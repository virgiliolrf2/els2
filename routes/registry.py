"""
Elysium Model Registry Routes
Version, manage, and promote trained models.
"""

import json
import os
import time
import hashlib
import flask
from pathlib import Path
from flask import jsonify, request
from werkzeug.utils import secure_filename


def init_registry_routes(app, db, log_fn):
    """Register model registry routes."""

    def _resolve_user():
        api_key = request.headers.get('X-API-Key') or request.headers.get(
            'Authorization', '').replace('Bearer ', '')
        if api_key and api_key.startswith('elk_'):
            key_hash = hashlib.sha256(api_key.encode()).hexdigest()
            key_data = db.get_api_key_by_hash(key_hash)
            if key_data:
                wallet_id = key_data.get('wallet_id')
                if wallet_id:
                    user = db.get_user_by_wallet(wallet_id) if hasattr(db, 'get_user_by_wallet') else None
                    if user:
                        return user
                    email = key_data.get('user_email')
                    if email:
                        return db.get_user_by_email(email)
        if 'user_id' in flask.session:
            return db.get_user_by_email(flask.session['user_id'])
        return None

    # ── List models in registry ──
    @app.route('/api/client/registry')
    def api_list_registry():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        models = db.get_registry_models(user['wallet_id'])
        result = []
        for m in models:
            result.append({
                'id': m['id'],
                'name': m['name'],
                'version': m['version'],
                'description': m.get('description', ''),
                'stage': m['stage'],
                'job_id': m.get('job_id'),
                'model_path': m.get('model_path'),
                'metrics': json.loads(m.get('metrics') or '{}'),
                'tags': json.loads(m.get('tags') or '[]'),
                'config': json.loads(m.get('config') or '{}'),
                'created_at': m.get('created_at'),
                'updated_at': m.get('updated_at'),
            })
        return jsonify(result)

    # ── Get single model ──
    @app.route('/api/client/registry/<int:model_id>')
    def api_get_registry_model(model_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        m = db.get_registry_model(model_id, user['wallet_id'])
        if not m:
            return jsonify({'error': 'Not found'}), 404
        # Get fairness reports for this model
        reports = db.get_fairness_reports(user['wallet_id'], model_id=model_id) if hasattr(db, 'get_fairness_reports') else []
        return jsonify({
            'id': m['id'],
            'name': m['name'],
            'version': m['version'],
            'description': m.get('description', ''),
            'stage': m['stage'],
            'job_id': m.get('job_id'),
            'model_path': m.get('model_path'),
            'metrics': json.loads(m.get('metrics') or '{}'),
            'tags': json.loads(m.get('tags') or '[]'),
            'config': json.loads(m.get('config') or '{}'),
            'created_at': m.get('created_at'),
            'updated_at': m.get('updated_at'),
            'fairness_reports': [
                {
                    'id': r['id'],
                    'report_data': json.loads(r.get('report_data') or '{}'),
                    'feature_importance': json.loads(r.get('feature_importance') or '{}'),
                    'created_at': r.get('created_at'),
                }
                for r in reports
            ],
        })

    # ── Register model ──
    @app.route('/api/client/registry', methods=['POST'])
    def api_register_model():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        name = data.get('name', '').strip()
        if not name:
            return jsonify({'error': 'Name is required'}), 400
        version = db.get_next_model_version(user['wallet_id'], name)
        model_id = db.register_model(
            wallet_id=user['wallet_id'],
            name=name,
            version=version,
            description=data.get('description', ''),
            job_id=data.get('job_id'),
            model_path=data.get('model_path'),
            metrics=json.dumps(data.get('metrics', {})),
            tags=json.dumps(data.get('tags', [])),
            config=json.dumps(data.get('config', {})),
        )
        if not model_id:
            return jsonify({'error': 'Failed to register model'}), 500
        return jsonify({'id': model_id, 'version': version, 'success': True}), 201

    # ── Update model ──
    @app.route('/api/client/registry/<int:model_id>', methods=['PUT'])
    def api_update_registry_model(model_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        updates = {}
        for field in ('name', 'description', 'stage', 'model_path'):
            if field in data:
                updates[field] = data[field]
        if 'tags' in data:
            updates['tags'] = json.dumps(data['tags'])
        if 'metrics' in data:
            updates['metrics'] = json.dumps(data['metrics'])
        db.update_registry_model(model_id, user['wallet_id'], **updates)
        return jsonify({'success': True})

    # ── Promote model stage ──
    @app.route('/api/client/registry/<int:model_id>/promote', methods=['POST'])
    def api_promote_model(model_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        stage = data.get('stage', 'staging')
        if stage not in ('draft', 'staging', 'production', 'archived'):
            return jsonify({'error': 'Invalid stage'}), 400
        db.update_registry_model(model_id, user['wallet_id'], stage=stage)
        return jsonify({'success': True, 'stage': stage})

    # ── Delete model ──
    @app.route('/api/client/registry/<int:model_id>', methods=['DELETE'])
    def api_delete_registry_model(model_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        db.delete_registry_model(model_id, user['wallet_id'])
        return jsonify({'success': True})

    # ── List all versions of a model (by name) ──
    @app.route('/api/client/registry/<int:model_id>/versions')
    def api_model_versions(model_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        m = db.get_registry_model(model_id, user['wallet_id'])
        if not m:
            return jsonify({'error': 'Not found'}), 404
        all_models = db.get_registry_models(user['wallet_id'])
        versions = []
        for mdl in all_models:
            if mdl['name'] == m['name']:
                versions.append({
                    'id': mdl['id'],
                    'version': mdl['version'],
                    'stage': mdl['stage'],
                    'metrics': json.loads(mdl.get('metrics') or '{}'),
                    'created_at': mdl.get('created_at'),
                    'description': mdl.get('description', ''),
                })
        versions.sort(key=lambda v: v['version'], reverse=True)
        return jsonify({'name': m['name'], 'versions': versions})

    # ── Auto-generate model card ──
    @app.route('/api/client/registry/<int:model_id>/card')
    def api_model_card(model_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        m = db.get_registry_model(model_id, user['wallet_id'])
        if not m:
            return jsonify({'error': 'Not found'}), 404
        metrics = json.loads(m.get('metrics') or '{}')
        config = json.loads(m.get('config') or '{}')
        tags = json.loads(m.get('tags') or '[]')
        # Build card from available metadata
        card = {
            'model_name': m['name'],
            'version': m['version'],
            'description': m.get('description', ''),
            'stage': m['stage'],
            'created_at': m.get('created_at'),
            'tags': tags,
            'intended_use': f"Fine-tuned model for tasks related to: {', '.join(tags) if tags else 'general use'}",
            'training_data': config.get('dataset', 'Not specified'),
            'training_method': config.get('training_method', config.get('method', 'Not specified')),
            'hyperparameters': {
                'learning_rate': config.get('learning_rate', config.get('lr')),
                'epochs': config.get('epochs'),
                'batch_size': config.get('batch_size'),
                'lora_r': config.get('lora_r'),
                'lora_alpha': config.get('lora_alpha'),
            },
            'metrics': metrics,
            'limitations': 'This model was fine-tuned on a specific dataset and may not generalize to all use cases. Always validate outputs before production use.',
            'ethical_considerations': 'Users should evaluate outputs for bias and harmful content. This model inherits limitations from its base model and training data.',
        }
        # Remove None values from hyperparameters
        card['hyperparameters'] = {k: v for k, v in card['hyperparameters'].items() if v is not None}
        # Get fairness reports if available
        reports = db.get_fairness_reports(user['wallet_id'], model_id=model_id) if hasattr(db, 'get_fairness_reports') else []
        if reports:
            card['fairness_summary'] = {
                'reports_count': len(reports),
                'latest_report': json.loads(reports[0].get('report_data') or '{}') if reports else {},
            }
        return jsonify(card)

    # ── Deploy model (save deployment config) ──
    @app.route('/api/client/registry/<int:model_id>/deploy', methods=['POST'])
    def api_deploy_model(model_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        m = db.get_registry_model(model_id, user['wallet_id'])
        if not m:
            return jsonify({'error': 'Not found'}), 404
        data = request.get_json(force=True)
        deploy_config = {
            'endpoint_name': data.get('endpoint_name', f"{m['name']}-endpoint"),
            'instance_type': data.get('instance_type', 'gpu.small'),
            'min_instances': data.get('min_instances', 1),
            'max_instances': data.get('max_instances', 1),
            'auto_scaling': data.get('auto_scaling', False),
            'deployed_at': time.time(),
            'model_id': model_id,
            'model_name': m['name'],
            'model_version': m['version'],
        }
        # Save deployment config in model's config field
        config = json.loads(m.get('config') or '{}')
        config['deployment'] = deploy_config
        db.update_registry_model(model_id, user['wallet_id'],
                                 config=json.dumps(config), stage='production')
        log_fn(f"[REGISTRY] Model {m['name']} v{m['version']} deployed as {deploy_config['endpoint_name']}")
        return jsonify({'success': True, 'deployment': deploy_config})

    # ── Duplicate model entry ──
    @app.route('/api/client/registry/<int:model_id>/duplicate', methods=['POST'])
    def api_duplicate_model(model_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        m = db.get_registry_model(model_id, user['wallet_id'])
        if not m:
            return jsonify({'error': 'Not found'}), 404
        data = request.get_json(force=True) if request.is_json else {}
        new_name = data.get('name', f"{m['name']}-copy")
        version = db.get_next_model_version(user['wallet_id'], new_name)
        new_id = db.register_model(
            wallet_id=user['wallet_id'],
            name=new_name,
            version=version,
            description=m.get('description', ''),
            job_id=m.get('job_id'),
            model_path=m.get('model_path'),
            metrics=m.get('metrics', '{}'),
            tags=m.get('tags', '[]'),
            config=m.get('config', '{}'),
        )
        return jsonify({'success': True, 'id': new_id, 'name': new_name, 'version': version}), 201

    # ── Compare models ──
    @app.route('/api/client/registry/compare', methods=['POST'])
    def api_compare_models():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        model_ids = data.get('model_ids', [])
        if len(model_ids) < 2:
            return jsonify({'error': 'At least 2 model IDs required'}), 400
        results = []
        for mid in model_ids[:5]:  # max 5 models
            m = db.get_registry_model(mid, user['wallet_id'])
            if m:
                results.append({
                    'id': m['id'],
                    'name': m['name'],
                    'version': m['version'],
                    'stage': m['stage'],
                    'metrics': json.loads(m.get('metrics') or '{}'),
                    'config': json.loads(m.get('config') or '{}'),
                    'tags': json.loads(m.get('tags') or '[]'),
                    'created_at': m.get('created_at'),
                })
        # Build comparison summary
        all_metric_keys = set()
        for r in results:
            all_metric_keys.update(r['metrics'].keys())
        return jsonify({
            'models': results,
            'metric_keys': sorted(all_metric_keys),
        })

    # ── Search / filter models ──
    @app.route('/api/client/registry/search')
    def api_search_registry():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        q = request.args.get('q', '').lower()
        stage = request.args.get('stage', '')
        tag = request.args.get('tag', '')
        all_models = db.get_registry_models(user['wallet_id'])
        results = []
        for m in all_models:
            tags = json.loads(m.get('tags') or '[]')
            if stage and m['stage'] != stage:
                continue
            if tag and tag not in tags:
                continue
            if q and q not in m['name'].lower() and q not in m.get('description', '').lower():
                continue
            results.append({
                'id': m['id'],
                'name': m['name'],
                'version': m['version'],
                'stage': m['stage'],
                'description': m.get('description', ''),
                'metrics': json.loads(m.get('metrics') or '{}'),
                'tags': tags,
                'created_at': m.get('created_at'),
            })
        return jsonify(results)

    # ── Export model artifacts ──
    @app.route('/api/client/registry/<int:model_id>/export')
    def api_export_model(model_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        model = db.get_registry_model(model_id, user['wallet_id'])
        if not model:
            return jsonify({'error': 'Model not found'}), 404
        model_path = model.get('model_path')
        if not model_path:
            return jsonify({'error': 'No model artifacts available for download'}), 404
        import os
        if not os.path.exists(model_path):
            return jsonify({'error': 'Model artifacts not found on disk'}), 404
        from flask import send_file
        return send_file(model_path, as_attachment=True,
                         download_name=f"model-{model_id}.tar.gz")

    # ── Update model tags ──
    @app.route('/api/client/registry/<int:model_id>/tags', methods=['PUT'])
    def api_update_model_tags(model_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        tags = data.get('tags', [])
        db.update_registry_model(model_id, user['wallet_id'], tags=json.dumps(tags))
        return jsonify({'success': True, 'tags': tags})

    # ── Upload model file ──
    @app.route('/api/client/registry/upload', methods=['POST'])
    def api_upload_model_file():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']

        if 'file' not in request.files:
            return jsonify({'error': 'No file provided'}), 400
        file = request.files['file']
        if not file.filename:
            return jsonify({'error': 'Empty filename'}), 400

        ALLOWED_MODEL_EXTENSIONS = {'.safetensors', '.bin', '.gguf', '.onnx', '.pt', '.pth'}
        ext = os.path.splitext(file.filename)[1].lower()
        if ext not in ALLOWED_MODEL_EXTENSIONS:
            return jsonify({'error': f'Unsupported file type. Allowed: {", ".join(ALLOWED_MODEL_EXTENSIONS)}'}), 400

        storage_dir = Path.home() / ".elysium_storage" / "models" / wallet_id
        storage_dir.mkdir(parents=True, exist_ok=True)

        safe_name = secure_filename(file.filename)
        out_path = storage_dir / safe_name
        file.save(str(out_path))

        log_fn(f"[REGISTRY] Model file uploaded: {safe_name} ({out_path.stat().st_size} bytes) (wallet={wallet_id})")
        return jsonify({'success': True, 'model_path': str(out_path)}), 201

    # ── Import model from URL/identifier ──
    @app.route('/api/client/registry/import-url', methods=['POST'])
    def api_import_model_url():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        wallet_id = user['wallet_id']

        data = request.get_json(force=True)
        url = data.get('url', '').strip()
        name = data.get('name', '').strip()

        if not url:
            return jsonify({'error': 'url is required'}), 400

        # For HuggingFace identifiers and URLs, store as-is (downloaded at training time)
        # For direct URLs, also store as reference
        model_path = url
        if not name:
            name = url.split('/')[-1] if '/' in url else url

        log_fn(f"[REGISTRY] Model imported by reference: {model_path} (wallet={wallet_id})")
        return jsonify({'success': True, 'model_path': model_path})
