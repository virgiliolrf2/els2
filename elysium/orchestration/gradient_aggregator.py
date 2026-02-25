"""
Async Gradient Aggregation for Elysium 2.0

Replaces the synchronous gradient processing in elysium_master.py (line ~1220)
with an asynchronous batch aggregation system designed for 500+ concurrent workers.

Architecture:
    Workers POST gradient -> 202 Accepted (immediate return)
    Background thread monitors GradientBuffers per (job_id, step)
    Aggregation fires when min_workers reached OR timeout expires
    Workers poll GET for aggregated result

Aggregation uses coordinate-wise median with outlier rejection,
matching the Byzantine-tolerant approach in elysium_coordinator.py.
"""

import numpy as np
import base64
import time
import threading
import logging
from typing import Dict, Optional, List, Tuple
from collections import defaultdict
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class GradientSubmission:
    """A single gradient submission from a worker."""
    worker_id: str
    gradient_b64: str
    metadata: dict = field(default_factory=dict)
    received_at: float = field(default_factory=time.time)

    @property
    def weight(self) -> float:
        return self.metadata.get("weight", 1.0)


class GradientBuffer:
    """Thread-safe buffer that collects gradients for a specific (job, step) pair.

    Gradients accumulate until one of two conditions triggers aggregation:
      1. The number of submissions reaches ``min_workers``.
      2. ``timeout`` seconds have elapsed since the buffer was created
         (so stragglers do not block the entire cohort).
    """

    def __init__(self, step: int, min_workers: int = 2, timeout: float = 10.0):
        self.step = step
        self.min_workers = min_workers
        self.timeout = timeout
        self.gradients: List[GradientSubmission] = []
        self.created_at: float = time.time()
        self.aggregated_result: Optional[str] = None
        self.lock = threading.Lock()

    # -- public API --------------------------------------------------------

    def add(self, worker_id: str, gradient_b64: str, metadata: Optional[dict] = None) -> int:
        """Add a gradient to the buffer.  Returns current buffer size."""
        submission = GradientSubmission(
            worker_id=worker_id,
            gradient_b64=gradient_b64,
            metadata=metadata or {},
        )
        with self.lock:
            self.gradients.append(submission)
            return len(self.gradients)

    def is_ready(self) -> bool:
        """Return True when the buffer should be aggregated.

        Ready when:
          - We have at least ``min_workers`` gradients, OR
          - The timeout has expired AND we have at least 2 gradients
            (need >= 2 for any meaningful aggregation).
        Already-aggregated buffers are never "ready" again.
        """
        with self.lock:
            if self.aggregated_result is not None:
                return False
            count = len(self.gradients)
            if count >= self.min_workers:
                return True
            if count >= 2 and (time.time() - self.created_at) >= self.timeout:
                return True
            return False

    def aggregate(self) -> str:
        """Aggregate buffered gradients using coordinate-wise median with
        outlier rejection.  Returns the aggregated gradient as a base64 string.

        This mirrors ``HierarchicalAggregator._weighted_median_aggregate``
        from ``elysium_coordinator.py`` so that both the sync and async
        paths produce identical results.

        Raises ``ValueError`` if fewer than 2 valid gradients are available.
        """
        with self.lock:
            if self.aggregated_result is not None:
                return self.aggregated_result

            decoded: List[np.ndarray] = []
            weights: List[float] = []
            valid_workers: List[str] = []

            for sub in self.gradients:
                try:
                    grad_bytes = base64.b64decode(sub.gradient_b64)
                    grad_array = np.frombuffer(grad_bytes, dtype=np.float32).copy()
                    decoded.append(grad_array)
                    weights.append(sub.weight)
                    valid_workers.append(sub.worker_id)
                except Exception as exc:
                    logger.warning(
                        "Skipping corrupt gradient from worker %s at step %d: %s",
                        sub.worker_id, self.step, exc,
                    )

            if len(decoded) < 2:
                raise ValueError(
                    f"Insufficient valid gradients for step {self.step}: "
                    f"{len(decoded)} decoded out of {len(self.gradients)} submitted"
                )

            stacked = np.stack(decoded)
            aggregated = _weighted_median_aggregate(stacked, weights)
            result_b64 = base64.b64encode(
                aggregated.astype(np.float32).tobytes()
            ).decode("utf-8")

            self.aggregated_result = result_b64
            logger.info(
                "Aggregated %d gradients for step %d (workers: %s)",
                len(decoded), self.step, ", ".join(valid_workers),
            )
            return result_b64


# ---------------------------------------------------------------------------
# Standalone aggregation helper (stateless, easy to unit-test)
# ---------------------------------------------------------------------------

def _weighted_median_aggregate(
    gradients: np.ndarray, weights: List[float]
) -> np.ndarray:
    """Coordinate-wise median with outlier rejection (Byzantine-tolerant).

    Improves upon ``HierarchicalAggregator._weighted_median_aggregate`` in
    ``elysium_coordinator.py`` by using Median Absolute Deviation (MAD)
    instead of mean+std for the outlier threshold.  MAD is a robust
    statistic that is not inflated by the very outliers we want to reject.

    Parameters
    ----------
    gradients : ndarray of shape (n_workers, gradient_dim)
    weights   : per-worker weights (e.g. proportional to batch size)

    Returns
    -------
    ndarray of shape (gradient_dim,) -- the aggregated gradient vector.
    """
    n_workers = gradients.shape[0]

    if n_workers <= 2:
        # Not enough diversity for outlier rejection -- weighted mean.
        w = np.asarray(weights, dtype=np.float64).reshape(-1, 1)
        w /= w.sum()
        return (gradients * w).sum(axis=0)

    # Step 1: coordinate-wise median (robust to < 50% Byzantine)
    median = np.median(gradients, axis=0)

    # Step 2: reject outliers using Median Absolute Deviation (MAD).
    # MAD is robust to up to 50% contamination, unlike mean+std which
    # gets inflated by the very outliers we are trying to detect.
    distances = np.linalg.norm(gradients - median, axis=1)
    median_dist = np.median(distances)
    # MAD with consistency constant 1.4826 (for normal distributions)
    mad = 1.4826 * median_dist
    # Threshold: median distance + 3 * MAD (generous but robust)
    threshold = median_dist + 3.0 * mad if mad > 0 else median_dist * 5.0

    mask = distances <= threshold

    if mask.sum() < 2:
        # Too many outliers -- fall back to pure median.
        logger.warning(
            "Byzantine scenario: %d/%d workers rejected, returning raw median",
            n_workers - int(mask.sum()), n_workers,
        )
        return median

    # Step 3: weighted mean of the non-outlier contributions.
    valid_grads = gradients[mask]
    valid_weights = np.asarray(weights, dtype=np.float64)[mask]
    valid_weights /= valid_weights.sum()
    return (valid_grads * valid_weights.reshape(-1, 1)).sum(axis=0)


# ---------------------------------------------------------------------------
# AsyncGradientAggregator -- the main public class
# ---------------------------------------------------------------------------

class AsyncGradientAggregator:
    """Asynchronous gradient aggregation with batch processing.

    Lifecycle (from a worker's perspective)::

        POST /api/job/gradient  ->  submit_gradient()  ->  202 Accepted
        GET  /api/job/gradient?step=N  ->  get_aggregated()  ->  result or None

    Internally a daemon thread (``_aggregation_loop``) polls active buffers
    every 0.5 s and triggers aggregation when conditions are met.

    Parameters
    ----------
    min_workers : int
        Minimum number of gradient submissions before a buffer is considered
        ready for aggregation.  Default 2.
    timeout_seconds : float
        Maximum wall-clock seconds to wait after a buffer is created before
        aggregating with whatever gradients are available.  Default 10.
    batch_size : int
        Maximum number of gradients accepted into a single buffer.  Once
        reached, additional submissions for the same (job, step) are rejected
        with ``{"accepted": False, "reason": "buffer_full"}``.  Default 32.
    poll_interval : float
        How often (seconds) the background thread checks buffers.  Default 0.5.
    max_completed_steps : int
        Number of completed step results to retain per job before eviction.
        Oldest results are evicted first.  Default 50.
    """

    def __init__(
        self,
        min_workers: int = 2,
        timeout_seconds: float = 10.0,
        batch_size: int = 32,
        poll_interval: float = 0.5,
        max_completed_steps: int = 50,
    ):
        # -- configuration --
        self._min_workers = min_workers
        self._timeout = timeout_seconds
        self._batch_size = batch_size
        self._poll_interval = poll_interval
        self._max_completed_steps = max_completed_steps

        # -- state --
        # job_id -> step -> GradientBuffer
        self._buffers: Dict[str, Dict[int, GradientBuffer]] = defaultdict(dict)
        # job_id -> step -> aggregated base64 result
        self._results: Dict[str, Dict[int, str]] = defaultdict(dict)
        self._lock = threading.Lock()

        # -- statistics (atomically updated under _lock) --
        self._stats = {
            "gradients_submitted": 0,
            "gradients_rejected": 0,
            "aggregations_completed": 0,
            "aggregation_errors": 0,
            "byzantine_detections": 0,
            "results_evicted": 0,
        }

        # -- background thread --
        self._running = True
        self._thread = threading.Thread(
            target=self._aggregation_loop, daemon=True, name="gradient-aggregator"
        )
        self._thread.start()
        logger.info(
            "AsyncGradientAggregator started (min_workers=%d, timeout=%.1fs, batch=%d)",
            min_workers, timeout_seconds, batch_size,
        )

    # -- public API --------------------------------------------------------

    def submit_gradient(
        self,
        job_id: str,
        worker_id: str,
        gradient_b64: str,
        step: int,
        metadata: Optional[dict] = None,
    ) -> dict:
        """Accept a gradient for deferred aggregation.

        Returns immediately with an acknowledgement dict.  The caller should
        respond to the worker with HTTP 202 Accepted.
        """
        with self._lock:
            # Reject if this step has already been aggregated and the result
            # is stored (the buffer itself may have been evicted already).
            if step in self._results.get(job_id, {}):
                self._stats["gradients_rejected"] += 1
                return {
                    "accepted": False,
                    "reason": "already_aggregated",
                    "step": step,
                }

            buf = self._buffers[job_id].get(step)

            # Create a new buffer if none exists for this (job, step).
            if buf is None:
                buf = GradientBuffer(
                    step=step,
                    min_workers=self._min_workers,
                    timeout=self._timeout,
                )
                self._buffers[job_id][step] = buf
                logger.debug(
                    "Created gradient buffer for job=%s step=%d", job_id, step
                )

            # Reject if buffer is already aggregated (still in _buffers
            # but aggregation happened inline or via race).
            if buf.aggregated_result is not None:
                self._stats["gradients_rejected"] += 1
                return {
                    "accepted": False,
                    "reason": "already_aggregated",
                    "step": step,
                }

            # Reject if buffer is full.
            current_count = len(buf.gradients)
            if current_count >= self._batch_size:
                self._stats["gradients_rejected"] += 1
                return {
                    "accepted": False,
                    "reason": "buffer_full",
                    "step": step,
                    "buffer_size": current_count,
                }

        # Add outside _lock (GradientBuffer has its own lock).
        count = buf.add(worker_id, gradient_b64, metadata)

        with self._lock:
            self._stats["gradients_submitted"] += 1

        logger.debug(
            "Gradient accepted: job=%s worker=%s step=%d (%d in buffer)",
            job_id, worker_id, step, count,
        )
        return {
            "accepted": True,
            "step": step,
            "buffer_size": count,
        }

    def get_aggregated(self, job_id: str, step: int) -> Optional[str]:
        """Return the aggregated gradient for ``(job_id, step)`` or ``None``
        if aggregation has not completed yet."""
        with self._lock:
            return self._results.get(job_id, {}).get(step)

    def get_stats(self) -> dict:
        """Return a snapshot of aggregation statistics."""
        with self._lock:
            stats = dict(self._stats)
        stats["active_buffers"] = sum(
            len(steps) for steps in self._buffers.values()
        )
        stats["completed_results"] = sum(
            len(steps) for steps in self._results.values()
        )
        stats["running"] = self._running
        return stats

    def shutdown(self) -> None:
        """Signal the background thread to stop and wait for it to finish."""
        logger.info("AsyncGradientAggregator shutting down ...")
        self._running = False
        self._thread.join(timeout=5.0)
        if self._thread.is_alive():
            logger.warning("Aggregation thread did not exit within 5 s")
        else:
            logger.info("AsyncGradientAggregator stopped cleanly")

    # -- background thread -------------------------------------------------

    def _aggregation_loop(self) -> None:
        """Continuously scan buffers and aggregate those that are ready.

        Runs as a daemon thread.  Exits when ``self._running`` is set to
        ``False``.
        """
        logger.debug("Aggregation loop started (poll_interval=%.2fs)", self._poll_interval)

        while self._running:
            try:
                self._scan_and_aggregate()
            except Exception:
                logger.exception("Unexpected error in aggregation loop")
            time.sleep(self._poll_interval)

        logger.debug("Aggregation loop exited")

    def _scan_and_aggregate(self) -> None:
        """One pass: find all ready buffers and aggregate them."""
        # Collect (job_id, step, buffer) triples that are ready.
        ready: List[Tuple[str, int, GradientBuffer]] = []

        with self._lock:
            for job_id, step_map in list(self._buffers.items()):
                for step, buf in list(step_map.items()):
                    if buf.is_ready():
                        ready.append((job_id, step, buf))

        if not ready:
            return

        for job_id, step, buf in ready:
            self._aggregate_buffer(job_id, step, buf)

    def _aggregate_buffer(
        self, job_id: str, step: int, buffer: GradientBuffer
    ) -> None:
        """Perform aggregation for a single buffer and store the result."""
        try:
            result_b64 = buffer.aggregate()
        except ValueError as exc:
            logger.error(
                "Aggregation failed for job=%s step=%d: %s", job_id, step, exc
            )
            with self._lock:
                self._stats["aggregation_errors"] += 1
                # Remove the broken buffer so it does not block future retries.
                self._buffers[job_id].pop(step, None)
            return
        except Exception:
            logger.exception(
                "Unexpected aggregation error for job=%s step=%d", job_id, step
            )
            with self._lock:
                self._stats["aggregation_errors"] += 1
            return

        with self._lock:
            self._results[job_id][step] = result_b64
            self._stats["aggregations_completed"] += 1

            # Evict old completed results to bound memory.
            self._evict_old_results(job_id)

            # Remove the buffer now that the result is stored.
            self._buffers[job_id].pop(step, None)
            if not self._buffers[job_id]:
                del self._buffers[job_id]

        logger.info(
            "Aggregation complete: job=%s step=%d (buffered %d gradients)",
            job_id, step, len(buffer.gradients),
        )

    def _evict_old_results(self, job_id: str) -> None:
        """Keep at most ``_max_completed_steps`` results per job.

        Must be called while holding ``self._lock``.
        """
        results = self._results.get(job_id)
        if results is None:
            return
        while len(results) > self._max_completed_steps:
            oldest_step = min(results.keys())
            del results[oldest_step]
            self._stats["results_evicted"] += 1
            logger.debug(
                "Evicted old aggregation result: job=%s step=%d", job_id, oldest_step
            )
