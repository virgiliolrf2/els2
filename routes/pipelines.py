"""
Elysium ML Pipeline Routes
Visual DAG pipelines: Dataset → Preprocess → Train → Evaluate → Register → Deploy.
"""

import json
import time
import hashlib
import flask
from flask import jsonify, request


def init_pipeline_routes(app, db, log_fn, pipeline_engine=None):
    """Register ML pipeline routes."""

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

    PIPELINE_TEMPLATES = {
        'fine-tune-deploy': {
            'name': 'Fine-tune & Deploy',
            'description': 'Upload dataset, fine-tune model, evaluate, and deploy to production.',
            'steps': [
                {'id': 'upload', 'type': 'dataset', 'label': 'Upload Dataset'},
                {'id': 'preprocess', 'type': 'process', 'label': 'Preprocess Data'},
                {'id': 'train', 'type': 'train', 'label': 'Fine-tune Model'},
                {'id': 'evaluate', 'type': 'evaluate', 'label': 'Evaluate Model'},
                {'id': 'register', 'type': 'register', 'label': 'Register Model'},
                {'id': 'deploy', 'type': 'deploy', 'label': 'Deploy to Production'},
            ],
        },
        'train-evaluate': {
            'name': 'Train & Evaluate',
            'description': 'Train a model and evaluate performance metrics.',
            'steps': [
                {'id': 'upload', 'type': 'dataset', 'label': 'Upload Dataset'},
                {'id': 'train', 'type': 'train', 'label': 'Train Model'},
                {'id': 'evaluate', 'type': 'evaluate', 'label': 'Evaluate Model'},
                {'id': 'register', 'type': 'register', 'label': 'Register Model'},
            ],
        },
        'retrain-monitor': {
            'name': 'Retrain on Drift',
            'description': 'Monitor production model, retrain when drift is detected.',
            'steps': [
                {'id': 'monitor', 'type': 'monitor', 'label': 'Monitor Drift'},
                {'id': 'fetch_data', 'type': 'dataset', 'label': 'Fetch New Data'},
                {'id': 'retrain', 'type': 'train', 'label': 'Retrain Model'},
                {'id': 'evaluate', 'type': 'evaluate', 'label': 'Evaluate'},
                {'id': 'ab_test', 'type': 'ab_test', 'label': 'A/B Test'},
                {'id': 'promote', 'type': 'deploy', 'label': 'Promote Winner'},
            ],
        },
    }

    # ── Get templates ──
    @app.route('/api/client/pipelines/templates')
    def api_pipeline_templates():
        return jsonify(PIPELINE_TEMPLATES)

    # ── List pipelines ──
    @app.route('/api/client/pipelines')
    def api_list_pipelines():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        pipelines = db.get_pipelines(user['wallet_id'])
        result = []
        for p in pipelines:
            result.append({
                'id': p['id'],
                'name': p['name'],
                'description': p.get('description', ''),
                'template': p.get('template', 'custom'),
                'steps': json.loads(p.get('steps') or '[]'),
                'schedule': p.get('schedule'),
                'status': p['status'],
                'last_run': p.get('last_run'),
                'created_at': p.get('created_at'),
            })
        return jsonify(result)

    # ── Get pipeline with runs ──
    @app.route('/api/client/pipelines/<int:pipeline_id>')
    def api_get_pipeline(pipeline_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        p = db.get_pipeline(pipeline_id, user['wallet_id'])
        if not p:
            return jsonify({'error': 'Not found'}), 404
        runs = db.get_pipeline_runs(pipeline_id)
        return jsonify({
            'id': p['id'],
            'name': p['name'],
            'description': p.get('description', ''),
            'template': p.get('template', 'custom'),
            'steps': json.loads(p.get('steps') or '[]'),
            'schedule': p.get('schedule'),
            'status': p['status'],
            'last_run': p.get('last_run'),
            'created_at': p.get('created_at'),
            'runs': [
                {
                    'id': r['id'],
                    'status': r['status'],
                    'step_results': json.loads(r.get('step_results') or '{}'),
                    'started_at': r.get('started_at'),
                    'completed_at': r.get('completed_at'),
                }
                for r in runs
            ],
        })

    # ── Create pipeline ──
    @app.route('/api/client/pipelines', methods=['POST'])
    def api_create_pipeline():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        name = data.get('name', '').strip()
        if not name:
            return jsonify({'error': 'name required'}), 400
        template = data.get('template', 'custom')
        steps = data.get('steps')
        if not steps and template in PIPELINE_TEMPLATES:
            steps = PIPELINE_TEMPLATES[template]['steps']
        pipeline_id = db.create_pipeline(
            wallet_id=user['wallet_id'],
            name=name,
            description=data.get('description', ''),
            template=template,
            steps=json.dumps(steps or []),
            schedule=data.get('schedule'),
        )
        if not pipeline_id:
            return jsonify({'error': 'Failed'}), 500
        return jsonify({'id': pipeline_id, 'success': True}), 201

    # ── Update pipeline ──
    @app.route('/api/client/pipelines/<int:pipeline_id>', methods=['PUT'])
    def api_update_pipeline(pipeline_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        updates = {}
        for field in ('name', 'description', 'schedule', 'status'):
            if field in data:
                updates[field] = data[field]
        if 'steps' in data:
            updates['steps'] = json.dumps(data['steps'])
        db.update_pipeline(pipeline_id, user['wallet_id'], **updates)
        return jsonify({'success': True})

    # ── Delete pipeline ──
    @app.route('/api/client/pipelines/<int:pipeline_id>', methods=['DELETE'])
    def api_delete_pipeline(pipeline_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        db.delete_pipeline(pipeline_id, user['wallet_id'])
        return jsonify({'success': True})

    # ── Run pipeline ──
    @app.route('/api/client/pipelines/<int:pipeline_id>/run', methods=['POST'])
    def api_run_pipeline(pipeline_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        p = db.get_pipeline(pipeline_id, user['wallet_id'])
        if not p:
            return jsonify({'error': 'Not found'}), 404

        # Use PipelineEngine for real execution if available
        if pipeline_engine:
            run_id = pipeline_engine.execute_pipeline(pipeline_id, user['wallet_id'])
            if not run_id:
                return jsonify({'error': 'Failed to start pipeline'}), 500
            db.update_pipeline(pipeline_id, user['wallet_id'], status='active', last_run=time.time())
            log_fn(f"[PIPELINE] Started pipeline {pipeline_id} run {run_id}")
            return jsonify({'run_id': run_id, 'success': True}), 201

        # Fallback: just create a run record
        run_id = db.create_pipeline_run(pipeline_id)
        db.update_pipeline(pipeline_id, user['wallet_id'], status='active', last_run=time.time())
        return jsonify({'run_id': run_id, 'success': True}), 201
