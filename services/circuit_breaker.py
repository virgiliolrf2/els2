"""
Elysium Circuit Breaker
Tracks worker failures and temporarily bans workers with repeated outlier gradients
or excessive errors. Prevents a single faulty worker from degrading the swarm.
"""

import time
import threading
import logging

logger = logging.getLogger(__name__)


class WorkerCircuitBreaker:
    """
    Per-worker circuit breaker with three states:
    - CLOSED: worker is healthy, requests pass through
    - OPEN: worker is banned, requests are rejected
    - HALF_OPEN: ban period expired, next request is a test

    Trips after `threshold` failures within `window` seconds.
    Resets after `recovery_timeout` seconds.
    """

    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"

    def __init__(self, threshold=5, window=300, recovery_timeout=300):
        self.threshold = threshold
        self.window = window
        self.recovery_timeout = recovery_timeout
        self._workers = {}
        self._lock = threading.Lock()

    def _get_worker(self, worker_id):
        if worker_id not in self._workers:
            self._workers[worker_id] = {
                'state': self.CLOSED,
                'failures': [],
                'opened_at': None,
                'total_trips': 0,
            }
        return self._workers[worker_id]

    def is_allowed(self, worker_id):
        """Check if a worker is allowed to participate."""
        with self._lock:
            w = self._get_worker(worker_id)
            now = time.time()

            if w['state'] == self.CLOSED:
                return True
            elif w['state'] == self.OPEN:
                if now - w['opened_at'] >= self.recovery_timeout:
                    w['state'] = self.HALF_OPEN
                    logger.info(f"Circuit breaker HALF_OPEN for worker {worker_id[:12]}")
                    return True
                return False
            elif w['state'] == self.HALF_OPEN:
                return True

        return True

    def record_failure(self, worker_id, reason="unknown"):
        """Record a failure for a worker (outlier gradient, timeout, error)."""
        with self._lock:
            w = self._get_worker(worker_id)
            now = time.time()

            if w['state'] == self.HALF_OPEN:
                # Failed during recovery test -> back to OPEN
                w['state'] = self.OPEN
                w['opened_at'] = now
                w['total_trips'] += 1
                logger.warning(
                    f"Circuit breaker re-OPENED for worker {worker_id[:12]} "
                    f"(failed during recovery: {reason})"
                )
                return

            # Trim old failures outside the window
            w['failures'] = [t for t in w['failures'] if now - t < self.window]
            w['failures'].append(now)

            if len(w['failures']) >= self.threshold:
                w['state'] = self.OPEN
                w['opened_at'] = now
                w['total_trips'] += 1
                logger.warning(
                    f"Circuit breaker OPENED for worker {worker_id[:12]} "
                    f"({len(w['failures'])} failures in {self.window}s, reason: {reason})"
                )

    def record_success(self, worker_id):
        """Record a success — resets HALF_OPEN to CLOSED."""
        with self._lock:
            w = self._get_worker(worker_id)
            if w['state'] == self.HALF_OPEN:
                w['state'] = self.CLOSED
                w['failures'] = []
                logger.info(f"Circuit breaker CLOSED for worker {worker_id[:12]} (recovered)")

    def get_status(self, worker_id):
        """Get circuit breaker status for a worker."""
        with self._lock:
            w = self._get_worker(worker_id)
            return {
                'state': w['state'],
                'failures_in_window': len([
                    t for t in w['failures']
                    if time.time() - t < self.window
                ]),
                'total_trips': w['total_trips'],
            }

    def get_all_statuses(self):
        """Get status summary for all tracked workers."""
        with self._lock:
            result = {}
            for wid, w in self._workers.items():
                result[wid] = {
                    'state': w['state'],
                    'total_trips': w['total_trips'],
                }
            return result

    def reset(self, worker_id):
        """Manually reset a worker's circuit breaker."""
        with self._lock:
            if worker_id in self._workers:
                self._workers[worker_id] = {
                    'state': self.CLOSED,
                    'failures': [],
                    'opened_at': None,
                    'total_trips': 0,
                }
