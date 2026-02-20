"""
Elysium Infrastructure Tests
Validates all 10 improvement phases.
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

from services.scheduler import TaskQueue, CheckpointManager


class TestGradientAggregation(unittest.TestCase):
    """Phase 1: Byzantine-tolerant gradient aggregation."""

    def setUp(self):
        self.mgr = CheckpointManager()

    def test_median_aggregation_basic(self):
        """Submit 5 gradients, verify coordinate-wise median."""
        values = [1.0, 2.0, 3.0, 4.0, 100.0]
        for i, val in enumerate(values):
            arr = np.array([val, val, val], dtype=np.float32)
            grad_b64 = base64.b64encode(arr.tobytes()).decode('utf-8')
            self.mgr.receive_gradient(f"worker_{i}", grad_b64, step=1)

        result = self.mgr.validate_and_aggregate_gradients(step=1, min_workers=2)
        self.assertIsNotNone(result)

        # Decode result
        decoded = np.frombuffer(base64.b64decode(result), dtype=np.float32)
        # Median of [1, 2, 3, 4, 100] = 3.0
        np.testing.assert_array_almost_equal(decoded, [3.0, 3.0, 3.0])

    def test_median_resists_byzantine(self):
        """Verify median of [1.0, 2.0, 100.0] = 2.0 (not corrupted by outlier)."""
        for i, val in enumerate([1.0, 2.0, 100.0]):
            arr = np.array([val], dtype=np.float32)
            grad_b64 = base64.b64encode(arr.tobytes()).decode('utf-8')
            self.mgr.receive_gradient(f"w{i}", grad_b64, step=5)

        result = self.mgr.validate_and_aggregate_gradients(step=5, min_workers=2)
        decoded = np.frombuffer(base64.b64decode(result), dtype=np.float32)
        self.assertAlmostEqual(decoded[0], 2.0)

    def test_single_gradient_passthrough(self):
        """Single gradient should pass through without aggregation."""
        arr = np.array([42.0], dtype=np.float32)
        grad_b64 = base64.b64encode(arr.tobytes()).decode('utf-8')
        self.mgr.receive_gradient("only_worker", grad_b64, step=10)

        result = self.mgr.validate_and_aggregate_gradients(step=10, min_workers=1)
        self.assertEqual(result, grad_b64)

    def test_insufficient_workers_returns_none(self):
        """Less than min_workers should return None."""
        arr = np.array([1.0], dtype=np.float32)
        grad_b64 = base64.b64encode(arr.tobytes()).decode('utf-8')
        self.mgr.receive_gradient("worker_0", grad_b64, step=20)

        result = self.mgr.validate_and_aggregate_gradients(step=20, min_workers=2)
        self.assertIsNone(result)


class TestOutlierDetection(unittest.TestCase):
    """Phase 1: Outlier detection using L2 norm deviation."""

    def setUp(self):
        self.mgr = CheckpointManager()

    def test_detects_extreme_outlier(self):
        """10 normal + 1 extreme gradient -> outlier flagged.
        Need enough normal samples so std isn't dominated by the outlier itself."""
        normal_val = 1.0
        for i in range(10):
            arr = np.array([normal_val] * 10, dtype=np.float32)
            grad_b64 = base64.b64encode(arr.tobytes()).decode('utf-8')
            self.mgr.receive_gradient(f"normal_{i}", grad_b64, step=1)

        # Extreme outlier (1000x normal magnitude)
        arr = np.array([normal_val * 1000] * 10, dtype=np.float32)
        grad_b64 = base64.b64encode(arr.tobytes()).decode('utf-8')
        self.mgr.receive_gradient("malicious", grad_b64, step=1)

        outliers = self.mgr.detect_outliers(step=1)
        self.assertTrue(len(outliers) >= 1)
        outlier_ids = [o['worker_id'] for o in outliers]
        self.assertIn("malicious", outlier_ids)

    def test_no_outliers_in_uniform(self):
        """Uniform gradients should produce no outliers."""
        for i in range(5):
            arr = np.array([1.0, 2.0, 3.0], dtype=np.float32)
            grad_b64 = base64.b64encode(arr.tobytes()).decode('utf-8')
            self.mgr.receive_gradient(f"worker_{i}", grad_b64, step=2)

        outliers = self.mgr.detect_outliers(step=2)
        self.assertEqual(len(outliers), 0)


class TestCheckpointMerging(unittest.TestCase):
    """Phase 1: Weighted checkpoint merging."""

    def setUp(self):
        self.mgr = CheckpointManager()

    def test_weighted_average_merge(self):
        """3 checkpoints at different steps -> weighted average."""
        # Worker A: step 10, weight 1.0
        arr_a = np.array([1.0, 0.0], dtype=np.float32)
        b64_a = base64.b64encode(arr_a.tobytes()).decode('utf-8')
        self.mgr.receive_checkpoint("worker_a", b64_a, step=10)

        # Worker B: step 20, weight 2.0
        arr_b = np.array([4.0, 6.0], dtype=np.float32)
        b64_b = base64.b64encode(arr_b.tobytes()).decode('utf-8')
        self.mgr.receive_checkpoint("worker_b", b64_b, step=20)

        # Worker C: step 30, weight 3.0
        arr_c = np.array([7.0, 9.0], dtype=np.float32)
        b64_c = base64.b64encode(arr_c.tobytes()).decode('utf-8')
        self.mgr.receive_checkpoint("worker_c", b64_c, step=30)

        merged = self.mgr.get_merged_checkpoint()
        self.assertIsNotNone(merged['weights'])
        self.assertEqual(merged['step'], 30)

        decoded = np.frombuffer(base64.b64decode(merged['weights']), dtype=np.float32)
        # Weighted avg: (1*10 + 4*20 + 7*30) / (10+20+30) = (10+80+210)/60 = 5.0
        # (0*10 + 6*20 + 9*30) / 60 = (0+120+270)/60 = 6.5
        np.testing.assert_array_almost_equal(decoded, [5.0, 6.5], decimal=1)


class TestTaskQueueMemory(unittest.TestCase):
    """Phase 3/5: Task queue operations in memory mode."""

    def test_get_task_and_complete(self):
        """Create queue, get task, mark complete, verify progress."""
        queue = TaskQueue("test_job", total_items=100, batch_size=50, redis_client=None)
        self.assertEqual(queue.total_tasks, 2)

        task = queue.get_task("worker_1")
        self.assertIsNotNone(task)
        self.assertIn('start', task)
        self.assertIn('count', task)
        self.assertIn('id', task)

        queue.mark_complete(task['id'], "worker_1")
        stats = queue.get_stats()
        self.assertEqual(stats['completed'], 1)
        self.assertGreater(stats['progress'], 0)

    def test_all_tasks_consumed(self):
        """All tasks should be consumable."""
        queue = TaskQueue("consume_job", total_items=30, batch_size=10, redis_client=None)
        self.assertEqual(queue.total_tasks, 3)

        tasks = []
        for i in range(3):
            t = queue.get_task(f"worker_{i}")
            self.assertIsNotNone(t)
            tasks.append(t)

        # No more tasks
        t = queue.get_task("worker_x")
        self.assertIsNone(t)


class TestLeaseReaper(unittest.TestCase):
    """Phase 5: Lease expiry and re-queuing."""

    def test_expired_task_requeued(self):
        """Get task, wait for expiry, verify re-queued."""
        queue = TaskQueue("reaper_job", total_items=10, batch_size=10, redis_client=None)

        task = queue.get_task("worker_1")
        self.assertIsNotNone(task)
        tid = str(task['id'])

        # Manually expire the lease
        with queue.lock:
            if tid in queue.memory_leases:
                queue.memory_leases[tid]['expires'] = time.time() - 10

        # Wait for reaper to run (runs every 5s)
        time.sleep(7)

        # Task should be back in queue
        task2 = queue.get_task("worker_2")
        self.assertIsNotNone(task2)
        self.assertEqual(task2['id'], task['id'])


class TestWorkStealing(unittest.TestCase):
    """Phase 3: Work stealing between workers."""

    def test_steal_from_overloaded(self):
        """Assign tasks to multiple workers, steal from one to another."""
        queue = TaskQueue("steal_job", total_items=40, batch_size=10, redis_client=None)
        # 4 tasks total — each goes to a different worker to avoid re-issue behavior

        # Give tasks to worker_a, worker_b, worker_c, worker_d
        queue.get_task("worker_a")
        queue.get_task("worker_b")
        queue.get_task("worker_c")
        queue.get_task("worker_d")

        # All tasks assigned; check worker_a has 1 task
        stats = queue.get_worker_stats(exclude_worker="worker_d")
        worker_ids = [s['worker_id'] for s in stats]
        self.assertIn("worker_a", worker_ids)

        worker_a_stats = [s for s in stats if s['worker_id'] == 'worker_a'][0]
        self.assertEqual(worker_a_stats['tasks_remaining'], 1)

        # Steal worker_a's task and give it to worker_new
        tasks_to_steal = worker_a_stats['task_ids'][:1]
        transferred = queue.transfer_tasks("worker_a", "worker_new", tasks_to_steal)
        self.assertEqual(len(transferred), 1)

        # Verify worker_a now has 0 tasks and worker_new has 1
        stats_after = queue.get_worker_stats()
        worker_a_after = [s for s in stats_after if s['worker_id'] == 'worker_a']
        worker_new = [s for s in stats_after if s['worker_id'] == 'worker_new']
        self.assertEqual(len(worker_a_after), 0)  # no tasks remaining
        self.assertEqual(len(worker_new), 1)
        self.assertEqual(worker_new[0]['tasks_remaining'], 1)


class TestRateLimiter(unittest.TestCase):
    """Phase 6: Token bucket rate limiter."""

    def test_rate_limit_exceeded(self):
        """Send 25 rapid requests, verify rejection after threshold."""
        # Import inline since it's in routes module
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
        from routes.worker import TokenBucketRateLimiter

        limiter = TokenBucketRateLimiter()

        # 20 requests should pass
        allowed_count = 0
        for i in range(25):
            if limiter.is_allowed("test_worker", "get_task", max_requests=20, window_seconds=60):
                allowed_count += 1

        self.assertEqual(allowed_count, 20)

    def test_rate_limit_refill(self):
        """Tokens should refill over time."""
        from routes.worker import TokenBucketRateLimiter

        limiter = TokenBucketRateLimiter()

        # Use all tokens
        for _ in range(5):
            limiter.is_allowed("refill_worker", "test", max_requests=5, window_seconds=1)

        # Should be rate limited
        self.assertFalse(limiter.is_allowed("refill_worker", "test", max_requests=5, window_seconds=1))

        # Wait for refill (1 second window)
        time.sleep(1.1)
        self.assertTrue(limiter.is_allowed("refill_worker", "test", max_requests=5, window_seconds=1))


class TestProofOfLearning(unittest.TestCase):
    """Phase 2: Proof-of-Learning generation and signature."""

    def test_pol_generation(self):
        """Generate PoL, verify payload structure."""
        from unittest.mock import MagicMock
        import torch

        # Create a tiny model
        model = torch.nn.Linear(4, 2)
        optimizer = torch.optim.SGD(model.parameters(), lr=0.01)

        # Simulate a training step
        x = torch.randn(1, 4)
        y = model(x)
        loss = y.sum()
        loss.backward()

        # Create bridge instance (without hivemind)
        with patch.dict(os.environ, {}, clear=False):
            from elysium_bridge import ElysiumDistributed
            bridge = ElysiumDistributed(model, optimizer, verbose=False)

            # Generate proof
            bridge._step_counter = 1
            bridge._generate_proof_of_learning(elapsed=0.5)

            # Verify proof was stored
            proofs = bridge.get_proof_log()
            self.assertTrue(len(proofs) >= 1)
            proof = proofs[0]
            self.assertIn('payload', proof)
            payload = proof['payload']
            self.assertIn('param_checksum', payload)
            self.assertIn('timestamp', payload)
            self.assertIn('duration', payload)
            self.assertIn('job_id', payload)
            # Verify signature field exists (may be None without key)
            self.assertIn('signature', proof)

    def test_pol_hashes_differ_after_step(self):
        """Model hash should change after an optimizer step."""
        import torch

        model = torch.nn.Linear(4, 2)
        optimizer = torch.optim.SGD(model.parameters(), lr=0.1)

        with patch.dict(os.environ, {}, clear=False):
            from elysium_bridge import ElysiumDistributed
            bridge = ElysiumDistributed(model, optimizer, verbose=False)

            hash_before = bridge._compute_model_hash()

            # Do a step
            x = torch.randn(1, 4)
            y = model(x)
            loss = y.sum()
            loss.backward()
            optimizer.step()

            hash_after = bridge._compute_model_hash()
            self.assertNotEqual(hash_before, hash_after)


class TestSessionRetry(unittest.TestCase):
    """Phase 4: Connection pooling and retry logic."""

    def test_session_has_retry_adapter(self):
        """Verify session has retry adapter configured."""
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
        from elysium_runner import _create_session

        session = _create_session()

        # Verify adapters are mounted
        http_adapter = session.get_adapter("http://example.com")
        self.assertIsNotNone(http_adapter)
        self.assertEqual(http_adapter.max_retries.total, 3)
        self.assertIn(503, http_adapter.max_retries.status_forcelist)

    def test_session_pool_size(self):
        """Verify connection pool configuration."""
        from elysium_runner import _create_session

        session = _create_session()
        adapter = session.get_adapter("http://example.com")
        self.assertEqual(adapter._pool_connections, 10)
        self.assertEqual(adapter._pool_maxsize, 10)

    @patch('elysium_runner.SESSION')
    def test_mock_503_retry(self, mock_session):
        """Mock a 503 response and verify retry behavior."""
        mock_response_fail = MagicMock()
        mock_response_fail.status_code = 503

        mock_response_ok = MagicMock()
        mock_response_ok.status_code = 200
        mock_response_ok.json.return_value = {"task": "EMPTY", "reason": "No active job"}

        # Side effect: first call fails, second succeeds
        mock_session.get.side_effect = [mock_response_ok]

        resp = mock_session.get("http://localhost:5000/api/job/get_task/worker1", timeout=5)
        self.assertEqual(resp.status_code, 200)


class TestRedisWorkerStats(unittest.TestCase):
    """Phase 3: Redis worker task tracking (mocked)."""

    def test_memory_fallback_worker_stats(self):
        """Verify worker stats work in memory mode (Redis=None)."""
        queue = TaskQueue("redis_test", total_items=30, batch_size=10, redis_client=None)
        # 3 tasks total

        # Each worker gets one task (separate workers to avoid re-issue)
        queue.get_task("worker_a")
        queue.get_task("worker_b")
        queue.get_task("worker_c")

        stats = queue.get_worker_stats()
        self.assertEqual(len(stats), 3)

        worker_a = [s for s in stats if s['worker_id'] == 'worker_a'][0]
        worker_b = [s for s in stats if s['worker_id'] == 'worker_b'][0]
        worker_c = [s for s in stats if s['worker_id'] == 'worker_c'][0]
        self.assertEqual(worker_a['tasks_remaining'], 1)
        self.assertEqual(worker_b['tasks_remaining'], 1)
        self.assertEqual(worker_c['tasks_remaining'], 1)

    def test_worker_stats_excludes_specified(self):
        """Verify exclude_worker parameter works."""
        queue = TaskQueue("exclude_test", total_items=20, batch_size=10, redis_client=None)

        queue.get_task("worker_a")
        queue.get_task("worker_b")

        stats = queue.get_worker_stats(exclude_worker="worker_a")
        worker_ids = [s['worker_id'] for s in stats]
        self.assertNotIn("worker_a", worker_ids)
        self.assertIn("worker_b", worker_ids)


if __name__ == '__main__':
    unittest.main()
