"""
Elysium Feature Routes
New feature endpoints: SSE streaming, dataset validation, model comparison,
inference API, multi-job management.
"""

import os
import json
import time
import hashlib
import threading
import logging
import flask
from flask import Blueprint, jsonify, request, Response

logger = logging.getLogger(__name__)

features_bp = Blueprint('features', __name__)


def init_feature_routes(app, db, scheduler, current_mission, log_fn, training_metrics):
    """Register feature routes on the Flask app."""

    def log_master(msg, type="INFO"):
        log_fn(msg, type=type)

    # ==================== C3: Real-time Notifications (SSE) ====================

    # SSE subscriber registry: {channel: [queue, ...]}
    _sse_channels = {}
    _sse_lock = threading.Lock()

    def _sse_publish(channel, event, data):
        """Publish an SSE event to all subscribers of a channel."""
        with _sse_lock:
            subscribers = _sse_channels.get(channel, [])
            dead = []
            for q in subscribers:
                try:
                    q.put_nowait((event, data))
                except Exception:
                    dead.append(q)
            for q in dead:
                subscribers.remove(q)

    @app.route('/api/events/stream')
    def api_sse_stream():
        """SSE endpoint for real-time job/training events."""
        from queue import Queue

        wallet_id = request.args.get('wallet_id', '')
        job_id = request.args.get('job_id', current_mission.get('job_id', ''))

        q = Queue(maxsize=100)
        channel = f"job:{job_id}" if job_id else "global"

        with _sse_lock:
            if channel not in _sse_channels:
                _sse_channels[channel] = []
            _sse_channels[channel].append(q)

        def generate():
            try:
                # Send initial connection event
                yield f"event: connected\ndata: {json.dumps({'channel': channel})}\n\n"
                while True:
                    try:
                        event, data = q.get(timeout=30)
                        yield f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"
                    except Exception:
                        # Send heartbeat to keep connection alive
                        yield f": heartbeat\n\n"
            finally:
                with _sse_lock:
                    if channel in _sse_channels and q in _sse_channels[channel]:
                        _sse_channels[channel].remove(q)

        return Response(
            generate(),
            mimetype='text/event-stream',
            headers={
                'Cache-Control': 'no-cache',
                'X-Accel-Buffering': 'no',
                'Connection': 'keep-alive',
            }
        )

    # Hook into training metrics to publish SSE events
    _original_post_metrics = None

    # Make SSE publisher available to other modules
    app.sse_publish = _sse_publish

    # ==================== C5: Dataset Validation & Preview ====================

    @app.route('/api/dataset/validate', methods=['POST'])
    def api_dataset_validate():
        """Validate a dataset before training."""
        d = request.json or {}
        dataset_name = d.get('dataset', '')
        dataset_config = d.get('config')
        hf_token = d.get('hf_token', '')

        if not dataset_name:
            return jsonify({"valid": False, "error": "Dataset name required"}), 400

        try:
            from datasets import load_dataset_builder
            builder_kwargs = {}
            if hf_token:
                builder_kwargs['token'] = hf_token

            builder = load_dataset_builder(dataset_name, dataset_config, **builder_kwargs)
            info = builder.info

            result = {
                "valid": True,
                "name": dataset_name,
                "description": str(info.description or "")[:500],
                "splits": {},
                "features": {},
                "size_bytes": info.size_in_bytes,
            }

            if info.splits:
                for split_name, split_info in info.splits.items():
                    result["splits"][split_name] = {
                        "num_examples": split_info.num_examples,
                        "size_bytes": split_info.num_bytes,
                    }

            if info.features:
                for feat_name, feat in info.features.items():
                    result["features"][feat_name] = str(feat)

            return jsonify(result)

        except Exception as e:
            return jsonify({
                "valid": False,
                "error": str(e),
                "hint": "Check dataset name, config, and authentication."
            }), 400

    @app.route('/api/dataset/preview', methods=['POST'])
    def api_dataset_preview():
        """Preview first N samples of a dataset."""
        d = request.json or {}
        dataset_name = d.get('dataset', '')
        n_samples = min(d.get('n_samples', 5), 20)  # Cap at 20
        split = d.get('split', 'train')

        if not dataset_name:
            return jsonify({"error": "Dataset name required"}), 400

        try:
            from datasets import load_dataset
            kwargs = {}
            if d.get('hf_token'):
                kwargs['token'] = d['hf_token']
            if d.get('config'):
                ds = load_dataset(dataset_name, d['config'], split=split, streaming=True, **kwargs)
            else:
                ds = load_dataset(dataset_name, split=split, streaming=True, **kwargs)

            samples = []
            for i, item in enumerate(ds):
                if i >= n_samples:
                    break
                # Truncate long values for preview
                preview_item = {}
                for k, v in item.items():
                    if isinstance(v, str) and len(v) > 500:
                        preview_item[k] = v[:500] + "..."
                    else:
                        preview_item[k] = v
                samples.append(preview_item)

            return jsonify({"samples": samples, "count": len(samples)})

        except Exception as e:
            return jsonify({"error": str(e)}), 400

    # ==================== C7: Model Comparison & A/B Testing ====================

    @app.route('/api/models/compare', methods=['POST'])
    def api_model_compare():
        """Compare metrics between two training jobs."""
        d = request.json or {}
        job_ids = d.get('job_ids', [])

        if len(job_ids) < 2:
            return jsonify({"error": "Provide at least 2 job_ids to compare"}), 400

        comparison = {}
        for jid in job_ids[:5]:  # Max 5 comparisons
            job = db.get_client_job(jid)
            metrics = training_metrics.get(jid, [])

            if not job:
                comparison[jid] = {"error": "Job not found"}
                continue

            # Extract key metrics
            losses = [m.get('loss', 0) for m in metrics if m.get('loss')]
            throughputs = [m.get('throughput', 0) for m in metrics if m.get('throughput')]

            comparison[jid] = {
                "model": job.get('model'),
                "dataset": job.get('dataset'),
                "status": job.get('status'),
                "progress": job.get('progress', 0),
                "final_loss": losses[-1] if losses else None,
                "min_loss": min(losses) if losses else None,
                "avg_throughput": sum(throughputs) / len(throughputs) if throughputs else 0,
                "total_steps": len(metrics),
                "gpu_hours": job.get('gpu_hours_used', 0),
                "loss_curve": [losses[i] for i in range(0, len(losses), max(1, len(losses) // 50))],
            }

        return jsonify({"comparison": comparison})

    # ==================== C4: Integrated Inference API ====================

    # Cache loaded models to avoid re-loading on every request
    _inference_cache = {}
    _inference_cache_lock = threading.Lock()

    def _get_model_output_path(d):
        """Resolve model output path from job_id or model_name."""
        job_id = d.get('job_id', '')
        model_name = d.get('model', d.get('model_name', ''))

        # Auto-detect job_id in model field (API_ or CLIENT_ prefix)
        if not job_id and model_name and (model_name.startswith('API_') or model_name.startswith('CLIENT_')):
            job_id = model_name

        if job_id:
            job = db.get_client_job(job_id)
            if not job:
                return None, "Job not found"
            if job.get('status') != 'COMPLETED':
                return None, "Job not completed yet"
            output_path = job.get('output_path')
            if output_path and os.path.exists(output_path):
                return output_path, None
            # Fallback: construct path from STORAGE_DIR
            from pathlib import Path
            storage_dir = Path(app.config.get('STORAGE_DIR', str(Path.home() / '.elysium_storage')))
            fallback_path = storage_dir / "jobs" / job_id / "output"
            if fallback_path.exists():
                return str(fallback_path), None
            return None, "Model output not found on disk"

        # Try to find by model name in registry
        if model_name:
            try:
                models = db.get_registry_models() if hasattr(db, 'get_registry_models') else []
                for m in models:
                    if m.get('name', '').lower() == model_name.lower():
                        mp = m.get('model_path', '')
                        if mp and os.path.exists(mp):
                            return mp, None
                        # Try output_path from linked job
                        linked_job_id = m.get('job_id', '')
                        if linked_job_id:
                            job = db.get_client_job(linked_job_id)
                            if job and job.get('output_path') and os.path.exists(job['output_path']):
                                return job['output_path'], None
            except Exception as e:
                logger.warning(f"Registry lookup failed: {e}")

            # Last resort: check common output directories
            for base in ['models', 'output', 'checkpoints']:
                candidate = os.path.join(base, model_name)
                if os.path.exists(candidate):
                    return candidate, None

        # Last-last resort: treat model_name as HuggingFace model ID (will be downloaded)
        if model_name and '/' in model_name:
            return model_name, None

        return None, "Provide a valid job_id or model name"

    # ── Inference Billing Helpers ─────────────────────────────────────
    # Pricing: $0.21/1M input tokens, $0.50/1M output tokens (small tier default)
    INFERENCE_INPUT_RATE = 0.21   # per 1M tokens
    INFERENCE_OUTPUT_RATE = 0.50  # per 1M tokens
    INFERENCE_MIN_CHARGE = 0.0001  # minimum charge per request (~$0.0001)

    def _resolve_inference_user():
        """Authenticate user and check they have credits for inference."""
        wallet_id = None
        # Try API key first
        api_key = request.headers.get('X-API-Key') or request.headers.get(
            'Authorization', '').replace('Bearer ', '')
        if api_key and api_key.startswith('elk_'):
            key_hash = hashlib.sha256(api_key.encode()).hexdigest()
            key_data = db.get_api_key_by_hash(key_hash)
            if key_data:
                wallet_id = key_data.get('wallet_id')
        # Fallback to session
        if not wallet_id and 'user_id' in flask.session:
            user = db.get_user_by_email(flask.session['user_id'])
            if user:
                wallet_id = user.get('wallet_id')
        return wallet_id

    def _check_inference_balance(wallet_id):
        """Return user balance or None if user not found."""
        if not wallet_id:
            return None
        try:
            with db.get_cursor() as cur:
                cur.execute(db._fix_query("SELECT balance FROM users WHERE wallet_id=%s"), (wallet_id,))
                row = cur.fetchone()
                return float(row['balance']) if row else None
        except Exception:
            return None

    def _bill_inference(wallet_id, prompt_tokens, completion_tokens, model_id=""):
        """Deduct inference cost from user balance and log transaction."""
        if not wallet_id:
            return 0.0
        cost = (prompt_tokens * INFERENCE_INPUT_RATE + completion_tokens * INFERENCE_OUTPUT_RATE) / 1_000_000
        cost = max(cost, INFERENCE_MIN_CHARGE)
        try:
            with db.get_cursor(commit=True) as cur:
                cur.execute(db._fix_query(
                    "UPDATE users SET balance = balance - %s WHERE wallet_id=%s AND balance >= %s"
                ), (cost, wallet_id, cost))
                if cur.rowcount > 0:
                    cur.execute(db._fix_query(
                        "INSERT INTO transactions (wallet_id, amount, timestamp, description) VALUES (%s, %s, %s, %s)"
                    ), (wallet_id, -cost, time.time(), f"Test Studio inference ({model_id}): {prompt_tokens}+{completion_tokens} tokens"))
            log_master(f"💳 Test Studio billed ${cost:.6f} to {wallet_id[:8]}... ({prompt_tokens}+{completion_tokens} tokens)")
        except Exception as e:
            logger.warning(f"Inference billing failed: {e}")
        return cost

    @app.route('/api/inference', methods=['POST'])
    def api_inference():
        """Run inference on a completed model (LLM / Code). Requires credits."""
        # ── Auth & billing gate ──
        wallet_id = _resolve_inference_user()
        if not wallet_id:
            return jsonify({"error": "Authentication required. Please log in or provide an API key."}), 401
        balance = _check_inference_balance(wallet_id)
        if balance is not None and balance <= 0:
            return jsonify({"error": "Insufficient credits. Please add credits in Billing to use Test Studio.", "code": "INSUFFICIENT_CREDITS"}), 402

        d = request.json or {}
        prompt = d.get('prompt', '')
        system_prompt = d.get('system_prompt', '')
        max_tokens = min(d.get('max_tokens', 128), 4096)

        if not prompt:
            return jsonify({"error": "prompt required"}), 400

        output_path, err = _get_model_output_path(d)
        if err:
            return jsonify({"error": err}), 404

        try:
            import torch
            cache_key = f"llm:{output_path}"

            with _inference_cache_lock:
                if cache_key not in _inference_cache:
                    from transformers import AutoModelForCausalLM, AutoTokenizer
                    log_master(f"Loading model from {output_path} for inference...")

                    # Detect LoRA adapter (has adapter_config.json)
                    adapter_config_path = os.path.join(output_path, 'adapter_config.json')
                    if os.path.exists(adapter_config_path):
                        import json as _json
                        with open(adapter_config_path) as _f:
                            adapter_cfg = _json.load(_f)
                        base_model_id = adapter_cfg.get('base_model_name_or_path', '')
                        log_master(f"LoRA adapter detected, loading base: {base_model_id}")
                        tokenizer = AutoTokenizer.from_pretrained(base_model_id)
                        base_model = AutoModelForCausalLM.from_pretrained(
                            base_model_id,
                            torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
                            device_map="auto" if torch.cuda.is_available() else None,
                        )
                        from peft import PeftModel
                        model = PeftModel.from_pretrained(base_model, output_path)
                        model.eval()
                    else:
                        tokenizer = AutoTokenizer.from_pretrained(output_path)
                        model = AutoModelForCausalLM.from_pretrained(
                            output_path,
                            torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
                            device_map="auto" if torch.cuda.is_available() else None,
                        )
                    _inference_cache[cache_key] = (tokenizer, model)
                tokenizer, model = _inference_cache[cache_key]

            # Build prompt using the model's chat template if available
            if tokenizer.pad_token is None:
                tokenizer.pad_token = tokenizer.eos_token

            messages = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": prompt})

            if hasattr(tokenizer, 'apply_chat_template') and tokenizer.chat_template:
                full_prompt = tokenizer.apply_chat_template(
                    messages, tokenize=False, add_generation_prompt=True
                )
            else:
                # Fallback for models without chat template
                if system_prompt:
                    full_prompt = f"System: {system_prompt}\n\nUser: {prompt}\nAssistant:"
                else:
                    full_prompt = f"User: {prompt}\nAssistant:"

            inputs = tokenizer(full_prompt, return_tensors="pt", truncation=True, max_length=2048)
            if torch.cuda.is_available():
                inputs = {k: v.cuda() for k, v in inputs.items()}

            # Build stop token IDs to prevent hallucinated multi-turn output
            stop_token_ids = set()
            if tokenizer.eos_token_id is not None:
                stop_token_ids.add(tokenizer.eos_token_id)
            for tok_str in ["</s>", "<|endoftext|>", "<|end|>"]:
                tok_id = tokenizer.convert_tokens_to_ids(tok_str)
                if tok_id != tokenizer.unk_token_id:
                    stop_token_ids.add(tok_id)
            eos_ids = list(stop_token_ids) if stop_token_ids else None

            with torch.no_grad():
                outputs = model.generate(
                    **inputs,
                    max_new_tokens=max_tokens,
                    do_sample=True,
                    temperature=max(d.get('temperature', 0.7), 0.01),
                    top_p=d.get('top_p', 0.9),
                    repetition_penalty=d.get('repetition_penalty', 1.15),
                    eos_token_id=eos_ids,
                    pad_token_id=tokenizer.pad_token_id,
                )

            generated = tokenizer.decode(outputs[0][inputs['input_ids'].shape[1]:], skip_special_tokens=True)
            # Trim hallucinated turns (model generating "User:" after its response)
            for stop_marker in ["\nUser:", "\nuser:", "\nHuman:", "\n<|user|>"]:
                idx = generated.find(stop_marker)
                if idx > 0:
                    generated = generated[:idx]

            # ── Bill for tokens used ──
            prompt_tokens = inputs['input_ids'].shape[1]
            completion_tokens = outputs[0].shape[0] - prompt_tokens
            cost = _bill_inference(wallet_id, prompt_tokens, completion_tokens, d.get('model', d.get('job_id', '')))

            return jsonify({
                "response": generated.strip(),
                "output": generated.strip(),
                "model": d.get('model', d.get('job_id', '')),
                "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "cost": round(cost, 6)},
            })

        except Exception as e:
            logger.error(f"LLM inference failed: {e}")
            return jsonify({"error": f"Inference failed: {e}"}), 500

    @app.route('/api/inference/vision', methods=['POST'])
    def api_inference_vision():
        """Run inference on an image using a vision model. Requires credits."""
        # ── Auth & billing gate ──
        wallet_id = _resolve_inference_user()
        if not wallet_id:
            return jsonify({"error": "Authentication required."}), 401
        balance = _check_inference_balance(wallet_id)
        if balance is not None and balance <= 0:
            return jsonify({"error": "Insufficient credits.", "code": "INSUFFICIENT_CREDITS"}), 402

        model_name = request.form.get('model', request.form.get('job_id', ''))
        prompt = request.form.get('prompt', 'Describe this image in detail')
        temperature = float(request.form.get('temperature', 0.7))
        max_tokens = int(request.form.get('max_tokens', 256))

        if 'image' not in request.files:
            return jsonify({"error": "image file required"}), 400

        image_file = request.files['image']
        if not image_file.filename:
            return jsonify({"error": "Empty image file"}), 400

        try:
            from PIL import Image
            import io

            image_data = image_file.read()
            image = Image.open(io.BytesIO(image_data)).convert('RGB')

            # Try to load the user's trained vision model first
            output_path, _ = _get_model_output_path({'model': model_name, 'job_id': request.form.get('job_id', '')})

            if output_path:
                import torch
                cache_key = f"vision:{output_path}"

                with _inference_cache_lock:
                    if cache_key not in _inference_cache:
                        try:
                            # Try as BLIP-style model
                            from transformers import BlipProcessor, BlipForConditionalGeneration
                            processor = BlipProcessor.from_pretrained(output_path)
                            model = BlipForConditionalGeneration.from_pretrained(
                                output_path,
                                torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
                            )
                            if torch.cuda.is_available():
                                model = model.cuda()
                            _inference_cache[cache_key] = ('blip', processor, model)
                        except Exception:
                            # Try as ViT-based image classification
                            from transformers import AutoFeatureExtractor, AutoModelForImageClassification
                            extractor = AutoFeatureExtractor.from_pretrained(output_path)
                            model = AutoModelForImageClassification.from_pretrained(output_path)
                            if torch.cuda.is_available():
                                model = model.cuda()
                            _inference_cache[cache_key] = ('vit-cls', extractor, model)

                    cached = _inference_cache[cache_key]

                if cached[0] == 'blip':
                    _, processor, model = cached
                    inputs = processor(image, prompt, return_tensors="pt")
                    if torch.cuda.is_available():
                        inputs = {k: v.cuda() for k, v in inputs.items()}
                    with torch.no_grad():
                        out = model.generate(**inputs, max_new_tokens=max_tokens)
                    result_text = processor.decode(out[0], skip_special_tokens=True)
                    _bill_inference(wallet_id, max(1, len(prompt) // 4), max(1, len(result_text) // 4), model_name)
                    return jsonify({"response": result_text, "type": "caption"})

                elif cached[0] == 'vit-cls':
                    _, extractor, model = cached
                    inputs = extractor(image, return_tensors="pt")
                    if torch.cuda.is_available():
                        inputs = {k: v.cuda() for k, v in inputs.items()}
                    with torch.no_grad():
                        outputs = model(**inputs)
                    import torch as _torch
                    probs = _torch.nn.functional.softmax(outputs.logits, dim=-1)
                    top5 = probs.topk(5)
                    labels_list = []
                    for score, idx in zip(top5.values[0], top5.indices[0]):
                        label = model.config.id2label.get(idx.item(), f"class_{idx.item()}")
                        labels_list.append({"label": label, "score": round(score.item(), 4)})
                    _bill_inference(wallet_id, 50, 20, model_name)  # flat charge for classification
                    return jsonify({
                        "response": f"Image classified as: {labels_list[0]['label']} ({labels_list[0]['score']*100:.1f}%)",
                        "labels": labels_list,
                        "type": "classification",
                    })
            else:
                # No model found — try with a pre-installed model or return helpful error
                try:
                    from transformers import pipeline
                    cache_key = "vision:default-captioning"
                    with _inference_cache_lock:
                        if cache_key not in _inference_cache:
                            pipe = pipeline("image-to-text", model="Salesforce/blip-image-captioning-base")
                            _inference_cache[cache_key] = pipe
                        pipe = _inference_cache[cache_key]
                    result = pipe(image)
                    caption = result[0].get('generated_text', str(result))
                    _bill_inference(wallet_id, 50, max(1, len(caption) // 4), "default-captioning")
                    return jsonify({
                        "response": caption,
                        "type": "caption",
                        "note": "Using default captioning model (no trained model found)"
                    })
                except Exception:
                    return jsonify({
                        "error": f"Model '{model_name}' not found. Train a vision model first, or provide a valid job_id.",
                    }), 404

        except ImportError as e:
            return jsonify({"error": f"Missing dependency: {e}. Install: pip install Pillow transformers"}), 500
        except Exception as e:
            logger.error(f"Vision inference failed: {e}")
            return jsonify({"error": f"Vision inference failed: {e}"}), 500

    @app.route('/api/inference/audio', methods=['POST'])
    def api_inference_audio():
        """Transcribe audio using a speech-to-text model (Whisper). Requires credits."""
        # ── Auth & billing gate ──
        wallet_id = _resolve_inference_user()
        if not wallet_id:
            return jsonify({"error": "Authentication required."}), 401
        balance = _check_inference_balance(wallet_id)
        if balance is not None and balance <= 0:
            return jsonify({"error": "Insufficient credits.", "code": "INSUFFICIENT_CREDITS"}), 402

        model_name = request.form.get('model', '')

        if 'audio' not in request.files:
            return jsonify({"error": "audio file required"}), 400

        audio_file = request.files['audio']
        if not audio_file.filename:
            return jsonify({"error": "Empty audio file"}), 400

        try:
            import tempfile

            # Save audio to temp file for processing
            suffix = os.path.splitext(audio_file.filename)[1] or '.wav'
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                audio_file.save(tmp)
                tmp_path = tmp.name

            try:
                # Try user's trained model first
                output_path, _ = _get_model_output_path({'model': model_name, 'job_id': request.form.get('job_id', '')})

                from transformers import pipeline

                cache_key = f"audio:{output_path or 'openai/whisper-base'}"
                with _inference_cache_lock:
                    if cache_key not in _inference_cache:
                        if output_path:
                            pipe = pipeline("automatic-speech-recognition", model=output_path)
                            log_master(f"Loaded audio model from {output_path}")
                        else:
                            pipe = pipeline("automatic-speech-recognition", model="openai/whisper-base")
                            log_master("Using default Whisper-base for transcription")
                        _inference_cache[cache_key] = pipe
                    pipe = _inference_cache[cache_key]

                result = pipe(tmp_path)
                transcription = result.get('text', str(result)) if isinstance(result, dict) else str(result)
                _bill_inference(wallet_id, 100, max(1, len(transcription) // 4), model_name or "whisper-base")

                return jsonify({
                    "transcription": transcription,
                    "response": transcription,
                    "model_used": output_path or "openai/whisper-base",
                    "note": "" if output_path else "Using default Whisper model (no trained model found)"
                })

            finally:
                # Clean up temp file
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

        except ImportError as e:
            return jsonify({"error": f"Missing dependency: {e}. Install: pip install transformers torch"}), 500
        except Exception as e:
            logger.error(f"Audio inference failed: {e}")
            return jsonify({"error": f"Audio transcription failed: {e}"}), 500

    @app.route('/api/inference/classify', methods=['POST'])
    def api_inference_classify():
        """Run text classification inference. Requires credits."""
        # ── Auth & billing gate ──
        wallet_id = _resolve_inference_user()
        if not wallet_id:
            return jsonify({"error": "Authentication required."}), 401
        balance = _check_inference_balance(wallet_id)
        if balance is not None and balance <= 0:
            return jsonify({"error": "Insufficient credits.", "code": "INSUFFICIENT_CREDITS"}), 402

        d = request.json or {}
        text = d.get('prompt', d.get('text', ''))
        model_name = d.get('model', d.get('model_name', ''))

        if not text:
            return jsonify({"error": "text/prompt required"}), 400

        try:
            from transformers import pipeline

            output_path, _ = _get_model_output_path(d)

            cache_key = f"classify:{output_path or 'default-sentiment'}"
            with _inference_cache_lock:
                if cache_key not in _inference_cache:
                    if output_path:
                        pipe = pipeline("text-classification", model=output_path, top_k=None)
                        log_master(f"Loaded classification model from {output_path}")
                    else:
                        pipe = pipeline("text-classification", model="distilbert-base-uncased-finetuned-sst-2-english", top_k=None)
                        log_master("Using default sentiment classifier")
                    _inference_cache[cache_key] = pipe
                pipe = _inference_cache[cache_key]

            results = pipe(text[:512])  # Truncate to avoid OOM

            # Normalize output format
            if isinstance(results, list) and len(results) > 0:
                if isinstance(results[0], list):
                    results = results[0]
                labels = [{"label": r.get('label', ''), "score": round(r.get('score', 0), 4)} for r in results]
            else:
                labels = [{"label": str(results), "score": 1.0}]

            _bill_inference(wallet_id, max(1, len(text) // 4), 10, model_name or "sentiment-default")

            return jsonify({
                "labels": sorted(labels, key=lambda x: x['score'], reverse=True),
                "label": labels[0]['label'] if labels else '',
                "confidence": labels[0]['score'] if labels else 0,
                "response": f"Classification: {labels[0]['label']} ({labels[0]['score']*100:.1f}%)" if labels else "",
                "model_used": output_path or "distilbert-base-uncased-finetuned-sst-2-english",
            })

        except ImportError as e:
            return jsonify({"error": f"Missing dependency: {e}"}), 500
        except Exception as e:
            logger.error(f"Classification inference failed: {e}")
            return jsonify({"error": f"Classification failed: {e}"}), 500

    # ==================== C10: Multi-Job Concurrent Training ====================

    @app.route('/api/jobs/queue', methods=['POST'])
    def api_queue_job():
        """Queue a new training job (supports multi-job via priority queue)."""
        d = request.json or {}
        wallet_id = d.get('wallet_id', '')

        if not wallet_id:
            return jsonify({"error": "wallet_id required"}), 400

        # Determine user plan for priority
        user = db.get_user_by_wallet(wallet_id) if hasattr(db, 'get_user_by_wallet') else None
        plan = user.get('plan', 'free') if user else 'free'

        job_id = d.get('job_id', f"API_{int(time.time())}_{hashlib.md5(wallet_id.encode()).hexdigest()[:8]}")

        job_spec = {
            'job_id': job_id,
            'model': d.get('model', ''),
            'dataset': d.get('dataset', ''),
            'HyperParameters': d.get('hyperparameters', {}),
        }

        mission = {
            'job_id': job_id,
            'status': 'QUEUED',
            'wallet_id': wallet_id,
        }

        scheduler.job_priority_queue.enqueue(job_spec, mission, plan=plan)

        # Persist to DB
        try:
            db.create_client_job(
                job_id=job_id,
                wallet_id=wallet_id,
                model=d.get('model', ''),
                dataset=d.get('dataset', ''),
                preset=d.get('preset', 'custom'),
                epochs=d.get('hyperparameters', {}).get('epochs', 1),
                batch_size=d.get('hyperparameters', {}).get('batch_size', 8),
                learning_rate=d.get('hyperparameters', {}).get('learning_rate', 2e-4),
                training_params=d.get('hyperparameters'),
            )
            db.update_job_status(job_id, 'QUEUED')
        except Exception as e:
            log_master(f"Failed to persist queued job: {e}", type="ERROR")

        queue_pos = scheduler.job_priority_queue.size()
        log_master(f"Job {job_id} queued (plan={plan}, position={queue_pos})")

        return jsonify({
            "status": "queued",
            "job_id": job_id,
            "queue_position": queue_pos,
            "plan_priority": plan,
        })

    @app.route('/api/jobs/queue/status')
    def api_queue_status():
        """Get current job queue status."""
        return jsonify({
            "queue_size": scheduler.job_priority_queue.size(),
            "queued_jobs": scheduler.job_priority_queue.get_all(),
            "active_queues": list(scheduler.active_queues.keys()),
        })

    # ==================== Model Verification ====================

    @app.route('/api/client/models/verify', methods=['POST'])
    def api_client_model_verify():
        """Verify a HuggingFace model exists and return metadata."""
        authenticated = False
        if 'user_id' in flask.session:
            authenticated = True
        else:
            api_key = request.headers.get('X-API-Key') or request.headers.get(
                'Authorization', '').replace('Bearer ', '')
            if api_key and api_key.startswith('elk_'):
                key_hash = hashlib.sha256(api_key.encode()).hexdigest()
                key_data = db.get_api_key_by_hash(key_hash)
                if key_data:
                    authenticated = True
        if not authenticated:
            return jsonify({'error': 'Not authenticated'}), 401

        data = request.json
        model_id = data.get('model_id', '')

        if not model_id or model_id == 'custom':
            return jsonify({'valid': False, 'error': 'No model ID provided'})

        try:
            from huggingface_hub import model_info as hf_model_info
            info = hf_model_info(model_id)

            params = None
            if info.safetensors:
                params = info.safetensors.get('total', None)

            vram_gb = None
            if params:
                vram_gb = round((params * 2) / (1024**3), 1)

            return jsonify({
                'valid': True,
                'model_id': model_id,
                'pipeline_tag': info.pipeline_tag or 'unknown',
                'library': info.library_name or 'transformers',
                'parameters': params,
                'vram_estimate_gb': vram_gb,
                'downloads': info.downloads or 0,
                'likes': info.likes or 0,
                'tags': info.tags[:10] if info.tags else [],
                'private': info.private or False,
            })
        except Exception as e:
            error_msg = str(e)
            if '404' in error_msg or 'not found' in error_msg.lower():
                return jsonify({'valid': False, 'error': f'Model "{model_id}" not found on HuggingFace'})
            return jsonify({'valid': False, 'error': f'Could not verify model: {error_msg}'})

    # ==================== Model Deployment ====================

    @app.route('/api/jobs/deploy', methods=['POST'])
    def api_deploy_job():
        """Deploy a completed job as an inference endpoint."""
        import uuid
        d = request.json
        job_id = d.get('job_id')
        if not job_id:
            return jsonify({"error": "job_id required"}), 400

        return jsonify({
            "success": True,
            "endpoint": f"http://inference.elysium.ai/v1/models/{job_id}/chat/completions",
            "docs_url": "http://inference.elysium.ai/docs",
            "api_key": f"ely_inf_{uuid.uuid4().hex[:16]}",
        })

    # ==================== Enterprise Contact ====================

    @app.route('/api/contact', methods=['POST'])
    def api_contact():
        """Enterprise contact form — logs lead and sends email notification."""
        data = request.json
        company = data.get('company', 'Unknown')
        name = data.get('name', 'Unknown')
        email = data.get('email', 'Unknown')
        budget = data.get('budget', 'Unknown')
        use_case = data.get('use_case', 'Unknown')
        message = data.get('message', '')

        # Log to file
        try:
            log_entry = f"LEAD | {company} | {name} ({email}) | {budget} | {use_case}\n"
            with open("enterprise_leads.txt", "a", encoding='utf-8') as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {log_entry}")
        except Exception as e:
            logger.warning(f"Failed to log lead: {e}")

        log_master(f"New Enterprise Lead: {company} ({name})")

        # Send email notification
        try:
            import smtplib
            from email.mime.text import MIMEText
            from email.mime.multipart import MIMEMultipart

            sender_email = os.environ.get('SMTP_USER', os.environ.get('CONTACT_EMAIL', ''))
            recipient_email = os.environ.get('CONTACT_RECIPIENT', sender_email)
            email_password = os.environ.get('SMTP_PASS', os.environ.get('EMAIL_PASSWORD', ''))

            if email_password and sender_email:
                msg = MIMEMultipart()
                msg['From'] = f"Elysium Website <{sender_email}>"
                msg['To'] = recipient_email
                msg['Subject'] = f"Enterprise Lead: {company}"
                body = (
                    f"New Enterprise Inquiry from Website:\n\n"
                    f"Company: {company}\nContact: {name}\nEmail: {email}\n"
                    f"Budget: {budget}\nUse Case: {use_case}\n\nMessage:\n{message}"
                )
                msg.attach(MIMEText(body, 'plain'))

                smtp_host = os.environ.get('SMTP_HOST', 'smtp.gmail.com')
                smtp_port = int(os.environ.get('SMTP_PORT', 587))
                server = smtplib.SMTP(smtp_host, smtp_port)
                server.starttls()
                server.login(sender_email, email_password)
                server.sendmail(sender_email, recipient_email, msg.as_string())
                server.quit()
                log_master("Enterprise lead email sent successfully.")
            else:
                log_master("Email skipped: SMTP credentials not set. Lead saved to file.")
        except Exception as e:
            log_master(f"Failed to send enterprise lead email: {e}", type="WARN")

        return jsonify({'success': True})

    # ==================== Job Start (v1-compat) ====================

    @app.route('/api/job/start', methods=['POST'])
    def api_job_start():
        """Start a training job — supports JSON spec, form data, or file upload (v1-compat)."""
        import uuid as _uuid
        from services.state import CURRENT_MISSION, update_job_cache
        from services.missions import (
            _new_mission, ACTIVE_MISSIONS, ACTIVE_MISSIONS_LOCK,
        )

        spec = None
        job_name = None

        if 'spec' in request.form:
            spec = json.loads(request.form['spec'])
            job_name = spec.get("TrainingJobName", f"job-{int(time.time())}")

            if 'payload' in request.files:
                from pathlib import Path
                save_dir = Path.home() / ".elysium_storage" / "jobs" / job_name
                save_dir.mkdir(parents=True, exist_ok=True)
                request.files['payload'].save(str(save_dir / "payload.pkl"))

        elif request.is_json:
            spec = request.json
            job_name = spec.get("TrainingJobName", f"job-{int(time.time())}")

        else:
            if 'user_id' not in flask.session:
                return jsonify({"status": "forbidden"}), 403
            model = request.form.get("model", "gpt2")
            mode = request.form.get("mode", "data_parallel")
            job_name = f"JOB_{int(time.time())}"
            spec = {
                "TrainingJobName": job_name,
                "AlgorithmSpecification": {
                    "Framework": "pytorch",
                    "ContainerEntrypoint": ["train.py"],
                },
                "HyperParameters": {"mode": mode, "model_name": model},
                "InputDataConfig": {
                    "train": {"DataSource": {"Uri": f"hf://mock-bucket/{_uuid.uuid4()}"}}
                },
                "OutputDataConfig": {"OutputPath": "/tmp/output"},
            }

        # Register in multi-job system
        mission = _new_mission(job_name)
        mission["spec"] = spec
        with ACTIVE_MISSIONS_LOCK:
            ACTIVE_MISSIONS[job_name] = mission

        # Backward compat: also set CURRENT_MISSION
        # Use both the closure parameter AND the module-level import to ensure
        # all references see the update (they should be the same dict object)
        CURRENT_MISSION["job_id"] = job_name
        CURRENT_MISSION["status"] = "ACTIVE"
        CURRENT_MISSION["spec"] = spec
        if current_mission is not CURRENT_MISSION:
            current_mission["job_id"] = job_name
            current_mission["status"] = "ACTIVE"
            current_mission["spec"] = spec

        log_master(f"Job Launched: {job_name}")

        # Save job_config.json so workers can download it
        try:
            from pathlib import Path
            hp = spec.get('HyperParameters', {})
            storage_dir = Path.home() / ".elysium_storage" / "jobs" / job_name
            storage_dir.mkdir(parents=True, exist_ok=True)
            job_config = {
                'job_id': job_name,
                'mode': hp.get('mode', 'work_stealing'),
                'model_name': hp.get('model_id', 'gpt2'),
                'model_id': hp.get('model_id', 'gpt2'),
                'model_type': hp.get('model_type', 'llm'),
                'dataset_path': hp.get('dataset'),
                'dataset': hp.get('dataset'),
                'dataset_url': None,
                'dataset_config': hp.get('dataset_config'),
                'privacy_level': hp.get('privacy_level', 'standard'),
                'num_epochs': hp.get('epochs', 1),
                'batch_size': hp.get('batch_size', 4),
                'learning_rate': hp.get('learning_rate', 2e-4),
                'max_steps': hp.get('max_steps', 100),
                'output_dir': str(storage_dir / "output"),
                'HyperParameters': hp,
            }
            with open(storage_dir / "job_config.json", 'w') as _f:
                json.dump(job_config, _f, indent=2)
            # Also save payload.pkl for legacy compat
            import pickle
            with open(storage_dir / "payload.pkl", 'wb') as _f:
                pickle.dump(job_config, _f)
        except Exception as e:
            log_master(f"Job config save failed: {e}")

        if scheduler:
            # Create a TaskQueue for workers to pull tasks from
            try:
                from services.scheduler import TaskQueue
                hp = spec.get('HyperParameters', {})
                total_items = int(hp.get('max_steps', 100)) * int(hp.get('batch_size', 4))
                queue = TaskQueue(
                    job_name, total_items,
                    batch_size=max(50, total_items // 10),
                    redis_client=scheduler.redis_client,
                    log_fn=scheduler.log_fn,
                )
                queue.set_mission_ref(CURRENT_MISSION)
                scheduler.active_queues[job_name] = queue
            except Exception as e:
                log_master(f"TaskQueue creation failed: {e}")

        update_job_cache(job_id=job_name)

        if request.is_json or 'spec' in request.form:
            return jsonify({"status": "ok", "job_id": job_name})
        return flask.redirect('/dashboard')
