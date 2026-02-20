"""
Elysium Enhanced Health Checks (B5)
Provides deep health checks for all system components.
"""

import time
import logging

logger = logging.getLogger(__name__)


class HealthChecker:
    """Checks health of all system components and returns structured status."""

    def __init__(self, db, redis_client=None, scheduler=None):
        self.db = db
        self.redis = redis_client
        self.scheduler = scheduler
        self._start_time = time.time()

    def check(self):
        """Run all health checks and return combined status."""
        checks = {
            'database': self._check_db(),
            'redis': self._check_redis(),
            'scheduler': self._check_scheduler(),
        }

        overall = all(c['healthy'] for c in checks.values())
        uptime = time.time() - self._start_time

        return {
            'healthy': overall,
            'uptime_seconds': round(uptime, 1),
            'timestamp': time.time(),
            'checks': checks,
        }

    def _check_db(self):
        """Check database connectivity."""
        start = time.time()
        try:
            with self.db.get_cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
            latency = (time.time() - start) * 1000
            return {
                'healthy': True,
                'type': self.db.type,
                'latency_ms': round(latency, 1),
            }
        except Exception as e:
            return {
                'healthy': False,
                'type': getattr(self.db, 'type', 'unknown'),
                'error': str(e),
            }

    def _check_redis(self):
        """Check Redis connectivity."""
        if not self.redis:
            return {'healthy': True, 'status': 'not_configured'}
        start = time.time()
        try:
            self.redis.ping()
            latency = (time.time() - start) * 1000
            info = self.redis.info('memory')
            return {
                'healthy': True,
                'latency_ms': round(latency, 1),
                'memory_used_mb': round(info.get('used_memory', 0) / 1024 / 1024, 1),
            }
        except Exception as e:
            return {
                'healthy': False,
                'error': str(e),
            }

    def _check_scheduler(self):
        """Check scheduler status."""
        if not self.scheduler:
            return {'healthy': True, 'status': 'not_initialized'}
        try:
            active_queues = len(self.scheduler.active_queues)
            return {
                'healthy': True,
                'active_queues': active_queues,
            }
        except Exception as e:
            return {
                'healthy': False,
                'error': str(e),
            }
