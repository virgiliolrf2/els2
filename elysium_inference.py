"""
Elysium Inference Module
OpenAI-compatible model serving for fine-tuned models.
Supports chat completions, model deployment/undeployment, and rate limiting by plan.
"""

import os
import time
import uuid
import json
import threading
from pathlib import Path
from datetime import datetime
from functools import wraps

# Optional torch/transformers imports
try:
    import torch
    TORCH_AVAILABLE = True
except ImportError:
    torch = None
    TORCH_AVAILABLE = False

try:
    from transformers import AutoModelForCausalLM, AutoTokenizer
    TRANSFORMERS_AVAILABLE = True
except ImportError:
    AutoModelForCausalLM = None
    AutoTokenizer = None
    TRANSFORMERS_AVAILABLE = False

try:
    from transformers import TextIteratorStreamer
    HAS_STREAMER = True
except ImportError:
    TextIteratorStreamer = None
    HAS_STREAMER = False

# Storage directory for trained model outputs
ELYSIUM_STORAGE_DIR = Path.home() / ".elysium_storage" / "jobs"

# Rate limits per plan (requests per minute)
RATE_LIMITS = {
    "free": 10,
    "pro": 100,
    "enterprise": 1000,
}


class ModelRegistry:
    """
    Tracks deployed models available for inference.
    Thread-safe registry mapping model_id -> metadata.
    """

    def __init__(self):
        self._models = {}
        self._lock = threading.Lock()

    def register(self, model_id, path, status="loading"):
        """Register a model in the registry."""
        with self._lock:
            self._models[model_id] = {
                "model_id": model_id,
                "path": str(path),
                "status": status,
                "loaded_at": time.time(),
            }

    def update_status(self, model_id, status):
        """Update the status of a registered model."""
        with self._lock:
            if model_id in self._models:
                self._models[model_id]["status"] = status

    def unregister(self, model_id):
        """Remove a model from the registry."""
        with self._lock:
            return self._models.pop(model_id, None)

    def get(self, model_id):
        """Get metadata for a specific model."""
        with self._lock:
            return self._models.get(model_id)

    def list_all(self):
        """Return a list of all registered models."""
        with self._lock:
            return list(self._models.values())

    def is_deployed(self, model_id):
        """Check if a model is deployed and ready."""
        with self._lock:
            entry = self._models.get(model_id)
            return entry is not None and entry["status"] == "ready"


class InferenceEngine:
    """
    Loads a HuggingFace model and generates text.
    Each engine instance manages one model at a time.
    """

    def __init__(self):
        self.model = None
        self.tokenizer = None
        self.model_id = None
        self.device = None

    def load_model(self, model_id, model_path):
        """
        Load a model and tokenizer from the given path.

        :param model_id: Identifier for the model
        :param model_path: Local filesystem path to the model directory
        :raises RuntimeError: If transformers/torch are not available
        """
        if not TRANSFORMERS_AVAILABLE:
            raise RuntimeError("transformers library is not installed. Cannot load models for inference.")
        if not TORCH_AVAILABLE:
            raise RuntimeError("torch library is not installed. Cannot load models for inference.")

        model_path = str(model_path)
        print(f"[INFERENCE] Loading model '{model_id}' from {model_path}...", flush=True)

        self.tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
        if self.tokenizer.pad_token is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token

        # Determine device
        if torch.cuda.is_available():
            self.device = "cuda"
        else:
            self.device = "cpu"

        self.model = AutoModelForCausalLM.from_pretrained(
            model_path,
            torch_dtype=torch.float16 if self.device == "cuda" else torch.float32,
            device_map="auto" if self.device == "cuda" else None,
            trust_remote_code=True,
        )

        if self.device == "cpu":
            self.model = self.model.to(self.device)

        self.model.eval()
        self.model_id = model_id
        print(f"[INFERENCE] Model '{model_id}' loaded on {self.device}.", flush=True)

    def generate(self, prompt, max_tokens=256, temperature=0.7, top_p=0.9):
        """
        Generate text given a prompt string.

        :param prompt: The input text prompt
        :param max_tokens: Maximum number of new tokens to generate
        :param temperature: Sampling temperature (0.0 = greedy)
        :param top_p: Nucleus sampling probability
        :returns: dict with 'text', 'prompt_tokens', 'completion_tokens'
        """
        if self.model is None or self.tokenizer is None:
            raise RuntimeError("No model loaded. Call load_model() first.")

        inputs = self.tokenizer(prompt, return_tensors="pt", truncation=True, max_length=2048)
        input_ids = inputs["input_ids"].to(self.model.device)
        attention_mask = inputs.get("attention_mask")
        if attention_mask is not None:
            attention_mask = attention_mask.to(self.model.device)

        prompt_token_count = input_ids.shape[1]

        # Build generation kwargs
        gen_kwargs = {
            "input_ids": input_ids,
            "max_new_tokens": max_tokens,
            "do_sample": temperature > 0,
            "top_p": top_p,
            "pad_token_id": self.tokenizer.pad_token_id,
        }
        if attention_mask is not None:
            gen_kwargs["attention_mask"] = attention_mask
        if temperature > 0:
            gen_kwargs["temperature"] = temperature

        t0 = time.time()
        with torch.no_grad():
            output_ids = self.model.generate(**gen_kwargs)
        latency = (time.time() - t0) * 1000  # ms

        # Decode only the newly generated tokens
        new_tokens = output_ids[0][prompt_token_count:]
        completion_text = self.tokenizer.decode(new_tokens, skip_special_tokens=True)
        completion_token_count = len(new_tokens)

        return {
            "text": completion_text,
            "prompt_tokens": prompt_token_count,
            "completion_tokens": completion_token_count,
            "latency": latency,
        }

    def generate_stream(self, prompt, max_tokens=256, temperature=0.7, top_p=0.9):
        """
        Generator that yields tokens as they are produced.
        Requires TextIteratorStreamer from transformers.
        Yields dicts: {"token": str, "prompt_tokens": int, "finish_reason": None|"stop"}
        """
        if not HAS_STREAMER:
            raise RuntimeError("TextIteratorStreamer not available. Update transformers.")
        if self.model is None or self.tokenizer is None:
            raise RuntimeError("No model loaded. Call load_model() first.")

        inputs = self.tokenizer(prompt, return_tensors="pt", truncation=True, max_length=2048)
        input_ids = inputs["input_ids"].to(self.model.device)
        attention_mask = inputs.get("attention_mask")
        if attention_mask is not None:
            attention_mask = attention_mask.to(self.model.device)

        prompt_token_count = input_ids.shape[1]

        streamer = TextIteratorStreamer(self.tokenizer, skip_prompt=True, skip_special_tokens=True)

        gen_kwargs = {
            "input_ids": input_ids,
            "max_new_tokens": max_tokens,
            "do_sample": temperature > 0,
            "top_p": top_p,
            "pad_token_id": self.tokenizer.pad_token_id,
            "streamer": streamer,
        }
        if attention_mask is not None:
            gen_kwargs["attention_mask"] = attention_mask
        if temperature > 0:
            gen_kwargs["temperature"] = temperature

        # Run generation in background thread
        gen_thread = threading.Thread(target=lambda: self.model.generate(**gen_kwargs), daemon=True)
        gen_thread.start()

        completion_tokens = 0
        for text in streamer:
            if text:
                completion_tokens += 1
                yield {"token": text, "prompt_tokens": prompt_token_count, "completion_tokens": completion_tokens, "finish_reason": None}

        # Final signal
        yield {"token": "", "prompt_tokens": prompt_token_count, "completion_tokens": completion_tokens, "finish_reason": "stop"}
        gen_thread.join(timeout=5)

    def unload(self):
        """Free model from memory."""
        model_id = self.model_id
        if self.model is not None:
            del self.model
            self.model = None
        if self.tokenizer is not None:
            del self.tokenizer
            self.tokenizer = None
        self.model_id = None
        self.device = None

        if TORCH_AVAILABLE and torch.cuda.is_available():
            torch.cuda.empty_cache()

        print(f"[INFERENCE] Model '{model_id}' unloaded.", flush=True)


# ---------------------------------------------------------------------------
# Rate limiter - simple in-memory sliding window per wallet_id
# ---------------------------------------------------------------------------
class _RateLimiter:
    """Simple in-memory sliding-window rate limiter."""

    def __init__(self):
        self._requests = {}  # wallet_id -> list of timestamps
        self._lock = threading.Lock()

    def is_allowed(self, wallet_id, limit_per_minute):
        """Return True if the request is within rate limits."""
        now = time.time()
        window_start = now - 60

        with self._lock:
            timestamps = self._requests.get(wallet_id, [])
            # Prune old entries
            timestamps = [t for t in timestamps if t > window_start]
            if len(timestamps) >= limit_per_minute:
                self._requests[wallet_id] = timestamps
                return False
            timestamps.append(now)
            self._requests[wallet_id] = timestamps
            return True


# Module-level singletons
_registry = ModelRegistry()
_engines = {}  # model_id -> InferenceEngine
_engines_lock = threading.Lock()
_rate_limiter = _RateLimiter()


def _format_messages_to_prompt(messages):
    """
    Convert an OpenAI-style messages list into a single prompt string.
    Uses a simple ChatML-like format.
    """
    parts = []
    for msg in messages:
        role = msg.get("role", "user")
        content = msg.get("content", "")
        if role == "system":
            parts.append(f"<|system|>\n{content}")
        elif role == "user":
            parts.append(f"<|user|>\n{content}")
        elif role == "assistant":
            parts.append(f"<|assistant|>\n{content}")
    # Signal the model to produce an assistant turn
    parts.append("<|assistant|>\n")
    return "\n".join(parts)


def _get_user_plan(db, wallet_id):
    """
    Retrieve the user's plan from the database.
    Falls back to 'free' if not found.
    """
    try:
        user = db.get_user_by_wallet(wallet_id)
        if user:
            return user.get("plan", "free") or "free"
    except Exception as e:
        print(f"[INFERENCE] Error fetching user plan: {e}", flush=True)
    return "free"


# ---------------------------------------------------------------------------
# Flask route initializer
# ---------------------------------------------------------------------------

def init_inference_routes(app, db, ab_router=None):
    """
    Register inference-related Flask routes on the given app.

    :param app: Flask application instance
    :param db: ElysiumDB instance
    :param ab_router: Optional ABRouter for A/B test traffic splitting
    """
    from flask import request, jsonify, Response

    # ------------------------------------------------------------------
    # Helper: extract wallet_id from request (header or session)
    # ------------------------------------------------------------------
    def _get_wallet_id():
        """
        Attempt to identify the caller's wallet_id.
        Checks X-Wallet-Id header, then Authorization bearer token lookup,
        then falls back to session.
        """
        # Direct header
        wid = request.headers.get("X-Wallet-Id")
        if wid:
            return wid

        # API key auth
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            import hashlib
            raw_key = auth_header[7:].strip()
            key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
            try:
                key_row = db.get_api_key_by_hash(key_hash)
                if key_row:
                    return key_row.get("wallet_id")
            except Exception:
                pass

        # Flask session
        try:
            from flask import session
            return session.get("wallet_id")
        except Exception:
            pass

        return None

    # ------------------------------------------------------------------
    # POST /api/inference/<model_id>  -  Chat Completions (OpenAI compat)
    # ------------------------------------------------------------------
    @app.route("/api/inference/<model_id>", methods=["POST"])
    def inference_chat_completion(model_id):
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({"error": "Authentication required. Provide X-Wallet-Id header or Bearer token."}), 401

        # Rate limiting
        plan = _get_user_plan(db, wallet_id)
        limit = RATE_LIMITS.get(plan, RATE_LIMITS["free"])
        if not _rate_limiter.is_allowed(wallet_id, limit):
            return jsonify({
                "error": f"Rate limit exceeded. Your plan ({plan}) allows {limit} requests/minute.",
                "type": "rate_limit_exceeded",
            }), 429

        # A/B test traffic routing
        ab_variant = 'none'
        original_model_id = model_id
        if ab_router:
            try:
                routed_id, ab_variant = ab_router.route_request(int(model_id) if model_id.isdigit() else 0)
                if ab_variant != 'none' and routed_id:
                    model_id = str(routed_id)
            except Exception:
                pass

        # Check model is deployed
        if not _registry.is_deployed(model_id):
            return jsonify({"error": f"Model '{model_id}' is not deployed or not ready."}), 404

        # Parse request body
        body = request.get_json(silent=True) or {}
        messages = body.get("messages")
        if not messages or not isinstance(messages, list):
            return jsonify({"error": "Field 'messages' is required and must be a list."}), 400

        max_tokens = body.get("max_tokens", 256)
        temperature = body.get("temperature", 0.7)
        top_p = body.get("top_p", 0.9)
        stream = body.get("stream", False)

        # Build prompt from messages
        prompt = _format_messages_to_prompt(messages)

        # Run inference
        with _engines_lock:
            engine = _engines.get(model_id)
        if engine is None:
            return jsonify({"error": f"Engine for model '{model_id}' not found."}), 500

        # --- Streaming response ---
        if stream:
            if not HAS_STREAMER:
                return jsonify({"error": "Streaming is not supported (transformers too old)."}), 501

            completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"

            def generate_sse():
                t0 = time.time()
                try:
                    for chunk in engine.generate_stream(
                        prompt=prompt,
                        max_tokens=int(max_tokens),
                        temperature=float(temperature),
                        top_p=float(top_p),
                    ):
                        if chunk["finish_reason"] == "stop":
                            # Final chunk with usage
                            final = {
                                "id": completion_id,
                                "object": "chat.completion.chunk",
                                "created": int(time.time()),
                                "model": model_id,
                                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                                "usage": {
                                    "prompt_tokens": chunk["prompt_tokens"],
                                    "completion_tokens": chunk["completion_tokens"],
                                    "total_tokens": chunk["prompt_tokens"] + chunk["completion_tokens"],
                                },
                            }
                            yield f"data: {json.dumps(final)}\n\n"
                        else:
                            delta = {
                                "id": completion_id,
                                "object": "chat.completion.chunk",
                                "created": int(time.time()),
                                "model": model_id,
                                "choices": [{"index": 0, "delta": {"content": chunk["token"]}, "finish_reason": None}],
                            }
                            yield f"data: {json.dumps(delta)}\n\n"
                    yield "data: [DONE]\n\n"
                except Exception as e:
                    err = {"error": {"message": str(e)}}
                    yield f"data: {json.dumps(err)}\n\n"
                    yield "data: [DONE]\n\n"

            return Response(generate_sse(), mimetype="text/event-stream",
                            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

        # --- Non-streaming response ---
        try:
            result = engine.generate(
                prompt=prompt,
                max_tokens=int(max_tokens),
                temperature=float(temperature),
                top_p=float(top_p),
            )
        except Exception as e:
            # Record A/B test failure
            if ab_router and ab_variant != 'none':
                try:
                    ab_router.record_result(
                        model_id=int(model_id) if model_id.isdigit() else 0,
                        variant=ab_variant, latency=0, success=False,
                    )
                except Exception:
                    pass
            return jsonify({"error": f"Inference failed: {str(e)}"}), 500

        # Build OpenAI-compatible response
        completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
        total_tokens = result["prompt_tokens"] + result["completion_tokens"]
        response = {
            "id": completion_id,
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model_id,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": result["text"],
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": result["prompt_tokens"],
                "completion_tokens": result["completion_tokens"],
                "total_tokens": total_tokens,
            },
        }

        # Record A/B test result
        if ab_router and ab_variant != 'none':
            try:
                latency = result.get("latency", 0)
                ab_router.record_result(
                    model_id=int(model_id) if model_id.isdigit() else 0,
                    variant=ab_variant,
                    latency=latency,
                    success=True,
                    tokens=total_tokens,
                )
            except Exception:
                pass

        # Log to monitoring worker
        try:
            monitor = app.config.get('MONITOR_WORKER')
            if monitor:
                monitor.log_inference(
                    model_id=int(model_id) if model_id.isdigit() else 0,
                    input_features={'prompt_tokens': result["prompt_tokens"]},
                    output={
                        'confidence': result.get("confidence", 0),
                        'latency': result.get("latency", 0),
                        'tokens': total_tokens,
                    },
                )
        except Exception:
            pass

        return jsonify(response), 200

    # ------------------------------------------------------------------
    # POST /api/jobs/<job_id>/deploy  -  Deploy a trained model
    # ------------------------------------------------------------------
    @app.route("/api/jobs/<job_id>/deploy", methods=["POST"])
    def deploy_model(job_id):
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({"error": "Authentication required."}), 401

        # Look up the job in the database
        job = db.get_client_job(job_id)
        if not job:
            return jsonify({"error": f"Job '{job_id}' not found."}), 404

        # Verify ownership
        if job.get("wallet_id") != wallet_id:
            return jsonify({"error": "You do not own this job."}), 403

        if job.get("status") != "COMPLETED":
            return jsonify({"error": f"Job is not completed (status: {job.get('status')}). Only completed jobs can be deployed."}), 400

        # Determine model path
        output_path = job.get("output_path")
        if output_path and os.path.isdir(output_path):
            model_path = output_path
        else:
            # Fallback: look in the standard storage directory
            model_path = str(ELYSIUM_STORAGE_DIR / job_id / "output")
            if not os.path.isdir(model_path):
                model_path = str(ELYSIUM_STORAGE_DIR / job_id)

        if not os.path.isdir(model_path):
            return jsonify({"error": f"Model artifacts not found at expected path for job '{job_id}'."}), 404

        # Use job_id as model_id for inference
        model_id = job_id

        # Check if already deployed
        if _registry.is_deployed(model_id):
            return jsonify({"error": f"Model '{model_id}' is already deployed."}), 409

        if not TRANSFORMERS_AVAILABLE or not TORCH_AVAILABLE:
            return jsonify({"error": "torch/transformers not available on this server. Cannot load models."}), 503

        # Register as loading
        _registry.register(model_id, model_path, status="loading")

        # Load in a background thread to avoid blocking
        def _load():
            try:
                engine = InferenceEngine()
                engine.load_model(model_id, model_path)
                with _engines_lock:
                    _engines[model_id] = engine
                _registry.update_status(model_id, "ready")
                print(f"[INFERENCE] Model '{model_id}' deployed successfully.", flush=True)
            except Exception as e:
                print(f"[INFERENCE] Failed to deploy model '{model_id}': {e}", flush=True)
                _registry.update_status(model_id, f"error: {str(e)[:200]}")

        loader_thread = threading.Thread(target=_load, daemon=True)
        loader_thread.start()

        return jsonify({
            "message": f"Deploying model '{model_id}'. It will be available shortly.",
            "model_id": model_id,
            "status": "loading",
            "path": model_path,
        }), 202

    # ------------------------------------------------------------------
    # GET /api/inference/models  -  List deployed models
    # ------------------------------------------------------------------
    @app.route("/api/inference/models", methods=["GET"])
    def list_deployed_models():
        models = _registry.list_all()
        # Convert loaded_at to ISO string for readability
        for m in models:
            m["loaded_at_iso"] = datetime.fromtimestamp(m["loaded_at"]).isoformat()
        return jsonify({"models": models, "count": len(models)}), 200

    # ------------------------------------------------------------------
    # DELETE /api/inference/<model_id>  -  Undeploy a model
    # ------------------------------------------------------------------
    @app.route("/api/inference/<model_id>", methods=["DELETE"])
    def undeploy_model(model_id):
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({"error": "Authentication required."}), 401

        entry = _registry.get(model_id)
        if not entry:
            return jsonify({"error": f"Model '{model_id}' is not deployed."}), 404

        # Unload engine
        with _engines_lock:
            engine = _engines.pop(model_id, None)
        if engine:
            try:
                engine.unload()
            except Exception as e:
                print(f"[INFERENCE] Error unloading engine for '{model_id}': {e}", flush=True)

        _registry.unregister(model_id)

        return jsonify({
            "message": f"Model '{model_id}' has been undeployed.",
            "model_id": model_id,
        }), 200

    print("[INFERENCE] Routes registered: /api/inference/<model_id>, /api/jobs/<job_id>/deploy, /api/inference/models", flush=True)
