"""
Inference Mesh Gateway Routes — OpenAI-compatible API for distributed inference.

Provides:
  POST /v1/chat/completions             — Mesh inference gateway (stream + non-stream)
  GET  /v1/models                       — List available models on the mesh
  POST /api/inference/mesh/deploy       — Deploy a model to the mesh
  GET  /api/inference/mesh/status       — Mesh topology and health
  GET  /api/inference/mesh/performance  — Optimizer/engine stats (RadixAttention, HiCache, speculative)
  POST /api/inference/mesh/memory-pressure — Worker memory pressure report (triggers HiCache demotion)
  DELETE /api/inference/mesh/<model_id> — Undeploy a model
"""

import time
import json
import uuid
from flask import request, jsonify, Response


# ── Tiered Pricing ───────────────────────────────────────────────────

PRICING_TIERS = {
    "nano": {
        "label": "Nano", "max_params_b": 3,
        "input": 0.07, "output": 0.17, "cached_input": 0.014,
        "examples": "Phi-3, Llama 3.2 1B/3B",
    },
    "small": {
        "label": "Small", "max_params_b": 13,
        "input": 0.21, "output": 0.50, "cached_input": 0.042,
        "examples": "Llama 8B, Mistral 7B, Qwen 8B",
    },
    "medium": {
        "label": "Medium", "max_params_b": 70,
        "input": 0.57, "output": 1.71, "cached_input": 0.114,
        "examples": "Llama 70B, DeepSeek 67B",
    },
    "large": {
        "label": "Large", "max_params_b": float("inf"),
        "input": 1.43, "output": 5.00, "cached_input": 0.286,
        "examples": "Llama 405B, fine-tuned 70B+",
    },
}

VOLUME_DISCOUNTS = [
    {"threshold_tokens": 2_000_000_000, "discount": 0.30, "label": "2B+"},
    {"threshold_tokens":   500_000_000, "discount": 0.20, "label": "500M+"},
    {"threshold_tokens":   100_000_000, "discount": 0.10, "label": "100M+"},
]

WORKER_SHARE = 0.70  # 70 % of revenue goes to GPU workers

# Optional per-model overrides: model_id -> tier key
MODEL_TIER_OVERRIDES: dict[str, str] = {}


def _resolve_tier(model_id, db=None):
    """Map a model_id to a pricing tier key."""
    if model_id in MODEL_TIER_OVERRIDES:
        return MODEL_TIER_OVERRIDES[model_id]
    if db:
        try:
            dep = db.get_inference_deployment(model_id)
            if dep:
                size = dep.get("model_size_params") or 0
                for key in ("nano", "small", "medium", "large"):
                    if size <= PRICING_TIERS[key]["max_params_b"]:
                        return key
        except Exception:
            pass
    return "small"  # safe default


def _calculate_cost(prompt_tokens, completion_tokens, model_id="", db=None, cached=False):
    """Calculate inference cost in dollars using tiered pricing."""
    tier = PRICING_TIERS[_resolve_tier(model_id, db)]
    input_rate = tier["cached_input"] if cached else tier["input"]
    return (prompt_tokens * input_rate + completion_tokens * tier["output"]) / 1_000_000


def init_inference_mesh_routes(app, db, mesh, log_fn=None, deduct_fn=None, credit_worker_fn=None):
    """
    Register inference mesh routes on the Flask app.

    :param app: Flask application
    :param db: ElysiumDB instance
    :param mesh: InferenceMesh instance
    :param log_fn: Logging function
    :param deduct_fn: Function(wallet_id, amount, model_id, db) -> bool to deduct user credits
    :param credit_worker_fn: Function(worker_id, amount) to credit worker earnings
    """
    log = log_fn or (lambda msg, **kw: print(f"[MESH-API] {msg}", flush=True))

    WORKER_POOL_FRACTION = WORKER_SHARE

    def _get_wallet_id():
        """Extract wallet_id from X-API-Key header (uses same hash pattern as master)."""
        import hashlib as _hl
        api_key = request.headers.get("X-API-Key") or request.headers.get("Authorization", "").replace("Bearer ", "")
        if not api_key:
            return None
        try:
            if api_key.startswith("elk_"):
                key_hash = _hl.sha256(api_key.encode()).hexdigest()
                key_data = db.get_api_key_by_hash(key_hash)
                if key_data:
                    return key_data.get("wallet_id")
        except Exception:
            pass
        return None

    # ── POST /v1/chat/completions — Mesh Gateway ────────────────────

    @app.route("/v1/chat/completions", methods=["POST"])
    def mesh_chat_completions():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({"error": "Authentication required. Provide X-API-Key header."}), 401

        body = request.get_json(silent=True) or {}
        messages = body.get("messages")
        if not messages or not isinstance(messages, list):
            return jsonify({"error": "'messages' is required and must be a list."}), 400

        model_id = body.get("model", "")
        stream = body.get("stream", False)
        privacy_level = body.get("privacy_level", "standard")

        # Extract conversation_id for cache-aware routing
        # Clients can pass it explicitly, or we derive it from message content
        conversation_id = body.get("conversation_id")
        if not conversation_id:
            try:
                from services.inference_optimizer import InferenceOptimizer
                conversation_id = InferenceOptimizer.extract_conversation_id(messages)
            except Exception:
                conversation_id = None

        params = {}
        for key in ("max_tokens", "temperature", "top_p", "repetition_penalty"):
            if key in body:
                params[key] = body[key]

        # Route to mesh with privacy-aware + cache-aware selection
        if stream:
            result, worker_id, _ = mesh.proxy_request(
                model_id, messages, params, stream=True, privacy_level=privacy_level,
                conversation_id=conversation_id)

            if isinstance(result, dict) and "error" in result:
                return jsonify(result), 503

            # Wrap the stream to capture usage for billing
            def billing_stream():
                total_completion_tokens = 0
                total_prompt_tokens = 0
                chunk_count = 0
                total_content_chars = 0
                for chunk_line in result:
                    yield chunk_line
                    if chunk_line.startswith("data: {"):
                        try:
                            data = json.loads(chunk_line[6:])
                            # Check for usage field (may appear in final chunk)
                            usage = data.get("usage")
                            if usage:
                                total_prompt_tokens = usage.get("prompt_tokens", 0)
                                total_completion_tokens = usage.get("completion_tokens", 0)
                            # Count content from delta for fallback estimation
                            choices = data.get("choices", [])
                            for choice in choices:
                                delta = choice.get("delta", {})
                                content = delta.get("content", "")
                                if content:
                                    total_content_chars += len(content)
                            chunk_count += 1
                        except (json.JSONDecodeError, ValueError):
                            pass

                # Fallback: estimate tokens from content chars if usage wasn't reported
                # Average English token is ~4 chars; this is a reasonable approximation
                if not total_completion_tokens and total_content_chars > 0:
                    total_completion_tokens = max(1, total_content_chars // 4)
                if not total_prompt_tokens and messages:
                    # Estimate prompt tokens from message content
                    prompt_chars = sum(len(m.get("content", "")) for m in messages if isinstance(m.get("content"), str))
                    total_prompt_tokens = max(1, prompt_chars // 4)

                # Bill after stream completes
                if total_prompt_tokens or total_completion_tokens:
                    cost = _calculate_cost(total_prompt_tokens, total_completion_tokens, model_id, db)
                    if deduct_fn and cost > 0:
                        deduct_fn(wallet_id, cost, model_id, db)
                    if credit_worker_fn and worker_id and cost > 0:
                        credit_worker_fn(worker_id, cost * WORKER_POOL_FRACTION)
                    db.record_inference_usage(
                        wallet_id=wallet_id, model_id=model_id,
                        prompt_tokens=total_prompt_tokens,
                        completion_tokens=total_completion_tokens,
                        cost=cost, worker_id=worker_id, latency_ms=0,
                    )

            return Response(billing_stream(), mimetype="text/event-stream",
                            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

        else:
            result, worker_id, latency_ms = mesh.proxy_request(
                model_id, messages, params, stream=False, privacy_level=privacy_level,
                conversation_id=conversation_id)

            if "error" in result:
                return jsonify(result), 503

            # Bill for non-streaming
            usage = result.get("usage", {})
            prompt_tokens = usage.get("prompt_tokens", 0)
            completion_tokens = usage.get("completion_tokens", 0)
            cost = _calculate_cost(prompt_tokens, completion_tokens, model_id, db)

            if deduct_fn and cost > 0:
                deduct_fn(wallet_id, cost, model_id, db)
            if credit_worker_fn and worker_id and cost > 0:
                credit_worker_fn(worker_id, cost * WORKER_POOL_FRACTION)

            db.record_inference_usage(
                wallet_id=wallet_id, model_id=model_id,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost=cost, worker_id=worker_id, latency_ms=latency_ms,
            )

            return jsonify(result)

    # ── GET /v1/models — List Mesh Models ────────────────────────────

    @app.route("/v1/models", methods=["GET"])
    def mesh_list_models():
        models = mesh.get_available_models()
        return jsonify({
            "object": "list",
            "data": models,
        })

    # ── POST /api/inference/mesh/deploy — Deploy Model ───────────────

    @app.route("/api/inference/mesh/deploy", methods=["POST"])
    def mesh_deploy_model():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({"error": "Authentication required."}), 401

        body = request.get_json(silent=True) or {}
        model_id = body.get("model_id")
        model_path = body.get("model_path")
        if not model_id or not model_path:
            return jsonify({"error": "'model_id' and 'model_path' are required."}), 400

        target_workers = body.get("target_workers")  # optional list

        result = mesh.deploy_model(
            model_id=model_id,
            model_path=model_path,
            owner_wallet_id=wallet_id,
            target_workers=target_workers,
        )

        if "error" in result:
            return jsonify(result), 400

        log(f"Model '{model_id}' deployed by {wallet_id[:8]}")
        return jsonify(result)

    # ── GET /api/inference/mesh/status — Mesh Status ─────────────────

    @app.route("/api/inference/mesh/status", methods=["GET"])
    def mesh_status():
        status = mesh.get_mesh_status()

        # Add usage stats
        try:
            since_24h = time.time() - 86400
            usage = db.get_inference_usage_stats(since=since_24h)
            status["usage_24h"] = dict(usage) if usage else {}
        except Exception:
            status["usage_24h"] = {}

        return jsonify(status)

    # ── DELETE /api/inference/mesh/<model_id> — Undeploy ─────────────

    @app.route("/api/inference/mesh/<model_id>", methods=["DELETE"])
    def mesh_undeploy_model(model_id):
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({"error": "Authentication required."}), 401

        result = mesh.undeploy_model(model_id)
        log(f"Model '{model_id}' undeployed by {wallet_id[:8]}")
        return jsonify(result)

    # ── GET /api/inference/mesh/performance — Optimizer & Engine Stats ──

    @app.route("/api/inference/mesh/performance", methods=["GET"])
    def mesh_performance():
        """
        Returns comprehensive inference performance metrics including:
        - Cache-aware routing hit rates
        - RadixAttention prefix matching stats
        - HiCache tier distribution and demotion/promotion counts
        - Speculative decoding acceptance rates
        - Prefill routing decisions
        - Per-worker engine stats (vLLM/SGLang/HuggingFace)
        """
        perf = {"timestamp": time.time()}

        # Optimizer stats (cache, prefix, prefill, speculative)
        optimizer = app.config.get("INFERENCE_OPTIMIZER")
        if optimizer:
            try:
                perf["optimizer"] = optimizer.get_stats()
            except Exception as e:
                perf["optimizer"] = {"error": str(e)}

        # KV Cache Router stats (HiCache tiers, hit rates)
        kv_router = app.config.get("KV_CACHE_ROUTER")
        if kv_router:
            try:
                perf["kv_cache"] = kv_router.get_stats()
            except Exception as e:
                perf["kv_cache"] = {"error": str(e)}

        # Prefix router stats (RadixAttention)
        prefix_router = app.config.get("PREFIX_ROUTER")
        if prefix_router:
            try:
                perf["prefix_router"] = prefix_router.stats
            except Exception as e:
                perf["prefix_router"] = {"error": str(e)}

        # Speculative controller stats
        spec_controller = app.config.get("SPECULATIVE_CONTROLLER")
        if spec_controller:
            try:
                perf["speculative_controller"] = spec_controller.stats
            except Exception as e:
                perf["speculative_controller"] = {"error": str(e)}

        # Mesh-level stats
        try:
            mesh_status = mesh.get_mesh_status()
            perf["mesh"] = {
                "total_workers": mesh_status.get("total_workers", 0),
                "healthy_workers": mesh_status.get("healthy_workers", 0),
                "models_served": len(mesh_status.get("models", {})),
            }
        except Exception:
            pass

        return jsonify(perf)

    # ── POST /api/inference/mesh/memory-pressure — Worker Memory Report ──

    @app.route("/api/inference/mesh/memory-pressure", methods=["POST"])
    def mesh_memory_pressure():
        """
        Workers report memory pressure to trigger HiCache async demotion.
        Body: { worker_id, vram_used_pct, ram_used_pct }
        """
        body = request.get_json(silent=True) or {}
        worker_id = body.get("worker_id")
        vram_pct = float(body.get("vram_used_pct", 0))
        ram_pct = float(body.get("ram_used_pct", 0))

        if not worker_id:
            return jsonify({"error": "worker_id required"}), 400

        kv_router = app.config.get("KV_CACHE_ROUTER")
        if kv_router:
            try:
                kv_router.on_memory_pressure(worker_id, vram_pct, ram_pct)
                return jsonify({"status": "ok", "action": "demotion_triggered"})
            except Exception as e:
                return jsonify({"error": str(e)}), 500

        return jsonify({"status": "ok", "action": "no_kv_router"})

    log("Inference mesh gateway routes registered (with performance + HiCache endpoints)")
