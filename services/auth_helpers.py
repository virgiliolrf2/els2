"""
Elysium Shared Authentication Helpers
Single source of truth for user resolution from API key or session.
"""

import hashlib
import flask
from flask import request


def resolve_user(db):
    """Resolve authenticated user from API key or session.

    Checks in order:
    1. X-API-Key / Authorization Bearer header (elk_ prefix)
    2. Flask session cookie

    Returns user dict or None.
    """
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
