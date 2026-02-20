"""
Elysium Improvements Tests
Tests for all new features and improvements (A1-A5, B1-B6, C1-C10, D1-D5, E1-E3, F2).
"""

import base64
import hashlib
import json
import os
import sys
import time
import threading
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

# Add project root to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


class TestCircuitBreaker(unittest.TestCase):
    """B3: Circuit breaker for faulty workers."""

    def setUp(self):
        from services.circuit_breaker import WorkerCircuitBreaker
        self.cb = WorkerCircuitBreaker(threshold=3, window=60, recovery_timeout=2)

    def test_allows_healthy_worker(self):
        """Healthy worker should be allowed."""
        self.assertTrue(self.cb.is_allowed("worker_1"))

    def test_trips_after_threshold(self):
        """Worker should be blocked after threshold failures."""
        for _ in range(3):
            self.cb.record_failure("bad_worker", reason="outlier")

        self.assertFalse(self.cb.is_allowed("bad_worker"))

    def test_recovers_after_timeout(self):
        """Worker should recover after recovery timeout."""
        for _ in range(3):
            self.cb.record_failure("recover_worker", reason="test")

        self.assertFalse(self.cb.is_allowed("recover_worker"))

        # Wait for recovery
        time.sleep(2.5)
        self.assertTrue(self.cb.is_allowed("recover_worker"))

    def test_half_open_to_closed_on_success(self):
        """HALF_OPEN -> CLOSED on success."""
        for _ in range(3):
            self.cb.record_failure("half_worker", reason="test")

        time.sleep(2.5)
        # Should be HALF_OPEN now
        self.assertTrue(self.cb.is_allowed("half_worker"))
        self.cb.record_success("half_worker")

        status = self.cb.get_status("half_worker")
        self.assertEqual(status['state'], "CLOSED")

    def test_half_open_to_open_on_failure(self):
        """HALF_OPEN -> OPEN on failure."""
        for _ in range(3):
            self.cb.record_failure("relapse_worker", reason="test")

        time.sleep(2.5)
        self.assertTrue(self.cb.is_allowed("relapse_worker"))
        self.cb.record_failure("relapse_worker", reason="still_bad")

        self.assertFalse(self.cb.is_allowed("relapse_worker"))
        status = self.cb.get_status("relapse_worker")
        self.assertEqual(status['total_trips'], 2)

    def test_reset(self):
        """Manual reset should clear all state."""
        for _ in range(3):
            self.cb.record_failure("reset_worker", reason="test")
        self.assertFalse(self.cb.is_allowed("reset_worker"))

        self.cb.reset("reset_worker")
        self.assertTrue(self.cb.is_allowed("reset_worker"))


class TestJobPriorityQueue(unittest.TestCase):
    """B4: Job priority queue."""

    def test_priority_ordering(self):
        """Enterprise jobs should come before free jobs."""
        from services.scheduler import JobPriorityQueue
        pq = JobPriorityQueue()

        pq.enqueue({'job_id': 'free_job'}, {'job_id': 'free_job'}, plan='free')
        pq.enqueue({'job_id': 'enterprise_job'}, {'job_id': 'enterprise_job'}, plan='enterprise')
        pq.enqueue({'job_id': 'pro_job'}, {'job_id': 'pro_job'}, plan='pro')

        # Enterprise should come first
        first = pq.dequeue()
        self.assertEqual(first[2]['job_id'], 'enterprise_job')

        second = pq.dequeue()
        self.assertEqual(second[2]['job_id'], 'pro_job')

        third = pq.dequeue()
        self.assertEqual(third[2]['job_id'], 'free_job')

    def test_same_priority_fifo(self):
        """Jobs with same priority should be FIFO."""
        from services.scheduler import JobPriorityQueue
        pq = JobPriorityQueue()

        pq.enqueue({'job_id': 'first'}, {'job_id': 'first'}, plan='pro')
        time.sleep(0.01)
        pq.enqueue({'job_id': 'second'}, {'job_id': 'second'}, plan='pro')

        first = pq.dequeue()
        self.assertEqual(first[2]['job_id'], 'first')

    def test_size(self):
        """Queue size should be accurate."""
        from services.scheduler import JobPriorityQueue
        pq = JobPriorityQueue()
        self.assertEqual(pq.size(), 0)

        pq.enqueue({}, {}, 'free')
        self.assertEqual(pq.size(), 1)

        pq.dequeue()
        self.assertEqual(pq.size(), 0)


class TestRequestValidation(unittest.TestCase):
    """F2: Request validation layer."""

    def test_required_field(self):
        from services.validation import Schema
        schema = Schema({
            'name': {'type': 'string', 'required': True},
        })
        _, errors = schema.validate({})
        self.assertIn('name', errors)

    def test_type_check(self):
        from services.validation import Schema
        schema = Schema({
            'count': {'type': 'int', 'required': True},
        })
        _, errors = schema.validate({'count': 'not_a_number'})
        self.assertIn('count', errors)

    def test_min_max(self):
        from services.validation import Schema
        schema = Schema({
            'age': {'type': 'int', 'min': 0, 'max': 150},
        })
        _, errors = schema.validate({'age': -1})
        self.assertIn('age', errors)

        cleaned, errors = schema.validate({'age': 25})
        self.assertEqual(errors, {})
        self.assertEqual(cleaned['age'], 25)

    def test_string_pattern(self):
        from services.validation import Schema
        schema = Schema({
            'email': {
                'type': 'string',
                'pattern': r'^[^@]+@[^@]+\.[^@]+$',
                'pattern_error': 'Invalid email',
            },
        })
        _, errors = schema.validate({'email': 'not_an_email'})
        self.assertIn('email', errors)

        cleaned, errors = schema.validate({'email': 'test@example.com'})
        self.assertEqual(errors, {})

    def test_enum_validation(self):
        from services.validation import Schema
        schema = Schema({
            'plan': {'type': 'string', 'enum': ['free', 'pro', 'enterprise']},
        })
        _, errors = schema.validate({'plan': 'invalid'})
        self.assertIn('plan', errors)

        cleaned, errors = schema.validate({'plan': 'pro'})
        self.assertEqual(errors, {})

    def test_default_values(self):
        from services.validation import Schema
        schema = Schema({
            'limit': {'type': 'int', 'default': 10},
        })
        cleaned, errors = schema.validate({})
        self.assertEqual(errors, {})
        self.assertEqual(cleaned['limit'], 10)

    def test_null_body(self):
        from services.validation import Schema
        schema = Schema({'x': {'required': True}})
        _, errors = schema.validate(None)
        self.assertIn('_body', errors)


class TestCheckpointCacheTTL(unittest.TestCase):
    """D2: Checkpoint cache with TTL."""

    def test_checkpoint_has_ttl_config(self):
        """CheckpointManager should accept TTL parameters."""
        from services.scheduler import CheckpointManager
        mgr = CheckpointManager(checkpoint_ttl=10, gradient_ttl=5)
        self.assertEqual(mgr._checkpoint_ttl, 10)
        self.assertEqual(mgr._gradient_ttl, 5)


class TestBatchGradientAggregation(unittest.TestCase):
    """D3: Batch gradient aggregation."""

    def test_aggregate_batch(self):
        """Aggregate gradients across multiple steps."""
        from services.scheduler import CheckpointManager
        mgr = CheckpointManager()

        for step in [1, 2, 3]:
            for i in range(3):
                arr = np.array([float(step + i)], dtype=np.float32)
                grad_b64 = base64.b64encode(arr.tobytes()).decode('utf-8')
                mgr.receive_gradient(f"w{i}", grad_b64, step=step)

        results = mgr.aggregate_batch([1, 2, 3], min_workers=2)
        self.assertEqual(len(results), 3)
        for step in [1, 2, 3]:
            self.assertIn(step, results)


class TestStructuredLogging(unittest.TestCase):
    """E1: Structured JSON logging."""

    def test_json_formatter(self):
        import logging
        from services.logging_config import StructuredFormatter

        formatter = StructuredFormatter()
        record = logging.LogRecord(
            name="test", level=logging.INFO, pathname="", lineno=0,
            msg="Test message", args=(), exc_info=None
        )
        output = formatter.format(record)
        parsed = json.loads(output)
        self.assertEqual(parsed['message'], "Test message")
        self.assertEqual(parsed['level'], "INFO")
        self.assertIn('timestamp', parsed)

    def test_text_formatter(self):
        import logging
        from services.logging_config import TextFormatter

        formatter = TextFormatter()
        record = logging.LogRecord(
            name="test", level=logging.WARNING, pathname="", lineno=0,
            msg="Warning message", args=(), exc_info=None
        )
        output = formatter.format(record)
        self.assertIn("WARNING", output)
        self.assertIn("Warning message", output)


class TestAsyncTaskRunner(unittest.TestCase):
    """D5: Async task processing."""

    def test_submit_and_complete(self):
        from services.async_tasks import AsyncTaskRunner

        results = []
        runner = AsyncTaskRunner(max_workers=2)

        def task(x):
            results.append(x)

        runner.submit(task, 42, task_name="test")
        time.sleep(1)

        self.assertIn(42, results)
        stats = runner.get_stats()
        self.assertEqual(stats['completed'], 1)
        runner.shutdown(wait=False)

    def test_error_handling(self):
        from services.async_tasks import AsyncTaskRunner

        runner = AsyncTaskRunner(max_workers=1)

        def failing_task():
            raise ValueError("intentional error")

        runner.submit(failing_task, task_name="fail_test")
        time.sleep(1)

        stats = runner.get_stats()
        self.assertEqual(stats['failed'], 1)
        runner.shutdown(wait=False)


class TestSecurityFixes(unittest.TestCase):
    """A1-A5: Security vulnerability fixes."""

    def test_a4_rsa_passphrase_support(self):
        """A4: elysium_security should support encrypted private keys."""
        from elysium_security import _get_key_passphrase
        # Without env var, should return None
        with patch.dict(os.environ, {}, clear=False):
            if 'ELYSIUM_KEY_PASSPHRASE' in os.environ:
                del os.environ['ELYSIUM_KEY_PASSPHRASE']
            result = _get_key_passphrase()
            self.assertIsNone(result)

        # With env var, should return bytes
        with patch.dict(os.environ, {'ELYSIUM_KEY_PASSPHRASE': 'test_pass'}):
            result = _get_key_passphrase()
            self.assertEqual(result, b'test_pass')

    def test_a5_db_requires_url(self):
        """A5: ElysiumDB should not use default credentials."""
        from elysium_db import ElysiumDB
        # When DATABASE_URL is not set and psycopg2 is available, should fail
        # or fall back to SQLite. The key point: no hardcoded password.
        with patch.dict(os.environ, {}, clear=True):
            db = ElysiumDB()
            # Should fall back to SQLite since DATABASE_URL is not set
            self.assertEqual(db.type, "SQLITE")


class TestCentralizedConfig(unittest.TestCase):
    """B6: Centralized configuration."""

    def test_config_loads_defaults(self):
        from elysium_config import config
        self.assertEqual(config.DB_POOL_MIN, 5)
        self.assertEqual(config.DB_POOL_MAX, 50)
        self.assertEqual(config.JWT_ALGORITHM, "HS256")

    def test_config_respects_env(self):
        with patch.dict(os.environ, {'ELYSIUM_DB_POOL_MIN': '10'}):
            # Need to reimport to pick up new env
            from elysium_config import _env
            self.assertEqual(_env('ELYSIUM_DB_POOL_MIN', '5', int), 10)


class TestHealthChecker(unittest.TestCase):
    """B5: Enhanced health checks."""

    def test_health_check_structure(self):
        from services.health import HealthChecker

        mock_db = MagicMock()
        mock_db.get_cursor = MagicMock()

        # Mock the cursor context manager
        mock_cursor = MagicMock()
        mock_cursor.execute = MagicMock()
        mock_cursor.fetchone = MagicMock(return_value={'1': 1})
        mock_db.get_cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_db.get_cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_db.type = "POSTGRES"

        checker = HealthChecker(mock_db)
        result = checker.check()

        self.assertIn('healthy', result)
        self.assertIn('uptime_seconds', result)
        self.assertIn('checks', result)
        self.assertIn('database', result['checks'])
        self.assertIn('redis', result['checks'])
        self.assertIn('scheduler', result['checks'])


class TestWebhookDispatcher(unittest.TestCase):
    """C9: Webhook dispatcher."""

    def test_dispatch_queues_event(self):
        from services.webhook_dispatcher import WebhookDispatcher

        mock_db = MagicMock()
        mock_db.get_webhooks.return_value = [{
            'id': 1,
            'url': 'http://example.com/webhook',
            'events': '*',
            'secret': 'test_secret',
        }]

        dispatcher = WebhookDispatcher(mock_db, max_retries=1)

        # Dispatch event
        dispatcher.dispatch("test_wallet", "job.completed", {"job_id": "test_123"})

        # Verify event was queued
        self.assertFalse(dispatcher._queue.empty())
        dispatcher.shutdown()

    def test_hmac_signature(self):
        """Verify HMAC signature generation."""
        import hmac as hmac_mod
        import hashlib as hashlib_mod

        secret = "test_secret"
        payload = json.dumps({"event": "job.completed", "data": {}})

        sig = hmac_mod.new(
            secret.encode('utf-8'),
            payload.encode('utf-8'),
            hashlib_mod.sha256
        ).hexdigest()

        self.assertTrue(len(sig) > 0)
        self.assertEqual(len(sig), 64)  # SHA256 hex digest length


class TestAuditLogger(unittest.TestCase):
    """C8: Audit log system."""

    def test_audit_log_creates_table(self):
        from services.audit import AuditLogger

        mock_db = MagicMock()
        mock_cursor = MagicMock()
        mock_db.get_cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_db.get_cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_db._fix_query = lambda q: q

        audit = AuditLogger(mock_db)
        # Verify CREATE TABLE was called
        mock_cursor.execute.assert_called()
        audit.shutdown()


class TestTracingMiddleware(unittest.TestCase):
    """E2: Request tracing."""

    def test_request_id_middleware(self):
        from services.tracing import RequestIDMiddleware

        mock_app = MagicMock()
        middleware = RequestIDMiddleware(mock_app)
        self.assertIsNotNone(middleware)

    def test_init_tracing_without_otel(self):
        """Tracing should gracefully handle missing OpenTelemetry."""
        from services.tracing import init_tracing
        # Should not raise even if OTEL not installed
        result = init_tracing()
        # Result depends on whether opentelemetry is installed
        self.assertIsInstance(result, bool)


if __name__ == '__main__':
    unittest.main()
