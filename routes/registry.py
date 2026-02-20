"""
Elysium Model Registry Routes
Version, manage, and promote trained models.
"""

import json
import time
import hashlib
import flask
from flask import jsonify, request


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
