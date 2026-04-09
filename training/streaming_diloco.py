"""
Streaming DiLoCo -- Subset-Sequential Synchronization with Training Overlap

Standard DiLoCo syncs ALL parameters at once, requiring all-reduce over the
entire model.  Streaming DiLoCo divides parameters into K subsets and syncs
them round-robin: while subset i is being transmitted/aggregated, the model
continues training on all other subsets.

Benefits:
    - 400x less peak bandwidth (only 1/K of params in flight at a time)
    - Near-zero idle time (training overlaps with communication)
    - Cross-continent friendly (large transfers amortized over inner loop)

Reference:
    Douillard et al., "Streaming DiLoCo with Overlapping Communication"
    (DeepMind, Jan 2025).  arXiv:2501.18512

Usage:
    diloco = StreamingDiLoCo(model, inner_optimizer, num_subsets=6,
                              inner_steps=500)

    for batch in dataloader:
        loss = model(batch)
        diloco.inner_step(loss)

        if diloco.should_sync():
            pseudo_grad = diloco.compute_pseudo_gradient()
            # Only the current subset is non-zero
            compressed = distro.compress(pseudo_grad)
            p2p.publish_gradient(step, compressed)
            aggregated = p2p.pull_aggregated(step)
            if aggregated:
                diloco.apply_outer_update(distro.decompress(aggregated))
"""

import math
import time
import logging
import threading
from collections import deque
from typing import Dict, List, Optional, Callable, Any

import torch
import torch.nn as nn

from training.diloco_engine import DiLoCoEngine

logger = logging.getLogger(__name__)


class StreamingDiLoCo(DiLoCoEngine):
    """
    Extends DiLoCoEngine with subset-sequential synchronization.

    Parameters are divided into ``num_subsets`` groups.  Each outer sync
    only transmits/applies one subset, cycling through them round-robin.
    While subset *i* is in flight, training continues — the model only
    freezes the params being synced for the brief apply phase.

    Parameters
    ----------
    model : nn.Module
        PyTorch model.
    inner_optimizer : torch.optim.Optimizer
        Inner-loop optimizer.
    num_subsets : int
        Number of parameter subsets for streaming sync (default 10).
    overlap_training : bool
        If True, training continues during sync communication (default True).
    sync_timeout_s : float
        Max seconds to wait for a subset sync to complete (default 30).
    **kwargs
        Forwarded to DiLoCoEngine (outer_lr, inner_steps, adaptive, etc.).
    """

    def __init__(
        self,
        model: nn.Module,
        inner_optimizer: torch.optim.Optimizer,
        num_subsets: int = 6,
        overlap_training: bool = True,
        sync_timeout_s: float = 30.0,
        **kwargs,
    ):
        super().__init__(model, inner_optimizer, **kwargs)

        if num_subsets < 1:
            raise ValueError(f"num_subsets must be >= 1, got {num_subsets}")

        self.num_subsets = num_subsets
        self.overlap_training = overlap_training
        self.sync_timeout_s = sync_timeout_s
        self._network_weather = None  # Injected by master for adaptive timeouts
        self._chaos_scheduler = None  # Injected by master for tier-aware sync

        # Build the subset partition: list of K lists of param names.
        self._subsets: List[List[str]] = self._partition_parameters()
        self._current_subset_idx: int = 0

        # Background sync state
        self._sync_lock = threading.Lock()
        self._pending_syncs: deque = deque()  # queue of pending results (no lost updates)
        self._sync_thread: Optional[threading.Thread] = None
        self._sync_in_progress = False

        # Streaming-specific stats
        self._subset_sync_times: List[float] = []
        _param_numel = {n: p.numel() for n, p in self.model.named_parameters()}
        self._subset_sizes: List[int] = [
            sum(_param_numel.get(n, 0) for n in subset)
            for subset in self._subsets
        ]

        logger.info(
            "StreamingDiLoCo: %d subsets, sizes=%s, overlap=%s",
            num_subsets,
            [f"{s / 1e6:.1f}M" for s in self._subset_sizes],
            overlap_training,
        )

    def set_chaos_aware(self, network_weather=None, chaos_scheduler=None):
        """Inject NetworkWeather + ChaosScheduler for adaptive sync behavior."""
        self._network_weather = network_weather
        self._chaos_scheduler = chaos_scheduler

    def get_adaptive_timeout(self, worker_id: str = None) -> float:
        """
        Return adaptive sync timeout for a worker.

        Uses NetworkWeather stability data. Falls back to self.sync_timeout_s.
        """
        if worker_id and self._network_weather:
            return self._network_weather.get_adaptive_timeout(
                worker_id, base_timeout=self.sync_timeout_s
            )
        return self.sync_timeout_s

    def get_worker_inner_steps(self, worker_id: str = None) -> int:
        """
        Return tier-adjusted inner_steps for a worker.

        Stable workers sync more often (H=100–300).
        Unstable workers sync less (H=1000+).
        """
        if worker_id and self._chaos_scheduler:
            config = self._chaos_scheduler.get_training_config(worker_id)
            if config.get("inner_steps", 0) > 0:
                return config["inner_steps"]
        return self.inner_steps

    def _has_param(self, name: str) -> bool:
        """Check if model has a parameter by name."""
        return name in dict(self.model.named_parameters())

    def _partition_parameters(self) -> List[List[str]]:
        """
        Divide trainable parameters into K roughly equal subsets.

        Strategy: sort params by numel (largest first), then greedily
        assign each to the subset with the least total elements (bin packing).
        """
        trainable = [
            (name, param.numel())
            for name, param in self.model.named_parameters()
            if param.requires_grad
        ]

        if not trainable:
            return [[] for _ in range(self.num_subsets)]

        # Sort largest first for better bin packing
        trainable.sort(key=lambda x: x[1], reverse=True)

        subsets: List[List[str]] = [[] for _ in range(self.num_subsets)]
        subset_sizes = [0] * self.num_subsets

        for name, numel in trainable:
            # Assign to the smallest subset
            min_idx = subset_sizes.index(min(subset_sizes))
            subsets[min_idx].append(name)
            subset_sizes[min_idx] += numel

        return subsets

    def get_current_subset_names(self) -> List[str]:
        """Return param names in the current sync subset."""
        return self._subsets[self._current_subset_idx]

    def compute_pseudo_gradient(self) -> Dict[str, torch.Tensor]:
        """
        Compute pseudo-gradient for the CURRENT SUBSET only.

        Other subsets return zero tensors (effectively skipped in compression).
        This is the key bandwidth reduction: only 1/K of params per sync.
        """
        current_names = set(self._subsets[self._current_subset_idx])
        pseudo_grad: Dict[str, torch.Tensor] = {}

        for name, param in self.model.named_parameters():
            if not param.requires_grad:
                continue

            if name in current_names:
                # Active subset: compute real pseudo-gradient
                if name in self._global_params:
                    pseudo_grad[name] = (
                        param.detach().to(self.device)
                        - self._global_params[name].to(self.device)
                    )
                else:
                    pseudo_grad[name] = param.detach().clone().to(self.device)
            # Non-active subsets are simply omitted — not transmitted

        return pseudo_grad

    def apply_outer_update(
        self,
        aggregated_pseudo_grad: Dict[str, torch.Tensor],
    ) -> None:
        """
        Apply aggregated pseudo-gradient for the current subset only.

        Only parameters in the current subset are updated via Nesterov SGD.
        Other parameters continue training undisturbed.
        """
        t0 = time.monotonic()
        current_names = set(self._subsets[self._current_subset_idx])

        # Guard: skip advancement if no peers responded (empty gradient)
        # BUT if the subset itself has no params, advance normally
        relevant_grads = {
            k: v for k, v in aggregated_pseudo_grad.items()
            if k in current_names
        }
        if not relevant_grads and current_names:
            logger.warning(
                "Streaming sync subset %d: empty gradient, "
                "NOT advancing subset index (will retry next sync)",
                self._current_subset_idx,
            )
            return

        # Optional: clip only the subset gradient
        if self.max_grad_norm is not None:
            if relevant_grads:
                self._clip_pseudo_gradient(relevant_grads)
                aggregated_pseudo_grad.update(relevant_grads)

        with torch.no_grad():
            for name, param in self.model.named_parameters():
                if not param.requires_grad:
                    continue
                if name not in current_names:
                    continue
                if name not in aggregated_pseudo_grad:
                    continue

                grad = aggregated_pseudo_grad[name].to(self.device)

                # Nesterov momentum SGD
                if name not in self._outer_momentum_buffer:
                    self._outer_momentum_buffer[name] = torch.zeros_like(
                        grad, device=self.device
                    )

                v = self._outer_momentum_buffer[name]
                v.mul_(self.outer_momentum).add_(grad)
                update = self.outer_lr * (self.outer_momentum * v + grad)

                # Update global snapshot for this subset
                if name in self._global_params:
                    self._global_params[name].sub_(update)
                else:
                    self._global_params[name] = (
                        param.detach().clone().to(self.device).sub_(update)
                    )

            # Reset model params to updated global for this subset only
            for name, param in self.model.named_parameters():
                if name in current_names and name in self._global_params:
                    param.data.copy_(self._global_params[name].to(param.device))

        # Advance to next subset (round-robin)
        elapsed = time.monotonic() - t0
        self._subset_sync_times.append(elapsed)

        old_idx = self._current_subset_idx
        self._current_subset_idx = (self._current_subset_idx + 1) % self.num_subsets

        # Full cycle = one logical outer step
        if self._current_subset_idx == 0:
            self._outer_step_count += 1
            # Adapt BEFORE clearing history so it sees the loss data
            if self.adaptive:
                self._adapt_inner_steps()
            # Only reset inner step count on full cycle completion,
            # NOT after every subset (Bug 14 fix: avoids 10x slowdown)
            self._inner_step_count = 0
            self._loss_history.clear()

        logger.info(
            "Streaming sync subset %d/%d applied (%.2fms), "
            "params=%d, next_subset=%d",
            old_idx, self.num_subsets, elapsed * 1000,
            len(current_names), self._current_subset_idx,
        )

    def start_async_sync(
        self,
        send_fn: Callable[[Dict[str, torch.Tensor]], None],
        receive_fn: Callable[[], Optional[Dict[str, torch.Tensor]]],
    ) -> None:
        """
        Start an async sync for the current subset in a background thread.

        Args:
            send_fn: Callable that sends pseudo-gradient dict (handles compression).
            receive_fn: Callable that returns aggregated gradient or None.
        """
        if not self.overlap_training:
            # Synchronous fallback
            pseudo_grad = self.compute_pseudo_gradient()
            send_fn(pseudo_grad)
            aggregated = receive_fn()
            if aggregated:
                self.apply_outer_update(aggregated)
            return

        with self._sync_lock:
            if self._sync_in_progress:
                logger.warning("Sync already in progress, skipping")
                return
            self._sync_in_progress = True

        pseudo_grad = self.compute_pseudo_gradient()

        def _sync_worker():
            try:
                send_fn(pseudo_grad)
                aggregated = receive_fn()
                if aggregated is not None:
                    with self._sync_lock:
                        self._pending_syncs.append(aggregated)
            except Exception as e:
                logger.error("Async sync failed: %s", e)
            finally:
                with self._sync_lock:
                    self._sync_in_progress = False

        self._sync_thread = threading.Thread(
            target=_sync_worker, daemon=True, name="streaming-diloco-sync"
        )
        self._sync_thread.start()

    def try_apply_pending(self) -> bool:
        """
        Check if a background sync has completed and apply the result.

        Returns True if an update was applied.
        Call this periodically during training (e.g., every inner step).
        """
        with self._sync_lock:
            if self._sync_in_progress:
                return False
            if not self._pending_syncs:
                return False
            pending = self._pending_syncs.popleft()

        self.apply_outer_update(pending)
        return True

    def get_stats(self) -> dict:
        """Return streaming-specific stats on top of base DiLoCo stats."""
        base = super().get_stats()

        avg_subset_time = (
            sum(self._subset_sync_times) / len(self._subset_sync_times)
            if self._subset_sync_times
            else 0.0
        )

        base.update({
            "num_subsets": self.num_subsets,
            "current_subset_idx": self._current_subset_idx,
            "overlap_training": self.overlap_training,
            "sync_in_progress": self._sync_in_progress,
            "avg_subset_sync_time_ms": round(avg_subset_time * 1000, 2),
            "subset_sizes_M": [round(s / 1e6, 1) for s in self._subset_sizes],
            "bandwidth_reduction_factor": self.num_subsets,
            "total_subset_syncs": len(self._subset_sync_times),
        })
        return base

    def state_dict(self) -> dict:
        """Extend base state dict with streaming state."""
        base = super().state_dict()
        base.update({
            "num_subsets": self.num_subsets,
            "current_subset_idx": self._current_subset_idx,
            "subset_sync_times": self._subset_sync_times,
        })
        return base

    def load_state_dict(self, state: dict) -> None:
        """Restore streaming state."""
        super().load_state_dict(state)
        if "current_subset_idx" in state:
            self._current_subset_idx = state["current_subset_idx"]
        if "subset_sync_times" in state:
            self._subset_sync_times = state["subset_sync_times"]
        # Re-partition in case model structure changed
        self._subsets = self._partition_parameters()

    def __repr__(self) -> str:
        return (
            f"StreamingDiLoCo("
            f"subsets={self.num_subsets}, "
            f"current_subset={self._current_subset_idx}, "
            f"outer_lr={self.outer_lr}, "
            f"H={self.current_inner_steps}, "
            f"overlap={self.overlap_training}, "
            f"outer_steps={self._outer_step_count})"
        )
