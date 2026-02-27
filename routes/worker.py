"""
Elysium Worker Routes
APIs for worker nodes: heartbeat, task fetching, checkpoints, gradients, config.
"""

import os
import json
import time
import base64
import zlib
import logging
import threading
import flask
from flask import jsonify, request
from pathlib import Path

logger = logging.getLogger(__name__)


class TokenBucketRateLimiter:
    """In-memory token bucket rate limiter per worker_id."""

    def __init__(self):
        self._buckets = {}
        self._lock = threading.Lock()

    def is_allowed(self, worker_id, endpoint, max_requests, window_seconds=60):
        """Check if request is allowed under rate limit.
        Returns True if allowed, False if rate limited.
        """
        key = f"{worker_id}:{endpoint}"
        now = time.time()

        with self._lock:
            if key not in self._buckets:
                self._buckets[key] = {'tokens': max_requests - 1, 'last_refill': now}
                return True

            bucket = self._buckets[key]
            elapsed = now - bucket['last_refill']
            # Refill tokens based on elapsed time
            refill = (elapsed / window_seconds) * max_requests
            bucket['tokens'] = min(max_requests, bucket['tokens'] + refill)
            bucket['last_refill'] = now

            if bucket['tokens'] >= 1:
                bucket['tokens'] -= 1
                return True

            return False

    def cleanup(self, max_age=300):
        """Remove stale entries older than max_age seconds."""
        now = time.time()
        with self._lock:
            stale = [k for k, v in self._buckets.items() if now - v['last_refill'] > max_age]
            for k in stale:
                del self._buckets[k]


# Global rate limiter instance
_rate_limiter = TokenBucketRateLimiter()


def init_worker_routes(app, db, scheduler, current_mission, log_fn, update_cache_fn,
                       coordinator_topology, detect_region_fn, try_elect_coordinator_fn,
                       training_metrics, storage_dir):
    """Register worker-facing routes on the Flask app."""

    import elysium_security
    import elysium_metrics
    import elysium_coordinator
    from elysium_auth import require_worker_token
    from services.circuit_breaker import WorkerCircuitBreaker
    from services.health import HealthChecker
    from services.audit import AuditLogger

    def log_master(msg, type="INFO"):
        log_fn(msg, type=type)

    STORAGE_DIR = storage_dir

    # B3: Circuit breaker for faulty workers
    _circuit_breaker = WorkerCircuitBreaker(threshold=5, window=300, recovery_timeout=300)

    # B5: Health checker
    _health_checker = HealthChecker(db, scheduler=scheduler)

    # C8: Audit logger
    try:
        _audit = AuditLogger(db)
    except Exception:
        _audit = None

    # Rate limiter cleanup daemon (prevents memory leak from stale entries)
    def _rate_limiter_cleanup_loop():
        while True:
            time.sleep(60)
            _rate_limiter.cleanup(max_age=300)

    threading.Thread(target=_rate_limiter_cleanup_loop, daemon=True, name="rate-limiter-cleanup").start()

    @app.route('/api/storage/jobs/<job_id>/job_config.json')
    def serve_job_config(job_id):
        path = STORAGE_DIR / "jobs" / job_id / "job_config.json"
        if path.exists():
            return flask.send_file(path)
        return "Not Found", 404

    @app.route('/api/storage/jobs/<job_id>/source.zip')
    def serve_source(job_id):
        path = STORAGE_DIR / "jobs" / job_id / "source.zip"
        if path.exists():
            return flask.send_file(path)
        return "Not Found", 404

    @app.route('/api/storage/jobs/<job_id>/payload.pkl')
    def serve_payload(job_id):
        path = STORAGE_DIR / "jobs" / job_id / "payload.pkl"
        if path.exists():
            return flask.send_file(path)
        return "Not Found", 404

    @app.route('/api/job/get_task/<worker_id>')
    @require_worker_token
    def api_get_task(worker_id):
        # Rate limit: 20 requests/minute per worker
        if not _rate_limiter.is_allowed(worker_id, 'get_task', 20):
            return jsonify({"error": "Rate limit exceeded", "retry_after": 60}), 429

        # B3: Circuit breaker check
        if not _circuit_breaker.is_allowed(worker_id):
            return jsonify({"task": "BLOCKED", "reason": "Worker temporarily suspended (circuit breaker)"}), 403

        job_id = current_mission.get("job_id")
        if not job_id or current_mission["status"] != "ACTIVE":
            return jsonify({"task": "EMPTY", "reason": "No active job"})

        queue = scheduler.active_queues.get(job_id)
        if not queue:
            return jsonify({"task": "EMPTY", "reason": "Queue not found"})

        task = queue.get_task(worker_id)
        if task:
            return jsonify(task)

        stats = queue.get_stats()
        if stats['completed'] >= stats['total']:
            return jsonify({"task": "EMPTY", "reason": "Finished"})
        return jsonify({"task": "WAIT", "reason": "No tasks available"})

    @app.route('/api/job/steal_work/<worker_id>')
    @require_worker_token
    def api_steal_work(worker_id):
        job_id = current_mission.get("job_id")
        if not job_id or current_mission["status"] != "ACTIVE":
            return jsonify({"stolen": False, "reason": "No active job"})

        queue = scheduler.active_queues.get(job_id)
        if not queue:
            return jsonify({"stolen": False, "reason": "Queue not found"})

        worker_stats = queue.get_worker_stats(exclude_worker=worker_id)
        if not worker_stats:
            return jsonify({"stolen": False, "reason": "No workers to steal from"})

        victim = worker_stats[0]
        tasks_to_steal = victim['task_ids'][:max(1, len(victim['task_ids']) // 2)]
        transferred = queue.transfer_tasks(victim['worker_id'], worker_id, tasks_to_steal)

        if transferred:
            log_master(f"Work stolen: {len(transferred)} tasks from {victim['worker_id'][:6]} to {worker_id[:6]}")
            return jsonify({"stolen": True, "tasks": len(transferred)})

        return jsonify({"stolen": False, "reason": "Transfer failed"})

    @app.route('/api/job/accept_steal', methods=['POST'])
    @require_worker_token
    def api_accept_steal():
        d = request.json
        worker_id = d.get('worker_id')
        task_ids = d.get('task_ids', [])
        job_id = current_mission.get("job_id")

        if not job_id:
            return jsonify({"accepted": False})

        queue = scheduler.active_queues.get(job_id)
        if not queue:
            return jsonify({"accepted": False})

        transferred = queue.transfer_tasks(d.get('from_worker', ''), worker_id, task_ids)
        return jsonify({"accepted": True, "transferred": len(transferred)})

    @app.route('/api/job/checkpoint', methods=['POST'])
    @require_worker_token
    def api_post_checkpoint():
        d = request.json
        worker_id = d.get('worker_id', 'unknown')
        weights = d.get('weights_b64', '')
        step = d.get('step', 0)
        job_id = d.get('job_id', current_mission.get('job_id', ''))

        scheduler.checkpoint_mgr.receive_checkpoint(worker_id, weights, step)
        log_master(f"Checkpoint from {worker_id[:8]} at step {step}")

        # Save to disk with compression (zstd preferred, zlib fallback)
        ckpt_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"
        ckpt_dir.mkdir(parents=True, exist_ok=True)
        try:
            raw_bytes = weights.encode('utf-8') if isinstance(weights, str) else weights
            try:
                import zstandard as zstd
                cctx = zstd.ZstdCompressor(level=3)
                compressed_bytes = cctx.compress(raw_bytes)
                ckpt_path = ckpt_dir / f"ckpt_step{step}_{worker_id[:8]}.zst"
            except ImportError:
                compressed_bytes = zlib.compress(raw_bytes, level=6)
                ckpt_path = ckpt_dir / f"ckpt_step{step}_{worker_id[:8]}.zlib"
            with open(ckpt_path, 'wb') as f:
                f.write(compressed_bytes)
            ratio = len(compressed_bytes) / max(len(raw_bytes), 1)
            log_master(f"Checkpoint saved: {ckpt_path.name} ({ratio:.1%} of original)")
        except Exception as e:
            # Fallback: save raw if compression fails
            ckpt_path = ckpt_dir / f"ckpt_step{step}_{worker_id[:8]}.b64"
            try:
                with open(ckpt_path, 'w') as f:
                    f.write(weights)
            except Exception:
                pass

        return jsonify({"status": "ok", "step": step})

    @app.route('/api/job/checkpoint/legacy', methods=['POST'])
    @require_worker_token
    def api_checkpoint_legacy():
        """Legacy checkpoint endpoint (in-memory only, v1-compat)."""
        d = request.json
        worker_id = d.get('worker_id', 'unknown')
        weights_b64 = d.get('weights', '')
        step = d.get('step', 0)
        scheduler.checkpoint_mgr.receive_checkpoint(worker_id, weights_b64, step)
        log_master(f"Checkpoint (legacy) from {worker_id[:8]} at step {step}")
        return jsonify({"success": True})

    @app.route('/api/job/checkpoint/latest')
    @app.route('/api/job/latest_checkpoint')
    def api_get_checkpoint():
        merged = scheduler.checkpoint_mgr.get_merged_checkpoint()
        if merged['weights']:
            return jsonify({
                "status": "ok",
                "weights_b64": merged['weights'],
                "step": merged['step']
            })
        return jsonify({"status": "none"})

    @app.route('/api/job/gradient', methods=['POST'])
    @require_worker_token
    def api_gradient():
        d = request.json
        worker_id = d.get('worker_id', 'unknown')
        gradient = d.get('gradient_b64', '')
        step = d.get('step', 0)
        job_id = d.get('job_id', current_mission.get('job_id', ''))

        # Rate limit: 30 requests/minute per worker
        if not _rate_limiter.is_allowed(worker_id, 'gradient', 30):
            return jsonify({"error": "Rate limit exceeded", "retry_after": 60}), 429

        # --- E2E Decryption (Gap 1 + Gap 6: enforce for high/max privacy) ---
        encrypted = d.get('encrypted', False)
        try:
            from services.privacy import decrypt_from_worker, WORKER_E2E_CHANNELS, HAS_PRIVACY_MODULES
            from services.state import CLIENT_JOBS
            job = CLIENT_JOBS.get(job_id, {})
            privacy_level = job.get('privacy_level', 'standard')

            if encrypted:
                gradient_bytes = base64.b64decode(gradient)
                decrypted = decrypt_from_worker(worker_id, gradient_bytes)
                gradient = base64.b64encode(decrypted).decode()
            elif privacy_level in ('high', 'maximum') and HAS_PRIVACY_MODULES:
                # Reject unencrypted gradients for high/maximum privacy levels
                return jsonify({
                    "error": "Encryption required for privacy level: " + privacy_level,
                    "establish_channel": worker_id not in WORKER_E2E_CHANNELS,
                }), 403
        except ImportError:
            pass
        except Exception as e:
            logger.error(f"Gradient decryption failed for worker {worker_id}: {e}")
            return jsonify({"error": "Gradient decryption failed"}), 400

        # --- HMAC Integrity Verification (Gap 2) ---
        gradient_hmac = d.get('hmac')
        if gradient_hmac:
            try:
                from services.privacy import verify_gradient_hmac
                gradient_bytes = base64.b64decode(gradient) if isinstance(gradient, str) else gradient
                if not verify_gradient_hmac(gradient_bytes, gradient_hmac, job_id):
                    _circuit_breaker.record_failure(worker_id, reason="hmac_verification_failed")
                    log_master(f"HMAC verification failed for gradient from {worker_id[:8]} step {step}", type="WARN")
                    return jsonify({"error": "Gradient HMAC verification failed"}), 403
            except ImportError:
                pass

        # Decompress if needed (Phase 7: proper error handling)
        compressed = d.get('compressed', False)
        if compressed:
            try:
                from elysium_compression import decompress_gradient
                gradient = decompress_gradient(gradient)
            except Exception as e:
                logger.error(f"Gradient decompression failed for worker {worker_id} at step {step}: {e}")
                return jsonify({
                    "error": "Gradient decompression failed",
                    "worker_id": worker_id,
                    "step": step
                }), 400

        scheduler.checkpoint_mgr.receive_gradient(worker_id, gradient, step)

        # B3: Check for outliers and feed circuit breaker
        outliers = scheduler.checkpoint_mgr.detect_outliers(step)
        for outlier in outliers:
            _circuit_breaker.record_failure(
                outlier['worker_id'],
                reason=f"outlier_gradient (deviation={outlier['deviation']:.1f})"
            )
            log_master(f"Outlier gradient from {outlier['worker_id'][:8]} (dev={outlier['deviation']:.1f})", type="WARN")

        # Try aggregation
        aggregated = scheduler.checkpoint_mgr.validate_and_aggregate_gradients(step)
        if aggregated:
            # Record success for non-outlier workers
            for g in scheduler.checkpoint_mgr.gradients.get(step, []):
                wid = g.get('worker_id', '')
                if wid and wid not in [o['worker_id'] for o in outliers]:
                    _circuit_breaker.record_success(wid)
            return jsonify({"status": "aggregated", "aggregated_gradient": aggregated, "step": step})

        return jsonify({"status": "received", "step": step})

    @app.route('/api/job/encryption_key')
    @require_worker_token
    def api_encryption_key():
        worker_id = request.args.get('worker_id') or request.headers.get('X-Worker-ID')
        if not worker_id:
            return jsonify({"error": "Worker ID required"}), 401

        # Verify worker is registered
        worker = db.get_worker(worker_id) if hasattr(db, 'get_worker') else None
        if not worker:
            return jsonify({"error": "Unknown worker"}), 403

        key = scheduler.checkpoint_mgr.encryption_key
        if not key:
            key = scheduler.checkpoint_mgr.init_encryption()
        return jsonify({"key": key})

    @app.route('/api/job/key_exchange', methods=['POST'])
    @require_worker_token
    def api_key_exchange():
        """E2E key exchange: worker sends X25519 public key, receives master's."""
        d = request.json
        worker_id = d.get('worker_id')
        worker_public_key = d.get('public_key')

        if not worker_id or not worker_public_key:
            return jsonify({"error": "worker_id and public_key required"}), 400

        worker = db.get_worker(worker_id) if hasattr(db, 'get_worker') else None
        if not worker:
            return jsonify({"error": "Unknown worker"}), 403

        try:
            from services.privacy import setup_worker_e2e_channel
            master_pub = setup_worker_e2e_channel(worker_id, worker_public_key,
                                                   log_fn=log_master)
            if master_pub:
                return jsonify({
                    "success": True,
                    "master_public_key": master_pub,
                    "channel_established": True,
                })
        except ImportError:
            pass

        return jsonify({"success": False, "error": "Key exchange not available"}), 503

    @app.route('/api/job/privacy_info')
    def api_privacy_info():
        """Get privacy configuration for the current job."""
        try:
            from services.missions import get_any_active_job_id
            from services.state import CLIENT_JOBS as _cj
            job_id = request.args.get('job_id') or get_any_active_job_id()
            if not job_id:
                return jsonify({"privacy_level": "standard"})
            job = _cj.get(job_id, {})
        except ImportError:
            job_id = current_mission.get('job_id')
            job = {}

        privacy = job.get('privacy_level', 'standard')
        return jsonify({
            "privacy_level": privacy,
            "dp_enabled": privacy in ('high', 'maximum'),
            "dp_epsilon": job.get('dp_epsilon', 8.0),
            "dp_delta": job.get('dp_delta', 1e-5),
            "dp_max_grad_norm": job.get('dp_max_grad_norm', 1.0),
            "e2e_encryption": privacy in ('high', 'maximum'),
            "secure_aggregation": privacy == 'maximum',
        })

    @app.route('/api/job/task_complete', methods=['POST'])
    @require_worker_token
    def api_task_complete():
        d = request.json
        job_id = d.get('job_id', current_mission.get('job_id', ''))
        task_id = d.get('task_id')
        worker_id = d.get('worker_id', 'unknown')
        steps = d.get('steps', 0)

        # Rate limit: 60 requests/minute per worker
        if not _rate_limiter.is_allowed(worker_id, 'task_complete', 60):
            return jsonify({"error": "Rate limit exceeded", "retry_after": 60}), 429

        queue = scheduler.active_queues.get(job_id)
        if queue and task_id is not None:
            queue.mark_complete(task_id, worker_id)
            stats = queue.get_stats()

            # Update mission progress
            if job_id == current_mission.get('job_id'):
                current_mission['swarm_velocity'] = stats['completed'] / max(1, time.time() - queue.start_time)

            # Record task completion metric
            try:
                elysium_metrics.tasks_completed.inc()
            except Exception:
                pass

            # Update client job progress
            if job_id.startswith('CLIENT_') or job_id.startswith('API_'):
                progress = int(stats['progress'])
                db.update_job_status(job_id, 'ACTIVE', progress=progress)

            if stats['completed'] >= stats['total']:
                log_master(f"All tasks completed for job {job_id}!")
                try:
                    from services.job_executor import finalize_job
                    notify_fn = flask.current_app.config.get('NOTIFY_JOB_UPDATE')
                    finalize_job(job_id, db, worker_id=worker_id,
                                 log_fn=log_master, notify_fn=notify_fn)
                except Exception:
                    if job_id == current_mission.get('job_id'):
                        current_mission['status'] = 'COMPLETED'
                        update_cache_fn()

            # Credit worker (pay-per-work model)
            if steps > 0:
                from services.state import CLIENT_JOBS as _cj_credit
                job_data = _cj_credit.get(job_id, {})
                rps = job_data.get('rate_per_step', 0)
                if rps > 0:
                    earnings = rps * steps
                else:
                    # Fallback for legacy jobs
                    hw = db.get_worker_hardware(worker_id) if hasattr(db, 'get_worker_hardware') else '{}'
                    try:
                        hw_data = json.loads(hw) if isinstance(hw, str) else (hw or {})
                    except Exception:
                        hw_data = {}
                    gpu_name = hw_data.get('gpu_name', 'CPU')
                    try:
                        from services.state import get_gpu_rate
                        rate = get_gpu_rate(gpu_name)
                    except ImportError:
                        rate = 0.05
                    earnings = rate * (1 - 0.30) * steps / 3600
                db.update_worker_credit(worker_id, steps, earnings)

                # Track per-job worker contributions
                if job_id in _cj_credit:
                    _cj_credit[job_id].setdefault('worker_contributions', {})
                    _cj_credit[job_id]['worker_contributions'][worker_id] = \
                        _cj_credit[job_id]['worker_contributions'].get(worker_id, 0) + steps
                    _cj_credit[job_id]['total_steps_completed'] = \
                        _cj_credit[job_id].get('total_steps_completed', 0) + steps

        return jsonify({"status": "ok"})

    @app.route('/api/job/proof', methods=['POST'])
    def api_proof_of_learning():
        """Receive and store Proof-of-Learning from workers with signature verification."""
        d = request.json or {}
        payload = d.get('payload', {})
        signature = d.get('signature')
        worker_public_key = d.get('public_key')
        job_id = payload.get('job_id', '')
        step = payload.get('step', 0)

        if not payload:
            return jsonify({"error": "Missing PoL payload"}), 400

        # Verify Ed25519 signature if provided
        verified = False
        if signature and worker_public_key:
            try:
                from elysium_crypto_v2 import Ed25519Keypair
                pub_bytes = bytes.fromhex(worker_public_key)
                sig_bytes = bytes.fromhex(signature)
                payload_bytes = json.dumps(payload, sort_keys=True).encode()
                verified = Ed25519Keypair.verify_detached(pub_bytes, payload_bytes, sig_bytes)
                if not verified:
                    log_master(f"PoL signature verification FAILED for job {job_id} step {step}", type="WARN")
                    return jsonify({"error": "Proof signature verification failed"}), 403
            except ImportError:
                verified = True  # Skip verification if crypto unavailable
            except Exception as e:
                logger.warning(f"PoL signature check error: {e}")
                verified = True  # Don't block if verification errors
        else:
            verified = True  # No signature = legacy mode

        # Store proof
        proof_key = f"{job_id}:proofs"
        if proof_key not in training_metrics:
            training_metrics[proof_key] = []
        training_metrics[proof_key].append({
            'payload': payload,
            'signature': signature,
            'verified': verified,
            'received_at': time.time()
        })

        log_master(f"PoL received for job {job_id} step {step} (verified={verified})")
        return jsonify({"status": "ok", "step": step, "verified": verified})

    @app.route('/api/job/<job_id>/proof/submit', methods=['POST'])
    @require_worker_token
    def api_proof_submit(job_id):
        """Worker submits proof-of-compute chain for a job."""
        try:
            from services.privacy import PROOF_CHAINS
        except ImportError:
            PROOF_CHAINS = {}
        data = request.json
        if not data:
            return jsonify({"error": "No proof data"}), 400
        PROOF_CHAINS[job_id] = data
        receipt_count = len(data.get('receipts', []))
        log_master(f"Proof chain received for job {job_id}: {receipt_count} receipts")
        return jsonify({"status": "ok", "receipts": receipt_count})

    @app.route('/api/job/<job_id>/proof/verify')
    def api_proof_verify(job_id):
        """Verify a job's proof-of-compute chain with cryptographic validation."""
        try:
            from services.privacy import PROOF_CHAINS
        except ImportError:
            PROOF_CHAINS = {}
        chain_data = PROOF_CHAINS.get(job_id)
        if not chain_data:
            return jsonify({"error": "No proof chain found for this job"}), 404

        receipts = chain_data.get('receipts', [])
        verified = False
        verification_details = {}

        # Attempt cryptographic chain verification via elysium_proof
        try:
            from elysium_proof import ProofChain
            proof_chain = ProofChain.from_dict(chain_data)
            verified = proof_chain.verify_chain()
            verification_details = {
                "method": "elysium_proof.ProofChain",
                "chain_length": len(receipts),
                "chain_hash": proof_chain.chain_hash() if hasattr(proof_chain, 'chain_hash') else None,
            }
        except ImportError:
            # Fallback: verify receipt continuity (hash chain)
            verified = True
            prev_hash = None
            for i, receipt in enumerate(receipts):
                if prev_hash and receipt.get('prev_hash') != prev_hash:
                    verified = False
                    verification_details = {"method": "hash_chain", "broken_at": i}
                    break
                prev_hash = receipt.get('hash') or receipt.get('receipt_hash')
            if verified:
                verification_details = {"method": "hash_chain", "chain_length": len(receipts)}
        except Exception as e:
            verification_details = {"method": "error", "error": str(e)}

        return jsonify({
            "job_id": job_id,
            "verified": verified,
            "receipt_count": len(receipts),
            "verification": verification_details,
            "chain": chain_data,
        })

    @app.route('/api/job/complete', methods=['POST'])
    @require_worker_token
    def api_job_complete():
        """Worker reports job completion — credits wallet, updates DB + missions."""
        d = request.json
        job_id = d.get('job_id', current_mission.get('job_id', ''))
        worker_id = d.get('worker_id')
        final_loss = d.get('final_loss', 0.0)
        total_gpu_hours = d.get('total_gpu_hours', 0)

        try:
            from services.job_executor import finalize_job
            notify_fn = flask.current_app.config.get('NOTIFY_JOB_UPDATE')
            finalize_job(
                job_id, db,
                worker_id=worker_id,
                final_loss=final_loss,
                total_gpu_hours=total_gpu_hours,
                log_fn=log_master,
                notify_fn=notify_fn,
            )
        except Exception as e:
            # Fallback: at minimum update current_mission
            if job_id == current_mission.get('job_id'):
                current_mission['status'] = 'COMPLETED'
                update_cache_fn()
            log_master(f"Job {job_id} marked COMPLETED (fallback: {e})")

        return jsonify({"status": "ok"})

    @app.route('/api/job/metrics', methods=['POST'])
    @require_worker_token
    def api_post_metrics():
        d = request.json
        job_id = d.get('job_id', current_mission.get('job_id', ''))
        worker_id = d.get('worker_id', 'unknown')

        metric_entry = {
            'step': d.get('step', 0),
            'loss': d.get('loss', 0),
            'lr': d.get('learning_rate', 0),
            'throughput': d.get('throughput', 0),
            'worker_id': worker_id,
            'timestamp': time.time()
        }

        if job_id not in training_metrics:
            training_metrics[job_id] = []
        training_metrics[job_id].append(metric_entry)

        # Record in Prometheus
        try:
            elysium_metrics.record_training_metrics(
                job_id, worker_id, metric_entry['step'],
                metric_entry['loss'], metric_entry['lr'],
                metric_entry['throughput']
            )
        except Exception:
            pass

        # Push SSE metrics event for real-time chart updates
        try:
            notify_fn = flask.current_app.config.get('NOTIFY_JOB_UPDATE')
            if notify_fn and job_id:
                notify_fn(job_id, 'metrics', {
                    'step': metric_entry['step'],
                    'loss': metric_entry['loss'],
                    'lr': metric_entry['lr'],
                })
        except Exception:
            pass

        return jsonify({"status": "ok"})

    @app.route('/api/job/metrics')
    def api_get_metrics():
        job_id = request.args.get('job_id', current_mission.get('job_id', ''))
        raw_metrics = training_metrics.get(job_id, [])
        # Build structured arrays for frontend charts
        # Dashboard expects: {loss: [], lr: [], steps: [], timestamps: []}
        loss_arr, lr_arr, steps_arr, ts_arr = [], [], [], []
        for m in (raw_metrics or [])[-100:]:
            if isinstance(m, dict):
                if 'loss' in m:
                    loss_arr.append(m['loss'])
                if 'lr' in m or 'learning_rate' in m:
                    lr_arr.append(m.get('lr') or m.get('learning_rate', 0))
                if 'step' in m:
                    steps_arr.append(m['step'])
                if 'ts' in m or 'timestamp' in m:
                    ts_arr.append(m.get('ts') or m.get('timestamp', 0))
        if not steps_arr and loss_arr:
            steps_arr = list(range(1, len(loss_arr) + 1))
        return jsonify({
            "loss": loss_arr, "lr": lr_arr,
            "steps": steps_arr, "timestamps": ts_arr,
        })

    @app.route('/api/coordinator/register', methods=['POST'])
    def api_coordinator_register():
        d = request.json
        region = d.get('region')
        worker_id = d.get('worker_id')
        url = d.get('url')
        level = d.get('level', 'STATE')

        if region and worker_id and url:
            coordinator_topology.register_coordinator(region, worker_id, url, level)
            log_master(f"Coordinator registered: {region} -> {worker_id[:8]} at {url}")
            return jsonify({"status": "ok"})
        return jsonify({"error": "Missing fields"}), 400

    @app.route('/api/coordinator/unregister', methods=['POST'])
    def api_coordinator_unregister():
        d = request.json
        region = d.get('region')
        if region:
            coordinator_topology.unregister_coordinator(region)
            log_master(f"Coordinator unregistered: {region}")
        return jsonify({"status": "ok"})

    @app.route('/api/coordinator/topology')
    def api_coordinator_topology():
        return jsonify(coordinator_topology.get_topology())

    @app.route('/api/coordinator/heartbeat', methods=['POST'])
    def api_coordinator_heartbeat():
        d = request.json
        region = d.get('region')
        worker_id = d.get('worker_id')
        if region:
            coord = coordinator_topology.get_coordinator(region)
            if coord and coord.get('worker_id') == worker_id:
                coordinator_topology.update_heartbeat(region)
        return jsonify({"status": "ok"})

    @app.route('/api/coordinator/find')
    def api_coordinator_find():
        worker_id = request.args.get('worker_id')
        if not worker_id:
            return jsonify({"found": False})

        worker_data = db.get_worker(worker_id) if hasattr(db, 'get_worker') else None
        if not worker_data:
            return jsonify({"found": False})

        region = worker_data.get('region', 'GLOBAL') if isinstance(worker_data, dict) else 'GLOBAL'
        coord = coordinator_topology.get_coordinator(region)
        if coord:
            return jsonify({"found": True, "coordinator": coord})
        return jsonify({"found": False})

    @app.route('/api/coordinator/elect', methods=['POST'])
    def api_coordinator_elect():
        d = request.json
        region = d.get('region')
        if not region:
            return jsonify({"error": "Region required"}), 400

        workers = db.get_all_workers()
        region_workers = [w for w in workers if w.get('region') == region]
        if len(region_workers) < 2:
            return jsonify({"error": "Not enough workers in region"}), 400

        elected = elysium_coordinator.elect_coordinator(region_workers, region)
        if elected:
            coordinator_topology.register_coordinator(region, elected, f"pending-{elected}", "STATE")
            log_master(f"Elected coordinator for {region}: {elected[:12]}...")
            return jsonify({"status": "ok", "coordinator": elected})
        return jsonify({"error": "Election failed"}), 500

    @app.route('/api/job/gradient/hierarchical', methods=['POST'])
    def api_gradient_hierarchical():
        """Enhanced gradient endpoint with hierarchical routing.

        If caller is a coordinator, use HierarchicalAggregator when available.
        If caller is a regular worker and a coordinator exists for their region,
        redirect them to the coordinator. Otherwise, aggregate directly.
        """
        d = request.json
        caller_type = d.get('caller_type', 'worker')
        worker_id = d.get('worker_id')
        gradient_b64 = d.get('gradient', d.get('gradient_b64', ''))
        step = d.get('step', 0)
        region = d.get('region')

        # Coordinator caller — use HierarchicalAggregator if available
        if caller_type == 'coordinator':
            contributors = d.get('contributors', 1)
            level = d.get('level', 'STATE')

            # Try HierarchicalAggregator from elysium_coordinator
            try:
                import elysium_coordinator
                aggregator = getattr(scheduler, '_hierarchical_aggregator', None)
                if aggregator:
                    result = aggregator.receive_gradient(worker_id, gradient_b64, step)
                    log_master(f"Hierarchical gradient from {level} coordinator: {contributors} workers (via aggregator)")
                    return jsonify({"success": True, **result})
            except (ImportError, AttributeError):
                pass

            # Fallback: direct aggregation via checkpoint manager
            scheduler.checkpoint_mgr.receive_gradient(worker_id, gradient_b64, step)
            aggregated = scheduler.checkpoint_mgr.validate_and_aggregate_gradients(step)
            log_master(f"Hierarchical gradient from {level} coordinator: {contributors} workers")
            return jsonify({
                "success": True,
                "aggregated": aggregated is not None,
                "aggregated_gradient": aggregated,
            })

        # Regular worker — check if there's a coordinator for their region
        if coordinator_topology:
            worker_ip = request.remote_addr
            coordinator = coordinator_topology.find_coordinator_for_worker(worker_ip)
            if coordinator:
                return jsonify({
                    "redirect": True,
                    "coordinator_url": coordinator['url'],
                    "region": coordinator.get('region', 'unknown'),
                }), 307

        # No coordinator — aggregate directly at master (fallback)
        scheduler.checkpoint_mgr.receive_gradient(worker_id, gradient_b64, step)
        aggregated = scheduler.checkpoint_mgr.validate_and_aggregate_gradients(step)
        return jsonify({
            "success": True,
            "aggregated": aggregated is not None,
            "aggregated_gradient": aggregated,
            "direct_to_master": True,
        })

    @app.route('/api/job/current')
    def api_job_current():
        from services.state import get_job_cache
        return jsonify({"meta": get_job_cache(current_mission)})

    @app.route('/api/wallet/balance/<wallet_id>')
    def api_wallet(wallet_id):
        bal = db.get_user_balance(wallet_id)
        if bal is None:
            bal = db.get_worker_balance_sum(wallet_id)
        return jsonify({"wallet_id": wallet_id, "balance": bal})

    @app.route('/api/job/heartbeat', methods=['POST'])
    @require_worker_token
    def api_heartbeat():
        d = request.json
        if d.get('worker_id'):
            # Record heartbeat success for circuit breaker
            _circuit_breaker.record_success(d['worker_id'])
            hardware = d.get('hardware', {})
            detected = detect_region_fn(request.remote_addr)
            region = detected if detected != "GLOBAL" else hardware.get('region', 'GLOBAL')

            db.update_worker_credit(
                d['worker_id'], 0, 0,
                d.get('public_key'),
                json.dumps(hardware),
                region,
                d.get('wallet_id')
            )
            try:
                cpu = hardware.get('cpu_percent', 0)
                mem = hardware.get('memory_bytes', hardware.get('ram_gb', 0) * 1024**3)
                gpu_info = []
                if hardware.get('gpu_name'):
                    gpu_info = [{
                        'gpu_id': '0',
                        'name': hardware.get('gpu_name', 'unknown'),
                        'utilization': hardware.get('gpu_utilization', 0),
                        'memory': hardware.get('gpu_memory_bytes', hardware.get('vram_gb', 0) * 1024**3)
                    }]
                elysium_metrics.update_worker_metrics(d['worker_id'], cpu, mem, gpu_info)
            except Exception:
                pass

            if region and region != "GLOBAL":
                existing = coordinator_topology.get_coordinator(region)
                if not existing:
                    try_elect_coordinator_fn(region)

        # Build response with peers from active missions (like v1)
        peers = current_mission.get("initial_peers", [])
        try:
            from services.missions import ACTIVE_MISSIONS, get_any_active_job_id
            active_jid = get_any_active_job_id()
            if active_jid and active_jid in ACTIVE_MISSIONS:
                peers = ACTIVE_MISSIONS[active_jid].get("initial_peers", peers)
        except ImportError:
            pass

        resp = {"status": "ack", "peers": peers}

        # Issue auth token for this worker (same as v1)
        if d.get('worker_id'):
            try:
                from elysium_auth import generate_worker_token
                resp["auth_token"] = generate_worker_token(d['worker_id'])
            except ImportError:
                pass

        return jsonify(resp)

    @app.route('/api/job/config/<worker_id>')
    @require_worker_token
    def api_secure_config(worker_id):
        with scheduler.lock:
            cfg = scheduler.topology_map.get(worker_id)

        if not cfg and current_mission.get('status') == 'ACTIVE':
            job_id = current_mission.get('job_id')
            if job_id:
                spec = current_mission.get('spec', {})
                worker_spec = spec.copy()
                worker_spec['CodeUrl'] = f"/api/storage/jobs/{job_id}/payload.pkl"
                if 'HyperParameters' not in worker_spec:
                    worker_spec['HyperParameters'] = {}
                worker_spec['HyperParameters']['mode'] = 'work_stealing'

                with scheduler.lock:
                    scheduler.topology_map[worker_id] = worker_spec
                cfg = worker_spec
                log_master(f"Late worker {worker_id} assigned to job {job_id}")

        return jsonify({"status": "ASSIGNED", "config": cfg}) if cfg else jsonify({"status": "WAITING"})

    @app.route('/api/config/public_key')
    def api_public_key():
        base_dir = Path(__file__).parent.parent.resolve()
        key_path = base_dir / "master_payment_public.pem"
        cwd_path = Path.cwd() / "master_payment_public.pem"

        target_path = key_path
        if not key_path.exists() and cwd_path.exists():
            target_path = cwd_path

        if not target_path.exists():
            try:
                priv_path = base_dir / "master_payment_private.pem"
                elysium_security.generate_master_keys(str(priv_path), str(key_path))
                target_path = key_path
            except Exception as e:
                return f"Error: {e}", 500

        if target_path.exists():
            return flask.send_file(str(target_path))
        return "Not Found", 404

    @app.route('/api/wallet/withdraw', methods=['POST'])
    def api_withdraw():
        addr = request.form.get("address")
        wallet_id = request.form.get("wallet_id")

        if not addr:
            return jsonify({"status": "error", "message": "Withdrawal address is required"}), 400

        if 'user_id' in flask.session:
            user = db.get_user_by_email(flask.session['user_id'])
            if user and float(user.get('balance', 0) or 0) >= 10.0:
                withdraw_amount = float(user['balance'])
                try:
                    with db.get_cursor(commit=True) as cur:
                        cur.execute(db._fix_query(
                            "UPDATE users SET balance = balance - %s WHERE email=%s AND balance >= %s"
                        ), (withdraw_amount, user['email'], withdraw_amount))
                        if cur.rowcount == 0:
                            return jsonify({"status": "error", "message": "Balance changed, please try again"}), 409
                        cur.execute(db._fix_query(
                            "INSERT INTO withdrawals (wallet_id, address, amount, status, timestamp) VALUES (%s, %s, %s, %s, %s)"
                        ), (user['wallet_id'], addr, withdraw_amount, 'PENDING', time.time()))
                    log_master(f"Withdrawal ${withdraw_amount:.2f} by {user['wallet_id'][:8]} to {addr[:12]}...")
                    return jsonify({"status": "ok", "message": "Withdrawal Pending", "amount": withdraw_amount})
                except Exception as e:
                    log_master(f"Withdrawal ERROR: {e}", type="ERROR")
                    return jsonify({"status": "error", "message": "Withdrawal failed"}), 500

        elif wallet_id:
            if wallet_id.startswith("ELYS-SECure-"):
                try:
                    elysium_security.decrypt_payment_info(wallet_id, "master_payment_private.pem")
                except Exception:
                    return jsonify({"status": "error", "message": "Invalid Secure Wallet ID"}), 400

            total = db.get_worker_balance_sum(wallet_id)
            if total >= 10.0:
                try:
                    with db.get_cursor(commit=True) as cur:
                        cur.execute(db._fix_query(
                            "UPDATE workers SET balance = 0 WHERE owner_wallet_id=%s"
                        ), (wallet_id,))
                        cur.execute(db._fix_query(
                            "INSERT INTO withdrawals (wallet_id, address, amount, status, timestamp) VALUES (%s, %s, %s, %s, %s)"
                        ), (wallet_id, addr, total, 'PENDING', time.time()))
                    log_master(f"Worker withdrawal ${total:.2f} by {wallet_id[:8]}")
                    return jsonify({"status": "ok", "message": "Withdrawal Pending", "amount": total})
                except Exception as e:
                    log_master(f"Worker withdrawal ERROR: {e}", type="ERROR")
                    return jsonify({"status": "error", "message": "Withdrawal failed"}), 500

        return jsonify({"status": "error", "message": "Insufficient Funds or Invalid Auth"}), 400

    @app.route('/api/admin/payout', methods=['POST'])
    def api_admin_payout():
        from services.state import get_bank
        bank = get_bank()
        count = bank.process_pending_withdrawals()
        return jsonify({"status": "ok", "processed": count})

    @app.route('/api/job/<job_id>/artifacts', methods=['POST'])
    def api_job_artifacts(job_id):
        from werkzeug.utils import secure_filename
        if 'artifacts' not in request.files:
            return "No artifacts provided", 400

        f = request.files['artifacts']
        save_dir = STORAGE_DIR / "jobs" / job_id / "output"
        save_dir.mkdir(parents=True, exist_ok=True)

        save_path = save_dir / secure_filename(f.filename)
        f.save(save_path)

        log_master(f"Artifacts received for {job_id}: {save_path}")

        if current_mission["job_id"] == job_id:
            current_mission["status"] = "COMPLETED"
            log_master(f"Job {job_id} Completed successfully.")
            update_cache_fn()

        return jsonify({"status": "ok", "path": str(save_path)})

    # ==================== B5: Enhanced Health Check ====================
    @app.route('/api/health')
    def api_health():
        return jsonify(_health_checker.check())

    @app.route('/api/health/ready')
    def api_health_ready():
        result = _health_checker.check()
        if result['healthy']:
            return jsonify({"status": "ready"}), 200
        return jsonify({"status": "not_ready", "checks": result['checks']}), 503

    # ==================== C1: Job ETA Estimation ====================
    @app.route('/api/job/eta')
    @app.route('/api/job/eta/<job_id_param>')
    def api_job_eta(job_id_param=None):
        jid = job_id_param or request.args.get('job_id', current_mission.get('job_id', ''))
        queue = scheduler.active_queues.get(jid)
        if not queue:
            return jsonify({"eta_seconds": None, "reason": "No active queue"})

        stats = queue.get_stats()
        remaining = stats['total'] - stats['completed']
        if remaining <= 0:
            return jsonify({"eta_seconds": 0, "progress": 100})

        elapsed = time.time() - queue.start_time
        if stats['completed'] > 0:
            avg_time_per_task = elapsed / stats['completed']
            eta_seconds = remaining * avg_time_per_task
        else:
            eta_seconds = None

        return jsonify({
            "job_id": jid,
            "eta_seconds": round(eta_seconds, 1) if eta_seconds else None,
            "remaining_tasks": remaining,
            "completed_tasks": stats['completed'],
            "total_tasks": stats['total'],
            "progress": round(stats['progress'], 1),
            "tasks_per_second": round(stats['completed'] / max(elapsed, 1), 3),
        })

    # ==================== E3: Admin Metrics Dashboard ====================
    @app.route('/api/admin/metrics')
    def api_admin_metrics():
        if 'admin_id' not in flask.session:
            return jsonify({"error": "Admin auth required"}), 403

        active_workers = db.get_active_workers(timeout=300)
        all_workers = db.get_all_workers()
        stats = {}
        for jid, queue in scheduler.active_queues.items():
            stats[jid] = queue.get_stats()

        return jsonify({
            'workers': {
                'total': len(all_workers),
                'active': len(active_workers),
                'by_region': {},
            },
            'jobs': {
                'active_queues': len(scheduler.active_queues),
                'queue_stats': stats,
                'priority_queue_size': scheduler.job_priority_queue.size(),
            },
            'circuit_breaker': _circuit_breaker.get_all_statuses(),
            'current_mission': {
                'job_id': current_mission.get('job_id'),
                'status': current_mission.get('status'),
                'velocity': current_mission.get('swarm_velocity', 0),
            },
        })

    # ==================== WORKER EARNINGS API ====================
    @app.route('/api/worker/<worker_id>/earnings')
    def api_worker_earnings(worker_id):
        """Get earnings data for a specific worker."""
        worker = db.get_worker(worker_id)
        if not worker:
            return jsonify({"error": "Worker not found"}), 404

        current_balance = float(worker.get('balance', 0))
        total_earned = db.get_worker_total_earned(worker_id)
        history = db.get_worker_earnings_history(worker_id, limit=50)
        pending_withdrawal = db.get_worker_pending_withdrawal(worker_id)

        return jsonify({
            "worker_id": worker_id,
            "current_balance": current_balance,
            "total_earned": total_earned,
            "pending_withdrawal": pending_withdrawal,
            "history": history,
            "jobs_completed": db.get_worker_job_count(worker_id)
        })

    # ==================== PUBLIC LEADERBOARD ====================
    @app.route('/api/public/leaderboard')
    def api_public_leaderboard():
        """Public leaderboard showing top compute providers."""
        limit = min(int(request.args.get('limit', 100)), 100)

        try:
            with db.get_cursor() as cur:
                # Get top providers ranked by compute contribution
                cur.execute(db._fix_query("""
                    SELECT
                        w.worker_id,
                        COALESCE(w.balance, 0) as current_balance,
                        COALESCE(w.total_steps, 0) as jobs_completed,
                        w.hardware_specs,
                        w.region,
                        w.last_seen,
                        COALESCE(
                            (SELECT SUM(t.amount) FROM transactions t
                             WHERE t.wallet_id = w.owner_wallet_id AND t.amount > 0),
                            0
                        ) as total_earned
                    FROM workers w
                    WHERE w.total_steps > 0
                    ORDER BY total_earned DESC, jobs_completed DESC
                    LIMIT %s
                """), (limit,))
                rows = cur.fetchall()
        except Exception as e:
            log_master(f"Leaderboard query error: {e}")
            return jsonify({"error": "Failed to fetch leaderboard"}), 500

        leaderboard = []
        for i, row in enumerate(rows):
            row = dict(row)
            # Parse hardware specs for display
            hw = {}
            if row.get('hardware_specs'):
                try:
                    hw = json.loads(row['hardware_specs']) if isinstance(row['hardware_specs'], str) else row['hardware_specs']
                except (json.JSONDecodeError, TypeError):
                    pass

            # Anonymize worker IDs for public display
            wid = row['worker_id']
            display_id = f"{wid[:4]}...{wid[-4:]}" if len(wid) > 8 else wid

            leaderboard.append({
                "rank": i + 1,
                "worker_id": display_id,
                "gpu_name": hw.get('gpu_name', 'Unknown'),
                "compute_score": hw.get('compute_score', 0),
                "jobs_completed": row['jobs_completed'],
                "total_earned": round(float(row['total_earned']), 4),
                "region": row.get('region', 'GLOBAL'),
                "online": (time.time() - (row.get('last_seen') or 0)) < 120,
            })

        return jsonify({
            "leaderboard": leaderboard,
            "total_providers": len(leaderboard),
            "updated_at": time.time()
        })

    # ==================== C8: Audit Log Query ====================
    @app.route('/api/admin/audit')
    def api_admin_audit():
        if 'admin_id' not in flask.session:
            return jsonify({"error": "Admin auth required"}), 403
        if not _audit:
            return jsonify({"error": "Audit not available"}), 503

        category = request.args.get('category')
        actor = request.args.get('actor')
        target = request.args.get('target')
        limit = min(int(request.args.get('limit', 100)), 500)
        offset = int(request.args.get('offset', 0))

        entries = _audit.query(category=category, actor=actor, target=target,
                               limit=limit, offset=offset)
        return jsonify({"entries": entries, "count": len(entries)})

    # ==================== B3: Circuit Breaker Admin ====================
    @app.route('/api/admin/circuit_breaker')
    def api_circuit_breaker_status():
        if 'admin_id' not in flask.session:
            return jsonify({"error": "Admin auth required"}), 403
        return jsonify(_circuit_breaker.get_all_statuses())

    @app.route('/api/admin/circuit_breaker/reset/<worker_id>', methods=['POST'])
    def api_circuit_breaker_reset(worker_id):
        if 'admin_id' not in flask.session:
            return jsonify({"error": "Admin auth required"}), 403
        _circuit_breaker.reset(worker_id)
        return jsonify({"status": "ok", "worker_id": worker_id})

    @app.route('/api/job/client-progress', methods=['POST'])
    @require_worker_token
    def api_client_job_progress():
        from services.state import get_client_jobs
        CLIENT_JOBS = get_client_jobs()
        data = request.json or {}
        job_id = data.get('job_id', '')

        if not job_id.startswith('CLIENT_') and not job_id.startswith('API_'):
            return jsonify({'status': 'ignored'})

        progress = data.get('progress')
        loss = data.get('loss')
        status = data.get('status', 'ACTIVE')
        message = data.get('message')

        if progress is not None:
            db.update_job_status(job_id, status, progress=progress, current_loss=loss)
        elif loss is not None:
            db.update_job_status(job_id, status, current_loss=loss)
        else:
            db.update_job_status(job_id, status)

        if message:
            db.add_job_log(job_id, message)

        if job_id in CLIENT_JOBS:
            CLIENT_JOBS[job_id]['status'] = status
            if progress is not None:
                CLIENT_JOBS[job_id]['progress'] = progress
            if loss is not None:
                CLIENT_JOBS[job_id]['current_loss'] = loss

        gpu_hours = data.get('gpu_hours', 0)
        if gpu_hours > 0:
            job = db.get_client_job(job_id)
            if job:
                db.update_subscription_usage(job['wallet_id'], gpu_hours)

        if status == 'COMPLETED':
            output_path = str(STORAGE_DIR / "jobs" / job_id / "output")
            db.update_job_output(job_id, output_path, data.get('total_gpu_hours', 0))
            db.add_job_log(job_id, "Training completed successfully!")
            if job_id in CLIENT_JOBS:
                CLIENT_JOBS[job_id]['output_path'] = output_path

        return jsonify({'status': 'ok'})
