"""
Elysium A/B Test Traffic Router
Routes inference requests between model variants based on traffic split configuration.
Collects per-variant metrics for comparison.
"""

import copy
import json
import time
import random
import logging
import threading
from typing import Dict, Any, Optional, Tuple

logger = logging.getLogger('elysium.ab_router')


class ABRouter:
    """
    Routes inference traffic between model variants in A/B tests.
    Thread-safe with per-variant metric collection.
    """

    def __init__(self, db):
        self.db = db
        self._tests = {}      # test_id -> test config
        self._model_map = {}   # model_id -> list of active test_ids
        self._metrics = {}     # test_id -> {'a': {...}, 'b': {...}}
        self._lock = threading.Lock()

    def load_active_tests(self):
        """Load all active A/B tests from DB."""
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT * FROM ab_tests WHERE status='running'"
                ))
                tests = cur.fetchall()
        except Exception:
            tests = []

        with self._lock:
            self._tests.clear()
            self._model_map.clear()
            for t in tests:
                test_id = t['id']
                self._tests[test_id] = {
                    'id': test_id,
                    'model_a_id': t['model_a_id'],
                    'model_b_id': t['model_b_id'],
                    'traffic_split': t.get('traffic_split', 0.5),
                    'wallet_id': t.get('wallet_id'),
                }
                # Map both models to this test
                for mid in (t['model_a_id'], t['model_b_id']):
                    if mid not in self._model_map:
                        self._model_map[mid] = []
                    self._model_map[mid].append(test_id)
                # Init metrics
                if test_id not in self._metrics:
                    self._metrics[test_id] = {
                        'a': self._empty_metrics(),
                        'b': self._empty_metrics(),
                    }
        logger.info("Loaded %d active A/B tests.", len(tests))

    def route_request(self, model_id: int) -> Tuple[int, str]:
        """
        Given a requested model_id, decide which variant to serve.
        Returns (actual_model_id, variant_label) where variant is 'a' or 'b'.
        If model is not in any A/B test, returns (model_id, 'none').
        """
        with self._lock:
            test_ids = self._model_map.get(model_id, [])
            if not test_ids:
                return model_id, 'none'

            # Use the first active test for this model
            test_id = test_ids[0]
            test = self._tests.get(test_id)
            if not test:
                return model_id, 'none'

            split = test['traffic_split']
            if random.random() < split:
                return test['model_b_id'], 'b'
            else:
                return test['model_a_id'], 'a'

    def record_result(self, model_id: int, variant: str, latency: float, success: bool, tokens: int = 0):
        """Record inference result for A/B test metrics."""
        with self._lock:
            test_ids = self._model_map.get(model_id, [])
            if not test_ids or variant == 'none':
                return

            test_id = test_ids[0]
            metrics = self._metrics.get(test_id, {}).get(variant)
            if not metrics:
                return

            metrics['total_requests'] += 1
            metrics['total_latency'] += latency
            metrics['total_tokens'] += tokens
            if success:
                metrics['successes'] += 1
            else:
                metrics['failures'] += 1

    def get_test_metrics(self, test_id: int) -> Dict[str, Any]:
        """Get current metrics for an A/B test."""
        # Deep-copy metrics under lock to avoid race with concurrent record_result()
        with self._lock:
            raw = copy.deepcopy(self._metrics.get(test_id, {}))

        result = {}
        for variant in ('a', 'b'):
            m = raw.get(variant, self._empty_metrics())
            total = m['total_requests']
            result[variant] = {
                'total_requests': total,
                'avg_latency': m['total_latency'] / max(total, 1),
                'success_rate': m['successes'] / max(total, 1),
                'error_rate': m['failures'] / max(total, 1),
                'total_tokens': m['total_tokens'],
            }
        return result

    def flush_metrics_to_db(self):
        """Persist current metrics to the database."""
        with self._lock:
            tests_to_update = list(self._tests.items())

        for test_id, test in tests_to_update:
            metrics = self.get_test_metrics(test_id)
            wallet_id = test.get('wallet_id')
            if wallet_id:
                self.db.update_ab_test(test_id, wallet_id,
                    metrics=json.dumps(metrics))

    def determine_winner(self, test_id: int) -> Optional[str]:
        """
        Determine the winner of an A/B test based on collected metrics.
        Uses success rate as primary metric, latency as tiebreaker.
        Returns 'a', 'b', or None if insufficient data.
        """
        metrics = self.get_test_metrics(test_id)
        a = metrics.get('a', {})
        b = metrics.get('b', {})

        # Need minimum 50 requests per variant
        min_requests = 50
        if a.get('total_requests', 0) < min_requests or b.get('total_requests', 0) < min_requests:
            return None

        a_score = a.get('success_rate', 0) * 100 - a.get('avg_latency', 0) * 0.1
        b_score = b.get('success_rate', 0) * 100 - b.get('avg_latency', 0) * 0.1

        if abs(a_score - b_score) < 0.5:
            return None  # Too close to call
        return 'a' if a_score > b_score else 'b'

    @staticmethod
    def _empty_metrics() -> Dict[str, Any]:
        return {
            'total_requests': 0,
            'total_latency': 0.0,
            'successes': 0,
            'failures': 0,
            'total_tokens': 0,
        }
