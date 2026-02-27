"""
Elysium Job Executor Service
Full job-execution pipeline extracted from elysium_master.py.

Handles the complete lifecycle of a client training job:
- Checkpoint recovery
- Dataset resolution (local uploads / HuggingFace)
- Privacy-level handling (standard / high / maximum)
- DP config injection
- Job config serialization
- Mission registration
"""

import json
import logging
import os
import pickle
import time
from pathlib import Path

from services.state import CURRENT_MISSION, CLIENT_JOBS, log_master as _state_log
from services.missions import (
    _new_mission, register_mission, complete_mission, update_mission_cache,
    ACTIVE_MISSIONS, ACTIVE_MISSIONS_LOCK,
)
from services.privacy import (
    HAS_PRIVACY_MODULES, tokenize_dataset_on_master,
)

logger = logging.getLogger(__name__)

STORAGE_DIR = Path.home() / ".elysium_storage"
CLIENT_DATASETS_DIR = STORAGE_DIR / "datasets"


def execute_client_job(job_id, db, log_fn=None, notify_fn=None):
    """
    Execute a client job on the distributed network.

    This is the full pipeline from the v1 master (lines 10495-10728).

    Parameters
    ----------
    job_id : str
        The job identifier.
    db : ElysiumDB
        Database handle.
    log_fn : callable | None
        Logging function (falls back to services.state.log_master).
    notify_fn : callable | None
        SSE notification callback ``notify_fn(job_id, event_type, payload)``.
    """
    log = log_fn or _state_log

    # ------- resolve job -------
    job = CLIENT_JOBS.get(job_id)
    if not job:
        job_db = db.get_client_job(job_id)
        if job_db:
            job = dict(job_db)
            CLIENT_JOBS[job_id] = job
        else:
            log(f"Job not found: {job_id}")
            return

    log(f"Starting client job: {job_id}")
    db.update_job_status(job_id, 'ACTIVE')

    # ------- checkpoint recovery -------
    checkpoint_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"
    recovery_step = 0
    if checkpoint_dir.exists():
        try:
            from elysium_checkpoint import VersionedCheckpointStore
            store = VersionedCheckpointStore(str(checkpoint_dir))
            result = store.load()
            if result:
                _, meta = result
                recovery_step = meta.step
                db.add_job_log(job_id, f"Recovery: found checkpoint at step {recovery_step}")
                log(f"Job {job_id} recovering from step {recovery_step}")
        except Exception as e:
            log(f"No checkpoint recovery for {job_id}: {e}")

    db.add_job_log(job_id, "Job started - preparing training environment")

    # Sync in-memory cache
    if job_id in CLIENT_JOBS:
        CLIENT_JOBS[job_id]['status'] = 'ACTIVE'
        CLIENT_JOBS[job_id]['progress'] = 0

    # ------- resolve dataset -------
    wallet_id = job['wallet_id']
    dataset_path = None
    dataset_for_worker = None
    dataset_url = None

    if job.get('dataset'):
        local_path = CLIENT_DATASETS_DIR / wallet_id / job['dataset']
        if local_path.exists():
            dataset_path = str(local_path)
            from werkzeug.utils import secure_filename
            safe_name = secure_filename(job['dataset'])
            dataset_url = f"/api/storage/datasets/{wallet_id}/{safe_name}"
            dataset_for_worker = job['dataset']

    if not dataset_for_worker:
        hf_dataset = job.get('hf_dataset_id')
        if not hf_dataset:
            tp = job.get('training_params') or job.get('spec', {}).get('HyperParameters', {})
            if isinstance(tp, str):
                try:
                    tp = json.loads(tp)
                except (json.JSONDecodeError, ValueError):
                    tp = {}
            hf_dataset = tp.get('hf_dataset_id') or tp.get('dataset')

        if hf_dataset:
            dataset_for_worker = hf_dataset
        elif job.get('dataset'):
            dataset_for_worker = job['dataset']
        else:
            dataset_for_worker = 'wikitext'

    # Dataset config (HuggingFace subset/split)
    dataset_config = job.get('hf_dataset_config')
    if not dataset_config:
        tp = job.get('training_params', {})
        if isinstance(tp, str):
            try:
                tp = json.loads(tp)
            except (json.JSONDecodeError, ValueError):
                tp = {}
        dataset_config = tp.get('hf_dataset_config') or tp.get('dataset_config')

    # ------- training params -------
    training_params = job.get('training_params', {})
    if isinstance(training_params, str):
        try:
            training_params = json.loads(training_params)
        except (json.JSONDecodeError, ValueError):
            training_params = {}

    # ------- privacy level handling -------
    privacy_level = job.get('privacy_level', 'standard')
    log(f"[PRIVACY] Job {job_id} privacy_level={privacy_level}")

    hf_token = training_params.get('hf_token') or job.get('hf_token')

    if privacy_level in ('high', 'maximum') and HAS_PRIVACY_MODULES:
        db.add_job_log(job_id, f"Privacy level: {privacy_level} — tokenizing dataset on master")

        tokenized_path = tokenize_dataset_on_master(
            dataset_for_worker, job['model'], hf_token=hf_token, log_fn=log,
        )
        if tokenized_path:
            dataset_for_worker = tokenized_path
            dataset_url = None
            db.add_job_log(job_id, "Dataset pre-tokenized — workers receive only numeric tokens")
        else:
            db.add_job_log(job_id, "Tokenization failed, falling back to standard mode")

        # Never send HF token to worker in high/maximum modes
        hf_token = None

    # DP parameters
    dp_config = {}
    if privacy_level in ('high', 'maximum'):
        dp_config = {
            'dp_enabled': True,
            'dp_epsilon': float(training_params.get('dp_epsilon', 8.0)),
            'dp_delta': float(training_params.get('dp_delta', 1e-5)),
            'dp_max_grad_norm': float(training_params.get('dp_max_grad_norm', 1.0)),
        }

    # ------- build job_config -------
    job_config = {
        'job_id': job_id,
        'mode': 'work_stealing',
        'model_name': job['model'],
        'model_id': job['model'],
        'model_type': training_params.get('model_type', job.get('model_type', 'llm')),
        'dataset_path': dataset_for_worker,
        'dataset': dataset_for_worker,
        'dataset_url': dataset_url,
        'dataset_config': dataset_config,
        'privacy_level': privacy_level,
        'num_epochs': job.get('epochs', 1),
        'batch_size': job.get('batch_size', 4),
        'learning_rate': job.get('learning_rate', 2e-5),
        'max_steps': job.get('max_steps', 100),
        'output_dir': str(STORAGE_DIR / "jobs" / job_id / "output"),
        'HyperParameters': {
            'model_id': job['model'],
            'model_type': training_params.get('model_type', job.get('model_type', 'llm')),
            'training_method': training_params.get('training_method', job.get('training_method', 'lora')),
            'dataset': dataset_for_worker,
            'dataset_config': dataset_config,
            'privacy_level': privacy_level,
            'epochs': job.get('epochs', 1),
            'batch_size': job.get('batch_size', 4),
            'learning_rate': job.get('learning_rate', 2e-5),
            'max_steps': job.get('max_steps', 100),
            'lora_r': training_params.get('lora_r', 16),
            'lora_alpha': training_params.get('lora_alpha', 32),
            'max_seq_length': training_params.get('max_seq_length', 2048),
            'gradient_accumulation_steps': training_params.get('gradient_accumulation', 4),
            **dp_config,
            **{k: v for k, v in training_params.items() if k not in ('hf_token',) and v is not None},
        },
    }

    # Strip credentials for high/maximum privacy
    if privacy_level in ('high', 'maximum'):
        for key_to_strip in ('hf_token', 'credentials', 'api_key', 'secret'):
            job_config.pop(key_to_strip, None)
            job_config.get('HyperParameters', {}).pop(key_to_strip, None)
        log(f"[PRIVACY] Credentials stripped from job_config for {job_id}")

    # ------- save payload -------
    payload_dir = STORAGE_DIR / "jobs" / job_id
    payload_dir.mkdir(parents=True, exist_ok=True)

    with open(payload_dir / "payload.pkl", 'wb') as f:
        pickle.dump(job_config, f)

    # Also save JSON config for workers
    with open(payload_dir / "job_config.json", 'w') as f:
        json.dump(job_config, f, indent=2)

    db.add_job_log(job_id, f"Payload saved - model: {job['model']}")

    # ------- build spec -------
    if 'spec' in job and job['spec']:
        spec = job['spec']
    else:
        spec = {
            "TrainingJobName": job_id,
            "HyperParameters": {
                "model_id": job.get('model', ''),
                "dataset": job.get('dataset', 'wikitext'),
                "epochs": job.get('epochs', 1),
                "batch_size": job.get('batch_size', 4),
                "learning_rate": job.get('learning_rate', 2e-5),
                "mode": "work_stealing",
                **{k: v for k, v in training_params.items() if v is not None},
            },
        }

    # Track start time for GPU metering
    job['started_at'] = time.time()
    if job_id in CLIENT_JOBS:
        CLIENT_JOBS[job_id]['started_at'] = time.time()

    # ------- register mission -------
    register_mission(job_id, config=job_config, spec=spec)

    # Push SSE notification
    if notify_fn:
        try:
            notify_fn(job_id, 'progress', {'status': 'ACTIVE', 'progress': 0})
        except Exception:
            pass

    log(f"Job {job_id} activated -> ACTIVE (recovery_step={recovery_step})")


def finalize_job(job_id, db, worker_id=None, final_loss=0.0,
                 total_gpu_hours=0, log_fn=None, notify_fn=None):
    """
    Complete a job: update missions, CLIENT_JOBS, DB, credit worker, push SSE.

    Extracted from v1 elysium_master.py (lines 1427-1537).
    Called by routes/worker.py api_job_complete and auto-completion in api_task_complete.
    """
    from services.state import get_gpu_rate
    log = log_fn or _state_log

    # ------- mission status -------
    complete_mission(job_id, 'COMPLETED')

    # ------- compute GPU hours -------
    actual_gpu_hours = total_gpu_hours
    if not actual_gpu_hours:
        started_at = None
        if job_id in CLIENT_JOBS:
            started_at = CLIENT_JOBS[job_id].get('started_at')
        if not started_at and job_id in ACTIVE_MISSIONS:
            started_at = ACTIVE_MISSIONS[job_id].get('started_at')
        if started_at:
            actual_gpu_hours = (time.time() - started_at) / 3600

    # ------- update CLIENT_JOBS in-memory cache -------
    output_path = str(STORAGE_DIR / "jobs" / job_id / "output")
    if job_id in CLIENT_JOBS:
        CLIENT_JOBS[job_id]['status'] = 'COMPLETED'
        CLIENT_JOBS[job_id]['progress'] = 100
        CLIENT_JOBS[job_id]['actual_gpu_hours'] = actual_gpu_hours
        CLIENT_JOBS[job_id]['output_path'] = output_path
        if final_loss:
            CLIENT_JOBS[job_id]['current_loss'] = final_loss

    # ------- update DB -------
    if job_id.startswith('CLIENT_') or job_id.startswith('API_'):
        try:
            db.update_job_status(job_id, 'COMPLETED', progress=100, current_loss=final_loss)
            db.update_job_output(job_id, output_path, actual_gpu_hours)
            db.add_job_log(job_id, f"Training completed! Final loss: {final_loss:.4f}, GPU hours: {actual_gpu_hours:.2f}")
        except Exception as e:
            log(f"DB update failed for {job_id}: {e}")

    # ------- credit worker -------
    if worker_id:
        try:
            worker = db.get_worker(worker_id)
            if worker:
                wallet_id = worker.get('owner_wallet_id')
                if wallet_id:
                    gpu_name = "CPU"
                    try:
                        hw = json.loads(worker.get('hardware_specs', '{}')) if isinstance(worker.get('hardware_specs'), str) else worker.get('hardware_specs', {})
                        gpu_name = hw.get('gpu_name', 'CPU')
                    except Exception:
                        pass
                    hourly_rate = get_gpu_rate(gpu_name)
                    # 10% platform fee, /6 = 10-minute fraction of hourly rate
                    PLATFORM_FEE = 0.30
                    CREDIT_PERIOD_FRACTION = 6  # 60min / 6 = 10min per credit
                    credit_amount = (hourly_rate * (1 - PLATFORM_FEE)) / CREDIT_PERIOD_FRACTION
                    db.update_user_balance(wallet_id, credit_amount)
                    log(f"Credited {credit_amount:.6f} ELYS to {wallet_id} for job {job_id} [GPU:{gpu_name}]",
                        type="SUCCESS", job_id=job_id)
        except Exception as e:
            log(f"Worker credit failed for {worker_id}: {e}")

    # ------- push SSE notification -------
    if notify_fn:
        try:
            notify_fn(job_id, 'progress', {
                'status': 'COMPLETED', 'progress': 100, 'current_loss': final_loss,
            })
        except Exception:
            pass

    log(f"Job {job_id} marked as COMPLETED (loss: {final_loss:.4f})", type="SUCCESS", job_id=job_id)
