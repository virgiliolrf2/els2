"""
Node Auth Routes - Separate authentication for the desktop node app (GPU providers).
These endpoints use the `node_users` table, completely separate from enterprise `users`.
"""
import time
import uuid
import hashlib
import random
import secrets

from flask import Blueprint, request, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from elysium_auth import rate_limit

node_auth_bp = Blueprint('node_auth', __name__, url_prefix='/api/node/auth')

# Module-level refs injected at init
_DB = None
_log = None


def init_node_auth_routes(app, db, log_fn=None):
    global _DB, _log
    _DB = db
    _log = log_fn or print
    app.register_blueprint(node_auth_bp)


def _log_msg(msg, **kw):
    if _log:
        _log(msg, **kw)


# ─── POST /api/node/auth/auto_register ───────────────────────────────────────
@node_auth_bp.route('/auto_register', methods=['POST'])
@rate_limit(limit=5, window_seconds=60)
def node_auto_register():
    """Simplified registration for the desktop node installer."""
    d = request.json or {}
    email = d.get('email', '').strip().lower()
    wallet_id = d.get('wallet_id')

    if not email or '@' not in email:
        return jsonify({"error": "Invalid email"}), 400

    existing = _DB.get_node_user_by_email(email)
    if existing:
        return jsonify({
            "success": True,
            "user_id": existing['email'],
            "wallet_id": existing['wallet_id'],
            "existing": True
        })

    if not wallet_id:
        wallet_id = f"ELY_{hashlib.sha256(email.encode()).hexdigest()[:32]}"

    try:
        _DB.create_or_update_node_user(email, wallet_id)
        _log_msg(f"[NODE-AUTH] Auto-registered node user: {email} (wallet: {wallet_id[:16]}...)")
        return jsonify({
            "success": True,
            "user_id": email,
            "wallet_id": wallet_id,
            "token": secrets.token_urlsafe(32),
            "new_user": True
        })
    except Exception as e:
        _log_msg(f"[NODE-AUTH] Auto-register failed for {email}: {e}", type="ERROR")
        return jsonify({"error": str(e)}), 500


# ─── POST /api/node/auth/verify_email ────────────────────────────────────────
@node_auth_bp.route('/verify_email', methods=['POST'])
def node_verify_email():
    """Check if a node user email is already registered."""
    d = request.json or {}
    email = d.get('email', '').strip().lower()
    existing = _DB.get_node_user_by_email(email)
    return jsonify({
        "exists": existing is not None,
        "wallet_id": existing['wallet_id'] if existing else None
    })


# ─── POST /api/node/auth/login ───────────────────────────────────────────────
@node_auth_bp.route('/login', methods=['POST'])
@rate_limit(limit=10, window_seconds=60)
def node_login():
    """Login for desktop node app. Returns wallet_id, does NOT create Flask session."""
    email = (request.form.get('email') or (request.json or {}).get('email', '')).strip().lower()
    password = request.form.get('password') or (request.json or {}).get('password', '')

    if not email or not password:
        return jsonify({"status": "error", "message": "Email and password are required"}), 400

    user = _DB.get_node_user_by_email(email)
    if not user or not check_password_hash(user.get('password_hash', ''), password):
        return jsonify({"status": "error", "message": "Invalid email or password"}), 401

    # MVP: skip email verification check (SMTP may not be configured)
    # TODO: re-enable when email service is production-ready
    # if not user.get('email_verified', 0):
    #     return jsonify({"status": "error", "message": "Please verify your email before logging in."}), 401

    return jsonify({"status": "ok", "wallet_id": user['wallet_id']})


# ─── POST /api/node/auth/signup ──────────────────────────────────────────────
@node_auth_bp.route('/signup', methods=['POST'])
@rate_limit(limit=5, window_seconds=60)
def node_signup():
    """Register a new node user (GPU provider) with email verification."""
    email = (request.form.get('email') or (request.json or {}).get('email', '')).strip().lower()
    password = request.form.get('password') or (request.json or {}).get('password', '')
    wallet_id = request.form.get('wallet_id') or (request.json or {}).get('wallet_id')

    if not email or not password:
        return jsonify({"status": "error", "message": "Email and password are required"}), 400

    if not wallet_id:
        wallet_id = f"ELYS-{str(uuid.uuid4())[:8].upper()}"

    verification_code = str(random.randint(100000, 999999))
    pw_hash = generate_password_hash(password)
    res_wid = _DB.register_node_user(email, pw_hash, wallet_id, time.time(), verification_code)

    if res_wid:
        # MVP: auto-verify the user so they can login immediately
        # (SMTP may not be configured for email verification)
        try:
            _DB.verify_node_user_by_code(email, verification_code)
            _log_msg(f"[NODE-AUTH] Auto-verified {email} (MVP mode)")
        except Exception:
            pass

        # Try to send welcome email (non-blocking, best-effort)
        try:
            from elysium_master import send_verification_code_email
            send_verification_code_email(email, verification_code)
            _log_msg(f"[NODE-AUTH] Verification code sent to {email}")
        except Exception as e:
            _log_msg(f"[NODE-AUTH] Email send skipped: {e}", type="WARN")

        return jsonify({
            "status": "ok",
            "message": "Account created successfully!",
            "wallet_id": res_wid,
            "email": email,
            "show_verification": False
        })

    return jsonify({"status": "error", "message": "Email already registered"}), 400


# ─── GET /api/node/auth/verify/<token> ───────────────────────────────────────
@node_auth_bp.route('/verify/<token>')
def node_verify_token(token):
    """Verify node user email via link token."""
    email = _DB.verify_node_user_email(token)
    if email:
        _log_msg(f"[NODE-AUTH] Email verified: {email}")
        return jsonify({"status": "ok", "message": "Email verified successfully!"})
    return jsonify({"status": "error", "message": "Invalid or expired verification link"}), 400


# ─── POST /api/node/auth/verify_code ─────────────────────────────────────────
@node_auth_bp.route('/verify_code', methods=['POST'])
@rate_limit(limit=10, window_seconds=60)
def node_verify_code():
    """Verify node user email using 6-digit code."""
    email = (request.form.get('email') or (request.json or {}).get('email', '')).strip().lower()
    code = (request.form.get('code') or (request.json or {}).get('code', '')).strip()

    if not email or not code:
        return jsonify({"status": "error", "message": "Email and code are required"}), 400

    if _DB.verify_node_user_by_code(email, code):
        _log_msg(f"[NODE-AUTH] Email verified via code: {email}")
        return jsonify({
            "status": "ok",
            "message": "Email verified successfully! You can now sign in.",
        })

    return jsonify({"status": "error", "message": "Invalid verification code"}), 400
