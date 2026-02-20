"""
Elysium Experiment Tracking Routes
Track, compare, and analyze training experiments.
"""

import json
import time
import hashlib
import flask
from flask import jsonify, request


def init_experiment_routes(app, db, log_fn):
    """Register experiment tracking routes."""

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

    # ── List experiments ──
    @app.route('/api/client/experiments')
    def api_list_experiments():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        experiments = db.get_experiments(user['wallet_id'])
        result = []
        for exp in experiments:
            result.append({
                'id': exp['id'],
                'name': exp['name'],
                'description': exp.get('description', ''),
                'status': exp['status'],
                'tags': json.loads(exp.get('tags') or '[]'),
                'config': json.loads(exp.get('config') or '{}'),
                'metrics': json.loads(exp.get('metrics') or '{}'),
                'job_id': exp.get('job_id'),
                'created_at': exp.get('created_at'),
                'updated_at': exp.get('updated_at'),
            })
        return jsonify(result)

    # ── Get single experiment ──
    @app.route('/api/client/experiments/<int:exp_id>')
    def api_get_experiment(exp_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        exp = db.get_experiment(exp_id, user['wallet_id'])
        if not exp:
            return jsonify({'error': 'Not found'}), 404
        metrics_history = db.get_experiment_metrics(exp_id)
        return jsonify({
            'id': exp['id'],
            'name': exp['name'],
            'description': exp.get('description', ''),
            'status': exp['status'],
            'tags': json.loads(exp.get('tags') or '[]'),
            'config': json.loads(exp.get('config') or '{}'),
            'metrics': json.loads(exp.get('metrics') or '{}'),
            'job_id': exp.get('job_id'),
            'created_at': exp.get('created_at'),
            'updated_at': exp.get('updated_at'),
            'metrics_history': [
                {'step': m['step'], 'metrics': json.loads(m.get('metrics') or '{}'), 'created_at': m.get('created_at')}
                for m in metrics_history
            ],
        })

    # ── Create experiment ──
    @app.route('/api/client/experiments', methods=['POST'])
    def api_create_experiment():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        name = data.get('name', '').strip()
        if not name:
            return jsonify({'error': 'Name is required'}), 400
        exp_id = db.create_experiment(
            wallet_id=user['wallet_id'],
            name=name,
            description=data.get('description', ''),
            tags=json.dumps(data.get('tags', [])),
            config=json.dumps(data.get('config', {})),
            job_id=data.get('job_id'),
        )
        if not exp_id:
            return jsonify({'error': 'Failed to create experiment'}), 500
        return jsonify({'id': exp_id, 'success': True}), 201

    # ── Update experiment ──
    @app.route('/api/client/experiments/<int:exp_id>', methods=['PUT'])
    def api_update_experiment(exp_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        updates = {}
        if 'name' in data:
            updates['name'] = data['name']
        if 'description' in data:
            updates['description'] = data['description']
        if 'status' in data:
            updates['status'] = data['status']
        if 'tags' in data:
            updates['tags'] = json.dumps(data['tags'])
        if 'metrics' in data:
            updates['metrics'] = json.dumps(data['metrics'])
        db.update_experiment(exp_id, user['wallet_id'], **updates)
        return jsonify({'success': True})

    # ── Log metrics for an experiment ──
    @app.route('/api/client/experiments/<int:exp_id>/metrics', methods=['POST'])
    def api_log_experiment_metrics(exp_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        step = data.get('step', 0)
        metrics = data.get('metrics', {})
        db.log_experiment_metrics(exp_id, step, json.dumps(metrics))
        return jsonify({'success': True})

    # ── Compare experiments ──
    @app.route('/api/client/experiments/compare', methods=['POST'])
    def api_compare_experiments():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        ids = data.get('ids', [])
        if len(ids) < 2:
            return jsonify({'error': 'Need at least 2 experiments'}), 400
        results = []
        for eid in ids[:10]:
            exp = db.get_experiment(eid, user['wallet_id'])
            if exp:
                history = db.get_experiment_metrics(eid)
                results.append({
                    'id': exp['id'],
                    'name': exp['name'],
                    'config': json.loads(exp.get('config') or '{}'),
                    'metrics': json.loads(exp.get('metrics') or '{}'),
                    'status': exp['status'],
                    'metrics_history': [
                        {'step': m['step'], 'metrics': json.loads(m.get('metrics') or '{}')}
                        for m in history
                    ],
                })
        return jsonify(results)
