"""
Elysium Auth Routes Blueprint
Authentication, registration, email verification, logout.
"""

import os
import time
import uuid
import hashlib
import secrets
import flask
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from flask import Blueprint, jsonify, request, render_template_string
from werkzeug.security import generate_password_hash, check_password_hash

auth_bp = Blueprint('auth', __name__)


def init_auth_routes(app, db, log_fn, logo_svg):
    """Register auth routes on the Flask app."""

    def log_master(msg, type="INFO"):
        log_fn(msg, type=type)

    @app.route('/api/auth/auto_register', methods=['POST'])
    def api_auto_register():
        d = request.json
        email = d.get('email', '').strip().lower()
        wallet_id = d.get('wallet_id')

        if not email or '@' not in email:
            return jsonify({"error": "Invalid email"}), 400

        existing = db.get_user_by_email(email)
        if existing:
            return jsonify({
                "success": True,
                "user_id": existing['email'],
                "wallet_id": existing['wallet_id'],
                "existing": True
            })

        if not wallet_id:
            wallet_id = f"ELY_{hashlib.sha256(email.encode()).hexdigest()[:32]}"

        token = secrets.token_urlsafe(32)

        try:
            db.create_or_update_user(email, wallet_id)
            log_master(f"Auto-registered user: {email} (wallet: {wallet_id[:16]}...)")
            return jsonify({
                "success": True,
                "user_id": email,
                "wallet_id": wallet_id,
                "token": token,
                "new_user": True
            })
        except Exception as e:
            log_master(f"Auto-register failed for {email}: {e}", type="ERROR")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/auth/verify_email', methods=['POST'])
    def api_verify_email():
        d = request.json
        email = d.get('email', '').strip().lower()
        existing = db.get_user_by_email(email)
        return jsonify({
            "exists": existing is not None,
            "wallet_id": existing['wallet_id'] if existing else None
        })

    @app.route('/api/auth/login', methods=['POST'])
    def api_login():
        user = db.get_user_by_email(request.form.get('email'))
        if user and check_password_hash(user['password_hash'], request.form.get('password')):
            if not user.get('email_verified', 0):
                return jsonify({"status": "error", "message": "Please verify your email before logging in."}), 401

            is_admin = user.get('is_admin', 0)
            if is_admin:
                flask.session['admin_id'] = user['email']
                flask.session['wallet_id'] = user['wallet_id']
                return jsonify({"status": "ok", "redirect": "/dashboard"})
            else:
                flask.session['user_id'] = user['email']
                flask.session['wallet_id'] = user['wallet_id']
                return jsonify({"status": "ok", "redirect": "/client/dashboard"})
        return jsonify({"status": "error", "message": "Invalid email or password"}), 401

    @app.route('/api/auth/signup', methods=['POST'])
    def api_signup():
        import random
        email = request.form.get('email')
        password = request.form.get('password')
        wallet_id = request.form.get('wallet_id')
        referral_code = request.form.get('referral_code', '').strip()
        if not wallet_id:
            wallet_id = f"ELYS-{str(uuid.uuid4())[:8].upper()}"

        verification_code = str(random.randint(100000, 999999))
        pw_hash = generate_password_hash(password)
        res_wid = db.register_user(email, pw_hash, wallet_id, time.time(), verification_code)

        if res_wid:
            # Apply referral code if provided
            if referral_code:
                referrer = db.apply_referral_code(wallet_id, referral_code)
                if referrer:
                    log_master(f"Referral code {referral_code} applied for {email} (referrer: {referrer[:16]}...)")

            try:
                _send_verification_code_email(email, verification_code, log_master)
                log_master(f"Verification code sent to {email}")
            except Exception as e:
                log_master(f"Failed to send verification email: {e}", type="ERROR")

            return jsonify({
                "status": "ok",
                "message": "Account created! Check your email for the verification code.",
                "email": email,
                "show_verification": True
            })
        return jsonify({"status": "error", "message": "Email already registered"}), 400

    @app.route('/api/auth/verify/<token>')
    def api_verify_email_token(token):
        email = db.verify_user_email(token)
        if email:
            log_master(f"Email verified: {email}")
            return render_template_string("""
<!DOCTYPE html><html><head><title>Email Verified</title>
<script src="https://cdn.tailwindcss.com"></script></head>
<body class="h-screen flex items-center justify-center bg-slate-900">
    <div class="text-center">
        <div class="text-6xl mb-4">✅</div>
        <h1 class="text-2xl font-bold text-white mb-2">Email Verified!</h1>
        <p class="text-slate-400 mb-6">Your account is now active.</p>
        <a href="/" class="px-6 py-3 bg-emerald-500 text-white rounded-lg font-semibold hover:bg-emerald-600">Sign In</a>
    </div>
</body></html>""")
        return render_template_string("""
<!DOCTYPE html><html><head><title>Invalid Link</title>
<script src="https://cdn.tailwindcss.com"></script></head>
<body class="h-screen flex items-center justify-center bg-slate-900">
    <div class="text-center">
        <div class="text-6xl mb-4">❌</div>
        <h1 class="text-2xl font-bold text-white mb-2">Invalid or Expired Link</h1>
        <p class="text-slate-400 mb-6">This verification link is no longer valid.</p>
        <a href="/" class="px-6 py-3 bg-slate-700 text-white rounded-lg font-semibold hover:bg-slate-600">Go to Login</a>
    </div>
</body></html>""")

    @app.route('/api/auth/verify_code', methods=['POST'])
    def api_verify_code():
        email = request.form.get('email') or request.json.get('email', '')
        code = request.form.get('code') or request.json.get('code', '')
        if not email or not code:
            return jsonify({"status": "error", "message": "Email and code are required"}), 400
        if db.verify_user_by_code(email.strip().lower(), code.strip()):
            log_master(f"Email verified via code: {email}")
            return jsonify({
                "status": "ok",
                "message": "Email verified successfully! You can now sign in.",
                "redirect": "/"
            })
        return jsonify({"status": "error", "message": "Invalid verification code"}), 400

    @app.route('/api/auth/logout')
    def api_logout():
        flask.session.pop('user_id', None)
        flask.session.pop('admin_id', None)
        flask.session.pop('wallet_id', None)
        return flask.redirect('/')

    @app.route('/api/admin/clear_users', methods=['POST'])
    def api_admin_clear_users():
        # A1: Require admin authentication
        if 'admin_id' not in flask.session:
            return jsonify({"status": "error", "message": "Admin authentication required"}), 403
        if db.delete_all_users():
            log_master(f"All users cleared by admin {flask.session['admin_id']}")
            return jsonify({"status": "ok", "message": "All users deleted"})
        return jsonify({"status": "error", "message": "Failed to delete users"}), 500

    # ── Referral System Routes ────────────────────────────────────

    @app.route('/api/referral/code', methods=['POST'])
    def api_get_referral_code():
        """Get or create a referral code for the authenticated user."""
        wallet_id = flask.session.get('wallet_id')
        if not wallet_id:
            return jsonify({"error": "Authentication required"}), 401

        code = db.create_referral_code(wallet_id)
        if code:
            return jsonify({"referral_code": code, "referral_url": f"https://elysium.ai/signup?ref={code}"})
        return jsonify({"error": "Failed to create referral code"}), 500

    @app.route('/api/referral/stats')
    def api_referral_stats():
        """Get referral statistics for the authenticated user."""
        wallet_id = flask.session.get('wallet_id')
        if not wallet_id:
            return jsonify({"error": "Authentication required"}), 401

        stats = db.get_referral_stats(wallet_id)
        return jsonify(stats)


def _send_verification_code_email(to_email, code, log_fn):
    smtp_host = os.environ.get('SMTP_HOST', 'smtp.gmail.com')
    smtp_port = int(os.environ.get('SMTP_PORT', 587))
    smtp_user = os.environ.get('SMTP_USER', '')
    smtp_pass = os.environ.get('SMTP_PASS', '')

    if not smtp_pass or not smtp_user:
        log_fn("SMTP credentials not set. Verification email not sent.", type="WARN")
        raise Exception("SMTP credentials not configured. Set SMTP_USER and SMTP_PASS in .env")

    msg = MIMEMultipart('alternative')
    msg['Subject'] = 'Your Elysium Verification Code'
    msg['From'] = smtp_user
    msg['To'] = to_email

    html = f"""
    <html>
    <body style="font-family: 'Inter', sans-serif; background: #0f172a; padding: 40px;">
        <div style="max-width: 500px; margin: 0 auto; background: #1e293b; border-radius: 16px; padding: 32px; border: 1px solid #334155;">
            <h1 style="color: #10b981; margin-bottom: 24px; text-align: center;">Welcome to Elysium</h1>
            <p style="color: #cbd5e1; font-size: 16px; line-height: 1.6; text-align: center;">
                Thanks for signing up! Use the code below to verify your email:
            </p>
            <div style="background: #10b981; border-radius: 12px; padding: 24px; margin: 24px 0; text-align: center;">
                <p style="font-size: 36px; font-weight: bold; color: white; margin: 0; letter-spacing: 8px; font-family: monospace;">{code}</p>
            </div>
            <p style="color: #64748b; font-size: 12px; margin-top: 32px; text-align: center;">
                If you didn't create an account, you can safely ignore this email.
            </p>
        </div>
    </body>
    </html>
    """

    msg.attach(MIMEText(html, 'html'))

    with smtplib.SMTP(smtp_host, smtp_port) as server:
        server.starttls()
        server.login(smtp_user, smtp_pass)
        server.sendmail(smtp_user, to_email, msg.as_string())


def send_verification_email(to_email, token, log_fn):
    smtp_host = os.environ.get('SMTP_HOST', 'smtp.gmail.com')
    smtp_port = int(os.environ.get('SMTP_PORT', 587))
    smtp_user = os.environ.get('SMTP_USER', '')
    smtp_pass = os.environ.get('SMTP_PASS', '')

    if not smtp_pass or not smtp_user:
        log_fn("SMTP credentials not set. Verification email not sent.", type="WARN")
        return

    base_url = os.environ.get('ELYSIUM_BASE_URL', 'http://localhost:5000')
    verify_url = f"{base_url}/api/auth/verify/{token}"

    msg = MIMEMultipart('alternative')
    msg['Subject'] = 'Verify your Elysium Account'
    msg['From'] = smtp_user
    msg['To'] = to_email

    html = f"""
    <html>
    <body style="font-family: 'Inter', sans-serif; background: #0f172a; padding: 40px;">
        <div style="max-width: 500px; margin: 0 auto; background: #1e293b; border-radius: 16px; padding: 32px; border: 1px solid #334155;">
            <h1 style="color: #10b981; margin-bottom: 24px;">Welcome to Elysium</h1>
            <p style="color: #cbd5e1; font-size: 16px; line-height: 1.6;">
                Thanks for signing up! Please verify your email to access your account.
            </p>
            <a href="{verify_url}" style="display: inline-block; margin-top: 24px; padding: 14px 28px; background: #10b981; color: white; text-decoration: none; border-radius: 8px; font-weight: 600;">Verify Email</a>
            <p style="color: #64748b; font-size: 12px; margin-top: 32px;">
                If you didn't create an account, you can safely ignore this email.
            </p>
        </div>
    </body>
    </html>
    """

    msg.attach(MIMEText(html, 'html'))

    with smtplib.SMTP(smtp_host, smtp_port) as server:
        server.starttls()
        server.login(smtp_user, smtp_pass)
        server.sendmail(smtp_user, to_email, msg.as_string())
