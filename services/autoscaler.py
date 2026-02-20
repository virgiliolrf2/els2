"""
Elysium Auto-Scaler (C6)
Monitors queue depth and worker count to suggest scaling actions.
Integrates with external orchestrators (K8s, Docker Swarm) via callbacks.
"""

import time
import threading
import logging

logger = logging.getLogger(__name__)


class AutoScaler:
    """
    Monitors queue depth vs. worker count and emits scaling decisions.

    Uses a simple threshold-based approach:
    - Scale UP when pending_tasks / workers > queue_threshold
    - Scale DOWN when workers > min_workers and pending_tasks == 0 for cooldown period
    """

    def __init__(self, db, scheduler, min_workers=1, max_workers=100,
                 queue_threshold=50, check_interval=30, cooldown=300,
                 scale_up_callback=None, scale_down_callback=None):
        self.db = db
        self.scheduler = scheduler
        self.min_workers = min_workers
        self.max_workers = max_workers
        self.queue_threshold = queue_threshold
        self.check_interval = check_interval
        self.cooldown = cooldown
        self.scale_up_callback = scale_up_callback
        self.scale_down_callback = scale_down_callback
        self._last_scale_time = 0
        self._idle_since = None
        self._running = False
        self._history = []

    def start(self):
        """Start the autoscaler background thread."""
        self._running = True
        threading.Thread(target=self._monitor_loop, daemon=True, name="autoscaler").start()
        logger.info(f"AutoScaler started (min={self.min_workers}, max={self.max_workers}, "
                     f"threshold={self.queue_threshold})")

    def stop(self):
        self._running = False

    def _monitor_loop(self):
        while self._running:
            try:
                self._evaluate()
            except Exception as e:
                logger.error(f"AutoScaler error: {e}")
            time.sleep(self.check_interval)

    def _evaluate(self):
        now = time.time()

        # Get current metrics
        active_workers = len(self.db.get_active_workers(timeout=120))
        total_pending = 0
        for queue in self.scheduler.active_queues.values():
            total_pending += queue.remaining()

        # Record history for metrics
        self._history.append({
            'timestamp': now,
            'workers': active_workers,
            'pending': total_pending,
        })
        # Keep last 100 entries
        if len(self._history) > 100:
            self._history = self._history[-100:]

        # Check cooldown
        if now - self._last_scale_time < self.cooldown:
            return

        tasks_per_worker = total_pending / max(active_workers, 1)

        # Scale UP
        if tasks_per_worker > self.queue_threshold and active_workers < self.max_workers:
            desired = min(active_workers + max(1, active_workers // 2), self.max_workers)
            scale_count = desired - active_workers
            logger.info(
                f"AutoScaler: SCALE UP by {scale_count} "
                f"(pending={total_pending}, workers={active_workers}, "
                f"ratio={tasks_per_worker:.1f})"
            )
            self._last_scale_time = now
            self._idle_since = None
            if self.scale_up_callback:
                self.scale_up_callback(scale_count)

        # Scale DOWN
        elif total_pending == 0 and active_workers > self.min_workers:
            if self._idle_since is None:
                self._idle_since = now
            elif now - self._idle_since > self.cooldown:
                remove_count = max(1, (active_workers - self.min_workers) // 2)
                logger.info(
                    f"AutoScaler: SCALE DOWN by {remove_count} "
                    f"(idle for {now - self._idle_since:.0f}s)"
                )
                self._last_scale_time = now
                self._idle_since = None
                if self.scale_down_callback:
                    self.scale_down_callback(remove_count)
        else:
            self._idle_since = None

    def get_status(self):
        """Get autoscaler status for monitoring."""
        active_workers = len(self.db.get_active_workers(timeout=120))
        total_pending = sum(q.remaining() for q in self.scheduler.active_queues.values())
        return {
            'enabled': self._running,
            'active_workers': active_workers,
            'total_pending': total_pending,
            'min_workers': self.min_workers,
            'max_workers': self.max_workers,
            'history': self._history[-10:],
        }
