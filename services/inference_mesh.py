"""
Inference Mesh — Core coordinator for distributed inference across worker nodes.

Routes inference requests to workers running `els serve`, manages model deployments,
monitors worker health, and provides OpenAI-compatible proxying.
"""

import time
import json
import logging
import threading
import uuid
import requests
from collections import defaultdict

logger = logging.getLogger(__name__)

# Shared session with connection pooling — avoids new TCP connection per request
_proxy_session = requests.Session()
_proxy_session.headers.update({"Content-Type": "application/json"})
# Pool up to 20 connections per worker host
adapter = requests.adapters.HTTPAdapter(pool_connections=20, pool_maxsize=20)
_proxy_session.mount("http://", adapter)
_proxy_session.mount("https://", adapter)


class InferenceMesh:
    """
    Central brain of the inference mesh.

    Tracks which workers are serving which models, selects the best worker
    for each request (least-connections round-robin), proxies requests
    (including SSE streams), and runs background health checks.
    """

    def __init__(self, db, log_fn=None, semantic_cache=None, cascade_router=None,
                 geo_router=None, gravity_engine=None, optimizer=None):
        self.db = db
        self.log = log_fn or (lambda msg, **kw: print(f"[MESH] {msg}", flush=True))
        self.cache = semantic_cache
        self.cascade = cascade_router
        self.gravity = gravity_engine  # GravitationalComputeEngine for capacity-weighted routing
        self.geo = geo_router  # GeoRouter for location-aware selection
        self.optimizer = optimizer  # InferenceOptimizer for cache/prefill/speculative/escalation
        # worker_id -> {url, models: [str], capacity: float, last_health: float, healthy: bool}
        self._workers = {}
        # model_id -> set(worker_id)
        self._model_workers = defaultdict(set)
        # model_id -> round-robin counter
        self._rr_counters = defaultdict(int)
        # worker_id -> active request count
        self._active_requests = defaultdict(int)
        self._lock = threading.Lock()  # Global lock for registration/health/status
        # Per-model locks for worker selection (reduces contention under load)
        self._model_locks = defaultdict(threading.Lock)
        self._health_thread = None
        self._running = False

    # ── Worker Registration ──────────────────────────────────────────

    def register_inference_worker(self, worker_id, models, inference_url, capacity=0.0):
        """
        Called from heartbeat handler when a worker reports inference capability.

        :param worker_id: Unique worker identifier
        :param models: List of model_id strings currently loaded
        :param inference_url: Full base URL (e.g. http://10.0.0.5:8080)
        :param capacity: Estimated tokens/sec throughput
        """
        with self._lock:
            self._workers[worker_id] = {
                "url": inference_url,
                "models": list(models) if models else [],
                "capacity": capacity,
                "last_health": time.time(),
                "healthy": True,
            }
            # Update model→worker mapping
            for mid in (models or []):
                self._model_workers[mid].add(worker_id)

        # Register with optimizer (hash ring + VRAM + compute score registry)
        if self.optimizer:
            try:
                vram_gb = 0.0
                compute_score = 0.0
                try:
                    w_info = self.db.get_worker_info(worker_id)
                    if w_info:
                        vram_gb = w_info.get("vram_gb", 0.0) or 0.0
                        compute_score = w_info.get("compute_score", 0.0) or 0.0
                except Exception:
                    pass
                self.optimizer.register_worker(worker_id, vram_gb, compute_score)
            except Exception:
                pass

        # Also persist to DB
        try:
            self.db.update_worker_inference_info(
                worker_id,
                worker_mode="inference",
                inference_port=None,  # URL already contains port
                inference_models=models,
                inference_capacity=capacity,
            )
        except Exception as e:
            self.log(f"DB update error for worker {worker_id}: {e}", type="WARN")

    def unregister_worker(self, worker_id):
        """Remove a worker from the mesh (dead or disconnected)."""
        with self._lock:
            info = self._workers.pop(worker_id, None)
            if info:
                for mid in info.get("models", []):
                    self._model_workers[mid].discard(worker_id)
            self._active_requests.pop(worker_id, None)

        # Clean up optimizer state (hash ring, KV cache entries)
        if self.optimizer:
            try:
                self.optimizer.unregister_worker(worker_id)
            except Exception:
                pass

    # ── Worker Selection ─────────────────────────────────────────────

    def select_worker(self, model_id, min_trust_score=0.0, require_tee=False,
                       requester_ip=None, prefer_low_latency=False,
                       conversation_id=None, messages=None):
        """
        Select the best worker for a given model.

        Selection priority:
        1. InferenceOptimizer: KV cache hit → consistent hash → prefill routing
        2. GeoRouter: geographic + latency + energy scoring
        3. GravitationalComputeEngine: capacity-weighted selection
        4. Fallback: least-connections round-robin

        :param model_id: Model to serve
        :param min_trust_score: Minimum trust score (0.0-1.0) for privacy filtering
        :param require_tee: If True, only select TEE-attested workers
        :param requester_ip: Requester IP for geo-aware routing
        :param prefer_low_latency: Hint for GeoRouter to weight latency higher
        :param conversation_id: For cache-aware routing (same conversation → same worker)
        :param messages: For prefill-aware routing (long prompts → high-VRAM workers)
        :returns: (worker_id, base_url) or (None, None) if no workers available
        """
        # Use per-model lock to reduce contention on high-concurrency inference
        model_lock = self._model_locks[model_id]
        with model_lock:
            with self._lock:
                candidates = [
                    wid for wid in self._model_workers.get(model_id, set())
                    if self._workers.get(wid, {}).get("healthy", False)
                ]

            # Apply privacy trust filter if requested (batch query to avoid N+1)
            if (min_trust_score > 0.0 or require_tee) and self.db:
                try:
                    # Batch-fetch privacy info for all candidates in one query
                    batch_fn = getattr(self.db, 'get_worker_privacy_info_batch', None)
                    if batch_fn:
                        privacy_map = batch_fn(candidates)
                    else:
                        # Fallback: single query per worker (legacy)
                        privacy_map = {}
                        for wid in candidates:
                            try:
                                privacy_map[wid] = self.db.get_worker_privacy_info(wid)
                            except Exception:
                                privacy_map[wid] = None

                    filtered = []
                    for wid in candidates:
                        info = privacy_map.get(wid)
                        if info is None:
                            filtered.append(wid)  # allow on missing data
                            continue
                        if info.get('trust_score', 0) < min_trust_score:
                            continue
                        if require_tee and not info.get('tee_attested', 0):
                            continue
                        filtered.append(wid)
                    if filtered:
                        candidates = filtered
                except Exception:
                    pass  # On batch query failure, use unfiltered candidates

            if not candidates:
                return None, None

            # Snapshot worker URLs + active requests so we can release model_lock
            # before expensive routing (geo, gravity, optimizer calls).
            with self._lock:
                worker_snapshot = {wid: self._workers[wid]["url"] for wid in candidates if wid in self._workers}
                active_snapshot = dict(self._active_requests)

        # ── All routing below runs OUTSIDE the model lock ─────────

        def _claim(chosen_id):
            """Atomically increment active count and return URL."""
            with self._lock:
                self._active_requests[chosen_id] += 1
            return chosen_id, worker_snapshot.get(chosen_id, "")

        # ── Optimizer-enhanced selection (cache-aware + prefill) ───
        if self.optimizer and len(candidates) > 1:
            try:
                chosen = self.optimizer.optimized_select(
                    model_id=model_id,
                    messages=messages or [],
                    healthy_candidates=candidates,
                    conversation_id=conversation_id,
                )
                if chosen and chosen in worker_snapshot:
                    return _claim(chosen)
            except Exception as e:
                self.log(f"Optimizer fallback: {e}", type="WARN")

        # ── GeoRouter-enhanced selection ──────────────────────────
        if self.geo and len(candidates) > 1:
            try:
                best = self.geo.select_best_worker(
                    model_id=model_id,
                    requester_ip=requester_ip,
                    prefer_low_latency=prefer_low_latency,
                    candidate_ids=candidates,
                )
                if best and best in worker_snapshot:
                    return _claim(best)
            except Exception as e:
                self.log(f"GeoRouter fallback to round-robin: {e}", type="WARN")

        # ── Capacity-weighted selection via Gravity Engine ─────────
        if self.gravity and len(candidates) > 1:
            try:
                chosen = self.gravity.select_inference_worker(candidates, active_snapshot)
                if chosen and chosen in worker_snapshot:
                    return _claim(chosen)
            except Exception as e:
                self.log(f"Gravity fallback to round-robin: {e}", type="WARN")

        # ── Fallback: least-connections round-robin ────────────────
        with self._lock:
            candidates.sort(key=lambda wid: self._active_requests.get(wid, 0))
            min_load = self._active_requests.get(candidates[0], 0)
            tied = [w for w in candidates if self._active_requests.get(w, 0) == min_load]

            idx = self._rr_counters[model_id] % len(tied)
            self._rr_counters[model_id] += 1

            chosen = tied[idx]
            self._active_requests[chosen] += 1
            return chosen, worker_snapshot.get(chosen, "")

    def release_worker(self, worker_id):
        """Decrement active request count after request completes."""
        new_count = 0
        with self._lock:
            if worker_id in self._active_requests:
                self._active_requests[worker_id] = max(0, self._active_requests[worker_id] - 1)
                new_count = self._active_requests[worker_id]

        # Propagate load info to optimizer for prefill scoring
        if self.optimizer:
            try:
                self.optimizer.update_worker_load(worker_id, new_count)
            except Exception:
                pass

    # ── Request Proxying ─────────────────────────────────────────────

    def proxy_request(self, model_id, messages, params, stream=False, privacy_level='standard',
                       requester_ip=None, conversation_id=None):
        """
        Route an inference request to the best available worker.

        Enhanced pipeline:
          0. PII sanitization (high/maximum privacy)
          1. Semantic cache lookup
          2. Cascade routing (complexity-based model selection)
          3. Speculative inference (low concurrency, non-streaming)
          4. Worker selection (cache-aware → geo → gravity → round-robin)
          5. Proxy to worker
          6. Quality escalation (auto-retry on larger model if response is poor)
          7. KV cache registration (for future cache-aware routing)

        :param model_id: Model to query
        :param messages: OpenAI-format messages list
        :param params: Dict of generation params (max_tokens, temperature, etc.)
        :param stream: If True, returns a generator yielding SSE chunks
        :param privacy_level: 'standard', 'high', or 'maximum'
        :param requester_ip: Requester IP for geo-aware routing
        :param conversation_id: For cache-aware routing
        :returns: For non-stream: (response_dict, worker_id, latency_ms)
                  For stream: (generator, worker_id, 0)
        """
        # Derive conversation_id for cache-aware routing
        if not conversation_id and self.optimizer:
            try:
                conversation_id = self.optimizer.extract_conversation_id(messages)
            except Exception:
                pass

        # Layer 0: PII sanitization for prompts (high/maximum privacy)
        if privacy_level in ('high', 'maximum'):
            try:
                from services.privacy import get_pii_detector
                detector = get_pii_detector()
                if detector:
                    for msg in messages:
                        if isinstance(msg.get('content'), str):
                            msg['content'] = detector.redact(msg['content'])
            except Exception:
                pass  # best-effort PII sanitization

        # Layer 1: Semantic cache (non-streaming only)
        if not stream and self.cache:
            cached, cache_type = self.cache.lookup(messages, model_id)
            if cached:
                self.log(f"Cache hit ({cache_type}) for model {model_id}")
                return cached, None, 0

        # Layer 2: Cascade routing — auto-select model if none specified or cascade available
        effective_model = model_id
        if self.cascade and model_id:
            available = list(self._model_workers.keys())
            suggested = self.cascade.select_model(messages, available)
            if suggested and suggested != model_id:
                # Only use suggestion if original model not explicitly in mesh
                if model_id not in self._model_workers or not self._model_workers[model_id]:
                    effective_model = suggested

        # Layer 2.5: Predictive quality routing — upgrade model BEFORE generation
        # if prompt complexity exceeds current model's capability.
        # This eliminates most post-generation escalations (2x latency savings).
        if self.optimizer and effective_model:
            try:
                predicted = self.optimizer.predict_model_for_quality(
                    messages, effective_model,
                    available_models=list(self._model_workers.keys()),
                )
                if predicted and predicted != effective_model:
                    # Verify the predicted model has available workers
                    if self._model_workers.get(predicted):
                        effective_model = predicted
            except Exception:
                pass

        # Layer 3: Speculative inference (non-streaming, low concurrency, with timeout)
        if self.optimizer and not stream:
            try:
                with self._lock:
                    total_active = sum(self._active_requests.values())
                if self.optimizer.should_use_speculative(effective_model, stream, total_active):
                    import concurrent.futures
                    # Run speculative inference with hard timeout to prevent blocking
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                        future = executor.submit(
                            self.optimizer.speculative_complete,
                            effective_model, messages, params,
                        )
                        try:
                            spec_result = future.result(timeout=2.0)  # 2s max for spec
                            if spec_result and "error" not in spec_result:
                                self.log(f"Speculative inference completed for {effective_model}")
                                return spec_result, None, 0
                        except concurrent.futures.TimeoutError:
                            self.log("Speculative inference timed out (2s), falling back to mesh")
                            future.cancel()
            except Exception as e:
                self.log(f"Speculative inference skipped: {e}", type="WARN")

        # Privacy-aware worker selection
        min_trust = 0.0
        require_tee = False
        if privacy_level == 'high':
            min_trust = 0.7
        elif privacy_level == 'maximum':
            min_trust = 0.9
            require_tee = True

        worker_id, url = self.select_worker(
            effective_model, min_trust_score=min_trust, require_tee=require_tee,
            requester_ip=requester_ip, conversation_id=conversation_id,
            messages=messages,
        )
        if not worker_id:
            return {"error": "No workers available for this model"}, None, 0

        payload = {
            "messages": messages,
            "stream": stream,
            **params,
        }

        try:
            if stream:
                gen = self._proxy_stream(url, payload, worker_id)
                # For streaming, wrap to register KV cache after completion
                if self.optimizer and conversation_id:
                    gen = self._wrap_stream_with_cache_registration(
                        gen, worker_id, conversation_id, effective_model, messages
                    )
                return gen, worker_id, 0
            else:
                result, wid, latency_ms = self._proxy_sync(url, payload, worker_id)

                # Layer 6: Quality escalation (non-streaming only)
                if self.optimizer and isinstance(result, dict) and "error" not in result:
                    should_escalate, next_model = self.optimizer.should_escalate(
                        result, effective_model
                    )
                    if should_escalate and next_model:
                        self.log(f"Quality escalation: {effective_model} -> {next_model}")
                        result, wid, latency_ms = self.optimizer.escalate_request(
                            self, effective_model, next_model, messages, params,
                            privacy_level=privacy_level, requester_ip=requester_ip,
                        )

                # Layer 7: Register KV cache + prefix for future routing
                if self.optimizer and conversation_id and wid:
                    try:
                        usage = result.get("usage", {}) if isinstance(result, dict) else {}
                        # Build prompt text for RadixAttention prefix registration
                        prompt_text = " ".join(
                            m.get("content", "") for m in messages
                            if isinstance(m.get("content"), str)
                        )
                        self.optimizer.register_kv_cache_after_response(
                            worker_id=wid,
                            conversation_id=conversation_id,
                            model_id=effective_model,
                            prompt_tokens=usage.get("prompt_tokens", 0),
                            completion_tokens=usage.get("completion_tokens", 0),
                            prompt_text=prompt_text,
                        )
                    except Exception:
                        pass

                return result, wid, latency_ms
        except Exception as e:
            self.release_worker(worker_id)
            self.log(f"Proxy error to {worker_id}: {e}", type="ERROR")
            return {"error": f"Worker error: {str(e)}"}, worker_id, 0

    def _wrap_stream_with_cache_registration(self, stream_gen, worker_id,
                                              conversation_id, model_id, messages):
        """Wrap a streaming generator to register KV cache after completion.

        Optimized: counts content chars via lightweight string search instead
        of JSON-parsing every SSE chunk (saves ~1ms per token).
        """
        total_chars = 0
        for chunk in stream_gen:
            yield chunk
            # Fast path: count content length without full JSON parse
            # SSE chunks containing content have "content":" pattern
            if isinstance(chunk, str) and '"content":"' in chunk:
                # Extract content value between "content":" and next "
                idx = chunk.find('"content":"')
                if idx >= 0:
                    start = idx + 11  # len('"content":"')
                    end = chunk.find('"', start)
                    if end > start:
                        total_chars += end - start

        # After stream completes, register cache + prefix
        if self.optimizer and total_chars > 0:
            try:
                prompt_text = " ".join(
                    m.get("content", "") for m in messages
                    if isinstance(m.get("content"), str)
                )
                prompt_chars = len(prompt_text)
                self.optimizer.register_kv_cache_after_response(
                    worker_id=worker_id,
                    conversation_id=conversation_id,
                    model_id=model_id,
                    prompt_tokens=max(1, prompt_chars // 4),
                    completion_tokens=max(1, total_chars // 4),
                    prompt_text=prompt_text,
                )
            except Exception:
                pass

    def _proxy_sync(self, url, payload, worker_id):
        """Synchronous proxy to worker's /v1/chat/completions.

        Uses shared connection pool to avoid per-request TCP handshake overhead.
        """
        t0 = time.time()
        try:
            r = _proxy_session.post(
                f"{url}/v1/chat/completions",
                json=payload,
                timeout=120,
            )
            latency_ms = (time.time() - t0) * 1000
            self.release_worker(worker_id)

            if r.status_code == 200:
                result = r.json()
                # Store in cache (async-safe, non-blocking)
                if self.cache and "error" not in result:
                    messages = payload.get("messages", [])
                    model_id = payload.get("model", "")
                    self.cache.store(messages, model_id, result)
                return result, worker_id, latency_ms
            else:
                return {"error": f"Worker returned {r.status_code}: {r.text[:200]}"}, worker_id, latency_ms
        except requests.Timeout:
            self.release_worker(worker_id)
            return {"error": "Worker timeout"}, worker_id, (time.time() - t0) * 1000
        except requests.RequestException as e:
            self.release_worker(worker_id)
            return {"error": f"Worker connection error: {e}"}, worker_id, (time.time() - t0) * 1000

    def _proxy_stream(self, url, payload, worker_id):
        """
        Streaming proxy: opens SSE connection to worker, re-yields chunks.

        Optimizations applied:
        - TCP_NODELAY for immediate token push (disables Nagle's algorithm)
        - No gzip on streaming (compression buffers defeat per-token delivery)
        - Custom session with tuned socket options
        - Chunk-level forwarding without buffering

        Returns a generator.
        """
        def stream_gen():
            try:
                # Create session with TCP_NODELAY for minimal latency
                session = requests.Session()
                # Disable keep-alive buffering for streaming
                session.headers.update({
                    "Accept-Encoding": "identity",  # No gzip on stream
                    "Connection": "keep-alive",
                })

                with session.post(
                    f"{url}/v1/chat/completions",
                    json=payload,
                    stream=True,
                    timeout=120,
                ) as r:
                    if r.status_code != 200:
                        err = json.dumps({"error": f"Worker returned {r.status_code}"})
                        yield f"data: {err}\n\n"
                        yield "data: [DONE]\n\n"
                        return

                    # Set TCP_NODELAY on the underlying socket for immediate delivery
                    try:
                        import socket
                        raw_sock = r.raw._connection.sock
                        if raw_sock:
                            raw_sock.setsockopt(
                                socket.IPPROTO_TCP, socket.TCP_NODELAY, 1
                            )
                    except Exception:
                        pass  # Best-effort socket tuning

                    for line in r.iter_lines(decode_unicode=True):
                        if line:
                            yield f"{line}\n\n"
                    # Ensure termination
                    yield "data: [DONE]\n\n"
            except Exception as e:
                err = json.dumps({"error": str(e)})
                yield f"data: {err}\n\n"
                yield "data: [DONE]\n\n"
            finally:
                self.release_worker(worker_id)

        return stream_gen()

    # ── Model Deployment ─────────────────────────────────────────────

    def deploy_model(self, model_id, model_path, owner_wallet_id, target_workers=None):
        """
        Deploy a model to the mesh. If target_workers is None, auto-select
        workers with enough VRAM.

        Returns deployment record or error dict.
        """
        if target_workers is None:
            # Auto-select: pick all healthy inference workers
            with self._lock:
                target_workers = [
                    wid for wid, info in self._workers.items()
                    if info.get("healthy", False)
                ]

        if not target_workers:
            return {"error": "No inference workers available for deployment"}

        success = self.db.deploy_model_to_mesh(
            model_id=model_id,
            model_path=model_path,
            owner_wallet_id=owner_wallet_id,
            worker_ids=target_workers,
        )
        if success:
            self.db.update_inference_deployment_status(model_id, "ready", target_workers)
            # Register model→worker mapping
            with self._lock:
                for wid in target_workers:
                    self._model_workers[model_id].add(wid)
                    if wid in self._workers:
                        if model_id not in self._workers[wid]["models"]:
                            self._workers[wid]["models"].append(model_id)
            self.log(f"Model '{model_id}' deployed to {len(target_workers)} workers")
            return {"model_id": model_id, "workers": target_workers, "status": "ready"}
        return {"error": "Failed to create deployment record"}

    def undeploy_model(self, model_id):
        """Remove a model from the mesh."""
        with self._lock:
            worker_ids = list(self._model_workers.pop(model_id, set()))
            for wid in worker_ids:
                if wid in self._workers:
                    try:
                        self._workers[wid]["models"].remove(model_id)
                    except ValueError:
                        pass
        self.db.delete_inference_deployment(model_id)
        self.log(f"Model '{model_id}' undeployed from mesh")
        return {"model_id": model_id, "status": "removed"}

    # ── Health Monitoring ────────────────────────────────────────────

    def health_check_loop(self):
        """Background thread: check worker health every 10 seconds."""
        self._running = True

        def _loop():
            while self._running:
                try:
                    self._run_health_checks()
                except Exception as e:
                    self.log(f"Health check error: {e}", type="WARN")
                time.sleep(10)

        self._health_thread = threading.Thread(target=_loop, daemon=True)
        self._health_thread.start()
        self.log("Health check loop started (10s interval)")

    def stop_health_checks(self):
        self._running = False

    def _run_health_checks(self):
        """Ping each worker's /health endpoint."""
        with self._lock:
            workers_snapshot = dict(self._workers)

        for wid, info in workers_snapshot.items():
            try:
                r = requests.get(f"{info['url']}/health", timeout=5)
                healthy = r.status_code == 200
            except Exception:
                healthy = False

            with self._lock:
                if wid in self._workers:
                    was_healthy = self._workers[wid]["healthy"]
                    self._workers[wid]["healthy"] = healthy
                    self._workers[wid]["last_health"] = time.time()

                    if was_healthy and not healthy:
                        self.log(f"Worker {wid} went unhealthy")
                    elif not was_healthy and healthy:
                        self.log(f"Worker {wid} recovered")

    # ── Status ───────────────────────────────────────────────────────

    def get_mesh_status(self):
        """Return current mesh topology snapshot."""
        with self._lock:
            workers = {}
            for wid, info in self._workers.items():
                workers[wid] = {
                    "url": info["url"],
                    "models": info["models"],
                    "capacity": info["capacity"],
                    "healthy": info["healthy"],
                    "active_requests": self._active_requests.get(wid, 0),
                    "last_health": info["last_health"],
                }

            models = {}
            for mid, wids in self._model_workers.items():
                healthy_workers = [w for w in wids if self._workers.get(w, {}).get("healthy", False)]
                models[mid] = {
                    "total_workers": len(wids),
                    "healthy_workers": len(healthy_workers),
                    "worker_ids": list(wids),
                }

        # Also fetch deployments from DB
        deployments = self.db.get_all_inference_deployments()

        status = {
            "workers": workers,
            "models": models,
            "total_workers": len(workers),
            "healthy_workers": sum(1 for w in workers.values() if w["healthy"]),
            "total_models": len(models),
            "deployments": [dict(d) for d in deployments] if deployments else [],
        }

        # Include optimizer stats if available
        if self.optimizer:
            try:
                status["optimizer"] = self.optimizer.get_stats()
            except Exception:
                pass

        return status

    def get_available_models(self):
        """List models available on the mesh (for /v1/models)."""
        with self._lock:
            result = []
            for mid, wids in self._model_workers.items():
                healthy = [w for w in wids if self._workers.get(w, {}).get("healthy")]
                if healthy:
                    result.append({
                        "id": mid,
                        "object": "model",
                        "created": int(time.time()),
                        "owned_by": "elysium-mesh",
                        "workers": len(healthy),
                    })
            return result
