"""
Elysium A/B Testing Routes
Traffic splitting, per-variant metrics, promote/rollback.
"""

import json
import time
import hashlib
import flask
from flask import jsonify, request


def init_ab_testing_routes(app, db, log_fn, ab_router=None):
    """Register A/B testing routes."""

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

    # ── List A/B tests ──
    @app.route('/api/client/ab-tests')
    def api_list_ab_tests():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        tests = db.get_ab_tests(user['wallet_id'])
        result = []
        for t in tests:
            result.append({
                'id': t['id'],
                'name': t['name'],
                'model_a_id': t['model_a_id'],
                'model_b_id': t['model_b_id'],
                'traffic_split': t.get('traffic_split', 0.5),
                'status': t['status'],
                'metrics': json.loads(t.get('metrics') or '{}'),
                'winner': t.get('winner'),
                'created_at': t.get('created_at'),
                'completed_at': t.get('completed_at'),
            })
        return jsonify(result)

    # ── Get A/B test ──
    @app.route('/api/client/ab-tests/<int:test_id>')
    def api_get_ab_test(test_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        t = db.get_ab_test(test_id, user['wallet_id'])
        if not t:
            return jsonify({'error': 'Not found'}), 404
        # Resolve model names
        model_a = db.get_registry_model(t['model_a_id'], user['wallet_id']) if hasattr(db, 'get_registry_model') else None
        model_b = db.get_registry_model(t['model_b_id'], user['wallet_id']) if hasattr(db, 'get_registry_model') else None

        # Get live metrics from ABRouter if available
        metrics = json.loads(t.get('metrics') or '{}')
        suggested_winner = t.get('winner')
        if ab_router and t['status'] == 'running':
            try:
                live_metrics = ab_router.get_test_metrics(test_id)
                if live_metrics:
                    metrics = live_metrics
                winner = ab_router.determine_winner(test_id)
                if winner:
                    suggested_winner = winner
            except Exception:
                pass

        return jsonify({
            'id': t['id'],
            'name': t['name'],
            'model_a_id': t['model_a_id'],
            'model_b_id': t['model_b_id'],
            'model_a_name': model_a['name'] if model_a else 'Unknown',
            'model_b_name': model_b['name'] if model_b else 'Unknown',
            'traffic_split': t.get('traffic_split', 0.5),
            'status': t['status'],
            'metrics': metrics,
            'winner': suggested_winner,
            'created_at': t.get('created_at'),
            'completed_at': t.get('completed_at'),
        })

    # ── Create A/B test ──
    @app.route('/api/client/ab-tests', methods=['POST'])
    def api_create_ab_test():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        name = data.get('name', '').strip()
        model_a = data.get('model_a_id')
        model_b = data.get('model_b_id')
        if not name or not model_a or not model_b:
            return jsonify({'error': 'name, model_a_id, model_b_id required'}), 400
        traffic_split = data.get('traffic_split', 0.5)
        try:
            traffic_split = float(traffic_split)
        except (TypeError, ValueError):
            return jsonify({'error': 'traffic_split must be a number'}), 400
        if not (0 < traffic_split < 1):
            return jsonify({'error': 'traffic_split must be between 0 and 1 (exclusive)'}), 400
        test_id = db.create_ab_test(
            wallet_id=user['wallet_id'],
            name=name,
            model_a_id=model_a,
            model_b_id=model_b,
            traffic_split=traffic_split,
        )
        if not test_id:
            return jsonify({'error': 'Failed'}), 500

        # Reload ABRouter to pick up new test
        if ab_router:
            try:
                ab_router.load_active_tests()
                log_fn(f"[AB] Created test {test_id}, router reloaded")
            except Exception:
                pass

        return jsonify({'id': test_id, 'success': True}), 201

    # ── Update A/B test ──
    @app.route('/api/client/ab-tests/<int:test_id>', methods=['PUT'])
    def api_update_ab_test(test_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        updates = {}
        if 'traffic_split' in data:
            updates['traffic_split'] = data['traffic_split']
        if 'status' in data:
            updates['status'] = data['status']
            if data['status'] in ('completed', 'stopped'):
                updates['completed_at'] = time.time()
        if 'metrics' in data:
            updates['metrics'] = json.dumps(data['metrics'])
        if 'winner' in data:
            updates['winner'] = data['winner']
        db.update_ab_test(test_id, user['wallet_id'], **updates)

        # Flush metrics and reload router on status changes
        if ab_router and 'status' in data:
            try:
                ab_router.flush_metrics_to_db()
                ab_router.load_active_tests()
            except Exception:
                pass

        return jsonify({'success': True})

    # ── Promote winner ──
    @app.route('/api/client/ab-tests/<int:test_id>/promote', methods=['POST'])
    def api_promote_ab_winner(test_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        winner = data.get('winner', 'a')
        t = db.get_ab_test(test_id, user['wallet_id'])
        if not t:
            return jsonify({'error': 'Not found'}), 404
        winner_model_id = t['model_a_id'] if winner == 'a' else t['model_b_id']
        # Promote to production
        if hasattr(db, 'update_registry_model'):
            db.update_registry_model(winner_model_id, user['wallet_id'], stage='production')
        db.update_ab_test(test_id, user['wallet_id'], status='completed', winner=winner, completed_at=time.time())
        return jsonify({'success': True, 'promoted_model_id': winner_model_id})
