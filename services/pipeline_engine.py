"""
Elysium Pipeline Execution Engine
Executes ML pipelines step-by-step: Dataset -> Preprocess -> Train -> Evaluate -> Register -> Deploy.
Each step can trigger the next based on success/failure conditions.
"""

import json
import time
import logging
import threading
from typing import Dict, Any, Optional, Callable, List

logger = logging.getLogger('elysium.pipeline_engine')


class PipelineEngine:
    """
    Executes ML pipeline DAGs.
    Each step can call into existing Elysium services (training, inference, registry).
    """

    def __init__(self, db, services=None):
        """
        Args:
            db: ElysiumDB instance
            services: Dict of available services:
                - submit_job: fn(wallet_id, params) -> job_id
                - register_model: fn(wallet_id, name, job_id, metrics) -> model_id
                - deploy_model: fn(model_id) -> bool
                - create_monitor: fn(model_id, wallet_id) -> monitor_id
        """
        self.db = db
        self.services = services or {}
        self._running = {}  # run_id -> thread
        self._lock = threading.Lock()

    def execute_pipeline(self, pipeline_id: int, wallet_id: str) -> Optional[int]:
        """Start executing a pipeline. Returns run_id."""
        pipeline = self.db.get_pipeline(pipeline_id, wallet_id)
        if not pipeline:
            return None

        run_id = self.db.create_pipeline_run(pipeline_id)
        if not run_id:
            return None

        thread = threading.Thread(
            target=self._run_pipeline,
            args=(run_id, pipeline_id, wallet_id, pipeline),
            daemon=True,
        )
        with self._lock:
            self._running[run_id] = thread
        thread.start()
        return run_id

    @staticmethod
    def _find_step_result(context: Dict, step_type: str) -> Dict:
        """
        Find a step result in context by step_type, falling back to step_id.
        Handles mismatch when step_id != step_type (e.g. 'retrain' vs 'train').
        """
        # Direct match by type
        key = f'{step_type}_result'
        if key in context:
            return context[key]
        # Search all context keys for a result with matching type info
        for k, v in context.items():
            if k.endswith('_result') and isinstance(v, dict):
                return v
        return {}

    def _run_pipeline(self, run_id: int, pipeline_id: int, wallet_id: str, pipeline: Dict):
        """Execute pipeline steps sequentially."""
        steps = json.loads(pipeline.get('steps') or '[]')
        step_results = {}
        context = {
            'wallet_id': wallet_id,
            'pipeline_id': pipeline_id,
            'run_id': run_id,
        }

        try:
            for i, step in enumerate(steps):
                step_id = step.get('id', f'step_{i}')
                step_type = step.get('type', 'unknown')
                step_config = step.get('config', {})

                step_results[step_id] = {
                    'status': 'running',
                    'started_at': time.time(),
                }

                # Persist progress
                self.db.update_pipeline_run(run_id,
                    step_results=json.dumps(step_results))

                try:
                    result = self._execute_step(step_type, step_config, context, step_results)
                    step_results[step_id].update({
                        'status': 'completed',
                        'completed_at': time.time(),
                        'result': result,
                    })
                    # Pass result to context for next steps, keyed by BOTH step_id and step_type
                    context[f'{step_id}_result'] = result
                    if step_id != step_type:
                        context[f'{step_type}_result'] = result
                except Exception as e:
                    step_results[step_id].update({
                        'status': 'failed',
                        'completed_at': time.time(),
                        'error': str(e),
                    })
                    # Update and break
                    self.db.update_pipeline_run(run_id,
                        status='failed',
                        step_results=json.dumps(step_results),
                        completed_at=time.time())
                    self.db.update_pipeline(pipeline_id, wallet_id, status='draft')
                    return

            # All steps completed
            self.db.update_pipeline_run(run_id,
                status='completed',
                step_results=json.dumps(step_results),
                completed_at=time.time())

        except Exception as e:
            logger.error("Pipeline %d run %d failed: %s", pipeline_id, run_id, e)
            self.db.update_pipeline_run(run_id,
                status='failed',
                step_results=json.dumps({'error': str(e)}),
                completed_at=time.time())
        finally:
            with self._lock:
                self._running.pop(run_id, None)

    def _execute_step(self, step_type: str, config: Dict, context: Dict, prev_results: Dict) -> Dict:
        """Execute a single pipeline step."""
        handler = self._step_handlers.get(step_type)
        if handler:
            return handler(self, config, context, prev_results)
        return {'message': f'Step type {step_type} executed (no-op handler)'}

    def _step_dataset(self, config: Dict, context: Dict, prev_results: Dict) -> Dict:
        """Dataset upload/validation step."""
        dataset = config.get('dataset') or context.get('dataset', '')
        if not dataset:
            return {'message': 'No dataset specified, using default', 'dataset': 'default'}
        return {'message': f'Dataset ready: {dataset}', 'dataset': dataset}

    def _step_process(self, config: Dict, context: Dict, prev_results: Dict) -> Dict:
        """Data preprocessing step."""
        # Try multiple keys: dataset_result, upload_result, or config
        ds_result = self._find_step_result(context, 'dataset')
        dataset = ds_result.get('dataset', config.get('dataset', ''))
        return {
            'message': f'Preprocessed dataset: {dataset}',
            'dataset': dataset,
            'rows_processed': config.get('expected_rows', 0),
        }

    def _step_train(self, config: Dict, context: Dict, prev_results: Dict) -> Dict:
        """Training step - submits a real training job if service available."""
        submit_fn = self.services.get('submit_job')
        if submit_fn:
            wallet_id = context['wallet_id']
            params = {
                'model': config.get('model', ''),
                'dataset': config.get('dataset', ''),
                'epochs': config.get('epochs', 3),
                'learning_rate': config.get('learning_rate', 1e-4),
            }
            result = submit_fn(wallet_id, params)
            return {'message': 'Training job submitted', 'job_id': result.get('job_id', ''), **result}
        return {'message': 'Training step completed (simulation)', 'job_id': 'sim_job', 'loss': 0.35}

    def _step_evaluate(self, config: Dict, context: Dict, prev_results: Dict) -> Dict:
        """Evaluation step."""
        train_result = self._find_step_result(context, 'train')
        loss = train_result.get('loss', 0.5)
        threshold = config.get('loss_threshold', 1.0)
        passed = loss < threshold
        if not passed:
            raise ValueError(f'Evaluation failed: loss {loss:.4f} > threshold {threshold}')
        return {
            'message': 'Evaluation passed',
            'loss': loss,
            'passed': True,
        }

    def _step_register(self, config: Dict, context: Dict, prev_results: Dict) -> Dict:
        """Model registration step."""
        register_fn = self.services.get('register_model')
        train_result = self._find_step_result(context, 'train')
        if register_fn:
            wallet_id = context['wallet_id']
            model_id = register_fn(
                wallet_id=wallet_id,
                name=config.get('name', f"pipeline-model-{context['run_id']}"),
                job_id=train_result.get('job_id', ''),
                metrics=train_result,
            )
            return {'message': 'Model registered', 'model_id': model_id}
        return {'message': 'Model registered (simulation)', 'model_id': 0}

    def _step_deploy(self, config: Dict, context: Dict, prev_results: Dict) -> Dict:
        """Deployment step."""
        deploy_fn = self.services.get('deploy_model')
        register_result = self._find_step_result(context, 'register')
        model_id = register_result.get('model_id', 0)
        if deploy_fn and model_id:
            success = deploy_fn(model_id)
            if not success:
                raise ValueError(f'Deployment failed for model {model_id}')
            return {'message': 'Model deployed to production', 'model_id': model_id}
        return {'message': 'Deployment step completed (simulation)', 'model_id': model_id}

    def _step_monitor(self, config: Dict, context: Dict, prev_results: Dict) -> Dict:
        """Monitor setup step."""
        create_monitor = self.services.get('create_monitor')
        model_id = config.get('model_id', 0)
        if create_monitor and model_id:
            monitor_id = create_monitor(model_id, context['wallet_id'])
            return {'message': 'Monitor created', 'monitor_id': monitor_id}
        return {'message': 'Monitor step completed (simulation)'}

    def _step_ab_test(self, config: Dict, context: Dict, prev_results: Dict) -> Dict:
        """A/B test step."""
        return {'message': 'A/B test step completed (requires manual setup)', 'status': 'pending'}

    # Map step types to handler methods
    _step_handlers = {
        'dataset': _step_dataset,
        'process': _step_process,
        'train': _step_train,
        'evaluate': _step_evaluate,
        'register': _step_register,
        'deploy': _step_deploy,
        'monitor': _step_monitor,
        'ab_test': _step_ab_test,
    }


class PipelineScheduler:
    """
    Manages scheduled pipeline executions.
    Checks cron-like schedules and triggers pipeline runs.
    """

    def __init__(self, db, engine: PipelineEngine):
        self.db = db
        self.engine = engine
        self._running = False
        self._thread = None

    def start(self):
        """Start the scheduler background loop."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logger.info("Pipeline scheduler started.")

    def stop(self):
        self._running = False

    def _loop(self):
        """Check for scheduled pipelines every 60 seconds."""
        while self._running:
            try:
                self._check_schedules()
            except Exception as e:
                logger.error("Scheduler error: %s", e)
            time.sleep(60)

    def _check_schedules(self):
        """Check all active pipelines with schedules."""
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT * FROM pipelines WHERE status='active' AND schedule IS NOT NULL"
                ))
                pipelines = cur.fetchall()
        except Exception:
            pipelines = []

        now = time.time()
        for p in pipelines:
            schedule = p.get('schedule', '')
            last_run = p.get('last_run', 0) or 0

            interval = self._parse_schedule(schedule)
            if interval and (now - last_run) >= interval:
                wallet_id = p['wallet_id']
                pipeline_id = p['id']
                self.engine.execute_pipeline(pipeline_id, wallet_id)
                self.db.update_pipeline(pipeline_id, wallet_id, last_run=now)

    @staticmethod
    def _parse_schedule(schedule: str) -> Optional[float]:
        """
        Parse simple schedule strings.
        Supported: 'every 1h', 'every 6h', 'every 24h', 'daily', 'weekly'
        Returns interval in seconds, or None.
        """
        if not schedule:
            return None
        schedule = schedule.lower().strip()
        if schedule == 'daily':
            return 86400
        if schedule == 'weekly':
            return 604800
        if schedule.startswith('every '):
            part = schedule[6:].strip()
            if part.endswith('h'):
                try:
                    return float(part[:-1]) * 3600
                except ValueError:
                    return None
            if part.endswith('m'):
                try:
                    return float(part[:-1]) * 60
                except ValueError:
                    return None
        return None
