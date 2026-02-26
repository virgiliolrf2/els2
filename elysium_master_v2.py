"""
Elysium Master V2 — Thin Entry Point

Replaces the monolithic elysium_master.py (11K LOC) with a modular entry point
that delegates to the Flask app factory and registered blueprints.

The original elysium_master.py is preserved for backward compatibility during
migration. Once all routes are migrated to blueprints, this becomes the sole
entry point.

Usage:
    python elysium_master_v2.py                    # Standalone
    python elysium_master_v2.py --raft             # With Raft consensus
    python elysium_master_v2.py --port 5001        # Custom port

Environment Variables:
    RAFT_ENABLED=true        Enable Raft consensus cluster
    RAFT_NODE_ID=master-1    Node identifier for Raft
    RAFT_PEERS=host:port,..  Comma-separated peer addresses
    REDIS_URL=redis://...    Redis connection URL
    ADMIN_EMAIL=...          Auto-create admin user
    ADMIN_PASSWORD=...       Admin password
"""

import sys
import os
import subprocess
import time
import logging
import threading
import argparse
import json
import queue as _queue_mod
from pathlib import Path
from logging.handlers import RotatingFileHandler

# --- Windows encoding fix ---
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

# --- WSL Bootloader (Windows -> Linux) ---
if __name__ == '__main__' and os.name == 'nt' and not os.environ.get("ELYSIUM_TEST"):
    print("[BOOT] Detectado Windows. Preparando ambiente WSL Linux...", flush=True)
    current_script = os.path.abspath(__file__)
    drive, path = os.path.splitdrive(current_script)
    wsl_path = f"/mnt/{drive.lower().replace(':', '')}{path.replace(os.sep, '/')}"
    venv_path = "~/.elysium_master_env"
    marker = f"{venv_path}/.installed"

    # Check if venv already installed
    try:
        check = subprocess.run(
            ["wsl", "bash", "-c", f"test -f {marker} && echo YES"],
            capture_output=True, text=True, timeout=5
        )
        needs_install = "YES" not in (check.stdout or "")
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        needs_install = True

    if needs_install:
        print("[BOOT] Configurando Ambiente Virtual no WSL...", flush=True)
        try:
            subprocess.check_call(
                ["wsl", "bash", "-c", f"if [ ! -d {venv_path} ]; then echo '[BOOT] Criando venv...' && python3 -m venv {venv_path}; fi"],
                timeout=60
            )
            pip = f"{venv_path}/bin/pip"
            # Detect CUDA for PyTorch wheel
            torch_index = ""
            try:
                cuda_check = subprocess.run(
                    ["wsl", "bash", "-c", "nvidia-smi 2>/dev/null | grep -oP 'CUDA Version:\\s*\\K[0-9]+\\.[0-9]+'"],
                    capture_output=True, text=True, timeout=10
                )
                if cuda_check.returncode == 0 and cuda_check.stdout.strip():
                    cv = cuda_check.stdout.strip()
                    major = int(cv.split('.')[0])
                    minor = int(cv.split('.')[1]) if '.' in cv else 0
                    if major >= 12 and minor >= 8:
                        torch_index = "--index-url https://download.pytorch.org/whl/cu128"
                    elif major >= 12 and minor >= 4:
                        torch_index = "--index-url https://download.pytorch.org/whl/cu124"
                    elif major >= 12:
                        torch_index = "--index-url https://download.pytorch.org/whl/cu121"
                    else:
                        torch_index = "--index-url https://download.pytorch.org/whl/cu118"
                    print(f"[BOOT] CUDA {cv} detected in WSL. PyTorch wheel: {torch_index.split('/')[-1]}", flush=True)
                else:
                    print("[BOOT] No CUDA in WSL. Installing CPU PyTorch.", flush=True)
            except Exception:
                print("[BOOT] Could not detect CUDA in WSL. Installing default PyTorch.", flush=True)

            print("[BOOT] [1/2] Instalando torch...", flush=True)
            subprocess.check_call(
                ["wsl", "bash", "-c", f"{pip} install torch torchvision torchaudio {torch_index}"],
                timeout=600
            )
            packages = ["flask", "cryptography", "transformers", "datasets",
                        "psycopg2-binary", "redis", "stripe", "python-dotenv", "requests", "hivemind"]
            print(f"[BOOT] [2/2] Instalando {len(packages)} pacotes...", flush=True)
            subprocess.check_call(
                ["wsl", "bash", "-c", f"{pip} install {' '.join(packages)}"],
                timeout=300
            )
            subprocess.check_call(["wsl", "bash", "-c", f"touch {marker}"], timeout=5)
            print("[BOOT] Ambiente configurado com sucesso!", flush=True)
        except subprocess.TimeoutExpired:
            print("[BOOT] TIMEOUT na instalacao. Tente 'wsl --shutdown' e tente novamente.", flush=True)
            sys.exit(1)
        except subprocess.CalledProcessError as e:
            print(f"[BOOT] Erro na instalacao: {e}", flush=True)

    # Forward CLI args to WSL
    extra_args = " ".join(sys.argv[1:])
    wsl_dir = wsl_path.rsplit('/', 1)[0]
    launch_cmd = f"cd '{wsl_dir}' && {venv_path}/bin/python3 {wsl_path} {extra_args}"
    print(f"[BOOT] Lancando Master V2 dentro do Linux: {wsl_path}")
    subprocess.call(["wsl", "bash", "-c", launch_cmd])
    sys.exit(0)

# ==============================================================================
# DAQUI PARA BAIXO E CODIGO LINUX
# ==============================================================================

# --- Environment ---
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def setup_logging():
    """Configure rotating file + console logging."""
    log_format = '%(asctime)s [%(levelname)s] %(name)s: %(message)s'
    formatter = logging.Formatter(log_format)

    # File handler
    file_handler = RotatingFileHandler(
        'master.log', maxBytes=50 * 1024 * 1024, backupCount=5
    )
    file_handler.setFormatter(formatter)

    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    root = logging.getLogger()
    root.addHandler(file_handler)
    root.addHandler(console_handler)
    root.setLevel(logging.INFO)

    # Suppress noisy libraries
    logging.getLogger('werkzeug').setLevel(logging.WARNING)


def ensure_admin_user(db):
    """Create initial admin user from environment variables."""
    admin_email = os.environ.get('ADMIN_EMAIL')
    admin_password = os.environ.get('ADMIN_PASSWORD')
    if not admin_email or not admin_password:
        return

    from werkzeug.security import generate_password_hash
    import uuid

    existing = db.get_user_by_email(admin_email)
    if not existing:
        pw_hash = generate_password_hash(admin_password)
        wallet_id = f"ELYS-ADMIN-{str(uuid.uuid4())[:8].upper()}"
        db.register_user(admin_email, pw_hash, wallet_id, time.time())
        try:
            with db.get_cursor(commit=True) as cur:
                cur.execute(db._fix_query(
                    "UPDATE users SET is_admin=1, email_verified=1 WHERE email=%s"
                ), (admin_email,))
            print(f"[BOOT] Admin user created: {admin_email}")
        except Exception as e:
            print(f"[BOOT] Failed to create admin: {e}")


def register_service_routes(app, services):
    """Register service-specific routes from routes/ directory."""
    db = services.get('db')
    bank = services.get('bank')

    # Use shared state module instead of creating local copies
    from services.state import (
        CURRENT_MISSION, CLIENT_JOBS as _STATE_CLIENT_JOBS,
        TRAINING_METRICS as _STATE_TRAINING_METRICS,
        log_master as _state_log_master, update_job_cache, get_job_cache,
    )
    from services.missions import (
        ACTIVE_MISSIONS, get_mission, get_any_active_job_id,
        count_active_missions, register_mission, update_mission_cache,
    )
    from services.privacy import init_privacy_system
    from services.dht import start_dht_service

    def log_master(msg, **kw):
        _state_log_master(msg, **kw)

    # Service engines
    engines = {}
    engine_configs = [
        ('experiment_tracker', 'services.experiment_tracker', 'ExperimentTracker', (db,)),
        ('tuning_engine', 'services.tuning_engine', 'TuningEngine', (db,)),
        ('ab_router', 'services.ab_router', 'ABRouter', (db,)),
        ('fairness_engine', 'services.fairness_engine', 'FairnessEngine', (db,)),
    ]
    for name, module_path, class_name, args in engine_configs:
        try:
            import importlib
            mod = importlib.import_module(module_path)
            engines[name] = getattr(mod, class_name)(*args)
            print(f"[BOOT] {class_name} initialized.")
        except Exception as e:
            print(f"[BOOT] {class_name} skipped: {e}")
            engines[name] = None

    # Monitor worker (has its own thread)
    try:
        from services.monitor_worker import MonitorWorker
        engines['monitor_worker'] = MonitorWorker(db, check_interval=300)
        engines['monitor_worker'].start()
        print("[BOOT] MonitorWorker started.")
    except Exception as e:
        print(f"[BOOT] MonitorWorker skipped: {e}")
        engines['monitor_worker'] = None

    # Pipeline engine
    try:
        from services.pipeline_engine import PipelineEngine, PipelineScheduler
        engines['pipeline_engine'] = PipelineEngine(db)
        engines['pipeline_scheduler'] = PipelineScheduler(db, engines['pipeline_engine'])
        engines['pipeline_scheduler'].start()
        print("[BOOT] PipelineEngine started.")
    except Exception as e:
        print(f"[BOOT] PipelineEngine skipped: {e}")

    # --- Initialize Orchestrator (scheduler) for worker routes ---
    try:
        from services.scheduler import Orchestrator
        redis_client = services.get('redis')
        orchestrator = Orchestrator(
            db, redis_client=redis_client,
            log_fn=log_master, update_cache_fn=lambda: update_job_cache(),
        )
        engines['orchestrator'] = orchestrator
        print("[BOOT] Orchestrator (scheduler) initialized.")
    except Exception as e:
        print(f"[BOOT] Orchestrator skipped: {e}")
        orchestrator = None

    # --- Initialize Privacy System ---
    try:
        init_privacy_system()
        print("[BOOT] Privacy system initialized.")
    except Exception as e:
        print(f"[BOOT] Privacy system skipped: {e}")

    # --- Initialize mTLS Certificate Authority ---
    MASTER_CA = None
    try:
        from elysium_mtls import MasterCertificateAuthority, create_mtls_middleware
        from services.privacy import HAS_PRIVACY_MODULES
        if HAS_PRIVACY_MODULES:
            from elysium_crypto_v2 import Ed25519Keypair
            _ca_keypair = Ed25519Keypair.generate()
            MASTER_CA = MasterCertificateAuthority(ca_keypair=_ca_keypair, master_id="elysium-master")
            _mtls_middleware = create_mtls_middleware(MASTER_CA)
            print(f"[BOOT] mTLS Certificate Authority initialized. CA key: {MASTER_CA.get_public_key().hex()[:16]}...")
    except ImportError:
        print("[BOOT] mTLS module not available, skipping.")
    except Exception as e:
        print(f"[BOOT] mTLS initialization failed: {e}")
    app.config['MASTER_CA'] = MASTER_CA

    # Store engine refs
    app.config['EXPERIMENT_TRACKER'] = engines.get('experiment_tracker')
    app.config['MONITOR_WORKER'] = engines.get('monitor_worker')
    app.config['AB_ROUTER'] = engines.get('ab_router')
    app.config['ORCHESTRATOR'] = orchestrator

    # Legacy route registration
    STORAGE_DIR = Path.home() / ".elysium_storage"
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    CLIENT_DATASETS_DIR = STORAGE_DIR / "datasets"

    # --- Dashboard API routes (login, account, billing, stats) ---
    try:
        from routes.dashboard_api import init_dashboard_api_routes
        init_dashboard_api_routes(app, db, log_master)
        print("[BOOT] Dashboard API routes registered (login, account, billing, stats).")
    except Exception as e:
        print(f"[BOOT] Dashboard API routes failed: {e}")

    # --- Core API v1 routes (jobs, notifications, webhooks, datasets) ---
    # Use shared state module (services.state) instead of local dicts
    CLIENT_JOBS = _STATE_CLIENT_JOBS
    TRAINING_METRICS = _STATE_TRAINING_METRICS

    try:
        active_jobs = db.get_active_client_jobs() if hasattr(db, 'get_active_client_jobs') else []
        for job in active_jobs:
            job_dict = dict(job)
            if 'logs' not in job_dict:
                job_dict['logs'] = []
            CLIENT_JOBS[job_dict['job_id']] = job_dict
        if active_jobs:
            print(f"[BOOT] Restored {len(active_jobs)} active client jobs from DB.")
    except Exception as e:
        print(f"[BOOT] Job restore skipped: {e}")

    def calculate_network_stats():
        """Calculates real-time network capacity using GPU TFLOPS (same as v1)."""
        from services.state import GPU_TFLOPS
        try:
            workers = db.get_active_workers(timeout=300)
            nodes_online = len(workers) if workers else 0
        except Exception:
            nodes_online = 0
            workers = []

        total_tflops = 0.0
        for w in (workers or []):
            try:
                hw_raw = w.get('hardware_specs', '{}')
                specs = json.loads(hw_raw) if isinstance(hw_raw, str) else (hw_raw or {})
                gpu_name = specs.get('gpu_name') or specs.get('gpu_model', 'Unknown')
                count = specs.get('gpu_count', 1)

                # Exact match first, then longest substring match (key in gpu name only)
                tflops = 10.0  # Default fallback
                gpu_lower = gpu_name.lower()
                if gpu_name in GPU_TFLOPS:
                    tflops = GPU_TFLOPS[gpu_name]
                else:
                    best_len = 0
                    for k, v in GPU_TFLOPS.items():
                        if k.lower() in gpu_lower and len(k) > best_len:
                            tflops = v
                            best_len = len(k)
                total_tflops += tflops * count
            except Exception:
                total_tflops += 10.0

        if total_tflops > 1000:
            capacity = f"{total_tflops / 1000:.1f} POps"
        else:
            capacity = f"{total_tflops:.1f} TFlops"

        jobs_completed = 0
        try:
            with db.get_cursor() as cur:
                cur.execute(db._fix_query("SELECT COUNT(*) as cnt FROM client_jobs WHERE status='COMPLETED'"))
                row = cur.fetchone()
                if row:
                    jobs_completed = row['cnt'] if isinstance(row, dict) else row[0]
        except Exception:
            pass
        return {'network_capacity': capacity, 'nodes_online': nodes_online, 'jobs_completed': jobs_completed}

    try:
        from routes.api_v1 import init_api_v1_routes
        init_api_v1_routes(
            app, db, log_master,
            storage_dir=STORAGE_DIR,
            client_jobs_ref=lambda: CLIENT_JOBS,
            training_metrics_ref=lambda: TRAINING_METRICS,
            calculate_network_stats_fn=calculate_network_stats,
        )
        print("[BOOT] API v1 routes registered (jobs, notifications, webhooks).")
    except Exception as e:
        print(f"[BOOT] API v1 routes failed: {e}")

    # Store job refs on app for external access
    app.config['CLIENT_JOBS'] = CLIENT_JOBS
    app.config['TRAINING_METRICS'] = TRAINING_METRICS
    app.config['STORAGE_DIR'] = str(STORAGE_DIR)
    app.config['ORCHESTRATOR'] = orchestrator

    # --- Storage routes ---
    # Note: /api/storage/jobs/*/job_config.json, payload.pkl are also in routes/worker.py
    # Only register dataset route here (not in worker.py)
    from flask import jsonify as _jsonify, send_file as _send_file, request

    @app.route('/api/storage/datasets/<wallet_id>/<filename>')
    def api_storage_dataset(wallet_id, filename):
        from werkzeug.utils import secure_filename as sf
        path = CLIENT_DATASETS_DIR / wallet_id / sf(filename)
        if path.exists():
            return _send_file(str(path))
        return _jsonify({"error": "Not found"}), 404

    # --- SSE infrastructure for real-time job streaming ---
    _job_subscribers = {}   # {job_id: [queue, ...]}
    _global_subscribers = []
    app.config['JOB_SUBSCRIBERS'] = _job_subscribers
    app.config['GLOBAL_SUBSCRIBERS'] = _global_subscribers

    def _notify_job_update(job_id, event_type, payload):
        """Push SSE event to all subscribers of a job + global stream."""
        msg = json.dumps({'type': event_type, 'job_id': job_id, **payload})
        for q in list(_job_subscribers.get(job_id, [])):
            try:
                q.put_nowait(msg)
            except Exception:
                pass
        for q in list(_global_subscribers):
            try:
                q.put_nowait(msg)
            except Exception:
                pass

    app.config['NOTIFY_JOB_UPDATE'] = _notify_job_update

    # --- SSE streaming endpoints ---
    @app.route('/api/v1/jobs/<job_id>/stream')
    def api_v1_job_stream(job_id):
        """SSE stream for real-time job updates."""
        import flask
        q = _queue_mod.Queue(maxsize=100)
        if job_id not in _job_subscribers:
            _job_subscribers[job_id] = []
        _job_subscribers[job_id].append(q)

        def generate():
            try:
                job = CLIENT_JOBS.get(job_id)
                if job:
                    yield f"data: {json.dumps({'type': 'init', 'job_id': job_id, 'status': job.get('status'), 'progress': job.get('progress', 0), 'step': job.get('step', 0), 'current_loss': job.get('current_loss'), 'current_lr': job.get('current_lr')})}\n\n"
                while True:
                    try:
                        data = q.get(timeout=15)
                        yield f"data: {data}\n\n"
                    except _queue_mod.Empty:
                        yield ": keepalive\n\n"
            except GeneratorExit:
                pass
            finally:
                try:
                    _job_subscribers.get(job_id, []).remove(q)
                except ValueError:
                    pass

        return flask.Response(generate(), mimetype='text/event-stream',
                              headers={'Cache-Control': 'no-cache', 'Connection': 'keep-alive',
                                       'X-Accel-Buffering': 'no'})

    @app.route('/api/v1/jobs/stream')
    def api_v1_jobs_stream():
        """SSE stream for all job updates (global)."""
        import flask
        q = _queue_mod.Queue(maxsize=100)
        _global_subscribers.append(q)

        def generate():
            try:
                while True:
                    try:
                        data = q.get(timeout=15)
                        yield f"data: {data}\n\n"
                    except _queue_mod.Empty:
                        yield ": keepalive\n\n"
            except GeneratorExit:
                pass
            finally:
                try:
                    _global_subscribers.remove(q)
                except ValueError:
                    pass

        return flask.Response(generate(), mimetype='text/event-stream',
                              headers={'Cache-Control': 'no-cache', 'Connection': 'keep-alive',
                                       'X-Accel-Buffering': 'no'})

    # --- Standalone utility endpoints (NOT in routes/worker.py) ---
    # wallet/balance, wallet/withdraw, config/public_key, health, health/ready,
    # admin/payout, job/current are registered via routes/worker.py.

    @app.route('/api/config/version')
    def api_config_version():
        return _jsonify({
            "version": "2.0.0",
            "download_url": os.environ.get("ELYSIUM_UPDATE_URL", ""),
            "signature": os.environ.get("ELYSIUM_UPDATE_SIGNATURE", ""),
            "signing_key": os.environ.get("ELYSIUM_SIGNING_KEY", ""),
        })

    @app.route('/api/dashboard/stats')
    def api_dashboard_stats_legacy():
        stats = calculate_network_stats()
        return _jsonify(stats)

    # --- Register all legacy route modules ---
    # Logo SVG placeholder (used by auth/billing templates)
    LOGO_SVG = '<svg viewBox="0 0 24 24" fill="currentColor"><circle cx="12" cy="12" r="10"/></svg>'

    legacy_routes = {
        'routes.node_auth': lambda: __import__('routes.node_auth', fromlist=['init_node_auth_routes']).init_node_auth_routes(app, db, log_master),
        'routes.auth': lambda: __import__('routes.auth', fromlist=['init_auth_routes']).init_auth_routes(app, db, log_master, LOGO_SVG),
        'routes.billing': lambda: __import__('routes.billing', fromlist=['init_billing_routes']).init_billing_routes(app, db, log_master, LOGO_SVG, lambda: CLIENT_JOBS),
        'routes.features': lambda: __import__('routes.features', fromlist=['init_feature_routes']).init_feature_routes(app, db, orchestrator, CURRENT_MISSION, log_master, TRAINING_METRICS),
        'routes.jobs': lambda: __import__('routes.jobs', fromlist=['init_job_routes']).init_job_routes(app, db, None, services.get('bank'), log_master, STORAGE_DIR),
        'routes.experiments': lambda: __import__('routes.experiments', fromlist=['init_experiment_routes']).init_experiment_routes(app, db, log_master),
        'routes.tuning': lambda: __import__('routes.tuning', fromlist=['init_tuning_routes']).init_tuning_routes(app, db, log_master, tuning_engine=engines.get('tuning_engine')),
        'routes.datasets': lambda: __import__('routes.datasets', fromlist=['init_dataset_routes']).init_dataset_routes(app, db, log_master, CLIENT_DATASETS_DIR),
        'routes.registry': lambda: __import__('routes.registry', fromlist=['init_registry_routes']).init_registry_routes(app, db, log_master),
        'routes.monitoring': lambda: __import__('routes.monitoring', fromlist=['init_monitoring_routes']).init_monitoring_routes(app, db, log_master, monitor_worker=engines.get('monitor_worker')),
        'routes.ab_testing': lambda: __import__('routes.ab_testing', fromlist=['init_ab_testing_routes']).init_ab_testing_routes(app, db, log_master, ab_router=engines.get('ab_router')),
        'routes.pipelines': lambda: __import__('routes.pipelines', fromlist=['init_pipeline_routes']).init_pipeline_routes(app, db, log_master, pipeline_engine=engines.get('pipeline_engine')),
        'routes.fairness': lambda: __import__('routes.fairness', fromlist=['init_fairness_routes']).init_fairness_routes(app, db, log_master, fairness_engine=engines.get('fairness_engine')),
        'routes.ai_chat': lambda: __import__('routes.ai_chat', fromlist=['init_ai_chat_routes']).init_ai_chat_routes(app, db, log_master, {}),
        'routes.cloud_accounts': lambda: __import__('routes.cloud_accounts', fromlist=['init_cloud_account_routes']).init_cloud_account_routes(app, db, log_master, CLIENT_DATASETS_DIR),
        'routes.admin': lambda: __import__('routes.admin', fromlist=['init_admin_routes']).init_admin_routes(app, db, log_master, STORAGE_DIR),
    }

    for name, register_fn in legacy_routes.items():
        try:
            register_fn()
            print(f"[BOOT] {name} routes registered.")
        except Exception as e:
            print(f"[BOOT] {name} routes skipped: {e}")

    # --- Worker routes (get_task, heartbeat, checkpoints, gradients, etc.) ---
    if orchestrator:
        try:
            # Coordinator topology stub (region-based coordinator election)
            try:
                import elysium_geo
                coordinator_topology = elysium_geo.RegionTopology()
                detect_region_fn = lambda ip: elysium_geo.get_region_key(ip, level="STATE")

                def try_elect_coordinator_fn(region):
                    workers = db.get_all_workers()
                    for w in workers:
                        if isinstance(w, dict) and w.get('region') == region:
                            coordinator_topology.register_coordinator(
                                region, w['worker_id'],
                                f"pending-{w['worker_id']}", "STATE",
                            )
                            log_master(f"Auto-elected coordinator for {region}: {w['worker_id'][:12]}...")
                            break
            except ImportError:
                coordinator_topology = None
                detect_region_fn = lambda ip: "GLOBAL"
                try_elect_coordinator_fn = lambda region: None

            from routes.worker import init_worker_routes
            init_worker_routes(
                app, db, orchestrator, CURRENT_MISSION, log_master,
                update_cache_fn=lambda: update_job_cache(),
                coordinator_topology=coordinator_topology,
                detect_region_fn=detect_region_fn,
                try_elect_coordinator_fn=try_elect_coordinator_fn,
                training_metrics=TRAINING_METRICS,
                storage_dir=STORAGE_DIR,
            )
            print("[BOOT] routes.worker routes registered (heartbeat, tasks, checkpoints, gradients).")
        except Exception as e:
            print(f"[BOOT] routes.worker routes skipped: {e}")
            import traceback
            traceback.print_exc()

    # --- mTLS Node Registration Routes (challenge-response certificate issuance) ---
    if MASTER_CA:
        from flask import jsonify as _j2, request as _r2

        @app.route('/api/node/register/challenge', methods=['POST'])
        def api_node_register_challenge():
            """Step 1: Node sends its public key, gets a challenge."""
            data = _r2.json or {}
            node_public_key_hex = data.get('public_key')
            if not node_public_key_hex:
                return _j2({"error": "public_key required"}), 400
            try:
                node_public_key = bytes.fromhex(node_public_key_hex)
            except ValueError:
                return _j2({"error": "Invalid public key format"}), 400

            challenge = MASTER_CA.create_challenge(node_public_key)
            log_master(f"mTLS challenge created for node (key: {node_public_key_hex[:16]}...)")
            return _j2({
                "challenge_id": challenge.challenge_id,
                "challenge": challenge.challenge_bytes.hex(),
                "ca_public_key": MASTER_CA.get_public_key().hex()
            })

        @app.route('/api/node/register/certificate', methods=['POST'])
        def api_node_register_certificate():
            """Step 2: Node sends signed challenge, gets certificate."""
            data = _r2.json or {}
            challenge_id = data.get('challenge_id')
            signature_hex = data.get('signature')
            if not challenge_id or not signature_hex:
                return _j2({"error": "challenge_id and signature required"}), 400
            try:
                signature = bytes.fromhex(signature_hex)
            except ValueError:
                return _j2({"error": "Invalid signature format"}), 400

            cert = MASTER_CA.verify_challenge_response(challenge_id, signature)
            if not cert:
                return _j2({"error": "Challenge verification failed"}), 401

            log_master(f"mTLS certificate issued for node {cert.node_id}")
            return _j2({
                "certificate": cert.to_bytes().hex(),
                "node_id": cert.node_id,
                "expires_at": cert.expires_at
            })

        print("[BOOT] mTLS node registration routes registered (challenge + certificate).")

    # Inference routes
    try:
        import elysium_inference
        elysium_inference.init_inference_routes(app, db, ab_router=engines.get('ab_router'))
        print("[BOOT] Inference routes registered.")
    except ImportError:
        pass

    # Export routes
    try:
        import elysium_export
        elysium_export.init_export_routes(app, db, STORAGE_DIR)
        print("[BOOT] Export routes registered.")
    except ImportError:
        pass

    # Metrics
    try:
        import elysium_metrics
        elysium_metrics.init_metrics_endpoint(app)
    except ImportError:
        pass

    return engines


def start_background_threads(app, services):
    """Start background scheduler and metrics threads."""
    from services.state import CURRENT_MISSION, update_job_cache
    from services.missions import ACTIVE_MISSIONS, get_any_active_job_id
    from services.dht import start_dht_service, monitor_swarm_metrics
    from services.state import log_master as _bg_log

    db = services.get('db')

    def metrics_updater():
        try:
            import elysium_metrics
        except ImportError:
            return
        while True:
            try:
                workers = db.get_active_workers(timeout=300)
                elysium_metrics.active_workers.set(len(workers))
            except Exception:
                pass
            time.sleep(30)

    threading.Thread(target=metrics_updater, daemon=True).start()

    # --- DHT / Hivemind bootstrap ---
    try:
        start_dht_service(
            CURRENT_MISSION,
            active_missions=ACTIVE_MISSIONS,
            update_cache_fn=lambda: update_job_cache(),
            log_fn=_bg_log,
        )
        print("[BOOT] DHT service started.")
    except Exception as e:
        print(f"[BOOT] DHT service skipped: {e}")

    # --- Swarm metrics monitor (DHT poll loop) ---
    threading.Thread(
        target=monitor_swarm_metrics,
        args=(db,),
        kwargs={'get_active_job_id_fn': get_any_active_job_id, 'log_fn': _bg_log},
        daemon=True,
        name="swarm-metrics",
    ).start()
    print("[BOOT] Swarm metrics monitor thread started.")

    # --- Hydrate CURRENT_MISSION from DB for any ACTIVE jobs on boot ---
    try:
        import json as _boot_json
        _hydrate_storage = Path(app.config.get('STORAGE_DIR', str(Path.home() / '.elysium_storage')))
        with app.app_context():
            client_jobs = app.config.get('CLIENT_JOBS', {})
            _orch = app.config.get('ORCHESTRATOR')
            for jid, jdata in client_jobs.items():
                if jdata.get('status') in ('ACTIVE', 'QUEUED'):
                    from services.missions import register_mission
                    # Try to load saved job config and spec from disk
                    _job_cfg = None
                    _job_spec = None
                    _cfg_path = _hydrate_storage / "jobs" / jid / "job_config.json"
                    if _cfg_path.exists():
                        try:
                            with open(_cfg_path) as _f:
                                _job_cfg = _boot_json.load(_f)
                            _job_spec = {
                                "TrainingJobName": jid,
                                "HyperParameters": _job_cfg.get("HyperParameters", {}),
                                "ConfigUrl": f"/api/storage/jobs/{jid}/job_config.json",
                            }
                        except Exception:
                            pass
                    register_mission(jid, config=_job_cfg, spec=_job_spec)
                    print(f"[BOOT] Re-registered active mission: {jid}")

                    # Create TaskQueue so workers can get tasks
                    if _orch and jid not in _orch.active_queues:
                        try:
                            from services.scheduler import TaskQueue
                            hp = (_job_cfg or {}).get('HyperParameters', {})
                            total_items = int(hp.get('max_steps', 100)) * int(hp.get('batch_size', 4))
                            queue = TaskQueue(
                                jid, total_items, batch_size=max(50, total_items // 10),
                                redis_client=_orch.redis_client, log_fn=_orch.log_fn,
                            )
                            queue.set_mission_ref(CURRENT_MISSION)
                            _orch.active_queues[jid] = queue
                            print(f"[BOOT] TaskQueue created for {jid} ({total_items} items)")
                        except Exception as eq:
                            print(f"[BOOT] TaskQueue creation failed: {eq}")

                    break  # Only one CURRENT_MISSION at a time for now
    except Exception as e:
        print(f"[BOOT] Mission hydration skipped: {e}")

    # --- Job Scheduler: moves QUEUED jobs → ACTIVE and prepares job configs ---
    def job_scheduler():
        import json as _json
        from services.missions import ACTIVE_MISSIONS, get_any_active_job_id as _sched_get_active
        db = services.get('db')
        MAX_CONCURRENT = 5
        while True:
            try:
                with app.app_context():
                    client_jobs = app.config.get('CLIENT_JOBS', {})
                    orch = app.config.get('ORCHESTRATOR')
                    active_count = sum(1 for j in client_jobs.values() if j.get('status') == 'ACTIVE')
                    available = MAX_CONCURRENT - active_count

                    # Re-hydrate ACTIVE jobs that lost their mission (e.g. after master restart)
                    for j in client_jobs.values():
                        if j.get('status') == 'ACTIVE':
                            jid = j['job_id']
                            if jid not in ACTIVE_MISSIONS:
                                try:
                                    _activate_job(app, db, jid, client_jobs)
                                    print(f"[SCHEDULER] Re-activated orphan job {jid}")
                                except Exception as e:
                                    print(f"[SCHEDULER] Failed to re-activate {jid}: {e}")

                    if available > 0:
                        queued = sorted(
                            [j for j in client_jobs.values() if j.get('status') == 'QUEUED'],
                            key=lambda j: j.get('created_at', 0)
                        )
                        for job in queued[:available]:
                            job_id = job['job_id']
                            try:
                                _activate_job(app, db, job_id, client_jobs)
                            except Exception as e:
                                print(f"[SCHEDULER] Failed to activate {job_id}: {e}")
            except Exception as e:
                print(f"[SCHEDULER] Error: {e}")
            time.sleep(5)

    threading.Thread(target=job_scheduler, daemon=True, name="job-scheduler").start()
    print("[BOOT] Job scheduler thread started.")

    # --- Weekly Payout Loop ---
    def weekly_payout():
        from datetime import datetime, timezone
        _last_payout_date = None
        db = services.get('db')
        bank = services.get('bank')
        if not bank:
            print("[BOOT] Weekly payout skipped (no bank service).")
            return
        print("[BOOT] Weekly payout loop started (Monday 06:00 UTC).")
        while True:
            try:
                now = datetime.now(timezone.utc)
                is_monday = now.weekday() == 0
                past_6am = now.hour >= 6
                min_payout = float(os.environ.get('MIN_PAYOUT_USD', '1.0'))

                if is_monday and past_6am and _last_payout_date != now.date():
                    print("[PAYOUT] Monday payout cycle starting...")
                    workers = db.get_all_workers() if hasattr(db, 'get_all_workers') else []
                    owner_balances = {}
                    for w in workers:
                        if isinstance(w, dict):
                            owner = w.get('owner_wallet_id', '') or ''
                            bal = float(w.get('balance', 0) or 0)
                        else:
                            owner = str(w[1] or '') if len(w) > 1 else ''
                            bal = float(w[6] or 0) if len(w) > 6 else 0.0
                        if owner:
                            owner_balances[owner] = owner_balances.get(owner, 0) + bal

                    created = 0
                    for owner_wallet, total_balance in owner_balances.items():
                        if total_balance < min_payout:
                            continue
                        try:
                            payout_addr = bank._resolve_payout_address(owner_wallet)
                            if payout_addr:
                                with db.get_cursor(commit=True) as cur:
                                    cur.execute(db._fix_query(
                                        "INSERT INTO withdrawals (wallet_id, address, amount, status, timestamp) "
                                        "VALUES (%s, %s, %s, %s, %s)"
                                    ), (owner_wallet, payout_addr, total_balance, 'PENDING', time.time()))
                                    cur.execute(db._fix_query(
                                        "UPDATE workers SET balance = 0 WHERE owner_wallet_id=%s"
                                    ), (owner_wallet,))
                                created += 1
                        except Exception as e:
                            print(f"[PAYOUT] Failed: {e}")

                    if created > 0:
                        processed = bank.process_pending_withdrawals()
                        print(f"[PAYOUT] Done. {processed} processed.")
                    _last_payout_date = now.date()
            except Exception as e:
                print(f"[PAYOUT] Error: {e}")
            time.sleep(60)

    threading.Thread(target=weekly_payout, daemon=True, name="weekly-payout").start()


def _activate_job(app, db, job_id, client_jobs):
    """Transition a QUEUED job to ACTIVE — delegates to services.job_executor."""
    from services.job_executor import execute_client_job
    from services.state import log_master, CURRENT_MISSION

    print(f"[SCHEDULER] Activating job {job_id}...")

    notify_fn = app.config.get('NOTIFY_JOB_UPDATE')
    execute_client_job(job_id, db, log_fn=log_master, notify_fn=notify_fn)

    # Create TaskQueue in orchestrator so workers can get tasks via get_task
    orch = app.config.get('ORCHESTRATOR')
    if orch and job_id not in orch.active_queues:
        try:
            from services.scheduler import TaskQueue
            job = client_jobs.get(job_id, {})
            tp = job.get('training_params', {})
            if isinstance(tp, str):
                import json
                try:
                    tp = json.loads(tp)
                except (ValueError, TypeError):
                    tp = {}
            max_steps = int(job.get('max_steps', tp.get('max_steps', 100)))
            batch_size = int(job.get('batch_size', tp.get('batch_size', 4)))
            total_items = max_steps * batch_size
            queue = TaskQueue(
                job_id, total_items, batch_size=max(50, total_items // 10),
                redis_client=getattr(orch, 'redis_client', None),
                log_fn=getattr(orch, 'log_fn', None),
            )
            queue.set_mission_ref(CURRENT_MISSION)
            orch.active_queues[job_id] = queue
            print(f"[SCHEDULER] TaskQueue created for {job_id} ({total_items} items, {queue.remaining()} tasks)")
        except Exception as e:
            print(f"[SCHEDULER] TaskQueue creation failed for {job_id}: {e}")


def main():
    parser = argparse.ArgumentParser(description='Elysium Master V2')
    parser.add_argument('--port', type=int, default=5000, help='Listen port')
    parser.add_argument('--host', default='0.0.0.0', help='Listen host')
    parser.add_argument('--raft', action='store_true', help='Enable Raft consensus')
    args = parser.parse_args()

    if args.raft:
        os.environ.setdefault('RAFT_ENABLED', 'true')

    setup_logging()
    print("[BOOT] Elysium Master V2 starting...")
    print(f"[BOOT] Port: {args.port}, Raft: {args.raft}")

    # Generate payment keys if missing (same as v1)
    try:
        import elysium_security
        if not os.path.exists("master_payment_private.pem"):
            print("[BOOT] Generating Payment Keys...")
            elysium_security.generate_master_keys()
    except Exception as e:
        print(f"[BOOT] Payment key generation skipped: {e}")

    # Stripe initialization
    try:
        import stripe
        stripe.api_key = os.environ.get('STRIPE_SECRET_KEY', '')
    except ImportError:
        pass

    # Create app via factory
    from elysium.core.app_factory import create_app, init_services
    app = create_app()

    # Initialize services (DB, Redis, state store, Raft, etc.)
    # register_routes=False: V2's register_service_routes() handles route
    # registration with correct engine params (tuning_engine, monitor_worker,
    # ab_router, pipeline_engine, fairness_engine, real client_jobs ref).
    services = init_services(app, register_routes=False)

    # Admin user
    db = services.get('db')
    if db:
        ensure_admin_user(db)

    # Register legacy service routes
    register_service_routes(app, services)

    # Background threads
    start_background_threads(app, services)

    print(f"[BOOT] Elysium Master V2 ready on {args.host}:{args.port}")
    app.run(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
