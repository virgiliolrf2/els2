"""
Elysium Checkpoint Manager — Extracted from master/scheduler

Manages checkpoint synchronization, gradient validation, and merging.
Enhanced with TTL-based cache cleanup and proper median aggregation.
"""

import time
import base64
import logging
import threading
from typing import Dict, Optional, List

import numpy as np

logger = logging.getLogger(__name__)


class CheckpointManager:
    """
    Manages checkpoint synchronization and gradient aggregation.

    Features:
    - Receives checkpoints from workers, merges via weighted average
    - Receives gradients, aggregates via coordinate-wise median (Byzantine-tolerant)
    - TTL-based eviction for stale checkpoints and gradients
    - Outlier detection for Byzantine gradient detection
    """

    def __init__(self, checkpoint_ttl: int = 600, gradient_ttl: int = 300):
        self.checkpoints: Dict[str, dict] = {}
        self.gradients: Dict[int, List[dict]] = {}
        self.merged_checkpoint = None
        self.merged_step = 0
        self.lock = threading.Lock()
        self.encryption_key = None
        self._checkpoint_ttl = checkpoint_ttl
        self._gradient_ttl = gradient_ttl

        # Start cache cleanup thread
        threading.Thread(target=self._cache_cleanup, daemon=True).start()

    def init_encryption(self) -> str:
        """Initialize encryption for the job."""
        try:
            from elysium_crypto import ElysiumCrypto
            crypto = ElysiumCrypto()
            self.encryption_key = crypto.get_key_b64()
            return self.encryption_key
        except ImportError:
            import os, base64 as b64
            key = os.urandom(32)
            self.encryption_key = b64.b64encode(key).decode()
            return self.encryption_key

    def _cache_cleanup(self):
        """Periodically evict stale checkpoints and gradients."""
        while True:
            time.sleep(60)
            now = time.time()
            with self.lock:
                # Evict old checkpoints
                stale = [wid for wid, ckpt in self.checkpoints.items()
                         if now - ckpt.get('timestamp', 0) > self._checkpoint_ttl]
                for wid in stale:
                    del self.checkpoints[wid]
                if stale:
                    logger.debug(f"Evicted {len(stale)} stale checkpoints")

                # Evict old gradients
                stale_steps = [step for step, grads in self.gradients.items()
                               if grads and now - grads[-1].get('timestamp', 0) > self._gradient_ttl]
                for step in stale_steps:
                    del self.gradients[step]

    def receive_checkpoint(self, worker_id: str, weights_b64: str, step: int):
        """Receive a checkpoint from a worker."""
        with self.lock:
            self.checkpoints[worker_id] = {
                'weights': weights_b64,
                'step': step,
                'timestamp': time.time()
            }
            if len(self.checkpoints) >= 2:
                self._merge_checkpoints()

    def _merge_checkpoints(self):
        """Merge checkpoints using weighted average by step count."""
        try:
            entries = list(self.checkpoints.values())
            if not entries:
                return

            if len(entries) == 1:
                self.merged_checkpoint = entries[0]['weights']
                self.merged_step = entries[0]['step']
                return

            decoded = []
            steps = []
            for entry in entries:
                try:
                    raw = base64.b64decode(entry['weights'])
                    arr = np.frombuffer(raw, dtype=np.float32).copy()
                    decoded.append(arr)
                    steps.append(max(entry['step'], 1))
                except Exception:
                    continue

            if not decoded:
                latest = max(entries, key=lambda x: x['step'])
                self.merged_checkpoint = latest['weights']
                self.merged_step = latest['step']
                return

            ref_len = len(decoded[0])
            compatible = [d for d in decoded if len(d) == ref_len]
            comp_steps = [s for d, s in zip(decoded, steps) if len(d) == ref_len]

            if len(compatible) < 2:
                latest = max(entries, key=lambda x: x['step'])
                self.merged_checkpoint = latest['weights']
                self.merged_step = latest['step']
                return

            total_steps = sum(comp_steps)
            weights = [s / total_steps for s in comp_steps]
            merged_arr = np.zeros_like(compatible[0])
            for arr, w in zip(compatible, weights):
                merged_arr += arr * w

            self.merged_checkpoint = base64.b64encode(merged_arr.tobytes()).decode('utf-8')
            self.merged_step = max(comp_steps)
        except Exception as e:
            logger.error(f"Checkpoint merge failed: {e}")
            if self.checkpoints:
                latest = max(self.checkpoints.values(), key=lambda x: x['step'])
                self.merged_checkpoint = latest['weights']
                self.merged_step = latest['step']

    def get_merged_checkpoint(self) -> dict:
        """Get the latest merged checkpoint."""
        with self.lock:
            return {
                'weights': self.merged_checkpoint,
                'step': self.merged_step
            }

    def receive_gradient(self, worker_id: str, gradient_b64: str, step: int):
        """Receive a gradient from a worker for aggregation."""
        with self.lock:
            if step not in self.gradients:
                self.gradients[step] = []
            self.gradients[step].append({
                'worker_id': worker_id,
                'gradient': gradient_b64,
                'timestamp': time.time()
            })

    def validate_and_aggregate_gradients(self, step: int, min_workers: int = 2) -> Optional[str]:
        """Aggregate gradients using coordinate-wise median (Byzantine-tolerant up to 49%)."""
        with self.lock:
            if step not in self.gradients or len(self.gradients[step]) < min_workers:
                return None
            grads = self.gradients[step]

            if len(grads) == 1:
                return grads[0]['gradient']

            decoded = []
            for g in grads:
                try:
                    raw = base64.b64decode(g['gradient'])
                    arr = np.frombuffer(raw, dtype=np.float32).copy()
                    decoded.append(arr)
                except Exception:
                    continue

            if not decoded:
                return grads[0]['gradient']

            ref_len = len(decoded[0])
            decoded = [d for d in decoded if len(d) == ref_len]

            if len(decoded) < min_workers:
                return grads[0]['gradient']

            stacked = np.stack(decoded, axis=0)
            median_grad = np.median(stacked, axis=0).astype(np.float32)

            return base64.b64encode(median_grad.tobytes()).decode('utf-8')

    def detect_outliers(self, step: int) -> list:
        """Detect outlier gradients using L2 norm deviation (>3 std from median)."""
        with self.lock:
            if step not in self.gradients or len(self.gradients[step]) < 3:
                return []

            grads = self.gradients[step]
            norms = []
            worker_ids = []

            for g in grads:
                try:
                    raw = base64.b64decode(g['gradient'])
                    arr = np.frombuffer(raw, dtype=np.float32)
                    norms.append(float(np.linalg.norm(arr)))
                    worker_ids.append(g['worker_id'])
                except Exception:
                    continue

            if len(norms) < 3:
                return []

            norms_arr = np.array(norms)
            median_norm = float(np.median(norms_arr))
            std_norm = float(np.std(norms_arr))

            if std_norm < 1e-8:
                return []

            outliers = []
            for norm, wid in zip(norms, worker_ids):
                deviation = abs(norm - median_norm) / std_norm
                if deviation > 3.0:
                    outliers.append({
                        'worker_id': wid,
                        'deviation': deviation,
                        'norm': norm,
                        'median_norm': median_norm
                    })
            return outliers

    def aggregate_batch(self, steps: list, min_workers: int = 2) -> dict:
        """Aggregate gradients across multiple steps in batch."""
        results = {}
        for step in steps:
            aggregated = self.validate_and_aggregate_gradients(step, min_workers)
            if aggregated:
                results[step] = aggregated
        return results
