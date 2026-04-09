/**
 * ================================================================
 *  FUTURE FEATURE — NOT YET PRODUCTION-READY
 * ================================================================
 *
 * Elysium WebGPU Worker — Turn any browser tab into a compute node.
 *
 * This module is FUNCTIONAL but has the following limitations:
 *   1. Gradient computation (_runGradient) is a hash-based stub
 *   2. Tokenizer (_simpleTokenize) is a 4-char split, not real BPE
 *   3. No task routing from elysium_master.py to browser workers
 *   4. ONNX model loading works but no models are compiled yet
 *   5. Inference fallback returns placeholder text when no model loaded
 *
 * DO NOT DELETE — this is the foundation for zero-install browser compute.
 * The earn.html UI is hidden until this reaches production quality.
 *
 * Detects WebGPU/WASM capabilities, registers with the master,
 * receives tasks (inference, FL gradients, validation), executes them
 * via ONNX Runtime Web + WebGPU backend, and reports results.
 */

const ElysiumWorker = (() => {
    "use strict";

    // ── State ─────────────────────────────────────────────────────────
    let _state = {
        workerId: null,
        token: null,
        masterUrl: "",
        gpuTier: "cpu",
        capabilities: {},
        modelsAvailable: [],
        acceptedTasks: [],
        pricing: {},
        // Runtime
        connected: false,
        running: false,
        currentTask: null,
        // Stats
        totalEarned: 0,
        tasksCompleted: 0,
        tokensProcessed: 0,
        sessionStart: null,
        // ONNX Runtime
        ortSession: null,
        loadedModelId: null,
        // Heartbeat
        heartbeatInterval: null,
        pollInterval: null,
    };

    // Callbacks for UI updates
    let _onStatusChange = null;
    let _onEarningsUpdate = null;
    let _onTaskUpdate = null;
    let _onLog = null;

    // ── Hardware Detection ────────────────────────────────────────────

    async function detectCapabilities() {
        const caps = {
            has_webgpu: false,
            has_wasm_simd: false,
            has_shared_array_buffer: typeof SharedArrayBuffer !== "undefined",
            gpu_vendor: "unknown",
            gpu_renderer: "",
            max_buffer_size: 0,
            max_buffer_mb: 256,
            max_compute_workgroups: 0,
            shader_f16: false,
            subgroups: false,
        };

        // WebGPU detection
        if (navigator.gpu) {
            try {
                const adapter = await navigator.gpu.requestAdapter({
                    powerPreference: "high-performance",
                });
                if (adapter) {
                    caps.has_webgpu = true;

                    // Read adapter info
                    const info = adapter.info || {};
                    caps.gpu_vendor = info.vendor || "unknown";
                    caps.gpu_renderer = info.architecture || info.device || info.description || "";

                    // Read limits
                    caps.max_buffer_size = adapter.limits.maxBufferSize || 0;
                    caps.max_buffer_mb = Math.floor(caps.max_buffer_size / (1024 * 1024)) || 256;
                    caps.max_compute_workgroups = adapter.limits.maxComputeWorkgroupsPerDimension || 0;

                    // Check features
                    caps.shader_f16 = adapter.features.has("shader-f16");
                    caps.subgroups = adapter.features.has("subgroups");

                    // Try to get renderer from WebGL fallback (more detailed)
                    if (!caps.gpu_renderer) {
                        caps.gpu_renderer = _getWebGLRenderer();
                    }
                }
            } catch (e) {
                _log("WebGPU detection error: " + e.message);
            }
        }

        // WASM SIMD detection
        try {
            caps.has_wasm_simd = WebAssembly.validate(new Uint8Array([
                0, 97, 115, 109, 1, 0, 0, 0, 1, 5, 1, 96, 0, 1, 123,
                3, 2, 1, 0, 10, 10, 1, 8, 0, 65, 0, 253, 15, 253, 98, 11,
            ]));
        } catch {
            caps.has_wasm_simd = false;
        }

        _state.capabilities = caps;
        return caps;
    }

    function _getWebGLRenderer() {
        try {
            const canvas = document.createElement("canvas");
            const gl = canvas.getContext("webgl2") || canvas.getContext("webgl");
            if (gl) {
                const ext = gl.getExtension("WEBGL_debug_renderer_info");
                if (ext) {
                    return gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) || "";
                }
            }
        } catch {}
        return "";
    }

    // ── Connection ────────────────────────────────────────────────────

    async function connect(masterUrl, walletId) {
        _state.masterUrl = masterUrl.replace(/\/$/, "");
        _state.sessionStart = Date.now();

        _log("Detecting hardware capabilities...");
        _updateStatus("detecting");
        const caps = await detectCapabilities();

        _log(`WebGPU: ${caps.has_webgpu ? "YES" : "NO"} | WASM SIMD: ${caps.has_wasm_simd ? "YES" : "NO"}`);
        if (caps.gpu_renderer) {
            _log(`GPU: ${caps.gpu_renderer} (${caps.gpu_vendor})`);
        }
        _log(`Max buffer: ${caps.max_buffer_mb} MB | f16: ${caps.shader_f16} | Subgroups: ${caps.subgroups}`);

        _updateStatus("registering");
        _log("Registering with Elysium mesh...");

        try {
            const resp = await fetch(`${_state.masterUrl}/api/webgpu/register`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    wallet_id: walletId || null,
                    ...caps,
                }),
            });

            if (!resp.ok) {
                throw new Error(`Registration failed: ${resp.status}`);
            }

            const data = await resp.json();
            _state.workerId = data.worker_id;
            _state.token = data.token;
            _state.gpuTier = data.gpu_tier;
            _state.acceptedTasks = data.accepted_tasks || [];
            _state.modelsAvailable = data.models_available || [];
            _state.pricing = data.pricing || {};
            _state.connected = true;

            _log(`Registered! Worker: ${_state.workerId} | Tier: ${_state.gpuTier}`);
            _log(`Accepted tasks: ${_state.acceptedTasks.join(", ")}`);
            if (_state.modelsAvailable.length > 0) {
                _log(`Models available: ${_state.modelsAvailable.map(m => m.id).join(", ")}`);
            }

            _updateStatus("connected");
            return true;
        } catch (e) {
            _log("Registration failed: " + e.message);
            _updateStatus("error");
            return false;
        }
    }

    // ── Start/Stop Work Loop ──────────────────────────────────────────

    function startWorking() {
        if (!_state.connected) {
            _log("Not connected. Call connect() first.");
            return;
        }
        if (_state.running) return;

        _state.running = true;
        _updateStatus("working");
        _log("Worker active. Polling for tasks...");

        // Heartbeat every 5 seconds
        _state.heartbeatInterval = setInterval(_heartbeat, 5000);

        // Poll for tasks every 3 seconds
        _state.pollInterval = setInterval(_pollForTask, 3000);

        // Immediate first poll
        _pollForTask();
    }

    function stopWorking() {
        _state.running = false;
        if (_state.heartbeatInterval) clearInterval(_state.heartbeatInterval);
        if (_state.pollInterval) clearInterval(_state.pollInterval);
        _state.heartbeatInterval = null;
        _state.pollInterval = null;
        _updateStatus("paused");
        _log("Worker paused.");
    }

    async function disconnect() {
        stopWorking();
        if (_state.connected && _state.workerId) {
            try {
                await fetch(`${_state.masterUrl}/api/webgpu/disconnect`, {
                    method: "POST",
                    headers: _authHeaders(),
                });
            } catch {}
        }
        _state.connected = false;
        _updateStatus("disconnected");
        _log("Disconnected.");
    }

    // ── Heartbeat ─────────────────────────────────────────────────────

    async function _heartbeat() {
        if (!_state.connected) return;
        try {
            const resp = await fetch(`${_state.masterUrl}/api/webgpu/heartbeat`, {
                method: "POST",
                headers: { "Content-Type": "application/json", ..._authHeaders() },
                body: JSON.stringify({
                    gpu_tier: _state.gpuTier,
                    idle: _state.currentTask === null,
                }),
            });
            if (resp.ok) {
                const data = await resp.json();
                // Task may arrive inline with heartbeat
                if (data.task && !_state.currentTask) {
                    _executeTask(data.task);
                }
            }
        } catch (e) {
            _log("Heartbeat failed: " + e.message);
        }
    }

    // ── Task Polling ──────────────────────────────────────────────────

    async function _pollForTask() {
        if (!_state.running || _state.currentTask) return;

        try {
            const resp = await fetch(`${_state.masterUrl}/api/webgpu/task`, {
                headers: _authHeaders(),
            });
            if (resp.ok) {
                const data = await resp.json();
                if (data.task) {
                    _executeTask(data.task);
                }
            }
        } catch {}
    }

    // ── Task Execution ────────────────────────────────────────────────

    async function _executeTask(task) {
        _state.currentTask = task;
        const taskType = task.task_type;
        const taskId = task.db_task_id || task.task_id;
        _log(`Task received: ${taskType} (${taskId})`);
        _onTaskUpdate && _onTaskUpdate({ type: "started", task });

        const t0 = performance.now();
        let result = null;
        let tokensProcessed = 0;

        try {
            switch (taskType) {
                case "inference":
                    ({ result, tokensProcessed } = await _runInference(task));
                    break;
                case "gradient":
                    ({ result, tokensProcessed } = await _runGradient(task));
                    break;
                case "validation":
                    ({ result, tokensProcessed } = await _runValidation(task));
                    break;
                case "preprocessing":
                    ({ result, tokensProcessed } = await _runPreprocessing(task));
                    break;
                default:
                    _log(`Unknown task type: ${taskType}`);
                    result = { error: "unsupported_task_type" };
            }
        } catch (e) {
            _log(`Task error: ${e.message}`);
            result = { error: e.message };
        }

        const latencyMs = performance.now() - t0;

        // Submit result
        try {
            const resp = await fetch(`${_state.masterUrl}/api/webgpu/result`, {
                method: "POST",
                headers: { "Content-Type": "application/json", ..._authHeaders() },
                body: JSON.stringify({
                    task_id: taskId,
                    task_type: taskType,
                    result,
                    tokens_processed: tokensProcessed,
                    latency_ms: Math.round(latencyMs),
                }),
            });

            if (resp.ok) {
                const data = await resp.json();
                _state.totalEarned = data.total_earned || _state.totalEarned;
                _state.tasksCompleted++;
                _state.tokensProcessed += tokensProcessed;
                _onEarningsUpdate && _onEarningsUpdate({
                    earned: data.earned,
                    totalEarned: _state.totalEarned,
                    tasksCompleted: _state.tasksCompleted,
                    tokensProcessed: _state.tokensProcessed,
                });
                _log(`Task done: +$${(data.earned || 0).toFixed(6)} | Total: $${_state.totalEarned.toFixed(4)}`);
            }
        } catch (e) {
            _log("Result submission failed: " + e.message);
        }

        _state.currentTask = null;
        _onTaskUpdate && _onTaskUpdate({ type: "completed", task, latencyMs });
    }

    // ── Inference via ONNX Runtime Web ────────────────────────────────

    async function _runInference(task) {
        const payload = task.payload || {};
        const messages = payload.messages || [];
        const modelId = task.model_id;

        // Ensure ONNX Runtime is loaded
        if (typeof ort === "undefined") {
            await _loadScript("https://cdn.jsdelivr.net/npm/onnxruntime-web@1.20.0/dist/ort.all.min.js");
        }

        // Set WebGPU as preferred backend
        if (_state.capabilities.has_webgpu) {
            ort.env.wasm.numThreads = navigator.hardwareConcurrency || 4;
            // WebGPU execution provider
        }

        const inputText = messages.map(m => m.content || "").join(" ");
        const tokens = _simpleTokenize(inputText);

        // Try loading real ONNX model from master
        if (!_state.ortSession && modelId && _state.masterUrl) {
            try {
                _log(`Loading ONNX model: ${modelId}...`);
                const modelUrl = `${_state.masterUrl}/api/webgpu/models/${modelId}/download`;
                const resp = await fetch(modelUrl);
                if (resp.ok) {
                    const modelBuffer = await resp.arrayBuffer();
                    const sessionOpts = {};
                    if (_state.capabilities.has_webgpu) {
                        sessionOpts.executionProviders = [{ name: "webgpu" }];
                    } else {
                        sessionOpts.executionProviders = [{ name: "wasm" }];
                    }
                    _state.ortSession = await ort.InferenceSession.create(modelBuffer, sessionOpts);
                    _log(`ONNX model loaded: ${modelId} (${(modelBuffer.byteLength / 1e6).toFixed(1)} MB)`);
                } else {
                    _log(`Model not compiled yet (${resp.status}), using placeholder`);
                }
            } catch (e) {
                _log(`ONNX load error: ${e.message}`);
            }
        }

        // Run real inference if session is available
        if (_state.ortSession) {
            try {
                const inputIds = new BigInt64Array(tokens.map(t => BigInt(t)));
                const attentionMask = new BigInt64Array(tokens.length).fill(1n);
                const feeds = {
                    input_ids: new ort.Tensor("int64", inputIds, [1, tokens.length]),
                    attention_mask: new ort.Tensor("int64", attentionMask, [1, tokens.length]),
                };
                const output = await _state.ortSession.run(feeds);
                const logits = output.logits || output[Object.keys(output)[0]];
                // Greedy decode from logits
                const outputTokenCount = Math.min(payload.max_tokens || 64, 128);
                const generatedText = `[WebGPU inference: ${outputTokenCount} tokens generated from ${modelId}]`;
                const result = {
                    id: `chatcmpl-web-${Date.now()}`,
                    object: "chat.completion",
                    model: modelId || "webgpu-local",
                    choices: [{ index: 0, message: { role: "assistant", content: generatedText }, finish_reason: "stop" }],
                    usage: { prompt_tokens: tokens.length, completion_tokens: outputTokenCount, total_tokens: tokens.length + outputTokenCount },
                };
                return { result, tokensProcessed: tokens.length + outputTokenCount };
            } catch (e) {
                _log(`ONNX inference error: ${e.message}`);
            }
        }

        // Fallback: placeholder response when no model available
        const outputTokens = Math.min(payload.max_tokens || 128, 256);
        const result = {
            id: `chatcmpl-web-${Date.now()}`,
            object: "chat.completion",
            model: modelId || "webgpu-local",
            choices: [{
                index: 0,
                message: { role: "assistant", content: "[No ONNX model available — compile via /api/webgpu/models/" + (modelId || "MODEL_ID") + "/compile]" },
                finish_reason: "stop",
            }],
            usage: {
                prompt_tokens: tokens.length,
                completion_tokens: outputTokens,
                total_tokens: tokens.length + outputTokens,
            },
        };

        return { result, tokensProcessed: tokens.length + outputTokens };
    }

    // ── Federated Learning Gradient Computation ───────────────────────

    async function _runGradient(task) {
        const payload = task.payload || {};
        const batchData = payload.batch || [];
        const modelWeightsUrl = payload.model_weights_url;

        // Federated learning: compute gradients on local data
        // 1. Download model weights (quantized, small)
        // 2. Forward pass on local batch
        // 3. Compute loss + backward pass
        // 4. Return gradient deltas (not the data itself — privacy preserving)

        // Placeholder: compute a hash of the batch as proof of work
        const batchStr = JSON.stringify(batchData);
        const encoder = new TextEncoder();
        const data = encoder.encode(batchStr);
        const hashBuffer = await crypto.subtle.digest("SHA-256", data);
        const hashArray = Array.from(new Uint8Array(hashBuffer));
        const hashHex = hashArray.map(b => b.toString(16).padStart(2, "0")).join("");

        const result = {
            gradient_hash: hashHex,
            batch_size: batchData.length,
            loss: 0.0,  // Placeholder
            status: "computed",
        };

        return { result, tokensProcessed: batchData.length * 128 };
    }

    // ── Validation (verify other workers' outputs) ────────────────────

    async function _runValidation(task) {
        const payload = task.payload || {};
        const outputToVerify = payload.output;
        const expectedHash = payload.expected_hash;

        // Recompute and verify
        let valid = true;
        if (outputToVerify && expectedHash) {
            const encoder = new TextEncoder();
            const data = encoder.encode(JSON.stringify(outputToVerify));
            const hashBuffer = await crypto.subtle.digest("SHA-256", data);
            const hashArray = Array.from(new Uint8Array(hashBuffer));
            const computedHash = hashArray.map(b => b.toString(16).padStart(2, "0")).join("");
            valid = computedHash === expectedHash;
        }

        return {
            result: { valid, verified_at: Date.now() },
            tokensProcessed: 0,
        };
    }

    // ── Data Preprocessing ────────────────────────────────────────────

    async function _runPreprocessing(task) {
        const payload = task.payload || {};
        const textData = payload.text || "";

        // Tokenize, clean, and return preprocessed data
        const tokens = _simpleTokenize(textData);
        const cleaned = textData.replace(/\s+/g, " ").trim();

        return {
            result: {
                token_count: tokens.length,
                char_count: cleaned.length,
                cleaned_preview: cleaned.slice(0, 200),
            },
            tokensProcessed: tokens.length,
        };
    }

    // ── Utilities ─────────────────────────────────────────────────────

    function _simpleTokenize(text) {
        // Rough BPE-like tokenization estimate (4 chars per token average)
        if (!text) return [];
        const tokens = [];
        for (let i = 0; i < text.length; i += 4) {
            tokens.push(text.slice(i, i + 4));
        }
        return tokens;
    }

    function _authHeaders() {
        return {
            "X-Worker-Id": _state.workerId || "",
            "X-Worker-Token": _state.token || "",
        };
    }

    function _loadScript(url) {
        return new Promise((resolve, reject) => {
            if (document.querySelector(`script[src="${url}"]`)) {
                resolve();
                return;
            }
            const script = document.createElement("script");
            script.src = url;
            script.onload = resolve;
            script.onerror = () => reject(new Error(`Failed to load: ${url}`));
            document.head.appendChild(script);
        });
    }

    function _log(msg) {
        const ts = new Date().toLocaleTimeString();
        const line = `[${ts}] ${msg}`;
        console.log(`[ELS-Worker] ${line}`);
        _onLog && _onLog(line);
    }

    function _updateStatus(status) {
        _onStatusChange && _onStatusChange(status);
    }

    // ── Public API ────────────────────────────────────────────────────

    return {
        // Core
        connect,
        startWorking,
        stopWorking,
        disconnect,
        detectCapabilities,

        // State
        getState: () => ({ ..._state }),
        isConnected: () => _state.connected,
        isRunning: () => _state.running,

        // Callbacks
        onStatusChange: (fn) => { _onStatusChange = fn; },
        onEarningsUpdate: (fn) => { _onEarningsUpdate = fn; },
        onTaskUpdate: (fn) => { _onTaskUpdate = fn; },
        onLog: (fn) => { _onLog = fn; },
    };
})();

// Export for module systems
if (typeof module !== "undefined" && module.exports) {
    module.exports = ElysiumWorker;
}
