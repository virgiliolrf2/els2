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

    @app.route('/api/inference', methods=['POST'])
    def api_inference():
        """Run inference on a completed model."""
        d = request.json or {}
        job_id = d.get('job_id', '')
        prompt = d.get('prompt', '')
        max_tokens = min(d.get('max_tokens', 128), 512)

        if not job_id or not prompt:
            return jsonify({"error": "job_id and prompt required"}), 400

        job = db.get_client_job(job_id)
        if not job:
            return jsonify({"error": "Job not found"}), 404
        if job.get('status') != 'COMPLETED':
            return jsonify({"error": "Job not completed yet"}), 400

        output_path = job.get('output_path')
        if not output_path or not os.path.exists(output_path):
            return jsonify({"error": "Model output not found"}), 404

        try:
            from transformers import AutoModelForCausalLM, AutoTokenizer
            import torch

            tokenizer = AutoTokenizer.from_pretrained(output_path)
            model = AutoModelForCausalLM.from_pretrained(
                output_path,
                torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
                device_map="auto" if torch.cuda.is_available() else None,
            )

            inputs = tokenizer(prompt, return_tensors="pt")
            if torch.cuda.is_available():
                inputs = {k: v.cuda() for k, v in inputs.items()}

            with torch.no_grad():
                outputs = model.generate(
                    **inputs,
                    max_new_tokens=max_tokens,
                    do_sample=True,
                    temperature=d.get('temperature', 0.7),
                    top_p=d.get('top_p', 0.9),
                )

            generated = tokenizer.decode(outputs[0], skip_special_tokens=True)

            return jsonify({
                "output": generated,
                "model": job.get('model'),
                "job_id": job_id,
            })

        except Exception as e:
            return jsonify({"error": f"Inference failed: {e}"}), 500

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
