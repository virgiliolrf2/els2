"""
Elysium Model Monitoring Worker
Background service that checks deployed models for drift, quality degradation, and bias.
Uses statistical tests (KL divergence, PSI, Wasserstein) to detect data drift.
"""

import json
import time
import math
import logging
import threading
from typing import Dict, Any, Optional, List

logger = logging.getLogger('elysium.monitor_worker')


class DriftDetector:
    """Statistical drift detection methods."""

    @staticmethod
    def kl_divergence(p: List[float], q: List[float]) -> float:
        """Compute KL divergence D_KL(P || Q)."""
        if len(p) != len(q) or len(p) == 0:
            return 0.0
        eps = 1e-10
        total = 0.0
        for pi, qi in zip(p, q):
            pi = max(pi, eps)
            qi = max(qi, eps)
            total += pi * math.log(pi / qi)
        return max(0.0, total)

    @staticmethod
    def psi(expected: List[float], actual: List[float]) -> float:
        """
        Population Stability Index.
        PSI < 0.1 = no drift, 0.1-0.2 = moderate, > 0.2 = significant.
        """
        if len(expected) != len(actual) or len(expected) == 0:
            return 0.0
        eps = 1e-10
        total = 0.0
        for e, a in zip(expected, actual):
            e = max(e, eps)
            a = max(a, eps)
            total += (a - e) * math.log(a / e)
        return abs(total)

    @staticmethod
    def wasserstein_1d(p: List[float], q: List[float]) -> float:
        """1D Wasserstein distance (Earth Mover's Distance)."""
        if not p or not q:
            return 0.0
        sp = sorted(p)
        sq = sorted(q)
        n = min(len(sp), len(sq))
        # Resample to same length
        if len(sp) != len(sq):
            sp = [sp[int(i * len(sp) / n)] for i in range(n)]
            sq = [sq[int(i * len(sq) / n)] for i in range(n)]
        return sum(abs(a - b) for a, b in zip(sp, sq)) / n

    @staticmethod
    def compute_stats(values: List[float]) -> Dict[str, float]:
        """Compute basic statistics for a list of values."""
        if not values:
            return {'mean': 0, 'std': 0, 'min': 0, 'max': 0, 'count': 0}
        n = len(values)
        mean = sum(values) / n
        variance = sum((x - mean) ** 2 for x in values) / max(n - 1, 1)
        return {
            'mean': mean,
            'std': math.sqrt(variance),
            'min': min(values),
            'max': max(values),
            'count': n,
        }


class MonitorWorker:
    """
    Background worker that periodically checks model health.
    Compares current inference distributions against training baselines.
    """

    def __init__(self, db, check_interval=300):
        self.db = db
        self.check_interval = check_interval
        self._running = False
        self._thread = None
        self._log_lock = threading.Lock()    # Hot path: inference logging
        self._check_lock = threading.Lock()  # Background checks
        self._inference_logs = {}  # model_id -> list of recent predictions

    def start(self):
        """Start the monitoring background loop."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logger.info("Background monitoring worker started.")

    def stop(self):
        """Stop the monitoring worker."""
        self._running = False

    def log_inference(self, model_id: int, input_features: Dict = None, output: Dict = None):
        """
        Log an inference event for monitoring.
        Called from the inference pipeline (hot path).
        Uses _log_lock only to minimize contention with background checks.
        """
        with self._log_lock:
            if model_id not in self._inference_logs:
                self._inference_logs[model_id] = []
            self._inference_logs[model_id].append({
                'timestamp': time.time(),
                'input': input_features or {},
                'output': output or {},
            })
            # Keep only last 1000 entries per model
            if len(self._inference_logs[model_id]) > 1000:
                self._inference_logs[model_id] = self._inference_logs[model_id][-1000:]

    def _loop(self):
        """Main monitoring loop."""
        while self._running:
            try:
                self._check_all_monitors()
            except Exception as e:
                logger.error("Error in check loop: %s", e)
            time.sleep(self.check_interval)

    def _check_all_monitors(self):
        """Check all active monitors for drift."""
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT mm.*, mr.name as model_name FROM model_monitors mm "
                    "JOIN model_registry mr ON mm.model_id = mr.id "
                    "WHERE mm.status='active'"
                ))
                monitors = cur.fetchall()
        except Exception:
            monitors = []

        now = time.time()
        for monitor in monitors:
            monitor_id = monitor['id']
            model_id = monitor['model_id']
            check_interval = monitor.get('check_interval', 3600)
            last_check = monitor.get('last_check', 0) or 0

            if now - last_check < check_interval:
                continue

            baseline = json.loads(monitor.get('baseline') or '{}')
            threshold = monitor.get('alert_threshold', 0.1)
            wallet_id = monitor['wallet_id']

            # Quick snapshot of logs under _log_lock, then process without lock
            with self._log_lock:
                logs = list(self._inference_logs.get(model_id, []))

            if not logs or not baseline:
                self.db.update_monitor(monitor_id, wallet_id, last_check=now)
                continue

            # Run drift checks (no lock held)
            drift_results = self._check_drift(baseline, logs)

            # Update last check
            self.db.update_monitor(monitor_id, wallet_id, last_check=now)

            # Check if any drift exceeds threshold
            for check_name, score in drift_results.items():
                if score > threshold:
                    severity = 'critical' if score > threshold * 3 else 'warning'
                    self.db.create_monitor_alert(
                        monitor_id=monitor_id,
                        alert_type=check_name,
                        severity=severity,
                        message=f"{check_name}: drift score {score:.4f} exceeds threshold {threshold}",
                        details=json.dumps({
                            'score': score,
                            'threshold': threshold,
                            'check': check_name,
                            'samples_checked': len(logs),
                        }),
                    )

    def _check_drift(self, baseline: Dict, logs: List[Dict]) -> Dict[str, float]:
        """
        Run drift checks comparing baseline stats to recent inference logs.
        Returns dict of check_name -> drift_score.
        """
        results = {}

        # Extract output probabilities/logits from logs
        output_values = []
        for log in logs[-500:]:
            out = log.get('output', {})
            if 'confidence' in out:
                output_values.append(out['confidence'])
            elif 'logits' in out:
                output_values.append(max(out['logits']) if isinstance(out['logits'], list) else 0)

        # Compare against baseline distribution
        baseline_dist = baseline.get('output_distribution', [])
        if output_values and baseline_dist:
            # Bin the values into histogram
            n_bins = min(len(baseline_dist), 20)
            current_hist = self._histogram(output_values, n_bins)
            baseline_hist = baseline_dist[:n_bins] if len(baseline_dist) >= n_bins else baseline_dist

            if len(current_hist) == len(baseline_hist):
                results['data_drift_psi'] = DriftDetector.psi(baseline_hist, current_hist)
                results['data_drift_kl'] = DriftDetector.kl_divergence(baseline_hist, current_hist)

        # Check response time drift
        response_times = [log.get('output', {}).get('latency', 0) for log in logs[-100:] if log.get('output', {}).get('latency')]
        baseline_latency = baseline.get('avg_latency', 0)
        if response_times and baseline_latency > 0:
            current_avg = sum(response_times) / len(response_times)
            latency_drift = abs(current_avg - baseline_latency) / max(baseline_latency, 0.001)
            results['latency_drift'] = latency_drift

        # Check accuracy drift (if ground truth available)
        accuracy_scores = [log.get('output', {}).get('accuracy', 0) for log in logs[-100:] if 'accuracy' in log.get('output', {})]
        baseline_accuracy = baseline.get('accuracy', 0)
        if accuracy_scores and baseline_accuracy > 0:
            current_accuracy = sum(accuracy_scores) / len(accuracy_scores)
            accuracy_drift = max(0, baseline_accuracy - current_accuracy)
            results['model_quality_drift'] = accuracy_drift

        return results

    def _histogram(self, values: List[float], n_bins: int) -> List[float]:
        """Create a normalized histogram from values."""
        if not values or n_bins <= 0:
            return []
        min_val = min(values)
        max_val = max(values)
        if max_val == min_val:
            return [1.0 / n_bins] * n_bins
        bin_width = (max_val - min_val) / n_bins
        counts = [0] * n_bins
        for v in values:
            idx = min(int((v - min_val) / bin_width), n_bins - 1)
            counts[idx] += 1
        total = sum(counts)
        if total == 0:
            return [1.0 / n_bins] * n_bins
        return [c / total for c in counts]

    def capture_baseline(self, model_id: int, wallet_id: str, sample_outputs: List[Dict] = None) -> Dict:
        """
        Capture a baseline snapshot for a model.
        Called when a model is deployed to production.
        """
        baseline = {
            'captured_at': time.time(),
            'model_id': model_id,
        }

        if sample_outputs:
            confidences = [o.get('confidence', 0) for o in sample_outputs if 'confidence' in o]
            latencies = [o.get('latency', 0) for o in sample_outputs if 'latency' in o]
            accuracies = [o.get('accuracy', 0) for o in sample_outputs if 'accuracy' in o]

            if confidences:
                baseline['output_distribution'] = self._histogram(confidences, 20)
                baseline['output_stats'] = DriftDetector.compute_stats(confidences)
            if latencies:
                baseline['avg_latency'] = sum(latencies) / len(latencies)
                baseline['latency_stats'] = DriftDetector.compute_stats(latencies)
            if accuracies:
                baseline['accuracy'] = sum(accuracies) / len(accuracies)

        return baseline
