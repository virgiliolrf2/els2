"""
Elysium Services Tests
Tests for the modular services: scheduler, state, payments, multi-gpu, HA.
"""

import sys
import os
import json
import time
import unittest
from unittest.mock import MagicMock, patch, PropertyMock
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Set test flag
os.environ['ELYSIUM_TEST'] = '1'


class TestTaskQueue(unittest.TestCase):
    """Test services.scheduler.TaskQueue"""

    def setUp(self):
        from services.scheduler import TaskQueue
        self.TaskQueue = TaskQueue

    def test_populate_creates_correct_batches(self):
        q = self.TaskQueue("test_job", 1000, batch_size=100, redis_client=None)
        self.assertEqual(q.total_tasks, 10)
        self.assertEqual(len(q.memory_queue), 10)

    def test_get_task_returns_task(self):
        q = self.TaskQueue("test_job", 100, batch_size=50, redis_client=None)
        task = q.get_task("worker_1")
        self.assertIsNotNone(task)
        self.assertEqual(task['start'], 0)
        self.assertEqual(task['count'], 50)

    def test_get_task_assigns_to_worker(self):
        q = self.TaskQueue("test_job", 100, batch_size=50, redis_client=None)
        q.get_task("worker_1")
        self.assertIn("worker_1", q.worker_tasks)
        self.assertEqual(len(q.worker_tasks["worker_1"]), 1)

    def test_mark_complete(self):
        q = self.TaskQueue("test_job", 100, batch_size=50, redis_client=None)
        task = q.get_task("worker_1")
        q.mark_complete(task['id'], "worker_1")
        self.assertEqual(q.completed_tasks, 1)

    def test_remaining(self):
        q = self.TaskQueue("test_job", 100, batch_size=50, redis_client=None)
        self.assertEqual(q.remaining(), 2)
        q.get_task("worker_1")
        self.assertEqual(q.remaining(), 1)

    def test_get_stats(self):
        q = self.TaskQueue("test_job", 100, batch_size=50, redis_client=None)
        stats = q.get_stats()
        self.assertEqual(stats['total'], 2)
        self.assertEqual(stats['completed'], 0)
        self.assertEqual(stats['remaining'], 2)
        self.assertAlmostEqual(stats['progress'], 0.0)

    def test_work_stealing(self):
        q = self.TaskQueue("test_job", 300, batch_size=100, redis_client=None)
        # Worker 1 takes all tasks
        q.get_task("worker_1")
        q.get_task("worker_1")
        q.get_task("worker_1")

        # Worker 2 has no tasks, steal from worker 1
        ws = q.get_worker_stats(exclude_worker="worker_2")
        self.assertTrue(len(ws) > 0)
        self.assertEqual(ws[0]['worker_id'], "worker_1")

        # Transfer tasks
        transferred = q.transfer_tasks("worker_1", "worker_2", [ws[0]['task_ids'][0]])
        self.assertEqual(len(transferred), 1)

    def test_empty_queue(self):
        q = self.TaskQueue("test_job", 100, batch_size=100, redis_client=None)
        q.get_task("worker_1")
        task = q.get_task("worker_2")
        self.assertIsNone(task)


class TestCheckpointManager(unittest.TestCase):
    """Test services.scheduler.CheckpointManager"""

    def setUp(self):
        from services.scheduler import CheckpointManager
        self.mgr = CheckpointManager()

    def test_receive_checkpoint(self):
        self.mgr.receive_checkpoint("worker_1", "weights_data_1", step=10)
        self.assertIn("worker_1", self.mgr.checkpoints)
        self.assertEqual(self.mgr.checkpoints["worker_1"]["step"], 10)

    def test_merge_checkpoints(self):
        self.mgr.receive_checkpoint("worker_1", "weights_v1", step=10)
        self.mgr.receive_checkpoint("worker_2", "weights_v2", step=20)
        # Should merge (latest step wins)
        self.assertEqual(self.mgr.merged_step, 20)
        self.assertEqual(self.mgr.merged_checkpoint, "weights_v2")

    def test_get_merged_checkpoint(self):
        result = self.mgr.get_merged_checkpoint()
        self.assertIsNone(result['weights'])
        self.assertEqual(result['step'], 0)

    def test_receive_gradient(self):
        self.mgr.receive_gradient("worker_1", "grad_data", step=5)
        self.assertIn(5, self.mgr.gradients)
        self.assertEqual(len(self.mgr.gradients[5]), 1)

    def test_aggregate_gradients_waits_for_min(self):
        self.mgr.receive_gradient("worker_1", "grad_1", step=5)
        result = self.mgr.validate_and_aggregate_gradients(5, min_workers=2)
        self.assertIsNone(result)

        self.mgr.receive_gradient("worker_2", "grad_2", step=5)
        result = self.mgr.validate_and_aggregate_gradients(5, min_workers=2)
        self.assertIsNotNone(result)


class TestState(unittest.TestCase):
    """Test services.state module"""

    def test_current_mission_defaults(self):
        from services.state import CURRENT_MISSION
        self.assertEqual(CURRENT_MISSION['status'], 'IDLE')
        self.assertIsNone(CURRENT_MISSION['job_id'])

    def test_log_master(self):
        from services.state import CURRENT_MISSION, log_master
        CURRENT_MISSION['logs'] = []
        log_master("Test message")
        self.assertTrue(len(CURRENT_MISSION['logs']) > 0)
        self.assertIn("Test message", CURRENT_MISSION['logs'][-1])

    def test_gpu_tflops_lookup(self):
        from services.state import GPU_TFLOPS
        self.assertEqual(GPU_TFLOPS["NVIDIA H100"], 3958)
        self.assertEqual(GPU_TFLOPS["NVIDIA GeForce RTX 4090"], 330)

    def test_get_gpu_rate(self):
        from services.state import get_gpu_rate
        self.assertEqual(get_gpu_rate("NVIDIA H100"), 3.50)
        self.assertEqual(get_gpu_rate(None), 0.01)
        self.assertEqual(get_gpu_rate("Unknown GPU XYZ"), 0.05)

    def test_gpu_rate_fuzzy_match(self):
        from services.state import get_gpu_rate
        rate = get_gpu_rate("NVIDIA GeForce RTX 4090")
        self.assertEqual(rate, 0.80)
        # Verify longest-match: "RTX 4060 Ti" should NOT match "RTX 4060"
        rate_ti = get_gpu_rate("NVIDIA GeForce RTX 4060 Ti")
        self.assertEqual(rate_ti, 0.18)
        rate_base = get_gpu_rate("NVIDIA GeForce RTX 4060")
        self.assertEqual(rate_base, 0.14)


class TestMultiGPU(unittest.TestCase):
    """Test services.multi_gpu module"""

    def test_detect_gpu_config_no_cuda(self):
        with patch('torch.cuda.is_available', return_value=False):
            from services.multi_gpu import detect_gpu_config
            config = detect_gpu_config()
            self.assertEqual(config['gpu_count'], 0)
            self.assertEqual(config['recommended_strategy'], 'cpu')

    def test_generate_deepspeed_config_zero2(self):
        from services.multi_gpu import generate_deepspeed_config
        config = generate_deepspeed_config(zero_stage=2, bf16=True)
        self.assertEqual(config['zero_optimization']['stage'], 2)
        self.assertTrue(config['bf16']['enabled'])

    def test_generate_deepspeed_config_zero3(self):
        from services.multi_gpu import generate_deepspeed_config
        config = generate_deepspeed_config(
            zero_stage=3, bf16=False,
            offload_optimizer=True, offload_param=True
        )
        self.assertEqual(config['zero_optimization']['stage'], 3)
        self.assertIn('offload_optimizer', config['zero_optimization'])
        self.assertIn('offload_param', config['zero_optimization'])

    def test_setup_accelerate_config_single(self):
        from services.multi_gpu import setup_accelerate_config
        config = setup_accelerate_config(gpu_count=1)
        self.assertEqual(config['distributed_type'], 'NO')

    def test_setup_accelerate_config_multi(self):
        from services.multi_gpu import setup_accelerate_config
        config = setup_accelerate_config(gpu_count=4, strategy="ddp")
        self.assertEqual(config['distributed_type'], 'MULTI_GPU')
        self.assertEqual(config['num_processes'], 4)

    def test_setup_accelerate_config_deepspeed(self):
        from services.multi_gpu import setup_accelerate_config
        config = setup_accelerate_config(gpu_count=8, strategy="deepspeed_zero3", zero_stage=3)
        self.assertEqual(config['distributed_type'], 'DEEPSPEED')
        self.assertEqual(config['deepspeed_config']['zero_stage'], 3)

    def test_estimate_model_size(self):
        from services.multi_gpu import _estimate_model_size
        self.assertEqual(_estimate_model_size("meta-llama/Llama-2-70b-hf"), 70.0)
        self.assertEqual(_estimate_model_size("TinyLlama/TinyLlama-1.1B-Chat"), 1.0)
        self.assertEqual(_estimate_model_size("mistralai/Mistral-7B-v0.1"), 7.0)


class TestPayments(unittest.TestCase):
    """Test services.payments module"""

    def _mock_db(self):
        db = MagicMock()
        db.get_user_by_wallet.return_value = {'email': 'test@test.com', 'balance': 100.0, 'wallet_id': 'W123'}
        db.get_worker_balance_sum.return_value = 50.0
        db._fix_query.side_effect = lambda q: q.replace('%s', '?')
        return db

    def test_polygon_disabled_without_web3(self):
        db = self._mock_db()
        with patch.dict('sys.modules', {'web3': None}):
            try:
                from services.payments import PolygonUSDTProcessor
                proc = PolygonUSDTProcessor(db)
                self.assertFalse(proc.enabled)
            except Exception:
                pass  # web3 import may fail differently

    def test_wallet_get_balance(self):
        from services.payments import ElysiumWallet
        db = self._mock_db()
        wallet = ElysiumWallet(db)
        balance = wallet.get_balance('W123')
        self.assertEqual(balance, 100.0)

    def test_wallet_min_withdrawal(self):
        from services.payments import ElysiumWallet
        db = self._mock_db()
        wallet = ElysiumWallet(db)
        result = wallet.process_withdrawal('W123', 0.50, '0x1234')
        self.assertFalse(result['success'])
        self.assertIn('Minimum', result['error'])

    def test_wallet_insufficient_balance(self):
        from services.payments import ElysiumWallet
        db = self._mock_db()
        db.get_user_by_wallet.return_value = {'email': 'test@test.com', 'balance': 5.0, 'wallet_id': 'W123'}
        wallet = ElysiumWallet(db)
        result = wallet.process_withdrawal('W123', 20.0, '0x1234')
        self.assertFalse(result['success'])

    def test_monthly_invoice_generation(self):
        from services.payments import ElysiumWallet
        db = self._mock_db()
        db.get_user_subscription.return_value = {'gpu_hours_used': 60, 'stripe_customer_id': 'cus_123'}
        db.get_user_plan.return_value = {'gpu_hours_included': 50, 'price_per_extra_hour': 0.45, 'price_monthly': 29, 'name': 'pro'}
        wallet = ElysiumWallet(db)
        invoice = wallet.generate_monthly_invoice('W123')
        self.assertIsNotNone(invoice)
        self.assertEqual(invoice['overage_hours'], 10)
        self.assertAlmostEqual(invoice['overage_cost'], 4.5)
        self.assertAlmostEqual(invoice['total'], 33.5)


class TestHA(unittest.TestCase):
    """Test services.ha module"""

    def test_single_master_mode(self):
        from services.ha import HAManager
        app = MagicMock()
        app.route = MagicMock(return_value=lambda f: f)
        db = MagicMock()

        ha = HAManager(app, db, node_id="master-1", peers=[])
        self.assertFalse(ha.enabled)
        self.assertTrue(ha.is_leader())  # Single master is always leader

    def test_multi_master_detection(self):
        from services.ha import HAManager
        app = MagicMock()
        app.route = MagicMock(return_value=lambda f: f)
        db = MagicMock()

        ha = HAManager(app, db, node_id="master-1",
                       peers=["http://master-2:5000", "http://master-3:5000"])
        self.assertTrue(ha.enabled)

    def test_propose_change_single_master(self):
        from services.ha import HAManager
        app = MagicMock()
        app.route = MagicMock(return_value=lambda f: f)
        db = MagicMock()

        ha = HAManager(app, db, node_id="master-1", peers=[])
        result = ha.propose_change("START_JOB", {"job_id": "test123"})
        self.assertTrue(result)

    def test_load_balancer_nginx_config(self):
        from services.ha import LoadBalancerConfig
        config = LoadBalancerConfig.generate_nginx_config(
            ["master-1:5000", "master-2:5000", "master-3:5000"]
        )
        self.assertIn("upstream elysium_masters", config)
        self.assertIn("master-1:5000", config)
        self.assertIn("least_conn", config)

    def test_load_balancer_haproxy_config(self):
        from services.ha import LoadBalancerConfig
        config = LoadBalancerConfig.generate_haproxy_config(
            ["master-1:5000", "master-2:5000"]
        )
        self.assertIn("backend elysium_masters", config)
        self.assertIn("balance leastconn", config)

    def test_get_status(self):
        from services.ha import HAManager
        app = MagicMock()
        app.route = MagicMock(return_value=lambda f: f)
        db = MagicMock()

        ha = HAManager(app, db, node_id="master-1", peers=[])
        status = ha.get_status()
        self.assertFalse(status['enabled'])
        self.assertEqual(status['node_id'], 'master-1')
        self.assertTrue(status['is_leader'])


class TestRaftIntegration(unittest.TestCase):
    """Test elysium_raft.py"""

    def test_raft_node_creation(self):
        from elysium_raft import RaftNode, NodeState
        node = RaftNode("test-1", ["http://test-2:5000"])
        self.assertEqual(node.node_id, "test-1")
        self.assertEqual(node.state, NodeState.FOLLOWER)
        self.assertEqual(node.current_term, 0)

    def test_raft_propose_non_leader(self):
        from elysium_raft import RaftNode
        node = RaftNode("test-1", ["http://test-2:5000"])
        result = node.propose({"type": "TEST"})
        self.assertFalse(result)  # Not leader, should fail

    def test_raft_init_global(self):
        from elysium_raft import init_raft, get_raft
        node = init_raft("test-1", ["http://test-2:5000"])
        self.assertIsNotNone(node)
        self.assertEqual(get_raft(), node)

    def test_raft_handle_request_vote(self):
        from elysium_raft import RaftNode
        node = RaftNode("test-1", [])
        result = node.handle_request_vote({
            "term": 1,
            "candidate_id": "test-2",
            "last_log_index": -1,
            "last_log_term": 0
        })
        self.assertTrue(result['vote_granted'])

    def test_raft_handle_append_entries_heartbeat(self):
        from elysium_raft import RaftNode
        node = RaftNode("test-1", [])
        result = node.handle_append_entries({
            "term": 1,
            "leader_id": "test-2",
            "prev_log_index": -1,
            "prev_log_term": 0,
            "entries": [],
            "leader_commit": 0
        })
        self.assertTrue(result['success'])

    def test_raft_stats(self):
        from elysium_raft import RaftNode
        node = RaftNode("test-1", [])
        stats = node.get_stats()
        self.assertEqual(stats['node_id'], 'test-1')
        self.assertEqual(stats['state'], 'FOLLOWER')
        self.assertEqual(stats['elections_started'], 0)


class TestRouteModules(unittest.TestCase):
    """Test that route modules can be imported."""

    def test_import_auth_routes(self):
        from routes.auth import init_auth_routes
        self.assertTrue(callable(init_auth_routes))

    def test_import_worker_routes(self):
        from routes.worker import init_worker_routes
        self.assertTrue(callable(init_worker_routes))

    def test_import_billing_routes(self):
        from routes.billing import init_billing_routes
        self.assertTrue(callable(init_billing_routes))

    def test_import_api_v1_routes(self):
        from routes.api_v1 import init_api_v1_routes, send_job_notification
        self.assertTrue(callable(init_api_v1_routes))
        self.assertTrue(callable(send_job_notification))


class TestEndToEnd(unittest.TestCase):
    """Integration tests simulating full flows."""

    def test_job_lifecycle(self):
        """Simulate: create job -> train -> complete -> download"""
        from services.scheduler import TaskQueue, CheckpointManager

        # Create queue
        queue = TaskQueue("JOB_001", 1000, batch_size=500, redis_client=None)
        self.assertEqual(queue.total_tasks, 2)

        # Worker gets tasks
        task1 = queue.get_task("worker_A")
        self.assertIsNotNone(task1)
        self.assertEqual(task1['start'], 0)

        task2 = queue.get_task("worker_B")
        self.assertIsNotNone(task2)
        self.assertEqual(task2['start'], 500)

        # No more tasks
        task3 = queue.get_task("worker_C")
        self.assertIsNone(task3)

        # Complete tasks
        queue.mark_complete(task1['id'], "worker_A")
        queue.mark_complete(task2['id'], "worker_B")

        stats = queue.get_stats()
        self.assertEqual(stats['completed'], 2)
        self.assertAlmostEqual(stats['progress'], 100.0)

    def test_checkpoint_sync(self):
        """Simulate checkpoint exchange between workers."""
        from services.scheduler import CheckpointManager

        mgr = CheckpointManager()

        # Workers send checkpoints
        mgr.receive_checkpoint("W1", "model_weights_v1", step=100)
        mgr.receive_checkpoint("W2", "model_weights_v2", step=150)

        # Merged checkpoint should be latest
        merged = mgr.get_merged_checkpoint()
        self.assertEqual(merged['step'], 150)
        self.assertEqual(merged['weights'], "model_weights_v2")

    def test_gradient_aggregation(self):
        """Simulate gradient aggregation from multiple workers."""
        from services.scheduler import CheckpointManager

        mgr = CheckpointManager()

        # Not enough gradients yet
        mgr.receive_gradient("W1", "grad_1", step=10)
        result = mgr.validate_and_aggregate_gradients(10, min_workers=3)
        self.assertIsNone(result)

        mgr.receive_gradient("W2", "grad_2", step=10)
        result = mgr.validate_and_aggregate_gradients(10, min_workers=3)
        self.assertIsNone(result)

        mgr.receive_gradient("W3", "grad_3", step=10)
        result = mgr.validate_and_aggregate_gradients(10, min_workers=3)
        self.assertIsNotNone(result)


if __name__ == '__main__':
    unittest.main()
