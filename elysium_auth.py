"""
Elysium Authentication Module
Provides JWT-based authentication and authorization for the platform.
Includes HMAC-SHA256 worker token authentication for distributed nodes.
"""

import jwt
import hmac
import hashlib
import time
import os
import logging
from functools import wraps
from flask import request, jsonify
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

# ======================= JWT SECRET MANAGEMENT =======================

# Worker secret for HMAC-based token generation
WORKER_SECRET = os.environ.get("ELYSIUM_WORKER_SECRET", "").encode('utf-8')
if not WORKER_SECRET:
    _worker_secret_file = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), ".elysium_worker_secret"
    )
    if os.path.exists(_worker_secret_file):
        with open(_worker_secret_file, "rb") as _f:
            WORKER_SECRET = _f.read().strip()
    else:
        import secrets as _secrets
        WORKER_SECRET = _secrets.token_bytes(32)
        os.makedirs(os.path.dirname(_worker_secret_file) or ".", exist_ok=True)
        with open(_worker_secret_file, "wb") as _f:
            _f.write(WORKER_SECRET)
        print("[AUTH] Generated persistent worker secret key.")


def _load_jwt_secret() -> str:
    """Load JWT secret, with optional at-rest encryption."""
    _auth_key_file = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), ".elysium_auth_secret"
    )

    # Try encrypted secret first
    _encrypted_key_file = _auth_key_file + ".enc"
    if os.path.exists(_encrypted_key_file):
        try:
            return _decrypt_jwt_secret(_encrypted_key_file)
        except Exception as e:
            logger.warning(f"[AUTH] Failed to decrypt JWT secret: {e}, falling back")

    if os.environ.get("ELYSIUM_SECRET_KEY"):
        secret = os.environ["ELYSIUM_SECRET_KEY"]
    elif os.path.exists(_auth_key_file):
        with open(_auth_key_file, "r") as _f:
            secret = _f.read().strip()
    else:
        import secrets as _secrets
        secret = _secrets.token_hex(32)
        with open(_auth_key_file, "w") as _f:
            _f.write(secret)
        print("[AUTH] Generated persistent JWT secret key.")

    # Attempt to encrypt the plaintext secret at rest
    try:
        _encrypt_jwt_secret(secret, _encrypted_key_file)
        # Remove plaintext file after successful encryption
        if os.path.exists(_auth_key_file):
            os.remove(_auth_key_file)
            logger.info("[AUTH] JWT secret encrypted at rest, plaintext removed")
    except Exception:
        pass  # Encryption optional, keep plaintext as fallback

    return secret


def _encrypt_jwt_secret(secret: str, enc_path: str):
    """Encrypt JWT secret at rest using platform-specific method."""
    import platform as _plat
    secret_bytes = secret.encode('utf-8')

    if _plat.system() == "Windows":
        # Use DPAPI (CryptProtectData)
        try:
            import ctypes
            import ctypes.wintypes

            _crypt32 = ctypes.windll.crypt32

            class DATA_BLOB(ctypes.Structure):
                _fields_ = [
                    ("cbData", ctypes.wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char)),
                ]

            input_blob = DATA_BLOB()
            input_blob.cbData = len(secret_bytes)
            input_blob.pbData = ctypes.cast(
                ctypes.create_string_buffer(secret_bytes, len(secret_bytes)),
                ctypes.POINTER(ctypes.c_char)
            )
            output_blob = DATA_BLOB()

            if _crypt32.CryptProtectData(
                ctypes.byref(input_blob), "ElysiumJWT", None, None, None, 0,
                ctypes.byref(output_blob)
            ):
                encrypted = ctypes.string_at(output_blob.pbData, output_blob.cbData)
                # Prefix with 'DPAPI:' marker
                with open(enc_path, 'wb') as f:
                    f.write(b'DPAPI:' + encrypted)
                ctypes.windll.kernel32.LocalFree(output_blob.pbData)
                return
        except Exception:
            pass

    # Fallback: derive encryption key from hardware fingerprint + Argon2id
    try:
        from elysium_crypto_v2 import generate_hardware_fingerprint, derive_key_argon2
        from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

        hw_fp = generate_hardware_fingerprint()
        key, salt = derive_key_argon2(hw_fp, time_cost=2, memory_cost=32768)
        cipher = ChaCha20Poly1305(key)
        nonce = os.urandom(12)
        encrypted = cipher.encrypt(nonce, secret_bytes, None)

        with open(enc_path, 'wb') as f:
            f.write(b'HW:' + salt + nonce + encrypted)
    except ImportError:
        pass  # If crypto_v2 not available, skip encryption


def _decrypt_jwt_secret(enc_path: str) -> str:
    """Decrypt JWT secret from encrypted file."""
    with open(enc_path, 'rb') as f:
        data = f.read()

    if data.startswith(b'DPAPI:'):
        import ctypes
        import ctypes.wintypes

        _crypt32 = ctypes.windll.crypt32
        encrypted = data[6:]  # Skip 'DPAPI:' prefix

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [
                ("cbData", ctypes.wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char)),
            ]

        input_blob = DATA_BLOB()
        input_blob.cbData = len(encrypted)
        input_blob.pbData = ctypes.cast(
            ctypes.create_string_buffer(encrypted, len(encrypted)),
            ctypes.POINTER(ctypes.c_char)
        )
        output_blob = DATA_BLOB()

        if _crypt32.CryptUnprotectData(
            ctypes.byref(input_blob), None, None, None, None, 0,
            ctypes.byref(output_blob)
        ):
            result = ctypes.string_at(output_blob.pbData, output_blob.cbData)
            ctypes.windll.kernel32.LocalFree(output_blob.pbData)
            return result.decode('utf-8')

        raise RuntimeError("DPAPI decryption failed")

    elif data.startswith(b'HW:'):
        from elysium_crypto_v2 import generate_hardware_fingerprint, derive_key_argon2
        from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

        payload = data[3:]  # Skip 'HW:' prefix
        salt = payload[:16]
        nonce = payload[16:28]
        encrypted = payload[28:]

        hw_fp = generate_hardware_fingerprint()
        key, _ = derive_key_argon2(hw_fp, salt=salt, time_cost=2, memory_cost=32768)
        cipher = ChaCha20Poly1305(key)
        decrypted = cipher.decrypt(nonce, encrypted, None)
        return decrypted.decode('utf-8')

    raise ValueError(f"Unknown encryption format in {enc_path}")


SECRET_KEY = _load_jwt_secret()
JWT_ALGORITHM = "HS256"
TOKEN_EXPIRY_HOURS = 24


class AuthenticationError(Exception):
    """Raised when authentication fails"""
    pass


class AuthorizationError(Exception):
    """Raised when user lacks required permissions"""
    pass


# ======================= WORKER TOKEN AUTH =======================

def generate_worker_token(worker_id: str) -> str:
    """
    Generate HMAC-SHA256 worker token: hmac(WORKER_SECRET, worker_id).
    Simple, fast, and verifiable without database lookup.
    """
    return hmac.new(WORKER_SECRET, worker_id.encode('utf-8'),
                    hashlib.sha256).hexdigest()


def verify_worker_token(worker_id: str, token: str) -> bool:
    """Verify worker token using constant-time comparison."""
    expected = generate_worker_token(worker_id)
    return hmac.compare_digest(expected, token)


def require_worker_token(f):
    """
    Decorator to authenticate worker endpoints via HMAC-SHA256 token.

    Workers must send either:
    1. X-Worker-Token header with HMAC(WORKER_SECRET, worker_id)
    2. Valid mTLS client certificate (fallback)
    3. Valid JWT with worker/admin role (backward compat)

    Worker ID is extracted from:
    - URL parameter 'worker_id' or '<worker_id>'
    - Request JSON 'worker_id' field
    - X-Worker-ID header
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # Extract worker_id from various sources
        worker_id = (
            kwargs.get('worker_id') or
            kwargs.get('wid') or
            request.args.get('worker_id') or
            request.headers.get('X-Worker-ID') or
            (request.json or {}).get('worker_id') if request.is_json else None
        )

        # Method 1: HMAC worker token
        token = request.headers.get('X-Worker-Token')
        if token and worker_id:
            if verify_worker_token(worker_id, token):
                request.authenticated_worker_id = worker_id
                return f(*args, **kwargs)
            else:
                return jsonify({'error': 'Invalid worker token'}), 401

        # Method 2: mTLS client certificate (if available)
        client_cert = request.environ.get('SSL_CLIENT_CERT') or \
                      request.environ.get('HTTP_X_SSL_CLIENT_CERT')
        if client_cert:
            # Certificate presence is sufficient (TLS layer verified it)
            request.authenticated_worker_id = worker_id or 'mtls-verified'
            return f(*args, **kwargs)

        # Method 3: JWT fallback (backward compatibility)
        jwt_token = get_token_from_request()
        if jwt_token:
            try:
                payload = verify_token(jwt_token)
                if payload.get('role') in ('worker', 'admin'):
                    request.current_user = payload
                    request.authenticated_worker_id = worker_id or payload.get('user_id')
                    return f(*args, **kwargs)
                return jsonify({'error': 'Worker or admin role required'}), 403
            except AuthenticationError as e:
                return jsonify({'error': str(e)}), 401

        return jsonify({
            'error': 'Worker authentication required. '
                     'Provide X-Worker-Token header or JWT Bearer token.'
        }), 401

    return decorated_function


# ======================= JWT AUTH =======================

def generate_token(user_id, email, role="user", expiry_hours=TOKEN_EXPIRY_HOURS):
    """Generate JWT token for authenticated user."""
    payload = {
        'user_id': user_id,
        'email': email,
        'role': role,
        'iat': datetime.utcnow(),
        'exp': datetime.utcnow() + timedelta(hours=expiry_hours)
    }

    token = jwt.encode(payload, SECRET_KEY, algorithm=JWT_ALGORITHM)
    return token


def verify_token(token):
    """Verify and decode JWT token."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[JWT_ALGORITHM])
        return payload
    except jwt.ExpiredSignatureError:
        raise AuthenticationError("Token has expired")
    except jwt.InvalidTokenError:
        raise AuthenticationError("Invalid token")


def get_token_from_request():
    """Extract JWT token from request headers."""
    auth_header = request.headers.get('Authorization', '')

    if auth_header.startswith('Bearer '):
        return auth_header[7:]

    return None


def require_auth(roles=None):
    """Decorator to protect endpoints with JWT authentication."""
    if roles is None:
        roles = []

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            token = get_token_from_request()

            if not token:
                return jsonify({'error': 'Missing authentication token'}), 401

            try:
                payload = verify_token(token)

                if roles and payload.get('role') not in roles:
                    return jsonify({'error': 'Insufficient permissions'}), 403

                request.current_user = payload
                return f(*args, **kwargs)

            except AuthenticationError as e:
                return jsonify({'error': str(e)}), 401
            except AuthorizationError as e:
                return jsonify({'error': str(e)}), 403

        return decorated_function
    return decorator


def require_worker_auth(f):
    """
    Decorator specifically for worker endpoints (legacy).
    Validates worker signature and permissions via JWT.
    Prefer require_worker_token for new endpoints.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        token = get_token_from_request()

        if not token:
            return jsonify({'error': 'Worker authentication required'}), 401

        try:
            payload = verify_token(token)

            if payload.get('role') not in ['worker', 'admin']:
                return jsonify({'error': 'Worker role required'}), 403

            request.current_user = payload
            return f(*args, **kwargs)

        except AuthenticationError as e:
            return jsonify({'error': str(e)}), 401

    return decorated_function


# ======================= RATE LIMITER =======================

class RateLimiter:
    """
    In-memory rate limiter with Redis backend support.
    Falls back to in-memory when Redis fails (fail CLOSED, not open).
    """

    def __init__(self, redis_client=None):
        self.redis = redis_client
        self.local_store = {}

    def is_allowed(self, key, limit=100, window_seconds=3600):
        """Check if request is allowed under rate limit."""
        now = time.time()
        window_start = now - window_seconds

        if self.redis:
            return self._check_redis(key, limit, window_seconds, now, window_start)
        else:
            return self._check_memory(key, limit, window_start, now)

    def _check_redis(self, key, limit, window_seconds, now, window_start):
        """Redis-backed rate limiting with fail-closed fallback."""
        redis_key = f"ratelimit:{key}"

        try:
            count = self.redis.incr(redis_key)
            if count == 1:
                self.redis.expire(redis_key, window_seconds)
            return count <= limit
        except Exception as e:
            # Fail CLOSED: fall back to in-memory check, not open access
            logger.warning(f"[AUTH] Redis rate limiter failed: {e}, using in-memory fallback")
            return self._check_memory(key, limit, window_start, now)

    def _check_memory(self, key, limit, window_start, now):
        """In-memory rate limiting (fallback)"""
        if key not in self.local_store:
            self.local_store[key] = []

        self.local_store[key] = [
            ts for ts in self.local_store[key]
            if ts > window_start
        ]

        if len(self.local_store[key]) >= limit:
            return False

        self.local_store[key].append(now)
        return True

    def cleanup_memory(self, max_age_seconds=7200):
        """Cleanup old entries from memory store"""
        now = time.time()
        cutoff = now - max_age_seconds

        keys_to_delete = []
        for key, timestamps in self.local_store.items():
            filtered = [ts for ts in timestamps if ts > cutoff]

            if not filtered:
                keys_to_delete.append(key)
            else:
                self.local_store[key] = filtered

        for key in keys_to_delete:
            del self.local_store[key]


def rate_limit(limit=100, window_seconds=3600, key_func=None):
    """Decorator to apply rate limiting to endpoints."""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if key_func:
                key = key_func(request)
            else:
                if hasattr(request, 'current_user'):
                    key = f"user:{request.current_user['user_id']}"
                else:
                    key = f"ip:{request.remote_addr}"

            limiter = getattr(request, '_rate_limiter', None)
            if limiter and not limiter.is_allowed(key, limit, window_seconds):
                return jsonify({
                    'error': 'Rate limit exceeded',
                    'limit': limit,
                    'window_seconds': window_seconds
                }), 429

            return f(*args, **kwargs)

        return decorated_function
    return decorator


# ======================= API KEY AUTH =======================

def generate_api_key(user_id):
    """Generate API key for programmatic access"""
    import secrets
    api_key = secrets.token_urlsafe(32)

    key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    return api_key, key_hash


def verify_api_key(api_key, stored_hash):
    """Verify API key against stored hash"""
    key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    return hmac.compare_digest(key_hash, stored_hash)
