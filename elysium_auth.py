"""
Elysium Authentication Module
Provides JWT-based authentication and authorization for the platform.
"""

import jwt
import time
import os
from functools import wraps
from flask import request, jsonify
from datetime import datetime, timedelta

# Secret key loaded from environment; fail-safe generates a persistent random key
_auth_key_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".elysium_auth_secret")
if os.environ.get("ELYSIUM_SECRET_KEY"):
    SECRET_KEY = os.environ["ELYSIUM_SECRET_KEY"]
elif os.path.exists(_auth_key_file):
    with open(_auth_key_file, "r") as _f:
        SECRET_KEY = _f.read().strip()
else:
    import secrets as _secrets
    SECRET_KEY = _secrets.token_hex(32)
    with open(_auth_key_file, "w") as _f:
        _f.write(SECRET_KEY)
    print("[AUTH] Generated persistent JWT secret key.")
JWT_ALGORITHM = "HS256"
TOKEN_EXPIRY_HOURS = 24


class AuthenticationError(Exception):
    """Raised when authentication fails"""
    pass


class AuthorizationError(Exception):
    """Raised when user lacks required permissions"""
    pass


def generate_token(user_id, email, role="user", expiry_hours=TOKEN_EXPIRY_HOURS):
    """
    Generate JWT token for authenticated user.
    
    Args:
        user_id: Unique user identifier
        email: User email
        role: User role (user, worker, admin)
        expiry_hours: Token validity in hours
    
    Returns:
        JWT token string
    """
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
    """
    Verify and decode JWT token.
    
    Args:
        token: JWT token string
    
    Returns:
        Decoded payload dictionary
    
    Raises:
        AuthenticationError: If token is invalid or expired
    """
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[JWT_ALGORITHM])
        return payload
    except jwt.ExpiredSignatureError:
        raise AuthenticationError("Token has expired")
    except jwt.InvalidTokenError:
        raise AuthenticationError("Invalid token")


def get_token_from_request():
    """
    Extract JWT token from request headers.
    
    Returns:
        Token string or None
    """
    auth_header = request.headers.get('Authorization', '')
    
    if auth_header.startswith('Bearer '):
        return auth_header[7:]  # Remove 'Bearer ' prefix
    
    return None


def require_auth(roles=None):
    """
    Decorator to protect endpoints with JWT authentication.
    
    Args:
        roles: List of allowed roles (None = any authenticated user)
    
    Usage:
        @app.route('/protected')
        @require_auth(roles=['admin'])
        def protected_endpoint():
            return jsonify({'message': 'Admin only'})
    """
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
                
                # Check role authorization
                if roles and payload.get('role') not in roles:
                    return jsonify({'error': 'Insufficient permissions'}), 403
                
                # Attach user info to request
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
    Decorator specifically for worker endpoints.
    Validates worker signature and permissions.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        token = get_token_from_request()
        
        if not token:
            return jsonify({'error': 'Worker authentication required'}), 401
        
        try:
            payload = verify_token(token)
            
            # Must be worker or admin
            if payload.get('role') not in ['worker', 'admin']:
                return jsonify({'error': 'Worker role required'}), 403
            
            request.current_user = payload
            return f(*args, **kwargs)
            
        except AuthenticationError as e:
            return jsonify({'error': str(e)}), 401
    
    return decorated_function


class RateLimiter:
    """
    Simple in-memory rate limiter.
    For production, use Redis-backed implementation.
    """
    
    def __init__(self, redis_client=None):
        self.redis = redis_client
        self.local_store = {}  # Fallback to memory if no Redis
    
    def is_allowed(self, key, limit=100, window_seconds=3600):
        """
        Check if request is allowed under rate limit.
        
        Args:
            key: Unique identifier (IP, user_id, etc.)
            limit: Maximum requests allowed
            window_seconds: Time window in seconds
        
        Returns:
            True if allowed, False if rate limited
        """
        now = time.time()
        window_start = now - window_seconds
        
        if self.redis:
            return self._check_redis(key, limit, window_seconds, now)
        else:
            return self._check_memory(key, limit, window_start, now)
    
    def _check_redis(self, key, limit, window_seconds, now):
        """Redis-backed rate limiting"""
        redis_key = f"ratelimit:{key}"
        
        try:
            # Increment counter
            count = self.redis.incr(redis_key)
            
            # Set expiry on first request
            if count == 1:
                self.redis.expire(redis_key, window_seconds)
            
            return count <= limit
        except:
            # Fallback to allowing request if Redis fails
            return True
    
    def _check_memory(self, key, limit, window_start, now):
        """In-memory rate limiting (fallback)"""
        if key not in self.local_store:
            self.local_store[key] = []
        
        # Remove old entries
        self.local_store[key] = [
            ts for ts in self.local_store[key] 
            if ts > window_start
        ]
        
        # Check limit
        if len(self.local_store[key]) >= limit:
            return False
        
        # Add current timestamp
        self.local_store[key].append(now)
        return True
    
    def cleanup_memory(self, max_age_seconds=7200):
        """Cleanup old entries from memory store"""
        now = time.time()
        cutoff = now - max_age_seconds
        
        keys_to_delete = []
        for key, timestamps in self.local_store.items():
            # Filter timestamps
            filtered = [ts for ts in timestamps if ts > cutoff]
            
            if not filtered:
                keys_to_delete.append(key)
            else:
                self.local_store[key] = filtered
        
        for key in keys_to_delete:
            del self.local_store[key]


def rate_limit(limit=100, window_seconds=3600, key_func=None):
    """
    Decorator to apply rate limiting to endpoints.
    
    Args:
        limit: Maximum requests allowed
        window_seconds: Time window in seconds
        key_func: Function to extract rate limit key from request
    
    Usage:
        @app.route('/api/jobs')
        @rate_limit(limit=50, window_seconds=60)
        def list_jobs():
            return jsonify({'jobs': []})
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            # Determine rate limit key
            if key_func:
                key = key_func(request)
            else:
                # Default: use IP or user_id
                if hasattr(request, 'current_user'):
                    key = f"user:{request.current_user['user_id']}"
                else:
                    key = f"ip:{request.remote_addr}"
            
            # Check rate limit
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


# Helper function for API key authentication (alternative to JWT)
def generate_api_key(user_id):
    """Generate API key for programmatic access"""
    import secrets
    api_key = secrets.token_urlsafe(32)
    
    # Store hash in database
    import hashlib
    key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    
    return api_key, key_hash


def verify_api_key(api_key, stored_hash):
    """Verify API key against stored hash"""
    import hashlib
    key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    return key_hash == stored_hash
