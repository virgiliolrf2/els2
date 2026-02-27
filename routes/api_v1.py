"""
Elysium Public API v1 Routes
Programmatic access: datasets, jobs, keys, notifications, webhooks, docs.
"""

import os
import json
import time
import uuid
import hashlib
import secrets
import flask
import smtplib
import hmac
import requests as http_requests
from functools import wraps
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from flask import jsonify, request
from werkzeug.utils import secure_filename


def init_api_v1_routes(app, db, log_fn, storage_dir, client_jobs_ref, training_metrics_ref,
                       calculate_network_stats_fn):
    """Register public API v1 routes on the Flask app."""

    CLIENT_DATASETS_DIR = storage_dir / "datasets"
    CLIENT_DATASETS_DIR.mkdir(parents=True, exist_ok=True)

    def log_master(msg, type="INFO"):
        log_fn(msg, type=type)

    # --- API KEY HELPERS ---

    def generate_client_api_key(wallet_id, user_email, name="default"):
        raw_key = f"elk_{secrets.token_hex(24)}"
        key_prefix = raw_key[:8]
        key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
        db.create_api_key(key_hash, key_prefix, user_email, wallet_id, name)
        return raw_key, key_prefix

    def verify_api_key():
        key = request.headers.get('X-API-Key') or request.headers.get('Authorization', '').replace('Bearer ', '')
        if not key or not key.startswith('elk_'):
            return None
        key_hash = hashlib.sha256(key.encode()).hexdigest()
        key_data = db.get_api_key_by_hash(key_hash)
        if not key_data:
            return None
        if key_data.get('expires_at') and key_data['expires_at'] < time.time():
            return None
        return key_data.get('wallet_id')

    def require_api_key(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            wallet_id = verify_api_key()
            if not wallet_id:
                if 'user_id' in flask.session:
                    user = db.get_user_by_email(flask.session['user_id'])
                    if user:
                        wallet_id = user['wallet_id']
            if not wallet_id:
                return jsonify({'error': 'Unauthorized. Provide X-API-Key or Authorization: Bearer elk_... header.'}), 401
            request.wallet_id = wallet_id
            return f(*args, **kwargs)
        return decorated

    def _get_wallet_id():
        wallet_id = verify_api_key()
        if not wallet_id:
            if 'user_id' not in flask.session:
                return None
            user = db.get_user_by_email(flask.session['user_id'])
            wallet_id = user['wallet_id'] if user else ''
        return wallet_id

    # --- API KEY MANAGEMENT ---

    @app.route('/api/keys/create', methods=['POST'])
    def api_keys_create():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Not authenticated'}), 401
        user = db.get_user_by_wallet(wallet_id)
        if not user:
            return jsonify({'error': 'User not found'}), 404

        data = request.json or {}
        name = data.get('name', 'default')
        raw_key, prefix = generate_client_api_key(wallet_id, user.get('email', ''), name)

        return jsonify({
            'success': True,
            'api_key': raw_key,
            'id': prefix,
            'prefix': prefix,
            'name': name,
            'message': 'Store this key securely. It will not be shown again.'
        })

    @app.route('/api/keys', methods=['GET'])
    def api_keys_list():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Not authenticated'}), 401
        keys = db.get_user_api_keys(wallet_id)
        return jsonify({'keys': [dict(k) for k in keys]})

    @app.route('/api/keys/<int:key_id>', methods=['DELETE'])
    def api_keys_delete(key_id):
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Not authenticated'}), 401
        success = db.delete_api_key(key_id, wallet_id)
        return jsonify({'success': success})

    # --- PUBLIC STATS ---

    @app.route('/api/public/stats')
    def api_public_stats():
        stats = calculate_network_stats_fn()
        return jsonify(stats)

    # --- DATASETS ---

    @app.route('/api/v1/datasets', methods=['GET'])
    def api_v1_datasets():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Unauthorized'}), 401

        user_dir = CLIENT_DATASETS_DIR / wallet_id
        datasets = []
        if user_dir.exists():
            for f in user_dir.iterdir():
                if f.is_file():
                    stat = f.stat()
                    size_bytes = stat.st_size
                    if size_bytes >= 1_073_741_824:
                        size_str = f"{size_bytes / 1_073_741_824:.1f} GB"
                    elif size_bytes >= 1_048_576:
                        size_str = f"{size_bytes / 1_048_576:.1f} MB"
                    elif size_bytes >= 1024:
                        size_str = f"{size_bytes / 1024:.1f} KB"
                    else:
                        size_str = f"{size_bytes} B"
                    datasets.append({
                        'filename': f.name,
                        'format': f.suffix.lstrip('.') or 'unknown',
                        'rows': 0,
                        'size': size_str,
                        'size_bytes': size_bytes,
                        'uploaded_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(stat.st_mtime)),
                        'tags': [],
                    })
        return jsonify({'datasets': datasets})

    @app.route('/api/v1/datasets/upload', methods=['POST'])
    def api_v1_upload():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Unauthorized'}), 401

        if 'file' not in request.files:
            return jsonify({'error': 'No file provided'}), 400

        f = request.files['file']
        if not f.filename:
            return jsonify({'error': 'Empty filename'}), 400

        allowed = {'.json', '.jsonl', '.csv', '.parquet', '.zip'}
        ext = os.path.splitext(f.filename)[1].lower()
        if ext not in allowed:
            return jsonify({'error': f'Invalid file type. Allowed: {list(allowed)}'}), 400

        user_dir = CLIENT_DATASETS_DIR / wallet_id
        user_dir.mkdir(parents=True, exist_ok=True)
        save_path = user_dir / secure_filename(f.filename)
        f.save(save_path)

        log_master(f"API Upload: {f.filename} by {wallet_id[:8]}")
        return jsonify({'success': True, 'filename': f.filename, 'size': save_path.stat().st_size})

    # --- JOBS ---

    @app.route('/api/v1/jobs', methods=['GET', 'POST'])
    def api_v1_jobs():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Unauthorized'}), 401

        CLIENT_JOBS = client_jobs_ref()

        if request.method == 'POST':
            data = request.json or {}

            # Bounds validation
            try:
                _epochs = int(data.get('epochs', 1))
                _batch_size = int(data.get('batch_size', 2))
                _max_steps = int(data.get('max_steps', 100)) if data.get('max_steps') else 100
                _lr = float(data.get('learning_rate', 2e-4))
                _lora_r = int(data.get('lora_r', 16))
                _seq_len = int(data.get('max_seq_length', 2048))
                if not (1 <= _epochs <= 100):
                    return jsonify({'error': 'epochs must be between 1 and 100'}), 400
                if not (1 <= _batch_size <= 128):
                    return jsonify({'error': 'batch_size must be between 1 and 128'}), 400
                if not (1 <= _max_steps <= 100000):
                    return jsonify({'error': 'max_steps must be between 1 and 100000'}), 400
                if not (1e-7 <= _lr <= 1.0):
                    return jsonify({'error': 'learning_rate must be between 1e-7 and 1.0'}), 400
                if _lora_r not in (4, 8, 16, 32, 64, 128):
                    return jsonify({'error': 'lora_r must be one of: 4, 8, 16, 32, 64, 128'}), 400
                if not (64 <= _seq_len <= 32768):
                    return jsonify({'error': 'max_seq_length must be between 64 and 32768'}), 400
            except (ValueError, TypeError) as e:
                return jsonify({'error': f'Invalid parameter type: {e}'}), 400

            job_id = f"API_{int(time.time())}_{uuid.uuid4().hex[:6]}"

            job = {
                'job_id': job_id,
                'wallet_id': wallet_id,
                'model': data.get('model', 'TinyLlama/TinyLlama-1.1B-Chat-v1.0'),
                'dataset': data.get('dataset'),
                'hf_dataset_id': data.get('hf_dataset_id'),
                'hf_dataset_config': data.get('dataset_config'),
                'model_type': data.get('model_type', 'llm'),
                'preset': data.get('preset', 'chatbot'),
                'training_method': data.get('training_method', 'lora'),
                'epochs': int(data.get('epochs', 1)),
                'batch_size': int(data.get('batch_size', 2)),
                'learning_rate': float(data.get('learning_rate', 2e-4)),
                'max_steps': int(data.get('max_steps', 100)) if data.get('max_steps') else 100,
                'optimizer': data.get('optimizer', 'adamw_8bit'),
                'precision': data.get('precision', 'auto'),
                'quantization': data.get('quantization', '4bit'),
                'lora_r': int(data.get('lora_r', 16)),
                'lora_alpha': int(data.get('lora_alpha', 32)),
                'lora_dropout': float(data.get('lora_dropout', 0.05)),
                'scheduler': data.get('scheduler', 'cosine'),
                'gradient_accumulation': int(data.get('gradient_accumulation', 4)),
                'max_seq_length': int(data.get('max_seq_length', 2048)),
                'warmup_steps': int(data.get('warmup_steps', 0)),
                'gradient_clipping': float(data.get('gradient_clipping', 1.0)),
                'seed': int(data.get('seed', 42)),
                'weight_decay': float(data.get('weight_decay', 0.01)),
                'dpo_beta': float(data.get('dpo_beta')) if data.get('dpo_beta') else None,
                'max_prompt_length': int(data.get('max_prompt_length')) if data.get('max_prompt_length') else None,
                'privacy_level': data.get('privacy_level', 'standard'),
                'status': 'QUEUED',
                'progress': 0,
                'step': 0,
                'current_loss': None,
                'current_lr': None,
                'tokens_per_sec': None,
                'estimated_cost': 0,
                'created_at': time.time(),
                'created': time.time(),
                'logs': []
            }

            CLIENT_JOBS[job_id] = job

            # Persist to DB with training_params
            training_params = {k: v for k, v in data.items() if k not in ('model', 'dataset', 'preset', 'epochs', 'batch_size', 'learning_rate') and v is not None}
            try:
                db.create_client_job(
                    job_id=job_id,
                    wallet_id=wallet_id,
                    model=job['model'],
                    dataset=job.get('hf_dataset_id') or job.get('dataset', ''),
                    preset=job.get('preset', 'chatbot'),
                    epochs=job.get('epochs', 1),
                    batch_size=job.get('batch_size', 2),
                    learning_rate=job.get('learning_rate', 2e-4),
                    training_params=training_params,
                )
                db.add_job_log(job_id, f"Job created: {job['model']} on {job.get('hf_dataset_id') or job.get('dataset', 'N/A')}")
            except Exception as e:
                log_master(f"DB persist error: {e}")

            log_master(f"API Job: {job_id} by {wallet_id[:8]}")
            return jsonify({'success': True, 'job': job})

        # Merge in-memory jobs with DB (DB has completed/historical jobs)
        user_jobs = {j['job_id']: j for j in CLIENT_JOBS.values() if j.get('wallet_id') == wallet_id}
        try:
            db_jobs = db.get_user_jobs(wallet_id) if hasattr(db, 'get_user_jobs') else []
            for dj in (db_jobs or []):
                dj_dict = dict(dj)
                jid = dj_dict.get('job_id')
                if jid and jid not in user_jobs:
                    user_jobs[jid] = dj_dict
        except Exception:
            pass
        jobs_list = list(user_jobs.values())
        for j in jobs_list:
            if 'created_at' not in j:
                j['created_at'] = j.get('created', 0)
        return jsonify({'jobs': jobs_list})

    @app.route('/api/v1/jobs/<job_id>', methods=['GET', 'DELETE'])
    def api_v1_job_detail(job_id):
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Unauthorized'}), 401

        CLIENT_JOBS = client_jobs_ref()
        job = CLIENT_JOBS.get(job_id)

        # Fallback to DB if not in memory
        if not job:
            db_job = db.get_client_job(job_id)
            if db_job:
                job = dict(db_job)
                CLIENT_JOBS[job_id] = job
            else:
                return jsonify({'error': 'Job not found'}), 404

        if job.get('wallet_id') != wallet_id:
            return jsonify({'error': 'Access denied'}), 403

        # --- DELETE: remove job ---
        if request.method == 'DELETE':
            if job.get('status') in ('TRAINING', 'ACTIVE'):
                CLIENT_JOBS[job_id]['status'] = 'CANCELLED'
                db.update_job_status(job_id, 'CANCELLED')
                db.add_job_log(job_id, "Job cancelled and deleted by user")
            del CLIENT_JOBS[job_id]
            try:
                db.update_job_status(job_id, 'DELETED')
            except Exception:
                pass
            log_master(f"Job {job_id} deleted by user")
            return jsonify({'success': True})

        # --- GET: return job detail with workers + cost ---
        metrics = training_metrics_ref().get(job_id, [])
        job_response = job.copy()
        job_response['metrics'] = metrics[-50:]
        # Ensure created_at field exists (frontend expects it)
        if 'created_at' not in job_response:
            job_response['created_at'] = job_response.get('created', time.time())

        # Enrich with worker/GPU data
        try:
            from services.state import GPU_HOURLY_RATE
            assigned_worker = job.get('assigned_worker_id')
            active_workers = db.get_active_workers(timeout=300)
            workers_list = []
            for w in (active_workers or []):
                w_id = w.get('worker_id', '')
                # Filter to job-specific worker if assigned
                if assigned_worker and w_id != assigned_worker:
                    continue
                hw_raw = w.get('hardware_specs', '{}')
                specs = json.loads(hw_raw) if isinstance(hw_raw, str) else (hw_raw or {})
                gpu_name = specs.get('gpu_name') or specs.get('gpu_model', 'Unknown')
                vram_mb = specs.get('vram_mb', 0)
                vram_gb = round(vram_mb / 1024, 1) if vram_mb else specs.get('vram_gb', 0)
                workers_list.append({
                    'worker_id': w_id,
                    'gpu': gpu_name,
                    'vram_gb': vram_gb,
                    'region': w.get('region', 'GLOBAL'),
                    'status': 'training' if w_id == assigned_worker else 'active'
                })

            # Synthetic fallback: job is active with assigned worker but worker not in DB yet
            if not workers_list and job.get('status') in ('ACTIVE', 'TRAINING') and assigned_worker:
                workers_list.append({
                    'worker_id': assigned_worker,
                    'gpu': job.get('gpu_name', 'GPU'),
                    'vram_gb': 0,
                    'region': 'LOCAL',
                    'status': 'training'
                })

            job_response['workers'] = workers_list

            # Cost tracking
            step = job.get('step', 0) or job.get('progress', 0)
            max_steps = job.get('max_steps', 100)
            # Calculate cost_per_step from GPU rates
            total_gpu_rate_per_hour = 0
            for wk in workers_list:
                gpu_lower = wk['gpu'].lower()
                best_rate = 0.05
                best_len = 0
                for key, rate in GPU_HOURLY_RATE.items():
                    if key.lower() in gpu_lower or gpu_lower in key.lower():
                        if len(key) > best_len:
                            best_rate = rate
                            best_len = len(key)
                total_gpu_rate_per_hour += best_rate

            # Estimate: ~10 steps/minute for a typical LoRA job
            steps_per_hour = 600
            cost_per_step = total_gpu_rate_per_hour / steps_per_hour if steps_per_hour > 0 else 0
            job_response['cost_per_step'] = round(cost_per_step, 6)

            # Generate cost checkpoints every 100 steps (or less for small jobs)
            interval = 100 if max_steps >= 200 else max(10, max_steps // 5)
            cost_checkpoints = []
            for s in range(interval, step + 1, interval):
                cost_checkpoints.append({'step': s, 'cost': round(s * cost_per_step, 4)})
            if step > 0 and (not cost_checkpoints or cost_checkpoints[-1]['step'] != step):
                cost_checkpoints.append({'step': step, 'cost': round(step * cost_per_step, 4)})
            job_response['cost_checkpoints'] = cost_checkpoints
            job_response['cost_interval'] = interval
        except Exception as e:
            log_master(f"Worker enrichment failed: {e}", type="WARN")

        # Enrich with usage/billing data
        try:
            from routes.dashboard_api import BILLING_PLAN_CATALOG

            user = db.get_user_by_wallet(wallet_id) if hasattr(db, 'get_user_by_wallet') else None
            plan = user.get('plan', 'free') if user else 'free'
            catalog = BILLING_PLAN_CATALOG.get(plan, BILLING_PLAN_CATALOG['free'])

            # Calculate GPU hours for this job from elapsed time
            created_at = job.get('created_at', job.get('created', time.time()))
            if isinstance(created_at, str):
                try:
                    import datetime
                    created_at = datetime.datetime.fromisoformat(created_at).timestamp()
                except Exception:
                    created_at = time.time()
            if job.get('status') in ('ACTIVE', 'TRAINING'):
                elapsed_seconds = time.time() - created_at
            else:
                completed_at = job.get('completed_at', time.time())
                if isinstance(completed_at, str):
                    try:
                        import datetime
                        completed_at = datetime.datetime.fromisoformat(completed_at).timestamp()
                    except Exception:
                        completed_at = time.time()
                elapsed_seconds = completed_at - created_at
            job_gpu_hours = round(max(0, elapsed_seconds) / 3600, 4)

            # Get plan-level usage
            sub = db.get_user_subscription(wallet_id) if hasattr(db, 'get_user_subscription') else None
            gpu_hours_included = catalog['gpu_hours_included']
            if sub:
                total_gpu_hours_used = float(sub.get('gpu_hours_used', 0) or 0)
                gpu_hours_included = float(sub.get('gpu_hours_included', gpu_hours_included))
            else:
                total_gpu_hours_used = job_gpu_hours

            gpu_hours_remaining = max(0, gpu_hours_included - total_gpu_hours_used)
            extra_hours = max(0, total_gpu_hours_used - gpu_hours_included)
            extra_rate = catalog.get('price_per_extra_hour', 0.50)

            job_response['usage'] = {
                'job_gpu_hours': job_gpu_hours,
                'plan': plan,
                'plan_name': catalog.get('name', 'Free Plan'),
                'gpu_hours_included': gpu_hours_included,
                'gpu_hours_used': round(total_gpu_hours_used, 2),
                'gpu_hours_remaining': round(gpu_hours_remaining, 2),
                'extra_hours': round(extra_hours, 2),
                'extra_rate': extra_rate,
                'extra_cost': round(extra_hours * extra_rate, 2),
                'price_monthly': catalog.get('amount', 0) / 100,
            }
        except Exception as e:
            log_master(f"Usage enrichment failed: {e}", type="WARN")

        return jsonify({'job': job_response})

    @app.route('/api/v1/jobs/<job_id>/download', methods=['GET'])
    def api_v1_download(job_id):
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Unauthorized'}), 401

        CLIENT_JOBS = client_jobs_ref()
        job = CLIENT_JOBS.get(job_id)
        if not job:
            db_job = db.get_client_job(job_id)
            if db_job:
                job = dict(db_job)
            else:
                return jsonify({'error': 'Job not found'}), 404

        if job.get('wallet_id') != wallet_id:
            return jsonify({'error': 'Access denied'}), 403

        if job.get('status') != 'COMPLETED':
            return jsonify({'error': 'Job not completed yet'}), 400

        # Check output/ first, then checkpoints/ as fallback
        output_dir = storage_dir / "jobs" / job_id / "output"
        ckpt_dir = storage_dir / "jobs" / job_id / "checkpoints"

        # Find model files directory
        model_dir = None
        if output_dir.exists() and any(output_dir.iterdir()):
            model_dir = output_dir
        elif ckpt_dir.exists() and any(ckpt_dir.iterdir()):
            model_dir = ckpt_dir

        if not model_dir:
            return jsonify({'error': 'Model file not found'}), 404

        # Regenerate README if it's the generic PEFT template
        readme_path = model_dir / "README.md"
        try:
            if readme_path.exists():
                readme_text = readme_path.read_text(encoding='utf-8', errors='ignore')
                if '[More Information Needed]' in readme_text:
                    # Import from master if available
                    from elysium_master import _generate_model_readme
                    _generate_model_readme(job_id, model_dir)
        except Exception:
            pass

        files = [f for f in model_dir.iterdir() if f.is_file()]
        if len(files) == 1:
            return flask.send_file(str(files[0]), as_attachment=True)

        # Multiple files (LoRA adapter): zip them
        import io
        import zipfile
        model_name = job.get('model_name', job_id).replace('/', '_')
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
            for f in files:
                zf.write(str(f), f.name)
        zip_buffer.seek(0)
        return flask.send_file(
            zip_buffer,
            mimetype='application/zip',
            as_attachment=True,
            download_name=f"{model_name}_lora.zip"
        )

    @app.route('/api/v1/jobs/<job_id>/cancel', methods=['POST'])
    def api_v1_cancel_job(job_id):
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Unauthorized'}), 401

        CLIENT_JOBS = client_jobs_ref()
        job = CLIENT_JOBS.get(job_id)
        if not job:
            return jsonify({'error': 'Job not found'}), 404
        if job.get('wallet_id') != wallet_id:
            return jsonify({'error': 'Not your job'}), 403
        if job.get('status') in ('COMPLETED', 'FAILED', 'CANCELLED'):
            return jsonify({'error': f'Job already {job["status"]}'}), 400

        CLIENT_JOBS[job_id]['status'] = 'CANCELLED'
        db.update_job_status(job_id, 'CANCELLED')
        db.add_job_log(job_id, "Job cancelled by user")
        log_master(f"Job {job_id} cancelled by user")
        return jsonify({'success': True, 'status': 'CANCELLED'})

    @app.route('/api/v1/auth/apikey', methods=['POST'])
    def api_v1_get_apikey():
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Login required'}), 401
        user = db.get_user_by_email(flask.session['user_id'])
        if not user:
            return jsonify({'error': 'User not found'}), 404
        raw_key, prefix = generate_client_api_key(user['wallet_id'], user['email'])
        return jsonify({'api_key': raw_key, 'prefix': prefix})

    # --- NOTIFICATIONS ---

    @app.route('/api/notifications', methods=['GET'])
    def api_notifications():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Unauthorized'}), 401

        unread_only = request.args.get('unread_only', '0') == '1'
        notifications = db.get_notifications(wallet_id, unread_only=unread_only)
        unread_count = db.count_unread_notifications(wallet_id)
        return jsonify({'notifications': [dict(n) for n in notifications], 'unread_count': unread_count})

    @app.route('/api/notifications/<int:notif_id>/read', methods=['POST'])
    def api_notification_read(notif_id):
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Unauthorized'}), 401
        db.mark_notification_read(notif_id, wallet_id)
        return jsonify({'success': True})

    @app.route('/api/notifications/read-all', methods=['POST'])
    def api_notifications_read_all():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Unauthorized'}), 401
        db.mark_all_notifications_read(wallet_id)
        return jsonify({'success': True})

    # --- WEBHOOKS ---

    @app.route('/api/webhooks', methods=['GET', 'POST'])
    def api_webhooks():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Unauthorized'}), 401

        if request.method == 'POST':
            data = request.json or {}
            webhook_secret = secrets.token_hex(16)
            db.create_webhook(
                wallet_id,
                data.get('url', ''),
                data.get('events', 'job.completed,job.failed'),
                webhook_secret
            )
            return jsonify({'success': True, 'secret': webhook_secret})

        webhooks = db.get_webhooks(wallet_id)
        return jsonify({'webhooks': [dict(w) for w in webhooks]})

    @app.route('/api/webhooks/<int:wh_id>', methods=['DELETE'])
    def api_webhook_delete(wh_id):
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({'error': 'Unauthorized'}), 401
        db.delete_webhook(wh_id, wallet_id)
        return jsonify({'success': True})

    # --- API DOCS ---

    @app.route('/api/docs')
    def api_docs():
        return flask.redirect('/api/openapi.json')

    @app.route('/api/openapi.json')
    def api_openapi():
        return jsonify(_OPENAPI_SPEC)

    # Store helper functions on app for external use
    app.verify_api_key = verify_api_key
    app.require_api_key = require_api_key
    app.generate_client_api_key = generate_client_api_key


def send_job_notification(db, job_id, status, wallet_id, user_email=None, log_fn=None):
    """Send notification when a job completes or fails. Also fires webhooks."""
    log_master = log_fn or (lambda msg, **kw: print(f"[NOTIFY] {msg}"))

    title = f"Job {status.lower()}: {job_id[:16]}..."
    message = f"Your training job {job_id} has {status.lower()}."
    if status == 'COMPLETED':
        message += " You can now download your model."
    elif status == 'FAILED':
        message += " Check job logs for details."
    db.add_notification(user_email, wallet_id, f'job.{status.lower()}', title, message, {'job_id': job_id})

    if user_email:
        try:
            smtp_host = os.environ.get('SMTP_HOST', 'smtp.gmail.com')
            smtp_port = int(os.environ.get('SMTP_PORT', 587))
            smtp_user = os.environ.get('SMTP_USER', '')
            smtp_pass = os.environ.get('SMTP_PASS', '')
            if smtp_user and smtp_pass:
                msg = MIMEMultipart('alternative')
                msg['Subject'] = f'Elysium: Job {status} - {job_id[:12]}'
                msg['From'] = smtp_user
                msg['To'] = user_email
                html = f"""<div style="font-family:sans-serif;max-width:600px;margin:auto">
                    <h2>Job {status}</h2><p>{message}</p>
                    <p><a href="http://localhost:5000/client/jobs/{job_id}">View Job Details</a></p>
                    <hr><p style="color:#888;font-size:12px">Elysium Platform</p></div>"""
                msg.attach(MIMEText(html, 'html'))
                with smtplib.SMTP(smtp_host, smtp_port) as server:
                    server.starttls()
                    server.login(smtp_user, smtp_pass)
                    server.sendmail(smtp_user, user_email, msg.as_string())
        except Exception as e:
            log_master(f"Notification email failed: {e}", type="WARN")

    try:
        webhooks = db.get_webhooks(wallet_id)
        event_type = f"job.{status.lower()}"
        for wh in webhooks:
            events = (wh.get('events') or '').split(',')
            if event_type in events or '*' in events:
                try:
                    payload = json.dumps({
                        'event': event_type, 'job_id': job_id,
                        'status': status, 'timestamp': time.time()
                    })
                    sig = hmac.new(wh['secret'].encode(), payload.encode(), hashlib.sha256).hexdigest()
                    http_requests.post(
                        wh['url'],
                        data=payload,
                        headers={'Content-Type': 'application/json', 'X-Elysium-Signature': sig},
                        timeout=10
                    )
                except Exception as e:
                    log_master(f"Webhook delivery failed: {e}", type="WARN")
    except Exception:
        pass


# Minimal OpenAPI spec
_OPENAPI_SPEC = {
    "openapi": "3.0.0",
    "info": {"title": "Elysium API", "version": "1.0.0"},
    "paths": {
        "/api/v1/jobs": {
            "get": {"summary": "List jobs", "security": [{"ApiKey": []}]},
            "post": {"summary": "Create job", "security": [{"ApiKey": []}]}
        },
        "/api/v1/datasets": {
            "get": {"summary": "List datasets", "security": [{"ApiKey": []}]}
        },
        "/api/v1/datasets/upload": {
            "post": {"summary": "Upload dataset", "security": [{"ApiKey": []}]}
        }
    },
    "components": {
        "securitySchemes": {
            "ApiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key"}
        }
    }
}
