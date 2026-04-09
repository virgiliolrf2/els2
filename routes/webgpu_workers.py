"""
WebGPU Browser Worker Routes — Zero-install distributed compute via browser tabs.

Provides:
  POST /api/webgpu/register              — Register a browser worker (WebGPU/WASM)
  POST /api/webgpu/heartbeat             — Keep-alive from browser tab
  GET  /api/webgpu/task                  — Poll for next task assignment
  POST /api/webgpu/result                — Submit completed task result
  GET  /api/webgpu/earnings              — Worker earnings summary
  GET  /api/webgpu/stats                 — Global mesh stats (public)
  POST /api/webgpu/disconnect            — Clean session disconnect
  GET  /api/webgpu/models                — List available ONNX models
  GET  /api/webgpu/models/<id>/download  — Download compiled ONNX model
  POST /api/webgpu/models/<id>/compile   — Trigger ONNX compilation for a model
"""

# ================================================================
#  FUTURE FEATURE — Routes are functional but NOT connected to
#  the master's task routing pipeline. The earn.html UI is hidden
#  (commented out) until browser compute is production-ready.
#  Key gaps: stub gradient computation, no real tokenizer,
#  no ONNX models compiled for browser delivery.
#  DO NOT DELETE — this is the backend for browser-based workers.
# ================================================================

import time
import json
import uuid
import hashlib
import hmac
import os
from flask import request, jsonify


# ── Pricing: browser workers earn less than native (lower throughput) ──────
WEBGPU_PRICING = {
    "inference_per_1k_tokens": 0.002,   # $0.002 per 1K tokens processed
    "gradient_per_batch": 0.005,         # $0.005 per FL gradient batch
    "validation_per_task": 0.001,        # $0.001 per validation task
    "preprocessing_per_mb": 0.0005,      # $0.0005 per MB preprocessed
}

# GPU tier classification by renderer string patterns
GPU_TIER_PATTERNS = {
    "high": ["RTX 40", "RTX 30", "RX 7", "RX 6", "Arc A7", "M1 Pro", "M1 Max", "M2", "M3", "M4",
             "Apple M", "A100", "H100", "V100", "Mali-G7"],
    "medium": ["RTX 20", "GTX 16", "RX 5", "Arc A5", "Intel Iris Xe", "Mali-G6",
               "Adreno 7", "Adreno 6"],
    "low": ["GTX 10", "GT 10", "RX 4", "Intel UHD", "Intel HD", "Adreno 5", "Mali-G5",
            "PowerVR"],
}


def _classify_gpu_tier(renderer):
    """Classify GPU into performance tier based on WebGPU renderer string."""
    if not renderer:
        return "cpu"
    r = renderer.upper()
    for tier, patterns in GPU_TIER_PATTERNS.items():
        for p in patterns:
            if p.upper() in r:
                return tier
    return "low"  # Unknown GPU defaults to low


def _generate_worker_token(worker_id, secret=None):
    """Generate a simple HMAC token for browser worker auth."""
    secret = secret or os.environ.get("ELYSIUM_WEBGPU_SECRET", "els_webgpu_default_dev_key")
    return hmac.new(secret.encode(), worker_id.encode(), hashlib.sha256).hexdigest()[:48]


def _verify_worker_token(worker_id, token, secret=None):
    """Verify a browser worker's auth token."""
    expected = _generate_worker_token(worker_id, secret)
    return hmac.compare_digest(expected, token)


def _get_worker_auth():
    """Extract worker_id and verify token from request headers."""
    worker_id = request.headers.get("X-Worker-Id")
    token = request.headers.get("X-Worker-Token")
    if not worker_id or not token:
        return None
    if _verify_worker_token(worker_id, token):
        return worker_id
    return None


def init_webgpu_worker_routes(app, db, mesh=None, log_fn=None):
    """
    Register browser worker routes.

    :param app: Flask application
    :param db: ElysiumDB instance
    :param mesh: InferenceMesh instance (optional, for routing browser inference)
    :param log_fn: Logging function
    """
    log = log_fn or (lambda msg, **kw: print(f"[WEBGPU] {msg}", flush=True))

    # Ensure schema exists
    db.init_webgpu_schema()

    # ── Task Queue (in-memory for speed, tasks are cheap) ──────────────
    # task_type -> list of pending task dicts
    _task_queues = {
        "inference": [],
        "gradient": [],
        "validation": [],
        "preprocessing": [],
    }
    # worker_id -> currently assigned task
    _active_tasks = {}

    # ── POST /api/webgpu/register ──────────────────────────────────────

    @app.route("/api/webgpu/register", methods=["POST", "OPTIONS"])
    def webgpu_register():
        if request.method == "OPTIONS":
            return _cors_preflight()

        body = request.get_json(silent=True) or {}

        # Hardware capabilities from browser
        gpu_vendor = body.get("gpu_vendor", "unknown")
        gpu_renderer = body.get("gpu_renderer", "")
        max_buffer_mb = body.get("max_buffer_mb", 256)
        capabilities = {
            "webgpu": body.get("has_webgpu", False),
            "wasm_simd": body.get("has_wasm_simd", False),
            "shared_array_buffer": body.get("has_shared_array_buffer", False),
            "max_compute_workgroups": body.get("max_compute_workgroups", 0),
            "max_buffer_size": body.get("max_buffer_size", 0),
            "shader_f16": body.get("shader_f16", False),
            "subgroups": body.get("subgroups", False),
        }

        gpu_tier = _classify_gpu_tier(gpu_renderer)

        # If user provides wallet_id (logged-in user) or anonymous
        wallet_id = body.get("wallet_id")

        worker_id = f"web_{uuid.uuid4().hex[:16]}"
        token = _generate_worker_token(worker_id)

        db.register_web_worker(
            worker_id=worker_id,
            wallet_id=wallet_id,
            user_agent=request.headers.get("User-Agent", "")[:200],
            gpu_vendor=gpu_vendor,
            gpu_renderer=gpu_renderer[:200] if gpu_renderer else None,
            gpu_tier=gpu_tier,
            max_buffer_mb=max_buffer_mb,
            capabilities=capabilities,
        )

        log(f"Browser worker registered: {worker_id} | {gpu_tier} | {gpu_renderer[:40] if gpu_renderer else 'N/A'}")

        # Register with GeoRouter for location-aware task routing
        try:
            _geo = app.config.get('GEO_ROUTER')
            if _geo:
                _geo.register_worker(
                    worker_id=worker_id,
                    ip=request.remote_addr,
                    timezone=body.get('timezone'),
                    gpu_tier=gpu_tier,
                    compute_score={"high": 30, "medium": 15, "low": 5, "cpu": 1}.get(gpu_tier, 1),
                    is_browser=True,
                    models=[m["id"] for m in _get_models_for_tier(gpu_tier, max_buffer_mb)],
                )
        except Exception:
            pass

        resp = jsonify({
            "worker_id": worker_id,
            "token": token,
            "gpu_tier": gpu_tier,
            "accepted_tasks": _get_accepted_tasks(gpu_tier, capabilities),
            "models_available": _get_models_for_tier(gpu_tier, max_buffer_mb),
            "pricing": WEBGPU_PRICING,
        })
        return _cors_response(resp)

    # ── POST /api/webgpu/heartbeat ─────────────────────────────────────

    @app.route("/api/webgpu/heartbeat", methods=["POST", "OPTIONS"])
    def webgpu_heartbeat():
        if request.method == "OPTIONS":
            return _cors_preflight()

        worker_id = _get_worker_auth()
        if not worker_id:
            return _cors_response(jsonify({"error": "Invalid worker auth"}), 401)

        body = request.get_json(silent=True) or {}
        db.web_worker_heartbeat(worker_id)

        # Return any pending task inline (avoids extra poll)
        task = _assign_task(worker_id, body.get("gpu_tier", "cpu"), body.get("idle", True))

        resp_data = {"status": "ok", "timestamp": time.time()}
        if task:
            resp_data["task"] = task

        return _cors_response(jsonify(resp_data))

    # ── GET /api/webgpu/task ───────────────────────────────────────────

    @app.route("/api/webgpu/task", methods=["GET", "OPTIONS"])
    def webgpu_get_task():
        if request.method == "OPTIONS":
            return _cors_preflight()

        worker_id = _get_worker_auth()
        if not worker_id:
            return _cors_response(jsonify({"error": "Invalid worker auth"}), 401)

        worker = db.get_web_worker(worker_id)
        if not worker:
            return _cors_response(jsonify({"error": "Worker not found"}), 404)

        gpu_tier = worker.get("gpu_tier", "cpu") if isinstance(worker, dict) else "cpu"
        task = _assign_task(worker_id, gpu_tier, True)

        if task:
            return _cors_response(jsonify({"task": task}))
        return _cors_response(jsonify({"task": None, "message": "No tasks available. Waiting..."}))

    # ── POST /api/webgpu/result ────────────────────────────────────────

    @app.route("/api/webgpu/result", methods=["POST", "OPTIONS"])
    def webgpu_submit_result():
        if request.method == "OPTIONS":
            return _cors_preflight()

        worker_id = _get_worker_auth()
        if not worker_id:
            return _cors_response(jsonify({"error": "Invalid worker auth"}), 401)

        body = request.get_json(silent=True) or {}
        task_id = body.get("task_id")
        task_type = body.get("task_type", "inference")
        result = body.get("result")
        tokens_processed = body.get("tokens_processed", 0)
        latency_ms = body.get("latency_ms", 0)

        # Calculate earnings
        earned = _calculate_earnings(task_type, tokens_processed, body)

        db.complete_web_worker_task(
            task_id=task_id,
            worker_id=worker_id,
            result=result,
            tokens_processed=tokens_processed,
            latency_ms=latency_ms,
            earned=earned,
        )

        # Clear active task
        _active_tasks.pop(worker_id, None)

        # Credit to user wallet if linked
        worker = db.get_web_worker(worker_id)
        if worker and worker.get("wallet_id") and earned > 0:
            try:
                db.update_user_balance_by_wallet(worker["wallet_id"], earned)
            except Exception:
                pass

        log(f"Task {task_id} completed by {worker_id}: +${earned:.6f} ({tokens_processed} tokens)")

        return _cors_response(jsonify({
            "status": "ok",
            "earned": earned,
            "total_earned": (worker.get("total_earnings", 0) + earned) if worker else earned,
        }))

    # ── GET /api/webgpu/earnings ───────────────────────────────────────

    @app.route("/api/webgpu/earnings", methods=["GET", "OPTIONS"])
    def webgpu_earnings():
        if request.method == "OPTIONS":
            return _cors_preflight()

        worker_id = _get_worker_auth()
        if not worker_id:
            return _cors_response(jsonify({"error": "Invalid worker auth"}), 401)

        data = db.get_web_worker_earnings(worker_id)
        if data:
            return _cors_response(jsonify({
                "total_earnings": data.get("total_earnings", 0),
                "tasks_completed": data.get("tasks_completed", 0),
                "tokens_processed": data.get("total_tokens_processed", 0),
            }))
        return _cors_response(jsonify({"total_earnings": 0, "tasks_completed": 0, "tokens_processed": 0}))

    # ── GET /api/webgpu/stats ──────────────────────────────────────────

    @app.route("/api/webgpu/stats", methods=["GET", "OPTIONS"])
    def webgpu_stats():
        if request.method == "OPTIONS":
            return _cors_preflight()

        stats = db.get_web_worker_stats()
        queue_sizes = {k: len(v) for k, v in _task_queues.items()}

        resp = {
            "total_workers": stats.get("total_workers", 0) if stats else 0,
            "active_workers": stats.get("active_workers", 0) if stats else 0,
            "total_paid": stats.get("total_paid", 0) if stats else 0,
            "total_tasks": stats.get("total_tasks", 0) if stats else 0,
            "total_tokens": stats.get("total_tokens", 0) if stats else 0,
            "queue": queue_sizes,
            "active_assignments": len(_active_tasks),
        }
        return _cors_response(jsonify(resp))

    # ── POST /api/webgpu/disconnect ────────────────────────────────────

    @app.route("/api/webgpu/disconnect", methods=["POST", "OPTIONS"])
    def webgpu_disconnect():
        if request.method == "OPTIONS":
            return _cors_preflight()

        worker_id = _get_worker_auth()
        if not worker_id:
            return _cors_response(jsonify({"error": "Invalid worker auth"}), 401)

        db.web_worker_disconnect(worker_id)
        _active_tasks.pop(worker_id, None)
        log(f"Browser worker disconnected: {worker_id}")

        return _cors_response(jsonify({"status": "disconnected"}))

    # ── GET /api/webgpu/models — List available ONNX models for browser workers ──

    @app.route("/api/webgpu/models", methods=["GET", "OPTIONS"])
    def webgpu_list_models():
        if request.method == "OPTIONS":
            return _cors_preflight()

        max_buffer = request.args.get("max_buffer_mb", 256, type=int)
        models = _get_models_for_tier("high", max_buffer)

        # Check which models have compiled ONNX artifacts
        compiler = app.config.get('MODEL_COMPILER')
        enriched = []
        for m in models:
            info = {"id": m["id"], "size_mb": m["size_mb"], "params": m["params"], "format": m["format"]}
            if compiler:
                cached = compiler.list_cached(m["id"])
                onnx_cached = [c for c in cached if c.get('format') == 'onnx']
                info["compiled"] = len(onnx_cached) > 0
                if onnx_cached:
                    info["download_url"] = f"/api/webgpu/models/{m['id']}/download"
            enriched.append(info)

        return _cors_response(jsonify({"models": enriched}))

    # ── GET /api/webgpu/models/<id>/download — Download compiled ONNX model ──

    @app.route("/api/webgpu/models/<model_id>/download", methods=["GET", "OPTIONS"])
    def webgpu_download_model(model_id):
        if request.method == "OPTIONS":
            return _cors_preflight()
        import flask
        compiler = app.config.get('MODEL_COMPILER')
        if not compiler:
            return _cors_response(jsonify({"error": "Model compiler not available"}), 503)

        cached = compiler.list_cached(model_id)
        onnx_cached = [c for c in cached if c.get('format') == 'onnx']
        if not onnx_cached:
            return _cors_response(jsonify({"error": f"No compiled ONNX model for {model_id}"}), 404)

        artifact = onnx_cached[0]
        model_path = artifact.get('output_path')
        if not model_path or not os.path.exists(model_path):
            return _cors_response(jsonify({"error": "Model artifact not found on disk"}), 404)

        # Serve the ONNX file or directory as a zip
        import pathlib
        p = pathlib.Path(model_path)
        if p.is_file():
            resp = flask.send_file(str(p), mimetype="application/octet-stream",
                                   as_attachment=True, download_name=f"{model_id}.onnx")
            resp.headers["Access-Control-Allow-Origin"] = "*"
            return resp
        elif p.is_dir():
            # Find main .onnx file in directory
            onnx_files = list(p.glob("*.onnx"))
            if onnx_files:
                resp = flask.send_file(str(onnx_files[0]), mimetype="application/octet-stream",
                                       as_attachment=True, download_name=f"{model_id}.onnx")
                resp.headers["Access-Control-Allow-Origin"] = "*"
                return resp

        return _cors_response(jsonify({"error": "No .onnx file found in artifact"}), 404)

    # ── POST /api/webgpu/models/<id>/compile — Trigger compilation for a model ──

    @app.route("/api/webgpu/models/<model_id>/compile", methods=["POST", "OPTIONS"])
    def webgpu_compile_model(model_id):
        if request.method == "OPTIONS":
            return _cors_preflight()

        compiler = app.config.get('MODEL_COMPILER')
        if not compiler:
            return _cors_response(jsonify({"error": "Model compiler not available"}), 503)

        # Check if already compiled
        cached = compiler.list_cached(model_id)
        onnx_cached = [c for c in cached if c.get('format') == 'onnx']
        if onnx_cached:
            return _cors_response(jsonify({"status": "already_compiled", "model_id": model_id}))

        # Trigger async compilation
        import threading
        def _compile():
            try:
                from services.model_compiler import CompilationTarget
                target = CompilationTarget(device_type="webgpu", format="onnx",
                                           quantization="int4", max_memory_mb=256)
                compiler.compile(model_id, None, target)
                log(f"WebGPU model compiled: {model_id}")
            except Exception as e:
                log(f"WebGPU model compilation failed for {model_id}: {e}")

        threading.Thread(target=_compile, daemon=True).start()
        return _cors_response(jsonify({"status": "compiling", "model_id": model_id}))

    # ── POST /api/webgpu/enqueue (master-internal: add task to queue) ──

    @app.route("/api/webgpu/enqueue", methods=["POST"])
    def webgpu_enqueue_task():
        """Internal endpoint for master to push tasks to browser worker queue."""
        body = request.get_json(silent=True) or {}
        task_type = body.get("task_type", "inference")
        if task_type not in _task_queues:
            return jsonify({"error": f"Unknown task type: {task_type}"}), 400

        task = {
            "task_id": f"wt_{uuid.uuid4().hex[:12]}",
            "task_type": task_type,
            "model_id": body.get("model_id"),
            "payload": body.get("payload", {}),
            "created_at": time.time(),
            "min_tier": body.get("min_tier", "cpu"),
        }
        _task_queues[task_type].append(task)
        return jsonify({"queued": True, "task_id": task["task_id"]})

    # ── Internal helpers ───────────────────────────────────────────────

    def _assign_task(worker_id, gpu_tier, idle):
        """Pop highest-priority task suitable for this worker's tier."""
        if not idle or worker_id in _active_tasks:
            return None

        tier_rank = {"high": 3, "medium": 2, "low": 1, "cpu": 0}
        worker_rank = tier_rank.get(gpu_tier, 0)

        # Priority: inference > gradient > validation > preprocessing
        for task_type in ["inference", "gradient", "validation", "preprocessing"]:
            queue = _task_queues[task_type]
            for i, task in enumerate(queue):
                min_rank = tier_rank.get(task.get("min_tier", "cpu"), 0)
                if worker_rank >= min_rank:
                    assigned = queue.pop(i)
                    # Record in DB
                    db_task_id = db.create_web_worker_task(
                        worker_id=worker_id,
                        task_type=task_type,
                        model_id=assigned.get("model_id"),
                        payload=assigned.get("payload"),
                    )
                    assigned["db_task_id"] = db_task_id
                    _active_tasks[worker_id] = assigned
                    return assigned
        return None

    def _calculate_earnings(task_type, tokens_processed, body):
        """Calculate earnings based on task type and work done."""
        if task_type == "inference":
            return (tokens_processed / 1000) * WEBGPU_PRICING["inference_per_1k_tokens"]
        elif task_type == "gradient":
            return WEBGPU_PRICING["gradient_per_batch"]
        elif task_type == "validation":
            return WEBGPU_PRICING["validation_per_task"]
        elif task_type == "preprocessing":
            mb = body.get("bytes_processed", 0) / (1024 * 1024)
            return mb * WEBGPU_PRICING["preprocessing_per_mb"]
        return 0.0

    def _get_accepted_tasks(gpu_tier, capabilities):
        """Return which task types this worker can handle."""
        tasks = ["preprocessing", "validation"]
        if capabilities.get("webgpu") or capabilities.get("wasm_simd"):
            tasks.append("inference")
        if gpu_tier in ("high", "medium") and capabilities.get("webgpu"):
            tasks.append("gradient")
        return tasks

    def _get_models_for_tier(gpu_tier, max_buffer_mb):
        """Return model IDs this tier can run locally (quantized ONNX)."""
        # Models will be served as ONNX artifacts from /api/webgpu/models/<id>
        # For now return tier-appropriate size limits
        models = []
        if max_buffer_mb >= 128:
            models.append({"id": "phi-2-q4", "size_mb": 120, "params": "2.7B", "format": "onnx-q4"})
        if max_buffer_mb >= 256:
            models.append({"id": "tinyllama-1.1b-q4", "size_mb": 200, "params": "1.1B", "format": "onnx-q4"})
        if max_buffer_mb >= 512:
            models.append({"id": "phi-3-mini-q4", "size_mb": 450, "params": "3.8B", "format": "onnx-q4"})
        if max_buffer_mb >= 1024:
            models.append({"id": "mistral-7b-q4", "size_mb": 900, "params": "7B", "format": "onnx-q4"})
        if max_buffer_mb >= 2048:
            models.append({"id": "llama-3-8b-q4", "size_mb": 1800, "params": "8B", "format": "onnx-q4"})
        return models

    def _cors_preflight():
        """Handle CORS preflight."""
        resp = app.make_default_options_response()
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Worker-Id, X-Worker-Token, X-API-Key"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        return resp

    def _cors_response(resp, status=None):
        """Add CORS headers to response."""
        if status:
            resp.status_code = status
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Worker-Id, X-Worker-Token, X-API-Key"
        return resp

    log("WebGPU browser worker routes registered")
