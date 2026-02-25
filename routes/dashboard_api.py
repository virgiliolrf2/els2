"""
Dashboard API routes — login, account, billing, stats.
Extracted from elysium_master.py for V2 modular architecture.
"""

import os
import time
import secrets
import hashlib
import flask
from flask import jsonify, request
from werkzeug.security import check_password_hash

PLAN_MAX_PARAMS = {
    'free': 7e9,
    'pro': 70e9,
    'enterprise': 70e9,
}

BILLING_PLAN_CATALOG = {
    'free': {
        'name': 'Free Plan',
        'amount': 0,
        'gpu_hours_included': 5,
        'price_per_extra_hour': 0.50,
    },
    'pro': {
        'name': 'Pro Plan',
        'amount': 2900,
        'gpu_hours_included': 50,
        'price_per_extra_hour': 0.45,
    },
    'enterprise': {
        'name': 'Enterprise Plan',
        'amount': 19900,
        'gpu_hours_included': 250,
        'price_per_extra_hour': 0.35,
    },
}


def init_dashboard_api_routes(app, db, log_fn):
    """Register dashboard-facing API routes."""

    def log_master(msg, **kw):
        log_fn(msg)

    # --- Auth helpers ---

    def verify_api_key():
        key = (request.headers.get('X-API-Key')
               or request.headers.get('Authorization', '').replace('Bearer ', '')
               or request.args.get('api_key', ''))
        if not key or not key.startswith('elk_'):
            return None
        key_hash = hashlib.sha256(key.encode()).hexdigest()
        key_data = db.get_api_key_by_hash(key_hash)
        if not key_data:
            return None
        if key_data.get('expires_at') and key_data['expires_at'] < time.time():
            return None
        return key_data.get('wallet_id')

    def generate_client_api_key(wallet_id, user_email, name="default"):
        for attempt in range(3):
            raw_key = f"elk_{secrets.token_hex(24)}"
            key_prefix = raw_key[:8]
            key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
            success = db.create_api_key(key_hash, key_prefix, user_email, wallet_id, name, key_value=raw_key)
            if success:
                stored = db.get_api_key_by_hash(key_hash)
                if stored and stored.get('wallet_id') == wallet_id:
                    return raw_key, key_prefix
        raise RuntimeError("Failed to generate API key after 3 attempts")

    def _resolve_user():
        wallet_id = verify_api_key()
        if wallet_id:
            return db.get_user_by_wallet(wallet_id)
        if 'user_id' in flask.session:
            return db.get_user_by_email(flask.session['user_id'])
        return None

    # --- LOGIN ---

    @app.route('/api/client/login', methods=['POST'])
    def api_client_login():
        d = request.get_json(silent=True) or {}
        email = d.get('email', '').strip().lower()
        password = d.get('password', '')

        if not email or not password:
            return jsonify({"error": "Email and password required"}), 400

        user = db.get_user_by_email(email)
        if not user or not check_password_hash(user.get('password_hash', ''), password):
            return jsonify({"error": "Invalid email or password"}), 401

        if not user.get('email_verified', 0):
            return jsonify({"error": "Please verify your email before logging in."}), 401

        wallet_id = user['wallet_id']

        try:
            raw_key, _ = generate_client_api_key(wallet_id, email, name="dashboard-session")
        except RuntimeError:
            return jsonify({"error": "Server error creating session. Please try again."}), 500

        flask.session['user_id'] = email
        flask.session['wallet_id'] = wallet_id

        return jsonify({
            "api_key": raw_key,
            "wallet_id": wallet_id,
            "email": email,
            "balance": user.get('balance', 0),
            "plan": user.get('plan', 'free'),
        })

    # --- ACCOUNT ---

    @app.route('/api/v1/account', methods=['GET'])
    def api_v1_account():
        wallet_id = verify_api_key()
        if not wallet_id:
            if 'user_id' not in flask.session:
                return jsonify({'error': 'Unauthorized'}), 401
            u = db.get_user_by_email(flask.session['user_id'])
            wallet_id = u['wallet_id'] if u else ''

        user = db.get_user_by_wallet(wallet_id)
        if not user:
            return jsonify({'error': 'User not found'}), 404

        plan_name = user.get('plan', 'free')
        balance = float(user.get('balance', 0) or 0)
        spending_limit = user.get('spending_limit')

        subscription = db.get_user_subscription(wallet_id) if hasattr(db, 'get_user_subscription') else None
        if subscription:
            hours_included = subscription.get('gpu_hours_included', 0)
            hours_used = float(subscription.get('gpu_hours_used', 0) or 0)
        else:
            hours_used = 0.0
            if plan_name == 'enterprise':
                hours_included = 250
            elif plan_name == 'pro':
                hours_included = 50
            else:
                hours_included = 5

        max_model = PLAN_MAX_PARAMS.get(plan_name, 1e9)
        max_model_display = f"{max_model/1e9:.0f}B"
        plan_limits_display = {k: f"{v/1e9:.0f}B" for k, v in PLAN_MAX_PARAMS.items()}

        return jsonify({
            'wallet_id': wallet_id,
            'email': user.get('email', ''),
            'plan': plan_name,
            'balance': round(balance, 2),
            'spending_limit': spending_limit,
            'subscription': {
                'gpu_hours_included': hours_included,
                'gpu_hours_used': round(hours_used, 2),
                'gpu_hours_remaining': round(max(0, hours_included - hours_used), 2),
                'max_model_params': max_model_display,
            },
            'plan_limits': plan_limits_display,
        })

    # --- BILLING OVERVIEW ---

    @app.route('/api/client/billing/overview', methods=['GET'])
    def api_billing_overview():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        wallet_id = user['wallet_id']
        sub = db.get_user_subscription(wallet_id) if hasattr(db, 'get_user_subscription') else None
        plan = db.get_user_plan(wallet_id) if hasattr(db, 'get_user_plan') else None
        txs = db.get_user_transactions(wallet_id) if hasattr(db, 'get_user_transactions') else []
        pm = db.get_payment_method(wallet_id) if hasattr(db, 'get_payment_method') else None

        current_plan = user.get('plan', 'free')
        catalog_entry = BILLING_PLAN_CATALOG.get(current_plan, BILLING_PLAN_CATALOG['free'])

        if sub:
            gpu_hours_used = float(sub.get('gpu_hours_used', 0) or 0)
            gpu_hours_included = plan.get('gpu_hours_included', 0) if plan else catalog_entry['gpu_hours_included']
        else:
            gpu_hours_used = 0.0
            try:
                _now = time.time()
                _t = time.localtime(_now)
                _month_start = time.mktime((_t.tm_year, _t.tm_mon, 1, 0, 0, 0, 0, 0, -1))
                with db.get_cursor() as _cur:
                    _cur.execute(db._fix_query(
                        "SELECT COALESCE(SUM(gpu_hours_used), 0) as total FROM client_jobs WHERE wallet_id=%s AND created_at >= %s"
                    ), (wallet_id, _month_start))
                    _row = _cur.fetchone()
                    if _row:
                        gpu_hours_used = float(_row['total'] if isinstance(_row, dict) else _row[0] or 0)
            except Exception:
                pass
            gpu_hours_included = catalog_entry['gpu_hours_included']

        extra_hours = max(0, gpu_hours_used - gpu_hours_included) if gpu_hours_included > 0 else 0
        extra_rate = catalog_entry.get('price_per_extra_hour', 0.50)
        extra_cost = round(extra_hours * extra_rate, 2)

        return jsonify({
            'balance': float(user.get('balance', 0) or 0),
            'plan': current_plan,
            'plan_name': catalog_entry.get('name', 'Free Plan'),
            'subscription': dict(sub) if sub else None,
            'plan_details': dict(plan) if plan else {'gpu_hours_included': gpu_hours_included, 'name': catalog_entry.get('name')},
            'gpu_hours_used': gpu_hours_used,
            'gpu_hours_included': gpu_hours_included,
            'extra_hours': extra_hours,
            'extra_cost': extra_cost,
            'extra_rate': extra_rate,
            'transactions': [dict(t) for t in (txs[:20] if txs else [])],
            'spending_limit': user.get('spending_limit'),
            'payment_method': {
                'has_card': True,
                'brand': pm.get('brand', ''),
                'last4': pm.get('last4', ''),
                'exp_month': pm.get('exp_month', 0),
                'exp_year': pm.get('exp_year', 0),
            } if pm else {'has_card': False},
            'stripe_publishable_key': os.environ.get('STRIPE_PUBLISHABLE_KEY', ''),
        })

    # --- BILLING: GET BALANCE ---

    @app.route('/api/client/billing', methods=['GET'])
    def api_billing():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        return jsonify({
            'balance': float(user.get('balance', 0) or 0),
            'plan': user.get('plan', 'free'),
            'wallet_id': user['wallet_id'],
        })

    # --- BILLING: ADD CREDITS ---

    @app.route('/api/client/billing/credits', methods=['POST'])
    def api_add_credits():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        data = request.get_json(silent=True) or {}
        amount = data.get('amount', 0)
        session_id = data.get('session_id')

        if session_id:
            # Stripe verification would go here
            pass

        if not amount or float(amount) <= 0:
            return jsonify({'error': 'Invalid amount'}), 400

        wallet_id = user['wallet_id']
        try:
            with db.get_cursor(commit=True) as cur:
                cur.execute(db._fix_query(
                    "UPDATE users SET balance = balance + %s WHERE wallet_id = %s"
                ), (float(amount), wallet_id))
            new_user = db.get_user_by_wallet(wallet_id)
            new_bal = float(new_user.get('balance', 0) or 0) if new_user else 0
            return jsonify({'success': True, 'new_balance': new_bal})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    # --- BILLING: SPENDING LIMIT ---

    @app.route('/api/client/billing/spending-limit', methods=['GET', 'POST'])
    def api_spending_limit():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        wallet_id = user['wallet_id']

        if request.method == 'GET':
            return jsonify({'spending_limit': user.get('spending_limit')})

        data = request.get_json(silent=True) or {}
        limit_val = data.get('limit')

        try:
            if hasattr(db, 'update_spending_limit'):
                db.update_spending_limit(wallet_id, limit_val)
            else:
                with db.get_cursor(commit=True) as cur:
                    cur.execute(db._fix_query(
                        "UPDATE users SET spending_limit=%s WHERE wallet_id=%s"
                    ), (limit_val, wallet_id))
            return jsonify({'success': True, 'spending_limit': limit_val})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    # --- JOB LOGS (from DB) ---

    @app.route('/api/v1/jobs/<job_id>/logs', methods=['GET'])
    def api_v1_job_logs(job_id):
        wallet_id = verify_api_key()
        if not wallet_id:
            if 'user_id' not in flask.session:
                return jsonify({'error': 'Unauthorized'}), 401
            u = db.get_user_by_email(flask.session['user_id'])
            wallet_id = u['wallet_id'] if u else ''

        level = request.args.get('level', '')
        limit = int(request.args.get('limit', 500))

        raw_logs = db.get_job_logs(job_id, limit=limit)
        logs = []
        for log in (raw_logs or []):
            entry = {
                'timestamp': log.get('timestamp'),
                'level': 'info',
                'message': log.get('message', ''),
                'source': 'system',
            }
            msg_lower = entry['message'].lower()
            if 'error' in msg_lower or 'fail' in msg_lower:
                entry['level'] = 'error'
            elif 'warn' in msg_lower:
                entry['level'] = 'warn'
            if not level or entry['level'] == level:
                logs.append(entry)

        return jsonify({'logs': logs, 'total': len(logs)})

    # --- JOB ESTIMATE ---

    @app.route('/api/v1/jobs/estimate', methods=['POST'])
    def api_v1_estimate():
        wallet_id = verify_api_key()
        if not wallet_id:
            return jsonify({'error': 'Unauthorized'}), 401

        data = request.get_json(silent=True) or {}
        epochs = data.get('epochs', 1)
        # Simple cost estimate
        gpu_hours = max(0.1, epochs * 0.5)
        estimated_cost = round(gpu_hours * 0.50, 2)

        return jsonify({
            'estimated_cost': estimated_cost,
            'estimated_time': f"{gpu_hours:.1f}h",
            'gpu_hours': gpu_hours,
        })

    # Store helpers on app for external use
    app.verify_api_key = verify_api_key
    app.generate_client_api_key = generate_client_api_key
