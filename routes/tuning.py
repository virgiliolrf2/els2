"""
Elysium Hyperparameter Tuning Routes
Bayesian optimization, grid/random search for training hyperparameters.
"""

import json
import time
import hashlib
import flask
from flask import jsonify, request


def init_tuning_routes(app, db, log_fn, tuning_engine=None):
    """Register hyperparameter tuning routes."""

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

    # ── List tuning jobs ──
    @app.route('/api/client/tuning')
    def api_list_tuning():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        jobs = db.get_tuning_jobs(user['wallet_id'])
        result = []
        for j in jobs:
            result.append({
                'id': j['id'],
                'name': j['name'],
                'base_model': j['base_model'],
                'dataset': j.get('dataset'),
                'strategy': j['strategy'],
                'max_trials': j['max_trials'],
                'status': j['status'],
                'best_trial': json.loads(j.get('best_trial') or 'null'),
                'search_space': json.loads(j.get('search_space') or '{}'),
                'created_at': j.get('created_at'),
                'completed_at': j.get('completed_at'),
            })
        return jsonify(result)

    # ── Get tuning job with trials ──
    @app.route('/api/client/tuning/<int:job_id>')
    def api_get_tuning(job_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        job = db.get_tuning_job(job_id, user['wallet_id'])
        if not job:
            return jsonify({'error': 'Not found'}), 404
        trials = db.get_tuning_trials(job_id)
        return jsonify({
            'id': job['id'],
            'name': job['name'],
            'base_model': job['base_model'],
            'dataset': job.get('dataset'),
            'strategy': job['strategy'],
            'max_trials': job['max_trials'],
            'status': job['status'],
            'best_trial': json.loads(job.get('best_trial') or 'null'),
            'search_space': json.loads(job.get('search_space') or '{}'),
            'created_at': job.get('created_at'),
            'completed_at': job.get('completed_at'),
            'trials': [
                {
                    'id': t['id'],
                    'trial_number': t['trial_number'],
                    'params': json.loads(t.get('params') or '{}'),
                    'metrics': json.loads(t.get('metrics') or '{}'),
                    'status': t['status'],
                    'duration': t.get('duration'),
                    'created_at': t.get('created_at'),
                }
                for t in trials
            ],
        })

    # ── Create tuning job ──
    @app.route('/api/client/tuning', methods=['POST'])
    def api_create_tuning():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        name = data.get('name', '').strip()
        base_model = data.get('base_model', '').strip()
        if not name or not base_model:
            return jsonify({'error': 'name and base_model are required'}), 400
        max_trials = data.get('max_trials', 20)
        try:
            max_trials = int(max_trials)
        except (TypeError, ValueError):
            return jsonify({'error': 'max_trials must be an integer'}), 400
        if not (1 <= max_trials <= 500):
            return jsonify({'error': 'max_trials must be between 1 and 500'}), 400
        strategy = data.get('strategy', 'bayesian')
        if strategy not in ('bayesian', 'random', 'grid'):
            return jsonify({'error': 'strategy must be one of: bayesian, random, grid'}), 400
        search_space = data.get('search_space', {
            'learning_rate': {'type': 'log_uniform', 'low': 1e-5, 'high': 1e-3},
            'lora_r': {'type': 'categorical', 'values': [4, 8, 16, 32]},
            'lora_alpha': {'type': 'categorical', 'values': [16, 32, 64]},
            'batch_size': {'type': 'categorical', 'values': [4, 8, 16]},
            'epochs': {'type': 'int', 'low': 1, 'high': 10},
        })
        job_id = db.create_tuning_job(
            wallet_id=user['wallet_id'],
            name=name,
            base_model=base_model,
            dataset=data.get('dataset', ''),
            search_space=json.dumps(search_space),
            strategy=strategy,
            max_trials=max_trials,
        )
        if not job_id:
            return jsonify({'error': 'Failed to create tuning job'}), 500

        # Auto-start tuning via engine if available
        if tuning_engine and data.get('auto_start', True):
            try:
                tuning_engine.start_tuning(job_id, user['wallet_id'])
                db.update_tuning_job(job_id, user['wallet_id'], status='running')
                log_fn(f"[TUNING] Started tuning job {job_id} ({data.get('strategy', 'bayesian')})")
            except Exception as e:
                log_fn(f"[TUNING] Failed to auto-start job {job_id}: {e}")

        return jsonify({'id': job_id, 'success': True}), 201

    # ── Update tuning job ──
    @app.route('/api/client/tuning/<int:job_id>', methods=['PUT'])
    def api_update_tuning(job_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        updates = {}
        if 'status' in data:
            updates['status'] = data['status']
            if data['status'] in ('completed', 'cancelled'):
                updates['completed_at'] = time.time()
            # Stop tuning engine if cancelling
            if data['status'] == 'cancelled' and tuning_engine:
                try:
                    tuning_engine.stop_tuning(job_id, user['wallet_id'])
                    log_fn(f"[TUNING] Cancelled tuning job {job_id}")
                except Exception:
                    pass
            # Start tuning engine if resuming
            if data['status'] == 'running' and tuning_engine:
                try:
                    tuning_engine.start_tuning(job_id, user['wallet_id'])
                    log_fn(f"[TUNING] Resumed tuning job {job_id}")
                except Exception:
                    pass
        if 'best_trial' in data:
            updates['best_trial'] = json.dumps(data['best_trial'])
        db.update_tuning_job(job_id, user['wallet_id'], **updates)
        return jsonify({'success': True})

    # ── Log trial result ──
    @app.route('/api/client/tuning/<int:job_id>/trials', methods=['POST'])
    def api_create_trial(job_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        trial_id = db.create_tuning_trial(
            tuning_job_id=job_id,
            trial_number=data.get('trial_number', 0),
            params=json.dumps(data.get('params', {})),
        )
        if not trial_id:
            return jsonify({'error': 'Failed'}), 500
        return jsonify({'id': trial_id, 'success': True}), 201

    # ── Update trial ──
    @app.route('/api/client/tuning/trials/<int:trial_id>', methods=['PUT'])
    def api_update_trial(trial_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        updates = {}
        if 'metrics' in data:
            updates['metrics'] = json.dumps(data['metrics'])
        if 'status' in data:
            updates['status'] = data['status']
        if 'duration' in data:
            updates['duration'] = data['duration']
        db.update_tuning_trial(trial_id, **updates)
        return jsonify({'success': True})
