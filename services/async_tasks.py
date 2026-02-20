"""
Elysium Async Task Processing (D5)
Background task runner for non-blocking operations like:
- Checkpoint merging
- Gradient aggregation
- Notification dispatch
- Audit log flushing
"""

import time
import logging
import threading
from queue import Queue, Empty
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)


class AsyncTaskRunner:
    """
    Background task runner with a bounded thread pool.
    Tasks are submitted and processed asynchronously.
    """

    def __init__(self, max_workers=4, queue_size=1000):
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="async-task"
        )
        self._queue = Queue(maxsize=queue_size)
        self._stats = {
            'submitted': 0,
            'completed': 0,
            'failed': 0,
        }
        self._lock = threading.Lock()
        self._running = True
        # Start dispatcher thread
        threading.Thread(target=self._dispatch_loop, daemon=True).start()

    def submit(self, fn, *args, task_name="unnamed", **kwargs):
        """
        Submit a task for async execution.

        Args:
            fn: Callable to execute
            task_name: Human-readable name for logging
            *args, **kwargs: Arguments to pass to fn
        """
        try:
            self._queue.put_nowait((fn, args, kwargs, task_name))
            with self._lock:
                self._stats['submitted'] += 1
        except Exception:
            logger.warning(f"Async task queue full, dropping: {task_name}")

    def _dispatch_loop(self):
        """Pull tasks from queue and submit to executor."""
        while self._running:
            try:
                fn, args, kwargs, task_name = self._queue.get(timeout=1)
                future = self._executor.submit(self._run_task, fn, args, kwargs, task_name)
            except Empty:
                continue
            except Exception as e:
                logger.error(f"Async dispatch error: {e}")

    def _run_task(self, fn, args, kwargs, task_name):
        """Execute a task with error handling."""
        try:
            fn(*args, **kwargs)
            with self._lock:
                self._stats['completed'] += 1
        except Exception as e:
            with self._lock:
                self._stats['failed'] += 1
            logger.error(f"Async task '{task_name}' failed: {e}")

    def get_stats(self):
        """Get task runner statistics."""
        with self._lock:
            return {
                **self._stats,
                'pending': self._queue.qsize(),
            }

    def shutdown(self, wait=True):
        """Shutdown the task runner."""
        self._running = False
        self._executor.shutdown(wait=wait)
