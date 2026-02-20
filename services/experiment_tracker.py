"""
Elysium Experiment Tracker Service
Auto-logs training metrics from jobs into the experiments system.
Hooks into training completion to capture final metrics.
"""

import json
import time
import threading


class ExperimentTracker:
    """
    Tracks training experiments automatically.
    Integrates with training jobs to log metrics per step.
    """

    def __init__(self, db):
        self.db = db
        self._active = {}  # job_id -> experiment_id
        self._lock = threading.Lock()

    def start_experiment(self, wallet_id, job_id, name=None, config=None):
        """Auto-create an experiment when a training job starts."""
        if not name:
            name = f"run-{job_id[:12]}"
        exp_id = self.db.create_experiment(
            wallet_id=wallet_id,
            name=name,
            description=f"Auto-tracked from job {job_id}",
            tags=json.dumps(['auto-tracked']),
            config=json.dumps(config or {}),
            job_id=job_id,
        )
        if exp_id:
            with self._lock:
                self._active[job_id] = exp_id
        return exp_id

    def log_step(self, job_id, step, metrics):
        """Log metrics for a given step. Called during training."""
        with self._lock:
            exp_id = self._active.get(job_id)
        if not exp_id:
            return False
        return self.db.log_experiment_metrics(exp_id, step, json.dumps(metrics))

    def complete_experiment(self, job_id, final_metrics=None, status='completed'):
        """Mark experiment as completed when job finishes."""
        with self._lock:
            exp_id = self._active.pop(job_id, None)
        if not exp_id:
            return False
        # Get the experiment to find wallet_id
        # We need wallet_id for update, try to find it
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT wallet_id FROM experiments WHERE id=%s"
                ), (exp_id,))
                row = cur.fetchone()
                if row:
                    updates = {'status': status}
                    if final_metrics:
                        updates['metrics'] = json.dumps(final_metrics)
                    self.db.update_experiment(exp_id, row['wallet_id'], **updates)
                    return True
        except Exception:
            pass
        return False

    def fail_experiment(self, job_id, error_msg=''):
        """Mark experiment as failed."""
        return self.complete_experiment(job_id, final_metrics={'error': error_msg}, status='failed')

    def get_active_experiments(self):
        """Return dict of currently tracked job_id -> experiment_id."""
        with self._lock:
            return dict(self._active)


def hook_into_training(tracker, job_id, wallet_id, training_params):
    """
    Hook called when a training job starts.
    Creates an experiment and returns the experiment_id.
    """
    config = {}
    if isinstance(training_params, dict):
        config = {
            'model': training_params.get('model', ''),
            'dataset': training_params.get('dataset', ''),
            'epochs': training_params.get('epochs', 0),
            'batch_size': training_params.get('batch_size', 0),
            'learning_rate': training_params.get('learning_rate', 0),
            'preset': training_params.get('preset', ''),
            'lora_r': training_params.get('lora_r', 0),
            'lora_alpha': training_params.get('lora_alpha', 0),
        }
    model_name = training_params.get('model', 'unknown') if isinstance(training_params, dict) else 'unknown'
    name = f"{model_name.split('/')[-1]}-{int(time.time()) % 100000}"
    return tracker.start_experiment(wallet_id, job_id, name=name, config=config)


def hook_into_completion(tracker, job_id, final_loss=None, gpu_hours=None):
    """
    Hook called when a training job completes.
    Finalizes the experiment with final metrics.
    """
    metrics = {}
    if final_loss is not None:
        metrics['loss'] = final_loss
    if gpu_hours is not None:
        metrics['gpu_hours'] = gpu_hours
    return tracker.complete_experiment(job_id, final_metrics=metrics)
