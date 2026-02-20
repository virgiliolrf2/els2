"""
Elysium Model Monitoring Routes
Drift detection, alerting, and continuous model quality tracking.
"""

import json
import time
import hashlib
import flask
from flask import jsonify, request


def init_monitoring_routes(app, db, log_fn, monitor_worker=None):
    """Register model monitoring routes."""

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

    # ── List monitors ──
    @app.route('/api/client/monitors')
    def api_list_monitors():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        monitors = db.get_monitors(user['wallet_id'])
        result = []
        for m in monitors:
            result.append({
                'id': m['id'],
                'model_id': m['model_id'],
                'model_name': m.get('model_name', 'Unknown'),
                'status': m['status'],
                'baseline': json.loads(m.get('baseline') or '{}'),
                'alert_threshold': m.get('alert_threshold', 0.1),
                'check_interval': m.get('check_interval', 3600),
                'last_check': m.get('last_check'),
                'created_at': m.get('created_at'),
            })
        return jsonify(result)

    # ── Get monitor detail ──
    @app.route('/api/client/monitors/<int:monitor_id>')
    def api_get_monitor(monitor_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        m = db.get_monitor(monitor_id, user['wallet_id'])
        if not m:
            return jsonify({'error': 'Not found'}), 404
        return jsonify({
            'id': m['id'],
            'model_id': m['model_id'],
            'status': m['status'],
            'baseline': json.loads(m.get('baseline') or '{}'),
            'alert_threshold': m.get('alert_threshold', 0.1),
            'check_interval': m.get('check_interval', 3600),
            'last_check': m.get('last_check'),
            'created_at': m.get('created_at'),
        })

    # ── Create monitor ──
    @app.route('/api/client/monitors', methods=['POST'])
    def api_create_monitor():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        model_id = data.get('model_id')
        if not model_id:
            return jsonify({'error': 'model_id required'}), 400
        alert_threshold = data.get('alert_threshold', 0.1)
        check_interval = data.get('check_interval', 3600)
        try:
            alert_threshold = float(alert_threshold)
            check_interval = int(check_interval)
        except (TypeError, ValueError):
            return jsonify({'error': 'Invalid threshold or interval'}), 400
        if alert_threshold <= 0:
            return jsonify({'error': 'alert_threshold must be > 0'}), 400
        if check_interval < 60:
            return jsonify({'error': 'check_interval must be >= 60 seconds'}), 400

        # Auto-capture baseline via MonitorWorker if available
        baseline = data.get('baseline', {})
        if not baseline and monitor_worker:
            try:
                sample_outputs = data.get('sample_outputs', [])
                baseline = monitor_worker.capture_baseline(
                    model_id, user['wallet_id'], sample_outputs=sample_outputs
                )
                log_fn(f"[MONITOR] Captured baseline for model {model_id}")
            except Exception as e:
                log_fn(f"[MONITOR] Baseline capture failed: {e}")

        monitor_id = db.create_monitor(
            model_id=model_id,
            wallet_id=user['wallet_id'],
            baseline=json.dumps(baseline),
            alert_threshold=alert_threshold,
            check_interval=check_interval,
        )
        if not monitor_id:
            return jsonify({'error': 'Failed'}), 500
        return jsonify({'id': monitor_id, 'success': True}), 201

    # ── Update monitor ──
    @app.route('/api/client/monitors/<int:monitor_id>', methods=['PUT'])
    def api_update_monitor(monitor_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        updates = {}
        if 'status' in data:
            updates['status'] = data['status']
        if 'alert_threshold' in data:
            updates['alert_threshold'] = data['alert_threshold']
        if 'check_interval' in data:
            updates['check_interval'] = data['check_interval']
        if 'baseline' in data:
            updates['baseline'] = json.dumps(data['baseline'])
        db.update_monitor(monitor_id, user['wallet_id'], **updates)
        return jsonify({'success': True})

    # ── Get alerts ──
    @app.route('/api/client/monitors/alerts')
    def api_list_alerts():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        alerts = db.get_monitor_alerts(user['wallet_id'])
        result = []
        for a in alerts:
            result.append({
                'id': a['id'],
                'monitor_id': a['monitor_id'],
                'alert_type': a['alert_type'],
                'severity': a['severity'],
                'message': a['message'],
                'details': json.loads(a.get('details') or '{}'),
                'acknowledged': bool(a.get('acknowledged')),
                'created_at': a.get('created_at'),
            })
        return jsonify(result)

    # ── Acknowledge alert ──
    @app.route('/api/client/monitors/alerts/<int:alert_id>/ack', methods=['POST'])
    def api_ack_alert(alert_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        db.acknowledge_alert(alert_id, user['wallet_id'])
        return jsonify({'success': True})

    # ── Report drift (called by monitoring worker) ──
    @app.route('/api/client/monitors/<int:monitor_id>/report', methods=['POST'])
    def api_report_drift(monitor_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        drift_score = data.get('drift_score', 0)
        m = db.get_monitor(monitor_id, user['wallet_id'])
        if not m:
            return jsonify({'error': 'Not found'}), 404
        threshold = m.get('alert_threshold', 0.1)
        db.update_monitor(monitor_id, user['wallet_id'], last_check=time.time())
        if drift_score > threshold:
            severity = 'critical' if drift_score > threshold * 2 else 'warning'
            db.create_monitor_alert(
                monitor_id=monitor_id,
                alert_type=data.get('type', 'data_drift'),
                severity=severity,
                message=f"Drift detected: {drift_score:.4f} exceeds threshold {threshold}",
                details=json.dumps(data.get('details', {})),
            )
        return jsonify({'success': True, 'alert_triggered': drift_score > threshold})
