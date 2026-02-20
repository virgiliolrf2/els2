"""
Elysium Hyperparameter Tuning Engine
Uses Optuna for Bayesian optimization of training hyperparameters.
Falls back to random search if Optuna is not available.
"""

import json
import time
import math
import random
import logging
import threading
from typing import Dict, Any, Optional, List

logger = logging.getLogger('elysium.tuning_engine')

try:
    import optuna
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    HAS_OPTUNA = True
except ImportError:
    HAS_OPTUNA = False
    logger.warning("Optuna not installed, falling back to random search.")


class TuningEngine:
    """
    Manages hyperparameter tuning jobs.
    Spawns trials, evaluates results, selects best config.
    """

    def __init__(self, db, job_submit_fn=None):
        self.db = db
        self.job_submit_fn = job_submit_fn  # Function to submit training jobs
        self._running = {}  # tuning_job_id -> thread
        self._lock = threading.Lock()

    def start_tuning(self, tuning_job_id, wallet_id):
        """Start a tuning job in a background thread."""
        job = self.db.get_tuning_job(tuning_job_id, wallet_id)
        if not job:
            return False

        thread = threading.Thread(
            target=self._run_tuning,
            args=(tuning_job_id, wallet_id, job),
            daemon=True,
        )
        with self._lock:
            self._running[tuning_job_id] = thread
        thread.start()
        return True

    def stop_tuning(self, tuning_job_id, wallet_id):
        """Stop a running tuning job."""
        self.db.update_tuning_job(tuning_job_id, wallet_id,
                                  status='cancelled', completed_at=time.time())
        with self._lock:
            self._running.pop(tuning_job_id, None)

    def _run_tuning(self, tuning_job_id, wallet_id, job):
        """Execute tuning job (runs in background thread)."""
        search_space = json.loads(job.get('search_space') or '{}')
        strategy = job.get('strategy', 'bayesian')
        max_trials = job.get('max_trials', 20)

        best_loss = float('inf')
        best_params = {}

        if HAS_OPTUNA and strategy == 'bayesian':
            self._run_optuna(tuning_job_id, wallet_id, search_space, max_trials)
        else:
            # Random/grid search fallback
            for trial_num in range(max_trials):
                # Check if still running
                running_job = self.db.get_tuning_job(tuning_job_id, wallet_id)
                if not running_job or running_job['status'] != 'running':
                    break

                params = self._sample_params(search_space, strategy, trial_num, max_trials)
                trial_id = self.db.create_tuning_trial(
                    tuning_job_id, trial_num, json.dumps(params)
                )

                # Simulate or run actual training
                metrics = self._evaluate_trial(wallet_id, job, params)

                # Check if job was cancelled during evaluation
                running_job = self.db.get_tuning_job(tuning_job_id, wallet_id)
                if not running_job or running_job['status'] != 'running':
                    self.db.update_tuning_trial(trial_id,
                        metrics=json.dumps(metrics),
                        status='cancelled',
                        duration=metrics.get('duration', 0),
                    )
                    break

                self.db.update_tuning_trial(trial_id,
                    metrics=json.dumps(metrics),
                    status='completed',
                    duration=metrics.get('duration', 0),
                )

                loss = metrics.get('loss', float('inf'))
                if loss < best_loss:
                    best_loss = loss
                    best_params = params
                    self.db.update_tuning_job(tuning_job_id, wallet_id,
                        best_trial=json.dumps({
                            'trial_number': trial_num,
                            'params': params,
                            'metrics': metrics,
                        })
                    )

        # Mark as completed (only if not already cancelled)
        final_job = self.db.get_tuning_job(tuning_job_id, wallet_id)
        if final_job and final_job['status'] == 'running':
            self.db.update_tuning_job(tuning_job_id, wallet_id,
                                      status='completed', completed_at=time.time())
        with self._lock:
            self._running.pop(tuning_job_id, None)

    def _run_optuna(self, tuning_job_id, wallet_id, search_space, max_trials):
        """Run Bayesian optimization with Optuna."""
        best_loss = float('inf')

        def objective(trial):
            nonlocal best_loss
            # Check if still running
            running_job = self.db.get_tuning_job(tuning_job_id, wallet_id)
            if not running_job or running_job['status'] != 'running':
                raise optuna.TrialPruned()

            params = self._suggest_optuna_params(trial, search_space)
            trial_num = trial.number
            trial_id = self.db.create_tuning_trial(
                tuning_job_id, trial_num, json.dumps(params)
            )

            job = self.db.get_tuning_job(tuning_job_id, wallet_id)
            metrics = self._evaluate_trial(wallet_id, job, params)

            self.db.update_tuning_trial(trial_id,
                metrics=json.dumps(metrics),
                status='completed',
                duration=metrics.get('duration', 0),
            )

            loss = metrics.get('loss', float('inf'))
            if loss < best_loss:
                best_loss = loss
                self.db.update_tuning_job(tuning_job_id, wallet_id,
                    best_trial=json.dumps({
                        'trial_number': trial_num,
                        'params': params,
                        'metrics': metrics,
                    })
                )
            return loss

        study = optuna.create_study(direction='minimize')
        study.optimize(objective, n_trials=max_trials, catch=(Exception,))

    def _suggest_optuna_params(self, trial, search_space: Dict) -> Dict:
        """Map search space definition to Optuna suggestions."""
        params = {}
        for name, spec in search_space.items():
            stype = spec.get('type', 'categorical')
            if stype == 'log_uniform':
                params[name] = trial.suggest_float(name, spec['low'], spec['high'], log=True)
            elif stype == 'uniform':
                params[name] = trial.suggest_float(name, spec['low'], spec['high'])
            elif stype == 'int':
                params[name] = trial.suggest_int(name, spec['low'], spec['high'])
            elif stype == 'categorical':
                params[name] = trial.suggest_categorical(name, spec.get('values', [0]))
            else:
                params[name] = trial.suggest_categorical(name, spec.get('values', [0]))
        return params

    def _sample_params(self, search_space: Dict, strategy: str, trial_num: int, max_trials: int) -> Dict:
        """Sample hyperparameters using random or grid search."""
        params = {}
        for name, spec in search_space.items():
            stype = spec.get('type', 'categorical')
            if strategy == 'grid':
                params[name] = self._grid_sample(spec, stype, trial_num, max_trials)
            else:
                params[name] = self._random_sample(spec, stype)
        return params

    def _random_sample(self, spec: Dict, stype: str):
        if stype == 'log_uniform':
            log_low = math.log(spec['low'])
            log_high = math.log(spec['high'])
            return math.exp(random.uniform(log_low, log_high))
        elif stype == 'uniform':
            return random.uniform(spec['low'], spec['high'])
        elif stype == 'int':
            return random.randint(spec['low'], spec['high'])
        elif stype == 'categorical':
            return random.choice(spec.get('values', [0]))
        return 0

    def _grid_sample(self, spec: Dict, stype: str, idx: int, total: int):
        if stype in ('log_uniform', 'uniform'):
            low, high = spec['low'], spec['high']
            if stype == 'log_uniform':
                low, high = math.log(low), math.log(high)
            val = low + (high - low) * (idx / max(total - 1, 1))
            return math.exp(val) if stype == 'log_uniform' else val
        elif stype == 'int':
            step = max(1, (spec['high'] - spec['low']) // max(total, 1))
            return min(spec['low'] + idx * step, spec['high'])
        elif stype == 'categorical':
            values = spec.get('values', [0])
            return values[idx % len(values)]
        return 0

    def _evaluate_trial(self, wallet_id, job, params: Dict) -> Dict:
        """
        Evaluate a set of hyperparameters.
        If job_submit_fn is available, submit a real training job.
        Otherwise, simulate evaluation with synthetic loss.
        """
        start = time.time()

        if self.job_submit_fn:
            try:
                result = self.job_submit_fn(
                    wallet_id=wallet_id,
                    model=job.get('base_model', ''),
                    dataset=job.get('dataset', ''),
                    params=params,
                )
                duration = time.time() - start
                return {
                    'loss': result.get('final_loss', 0.5),
                    'accuracy': result.get('accuracy', 0),
                    'duration': duration,
                    'job_id': result.get('job_id', ''),
                }
            except Exception as e:
                return {
                    'loss': float('inf'),
                    'error': str(e),
                    'duration': time.time() - start,
                }

        # Simulation mode: produce realistic synthetic loss
        lr = params.get('learning_rate', 1e-4)
        epochs = params.get('epochs', 3)
        batch_size = params.get('batch_size', 8)
        lora_r = params.get('lora_r', 8)

        # Synthetic loss function (lower lr + more epochs + moderate batch = better)
        base_loss = 2.0
        lr_effect = -0.3 * math.log10(max(lr, 1e-8)) - 1.0
        epoch_effect = -0.08 * min(epochs, 10)
        batch_effect = -0.01 * math.log2(max(batch_size, 1))
        lora_effect = -0.02 * math.log2(max(lora_r, 1))
        noise = random.gauss(0, 0.05)
        loss = max(0.01, base_loss + lr_effect + epoch_effect + batch_effect + lora_effect + noise)

        # Penalize extreme learning rates
        if lr > 1e-2 or lr < 1e-6:
            loss += 0.5

        duration = random.uniform(5, 30)  # Simulated duration
        return {
            'loss': round(loss, 6),
            'accuracy': round(max(0, 1 - loss / 2), 4),
            'perplexity': round(math.exp(min(loss, 5)), 2),
            'duration': round(duration, 1),
        }
