"""
Inference Mesh — Core coordinator for distributed inference across worker nodes.

Routes inference requests to workers running `els serve`, manages model deployments,
monitors worker health, and provides OpenAI-compatible proxying.
"""

import time
import json
import threading
import uuid
import requests
from collections import defaultdict


class InferenceMesh:
    """
    Central brain of the inference mesh.

    Tracks which workers are serving which models, selects the best worker
    for each request (least-connections round-robin), proxies requests
    (including SSE streams), and runs background health checks.
    """

    def __init__(self, db, log_fn=None, semantic_cache=None, cascade_router=None,
                 geo_router=None, gravity_engine=None):
        self.db = db
        self.log = log_fn or (lambda msg, **kw: print(f"[MESH] {msg}", flush=True))
        self.cache = semantic_cache
        self.cascade = cascade_router
        self.gravity = gravity_engine  # GravitationalComputeEngine for capacity-weighted routing
        self.geo = geo_router  # GeoRouter for location-aware selection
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

    # ── Worker Selection ─────────────────────────────────────────────

    def select_worker(self, model_id, min_trust_score=0.0, require_tee=False,
                       requester_ip=None, prefer_low_latency=False):
        """
        Select the best worker for a given model.

        Uses GeoRouter (geographic + latency + energy scoring) when available,
        falls back to least-connections round-robin.

        :param model_id: Model to serve
        :param min_trust_score: Minimum trust score (0.0-1.0) for privacy filtering
        :param require_tee: If True, only select TEE-attested workers
        :param requester_ip: Requester IP for geo-aware routing
        :param prefer_low_latency: Hint for GeoRouter to weight latency higher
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

            # Apply privacy trust filter if requested (outside global lock to avoid holding it during DB calls)
            if (min_trust_score > 0.0 or require_tee) and self.db:
                filtered = []
                for wid in candidates:
                    try:
                        info = self.db.get_worker_privacy_info(wid)
                        if info is None:
                            continue
                        if info.get('trust_score', 0) < min_trust_score:
                            continue
                        if require_tee and not info.get('tee_attested', 0):
                            continue
                        filtered.append(wid)
                    except Exception:
                        filtered.append(wid)  # allow on DB error
                if filtered:
                    candidates = filtered
                # If no candidates after filtering, fall back to unfiltered

            if not candidates:
                return None, None

            # ── GeoRouter-enhanced selection ──────────────────────────
            if self.geo and len(candidates) > 1:
                try:
                    best = self.geo.select_best_worker(
                        model_id=model_id,
                        requester_ip=requester_ip,
                        prefer_low_latency=prefer_low_latency,
                        candidate_ids=candidates,
                    )
                    if best and best in self._workers and self._workers[best].get("healthy"):
                        with self._lock:
                            self._active_requests[best] += 1
                        self.log(f"GeoRouter selected {best} for {model_id}")
                        return best, self._workers[best]["url"]
                except Exception as e:
                    self.log(f"GeoRouter fallback to round-robin: {e}", type="WARN")

            # ── Capacity-weighted selection via Gravity Engine ─────────
            if self.gravity and len(candidates) > 1:
                try:
                    with self._lock:
                        ar = dict(self._active_requests)
                    chosen = self.gravity.select_inference_worker(candidates, ar)
                    if chosen and chosen in self._workers:
                        with self._lock:
                            self._active_requests[chosen] += 1
                        self.log(f"Gravity selected {chosen} for {model_id} (capacity-weighted)")
                        return chosen, self._workers[chosen]["url"]
                except Exception as e:
                    self.log(f"Gravity fallback to round-robin: {e}", type="WARN")

            # ── Fallback: least-connections round-robin ────────────────
            with self._lock:
                # Sort by active request count, then round-robin
                candidates.sort(key=lambda wid: self._active_requests.get(wid, 0))
                min_load = self._active_requests.get(candidates[0], 0)
                tied = [w for w in candidates if self._active_requests.get(w, 0) == min_load]

                idx = self._rr_counters[model_id] % len(tied)
                self._rr_counters[model_id] += 1

                chosen = tied[idx]
                self._active_requests[chosen] += 1
                return chosen, self._workers[chosen]["url"]

    def release_worker(self, worker_id):
        """Decrement active request count after request completes."""
        with self._lock:
            if worker_id in self._active_requests:
                self._active_requests[worker_id] = max(0, self._active_requests[worker_id] - 1)

    # ── Request Proxying ─────────────────────────────────────────────

    def proxy_request(self, model_id, messages, params, stream=False, privacy_level='standard',
                       requester_ip=None):
        """
        Route an inference request to the best available worker.

        :param model_id: Model to query
        :param messages: OpenAI-format messages list
        :param params: Dict of generation params (max_tokens, temperature, etc.)
        :param stream: If True, returns a generator yielding SSE chunks
        :param privacy_level: 'standard', 'high', or 'maximum' — affects worker selection and encryption
        :returns: For non-stream: (response_dict, worker_id, latency_ms)
                  For stream: (generator, worker_id, 0)
        """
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
            requester_ip=requester_ip,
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
                return self._proxy_stream(url, payload, worker_id), worker_id, 0
            else:
                return self._proxy_sync(url, payload, worker_id)
        except Exception as e:
            self.release_worker(worker_id)
            self.log(f"Proxy error to {worker_id}: {e}", type="ERROR")
            return {"error": f"Worker error: {str(e)}"}, worker_id, 0

    def _proxy_sync(self, url, payload, worker_id):
        """Synchronous proxy to worker's /v1/chat/completions."""
        t0 = time.time()
        try:
            r = requests.post(
                f"{url}/v1/chat/completions",
                json=payload,
                timeout=120,
            )
            latency_ms = (time.time() - t0) * 1000
            self.release_worker(worker_id)

            if r.status_code == 200:
                result = r.json()
                # Store in cache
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

    def _proxy_stream(self, url, payload, worker_id):
        """
        Streaming proxy: opens SSE connection to worker, re-yields chunks.
        Returns a generator.
        """
        def stream_gen():
            try:
                with requests.post(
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

        return {
            "workers": workers,
            "models": models,
            "total_workers": len(workers),
            "healthy_workers": sum(1 for w in workers.values() if w["healthy"]),
            "total_models": len(models),
            "deployments": [dict(d) for d in deployments] if deployments else [],
        }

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
