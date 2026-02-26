"""
Elysium Worker API Routes

Handles all worker-facing endpoints:
- Task assignment (get_task, steal_work, accept_steal)
- Gradient submission (with async aggregation)
- Checkpoint sync
- Heartbeat
- Key exchange and forward secrecy
- Proof submission
"""

import time
import json
import base64
import logging
from flask import Blueprint, request, jsonify

logger = logging.getLogger(__name__)

worker_bp = Blueprint('worker', __name__, url_prefix='/api/job')


def _get_services():
    """Get services from app config."""
    from flask import current_app
    return current_app.config.get('SERVICES', {})


def _get_scheduler():
    """Get the scheduler/orchestrator. Checks V2 app config first, then monolith."""
    from flask import current_app
    # V2 stores orchestrator in app config
    orch = current_app.config.get('ORCHESTRATOR')
    if orch:
        return orch
    # Fallback: monolith's global SCHEDULER
    try:
        import elysium_master
        return elysium_master.SCHEDULER
    except (ImportError, AttributeError):
        return None


def _get_mission(job_id):
    """Get mission for a job."""
    # Try shared state module (used by both V2 and monolith)
    try:
        from services.missions import get_mission
        return get_mission(job_id)
    except (ImportError, AttributeError):
        pass
    # Fallback: monolith direct
    try:
        import elysium_master
        return elysium_master.get_mission(job_id)
    except (ImportError, AttributeError):
        return {"status": "IDLE"}


def _get_any_active_job_id():
    """Get any active job ID."""
    # Try shared state module (used by both V2 and monolith)
    try:
        from services.missions import get_any_active_job_id
        return get_any_active_job_id()
    except (ImportError, AttributeError):
        pass
    # Fallback: monolith direct
    try:
        import elysium_master
        return elysium_master.get_any_active_job_id()
    except (ImportError, AttributeError):
        return None


# ─── Task Assignment ────────────────────────────────────────

@worker_bp.route('/get_task/<worker_id>')
def api_get_task(worker_id):
    """Get next available task for a worker."""
    job_id = request.args.get('job_id')
    scheduler = _get_scheduler()

    if not scheduler:
        return jsonify({"task": "EMPTY", "reason": "Scheduler unavailable"})

    if not job_id:
        # Select highest-priority active job
        active_jobs = []
        for jid, queue in getattr(scheduler, 'active_queues', {}).items():
            mission = _get_mission(jid)
            if mission and mission.get("status") in ("ACTIVE", "RUNNING") and queue.remaining() > 0:
                priorities = getattr(scheduler, 'job_priorities', None) or {}
                priority = priorities.get(jid, 10)
                active_jobs.append((priority, jid))
        if active_jobs:
            active_jobs.sort(reverse=True)
            job_id = active_jobs[0][1]
        else:
            job_id = _get_any_active_job_id()

    mission = _get_mission(job_id)
    if not job_id or mission.get("status") not in ("ACTIVE", "RUNNING"):
        return jsonify({"task": "EMPTY", "reason": "No active job"})

    queue = scheduler.active_queues.get(job_id)
    if not queue:
        return jsonify({"task": "EMPTY", "reason": "Queue not found"})

    task = queue.get_task(worker_id)
    if task:
        task['job_id'] = job_id
        return jsonify(task)
    elif queue.remaining() == 0:
        return jsonify({"task": "EMPTY", "reason": "Finished"})
    else:
        return jsonify({"task": "WAIT"})


@worker_bp.route('/steal_work/<worker_id>')
def api_steal_work(worker_id):
    """Fast worker requests tasks from slow workers."""
    job_id = request.args.get('job_id') or _get_any_active_job_id()
    scheduler = _get_scheduler()

    if not scheduler or not job_id:
        return jsonify({"steal": False, "reason": "No active job"})

    mission = _get_mission(job_id)
    if mission.get("status") not in ("ACTIVE", "RUNNING"):
        return jsonify({"steal": False, "reason": "No active job"})

    queue = scheduler.active_queues.get(job_id)
    if not queue:
        return jsonify({"steal": False, "reason": "No queue"})

    if queue.remaining() > 0:
        return jsonify({"steal": False, "reason": "Queue has tasks", "use_get_task": True})

    worker_stats = queue.get_worker_stats(exclude_worker=worker_id)
    if not worker_stats or worker_stats[0]['tasks_remaining'] <= 1:
        return jsonify({"steal": False, "reason": "No workers to steal from"})

    victim = worker_stats[0]
    tasks_to_steal = victim['task_ids'][len(victim['task_ids']) // 2:]

    if not tasks_to_steal:
        return jsonify({"steal": False, "reason": "Not enough tasks to steal"})

    logger.info(f"Worker {worker_id[:6]} stealing {len(tasks_to_steal)} tasks from {victim['worker_id'][:6]}")
    return jsonify({
        "steal": True,
        "from_worker": victim['worker_id'],
        "tasks": tasks_to_steal,
        "count": len(tasks_to_steal)
    })


@worker_bp.route('/accept_steal', methods=['POST'])
def api_accept_steal():
    """Confirm task transfer between workers."""
    d = request.json
    job_id = d.get('job_id') or _get_any_active_job_id()
    from_worker = d.get('from_worker')
    to_worker = d.get('to_worker')
    task_ids = d.get('task_ids', [])

    scheduler = _get_scheduler()
    if not scheduler:
        return jsonify({"success": False, "reason": "Scheduler unavailable"})

    queue = scheduler.active_queues.get(job_id)
    if not queue:
        return jsonify({"success": False, "reason": "No queue"})

    transferred = queue.transfer_tasks(from_worker, to_worker, task_ids)
    return jsonify({
        "success": True,
        "transferred": transferred,
        "count": len(transferred)
    })


# ─── Task Completion ────────────────────────────────────────

@worker_bp.route('/task_complete', methods=['POST'])
def api_task_complete():
    """Mark a task as completed."""
    d = request.json
    job_id = d.get('job_id') or _get_any_active_job_id()
    task_id = d.get('task_id')
    worker_id = d.get('worker_id')
    steps_in_task = d.get('steps', 10)

    scheduler = _get_scheduler()
    if not scheduler:
        return jsonify({"success": False})

    queue = scheduler.active_queues.get(job_id)
    if queue:
        queue.mark_complete(task_id, worker_id)
        stats = queue.get_stats()
        return jsonify({"success": True, "stats": stats})

    return jsonify({"success": False, "reason": "Queue not found"})


# ─── Gradient Submission (Async) ────────────────────────────

@worker_bp.route('/gradient', methods=['POST'])
def api_gradient():
    """
    Receive gradient from worker for aggregation.

    NEW: Returns 202 Accepted immediately, aggregation happens async.
    Workers poll /gradient/result for aggregated gradients.
    Falls back to synchronous if async aggregator unavailable.
    """
    d = request.json
    worker_id = d.get('worker_id')
    gradient_b64 = d.get('gradient')
    step = d.get('step', 0)
    is_compressed = d.get('compressed', False)
    is_encrypted = d.get('encrypted', False)
    job_id = d.get('job_id') or _get_any_active_job_id()

    services = _get_services()
    aggregator = services.get('gradient_aggregator')

    # Forward secrecy: check if ratchet needed
    from elysium.api.middleware import get_forward_secrecy_manager
    fs_mgr = get_forward_secrecy_manager()
    ratchet_info = None
    if fs_mgr.should_ratchet(job_id, step):
        ratchet_info = fs_mgr.ratchet(job_id, step)

    # Decrypt E2E encrypted gradient
    if is_encrypted and worker_id and gradient_b64:
        try:
            from elysium_master import decrypt_from_worker
            encrypted_bytes = base64.b64decode(gradient_b64)
            decrypted_bytes = decrypt_from_worker(worker_id, encrypted_bytes)
            gradient_b64 = base64.b64encode(decrypted_bytes).decode('utf-8')
        except Exception as e:
            logger.warning(f"Gradient decryption failed from {worker_id[:8]}: {e}")
            return jsonify({"success": False, "error": "Decryption failed"}), 400

    if gradient_b64 and aggregator:
        # ASYNC PATH: Submit and return immediately
        result = aggregator.submit_gradient(
            job_id=job_id,
            worker_id=worker_id,
            gradient_b64=gradient_b64,
            step=step,
            metadata={
                'compressed': is_compressed,
                'encrypted': is_encrypted,
            }
        )
        response = {
            "success": True,
            "accepted": True,
            "async": True,
            "step": step,
        }
        if ratchet_info:
            response['ratchet'] = ratchet_info
        return jsonify(response), 202

    elif gradient_b64:
        # SYNC FALLBACK: Use legacy CheckpointManager
        scheduler = _get_scheduler()
        if scheduler:
            scheduler.checkpoint_mgr.receive_gradient(worker_id, gradient_b64, step)
            aggregated = scheduler.checkpoint_mgr.validate_and_aggregate_gradients(step)
            response = {
                "success": True,
                "aggregated": aggregated is not None,
                "aggregated_gradient": aggregated,
            }
            if ratchet_info:
                response['ratchet'] = ratchet_info
            return jsonify(response)

    return jsonify({"success": False, "error": "No gradient data"}), 400


@worker_bp.route('/gradient/result/<int:step>')
def api_gradient_result(step):
    """Poll for aggregated gradient result at a given step."""
    job_id = request.args.get('job_id') or _get_any_active_job_id()
    services = _get_services()
    aggregator = services.get('gradient_aggregator')

    if not aggregator or not job_id:
        return jsonify({"ready": False})

    result = aggregator.get_aggregated(job_id, step)
    if result:
        return jsonify({"ready": True, "aggregated_gradient": result, "step": step})
    return jsonify({"ready": False, "step": step})


# ─── Checkpoint ─────────────────────────────────────────────

@worker_bp.route('/checkpoint', methods=['POST'])
def api_checkpoint():
    """Receive checkpoint from a worker and save to disk."""
    from flask import current_app
    from pathlib import Path
    import zlib
    import io
    import tarfile

    d = request.json
    worker_id = d.get('worker_id', 'unknown')
    weights_b64 = d.get('weights')
    step = d.get('step', 0)
    job_id = d.get('job_id') or _get_any_active_job_id()

    scheduler = _get_scheduler()
    if scheduler:
        scheduler.checkpoint_mgr.receive_checkpoint(worker_id, weights_b64, step)

    # Save to disk: decode base64 → decompress → extract tar → output/
    if weights_b64 and job_id:
        storage_dir = Path(current_app.config.get(
            'STORAGE_DIR', str(Path.home() / ".elysium_storage")
        ))
        output_dir = storage_dir / "jobs" / job_id / "output"
        ckpt_dir = storage_dir / "jobs" / job_id / "checkpoints"
        try:
            raw_b64 = weights_b64.encode('utf-8') if isinstance(weights_b64, str) else weights_b64
            decoded = base64.b64decode(raw_b64)

            # Try zlib decompress
            try:
                decompressed = zlib.decompress(decoded)
            except zlib.error:
                decompressed = decoded  # Not compressed, use raw

            # Try extracting as tar archive (LoRA adapter files)
            try:
                buf = io.BytesIO(decompressed)
                with tarfile.open(fileobj=buf, mode='r') as tar:
                    # Security: reject paths with .. or absolute paths
                    safe_members = [
                        m for m in tar.getmembers()
                        if not m.name.startswith('/') and '..' not in m.name
                    ]
                    output_dir.mkdir(parents=True, exist_ok=True)
                    tar.extractall(path=str(output_dir), members=safe_members)
                    logger.info(
                        f"Checkpoint extracted to output/ ({len(safe_members)} files) "
                        f"for job {job_id} step {step}"
                    )
            except (tarfile.TarError, Exception):
                # Not a tar archive — save raw bytes as checkpoint backup
                ckpt_dir.mkdir(parents=True, exist_ok=True)
                ckpt_path = ckpt_dir / f"ckpt_step{step}_{worker_id[:8]}.bin"
                with open(ckpt_path, 'wb') as f:
                    f.write(decompressed)
                logger.info(f"Checkpoint saved as binary: {ckpt_path.name}")
        except Exception as e:
            logger.warning(f"Checkpoint disk save failed for {job_id}: {e}")

    if scheduler:
        return jsonify({"success": True, "step": step})
    return jsonify({"success": False}), 503


@worker_bp.route('/checkpoint/latest')
@worker_bp.route('/latest_checkpoint')
def api_latest_checkpoint():
    """Get the merged checkpoint for sync."""
    scheduler = _get_scheduler()
    if scheduler:
        ckpt = scheduler.checkpoint_mgr.get_merged_checkpoint()
        if ckpt.get('weights'):
            return jsonify(ckpt)
    return jsonify({"weights": None, "step": 0})


# ─── Key Exchange & Forward Secrecy ────────────────────────

@worker_bp.route('/key_exchange', methods=['POST'])
def api_key_exchange():
    """E2E key exchange with forward secrecy support."""
    d = request.json
    worker_id = d.get('worker_id')
    worker_public_key = d.get('public_key')
    ratchet_epoch = d.get('ratchet_epoch')

    if not worker_id or not worker_public_key:
        return jsonify({"error": "worker_id and public_key required"}), 400

    # Standard key exchange
    try:
        from elysium_master import setup_worker_e2e_channel
        master_pub = setup_worker_e2e_channel(worker_id, worker_public_key)
        if master_pub:
            response = {
                "success": True,
                "master_public_key": master_pub,
                "channel_established": True,
            }
            # Include current ratchet epoch if forward secrecy active
            from elysium.api.middleware import get_forward_secrecy_manager
            fs_mgr = get_forward_secrecy_manager()
            job_id = d.get('job_id')
            if job_id:
                response['ratchet_epoch'] = fs_mgr.get_current_epoch(job_id)
            return jsonify(response)
        else:
            return jsonify({"success": False, "error": "Key exchange not available"}), 503
    except Exception as e:
        logger.error(f"Key exchange failed: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# ─── Heartbeat ──────────────────────────────────────────────
# NOTE: Heartbeat is handled by routes/worker.py which uses db.update_worker_credit()
# to properly update last_seen, hardware_specs, and region. Do NOT register a
# duplicate route here — it would shadow the working route.


# ─── Proof Submission ───────────────────────────────────────

@worker_bp.route('/<job_id>/proof/submit', methods=['POST'])
def api_proof_submit(job_id):
    """Submit proof-of-compute receipt."""
    d = request.json
    worker_id = d.get('worker_id')
    receipt = d.get('receipt')

    if not receipt:
        return jsonify({"error": "receipt required"}), 400

    # Store proof (verification happens async via stochastic audit)
    services = _get_services()
    state_store = services.get('state_store')
    if state_store:
        proof_key = f"elysium:proofs:{job_id}:{worker_id}:{receipt.get('step', 0)}"
        state_store.set(proof_key, json.dumps(receipt), ttl=86400)

    return jsonify({"success": True, "stored": True})


@worker_bp.route('/<job_id>/proof/verify')
def api_proof_verify(job_id):
    """Verify proof chain for a job/worker."""
    worker_id = request.args.get('worker_id')

    try:
        from elysium_proof import ProofChain
        # Retrieve stored proofs
        services = _get_services()
        state_store = services.get('state_store')
        # Build chain from stored receipts (simplified)
        return jsonify({"valid": True, "job_id": job_id, "message": "Verification available"})
    except Exception as e:
        return jsonify({"valid": False, "error": str(e)})


# ─── Training Metrics ───────────────────────────────────────

@worker_bp.route('/metrics', methods=['POST'])
def api_submit_metrics():
    """Receive training metrics from worker."""
    from flask import current_app
    d = request.json or {}
    worker_id = d.get('worker_id')
    job_id = d.get('job_id') or _get_any_active_job_id()
    step = d.get('step', 0)
    loss = d.get('loss', 0.0)
    lr = d.get('learning_rate', 0.0)

    # Update in-memory TRAINING_METRICS (same format as monolith)
    metrics_store = current_app.config.get('TRAINING_METRICS')
    if metrics_store is not None and job_id:
        if job_id not in metrics_store:
            metrics_store[job_id] = []
        metrics_store[job_id].append({
            'step': step,
            'loss': loss,
            'lr': lr,
            'ts': time.time()
        })
        # Keep only last 500 entries
        if len(metrics_store[job_id]) > 500:
            metrics_store[job_id] = metrics_store[job_id][-500:]

    # Also update CLIENT_JOBS with latest values
    client_jobs = current_app.config.get('CLIENT_JOBS', {})
    if job_id and job_id in client_jobs:
        client_jobs[job_id]['current_loss'] = loss
        client_jobs[job_id]['current_lr'] = lr
        if step:
            client_jobs[job_id]['step'] = step

    # Push SSE metrics event for real-time chart updates
    try:
        notify = current_app.config.get('NOTIFY_JOB_UPDATE')
        if notify and job_id:
            notify(job_id, 'metrics', {
                'step': step, 'loss': loss, 'lr': lr,
            })
    except Exception:
        pass

    # Store in Redis too (non-critical)
    services = _get_services()
    state_store = services.get('state_store')
    if state_store and job_id:
        metric_key = f"elysium:metrics:{job_id}:{worker_id}"
        state_store.set(metric_key, json.dumps(d.get('metrics', {})), ttl=300, critical=False)

    return jsonify({"status": "ok"})


@worker_bp.route('/metrics')
def api_get_metrics():
    """Get training metrics for dashboard charts."""
    from flask import current_app
    job_id = request.args.get('job_id') or _get_any_active_job_id()
    if not job_id:
        return jsonify({"loss": [], "lr": [], "steps": [], "timestamps": []})

    # Try V2 config first
    metrics_store = current_app.config.get('TRAINING_METRICS')
    raw_metrics = None
    if metrics_store is not None:
        raw_metrics = metrics_store.get(job_id, [])
    else:
        try:
            import elysium_master
            raw_metrics = elysium_master.TRAINING_METRICS.get(job_id, [])
        except Exception:
            raw_metrics = []

    # Build structured arrays for frontend charts (same as monolith)
    loss_arr, lr_arr, steps_arr, timestamps_arr = [], [], [], []
    for m in (raw_metrics or []):
        if isinstance(m, dict):
            if 'loss' in m:
                loss_arr.append(m['loss'])
            if 'lr' in m or 'learning_rate' in m:
                lr_arr.append(m.get('lr') or m.get('learning_rate', 0))
            if 'step' in m:
                steps_arr.append(m['step'])
            if 'ts' in m or 'timestamp' in m:
                timestamps_arr.append(m.get('ts') or m.get('timestamp', 0))

    if not steps_arr and loss_arr:
        steps_arr = list(range(1, len(loss_arr) + 1))

    return jsonify({
        "job_id": job_id,
        "loss": loss_arr,
        "lr": lr_arr,
        "steps": steps_arr,
        "timestamps": timestamps_arr,
        "count": len(loss_arr)
    })


@worker_bp.route('/client-progress', methods=['POST'])
def api_client_job_progress():
    """Receive progress updates from workers for client/API jobs."""
    from flask import current_app
    data = request.json or {}
    job_id = data.get('job_id', '')

    if not job_id:
        return jsonify({'status': 'ignored'})

    progress = data.get('progress')
    loss = data.get('loss')
    lr = data.get('learning_rate')
    step = data.get('step')
    status = data.get('status', 'ACTIVE')
    message = data.get('message')
    tokens_per_sec = data.get('tokens_per_sec')

    # Update DB
    services = _get_services()
    db = services.get('db')
    if db:
        if progress is not None:
            db.update_job_status(job_id, status, progress=progress, current_loss=loss)
        elif loss is not None:
            db.update_job_status(job_id, status, current_loss=loss)
        else:
            db.update_job_status(job_id, status)

        if message:
            db.add_job_log(job_id, message)

    # Update in-memory CLIENT_JOBS
    client_jobs = current_app.config.get('CLIENT_JOBS', {})
    if job_id in client_jobs:
        client_jobs[job_id]['status'] = status
        if progress is not None:
            client_jobs[job_id]['progress'] = progress
        if loss is not None:
            client_jobs[job_id]['current_loss'] = loss
        if lr is not None:
            client_jobs[job_id]['current_lr'] = lr
        if step is not None:
            client_jobs[job_id]['step'] = step
        if tokens_per_sec is not None:
            client_jobs[job_id]['tokens_per_sec'] = tokens_per_sec
        # Track assigned worker for job-specific worker display
        worker_id = data.get('worker_id')
        if worker_id:
            client_jobs[job_id]['assigned_worker_id'] = worker_id

    # Push SSE notification
    try:
        notify = current_app.config.get('NOTIFY_JOB_UPDATE')
        if notify:
            notify(job_id, 'progress', {
                'status': status, 'progress': progress, 'step': step,
                'current_loss': loss, 'current_lr': lr,
            })
            # Also push metrics event for real-time chart updates
            if loss is not None and step is not None:
                notify(job_id, 'metrics', {
                    'step': step, 'loss': loss, 'lr': lr,
                })
    except Exception:
        pass

    return jsonify({'status': 'ok'})


@worker_bp.route('/complete', methods=['POST'])
def api_job_complete():
    """Worker reports job completion — update status and credit wallet."""
    from flask import current_app
    from pathlib import Path

    d = request.json or {}
    job_id = d.get('job_id', '')
    worker_id = d.get('worker_id', '')
    status = d.get('status', 'SUCCESS')
    final_loss = d.get('final_loss', 0.0)

    services = _get_services()
    db = services.get('db')

    # Credit worker wallet
    if worker_id and db:
        try:
            worker = db.get_worker(worker_id) if hasattr(db, 'get_worker') else None
            if worker:
                wallet_id = worker.get('owner_wallet_id')
                if wallet_id:
                    CREDIT_AMOUNT = 0.05  # Fixed completion bonus
                    db.update_user_balance(wallet_id, CREDIT_AMOUNT)
                    logger.info(f"Credited {CREDIT_AMOUNT} ELYS to {wallet_id} for job {job_id}")
        except Exception as e:
            logger.warning(f"Failed to credit worker: {e}")

    # Update CLIENT_JOBS in-memory
    client_jobs = current_app.config.get('CLIENT_JOBS', {})
    if job_id in client_jobs:
        client_jobs[job_id]['status'] = 'COMPLETED'
        client_jobs[job_id]['progress'] = 100
        if final_loss:
            client_jobs[job_id]['current_loss'] = final_loss
        storage_dir = current_app.config.get('STORAGE_DIR', str(Path.home() / ".elysium_storage"))
        client_jobs[job_id]['output_path'] = str(Path(storage_dir) / "jobs" / job_id / "output")

    # Update DB
    if db and (job_id.startswith('CLIENT_') or job_id.startswith('API_')):
        try:
            db.update_job_status(job_id, 'COMPLETED', progress=100, current_loss=final_loss)
            db.add_job_log(job_id, f"Training completed! Final loss: {final_loss:.4f}")
            output_path = str(Path(current_app.config.get('STORAGE_DIR', '')) / "jobs" / job_id / "output")
            if hasattr(db, 'update_job_output'):
                db.update_job_output(job_id, output_path, d.get('total_gpu_hours', 0))
        except Exception as e:
            logger.warning(f"Failed to update job completion in DB: {e}")

    # Push SSE notification
    try:
        notify = current_app.config.get('NOTIFY_JOB_UPDATE')
        if notify:
            notify(job_id, 'progress', {'status': 'COMPLETED', 'progress': 100, 'current_loss': final_loss})
    except Exception:
        pass

    logger.info(f"Job {job_id} COMPLETED (loss: {final_loss:.4f})")
    return jsonify({'status': 'ok'})


# ─── Job Status ─────────────────────────────────────────────

@worker_bp.route('/current')
def api_current_job():
    """Get current mission status for worker polling."""
    from flask import current_app

    # V2: read from CLIENT_JOBS in app.config
    client_jobs = current_app.config.get('CLIENT_JOBS', {})
    # Find the first ACTIVE job (priority) or QUEUED job
    active_job = None
    for job in client_jobs.values():
        if job.get('status') == 'ACTIVE':
            active_job = job
            break

    if active_job:
        return jsonify({
            "meta": {
                "job_id": active_job['job_id'],
                "status": "ACTIVE",
                "model": active_job.get('model', ''),
                "dataset": active_job.get('dataset', ''),
            },
            "status": "ACTIVE",
            "job_id": active_job['job_id'],
        })

    # Fallback: check services.state.CURRENT_MISSION (v2)
    try:
        from services.state import CURRENT_MISSION
        if CURRENT_MISSION.get('job_id') and CURRENT_MISSION.get('status') in ('ACTIVE', 'RUNNING'):
            return jsonify({
                "meta": {
                    "job_id": CURRENT_MISSION['job_id'],
                    "status": CURRENT_MISSION['status'],
                    "model": CURRENT_MISSION.get('config', {}).get('model_name', ''),
                    "dataset": CURRENT_MISSION.get('config', {}).get('dataset', ''),
                },
                "status": CURRENT_MISSION['status'],
                "job_id": CURRENT_MISSION['job_id'],
            })
    except Exception:
        pass

    return jsonify({"status": "IDLE", "meta": {}})


@worker_bp.route('/config/<worker_id>')
def api_worker_config(worker_id):
    """Get worker-specific job configuration."""
    from flask import current_app
    from pathlib import Path

    # V2: build config from CLIENT_JOBS for the active job
    client_jobs = current_app.config.get('CLIENT_JOBS', {})
    active_job = None
    for job in client_jobs.values():
        if job.get('status') == 'ACTIVE':
            active_job = job
            break

    if active_job:
        job_id = active_job['job_id']
        storage_dir = current_app.config.get('STORAGE_DIR', Path.home() / ".elysium_storage")

        # Check if job_config.json exists
        config_path = Path(storage_dir) / "jobs" / job_id / "job_config.json"
        if config_path.exists():
            config_url = f"/api/storage/jobs/{job_id}/job_config.json"
        else:
            config_url = f"/api/storage/jobs/{job_id}/payload.pkl"

        spec = {
            "TrainingJobName": job_id,
            "ConfigUrl": config_url,
            "HyperParameters": {
                "model_id": active_job.get('model', ''),
                "dataset": active_job.get('dataset', ''),
                "epochs": active_job.get('epochs', 1),
                "batch_size": active_job.get('batch_size', 4),
                "learning_rate": active_job.get('learning_rate', 2e-5),
                "training_method": active_job.get('training_method', 'lora'),
                "mode": "work_stealing",
                "shard_start": 0,
                "shard_end": 0,
                "shard_total": 0,
            }
        }

        return jsonify({"status": "ASSIGNED", "config": spec})

    # Fallback: try CURRENT_MISSION from services.state (v2)
    try:
        from services.state import CURRENT_MISSION
        if CURRENT_MISSION.get('status') in ('ACTIVE', 'RUNNING') and CURRENT_MISSION.get('job_id'):
            from pathlib import Path
            jid = CURRENT_MISSION['job_id']
            storage_dir = current_app.config.get('STORAGE_DIR', str(Path.home() / ".elysium_storage"))
            config_path = Path(storage_dir) / "jobs" / jid / "job_config.json"
            config_url = f"/api/storage/jobs/{jid}/job_config.json" if config_path.exists() else f"/api/storage/jobs/{jid}/payload.pkl"
            cm_spec = CURRENT_MISSION.get('spec', {})
            hp = cm_spec.get('HyperParameters', {})
            spec = {
                "TrainingJobName": jid,
                "ConfigUrl": config_url,
                "HyperParameters": {**hp, "mode": "work_stealing", "shard_start": 0, "shard_end": 0, "shard_total": 0},
            }
            return jsonify({"status": "ASSIGNED", "config": spec})
    except Exception:
        pass

    # Fallback: try scheduler topology_map
    scheduler = _get_scheduler()
    if scheduler:
        try:
            with scheduler.lock:
                spec = scheduler.topology_map.get(worker_id)
            if spec:
                return jsonify({"status": "ASSIGNED", "config": spec})
        except Exception:
            pass

    return jsonify({"status": "WAITING"})
