"""
Elysium API Middleware — Rate Limiting, mTLS, Worker Authentication

Extracted from elysium_master.py to provide reusable middleware functions.
"""

import time
import secrets
import logging
import threading
from functools import wraps
from collections import defaultdict

from flask import request, jsonify, g

logger = logging.getLogger(__name__)


# ============================================================
# Rate Limiter
# ============================================================

class RateLimiterStore:
    """Thread-safe in-memory rate limiting store."""

    def __init__(self):
        self._requests = defaultdict(list)  # key -> [timestamps]
        self._lock = threading.Lock()

    def is_allowed(self, key: str, limit: int, window_seconds: int) -> bool:
        """Check if request is allowed under rate limit."""
        now = time.time()
        cutoff = now - window_seconds

        with self._lock:
            # Prune old entries
            self._requests[key] = [
                ts for ts in self._requests[key] if ts > cutoff
            ]

            if len(self._requests[key]) >= limit:
                return False

            self._requests[key].append(now)
            return True

    def cleanup(self):
        """Remove all expired entries."""
        now = time.time()
        with self._lock:
            stale_keys = []
            for key, timestamps in self._requests.items():
                self._requests[key] = [ts for ts in timestamps if ts > now - 3600]
                if not self._requests[key]:
                    stale_keys.append(key)
            for key in stale_keys:
                del self._requests[key]


# Global rate limiter instance
_rate_limiter = RateLimiterStore()

# Start cleanup thread
def _cleanup_loop():
    while True:
        time.sleep(1800)
        _rate_limiter.cleanup()

_cleanup_thread = threading.Thread(target=_cleanup_loop, daemon=True)
_cleanup_thread.start()


def create_rate_limiter_middleware():
    """Create rate limiter before_request handler."""
    def rate_limiter_middleware():
        # Inject rate limiter into request context for route-level use
        g.rate_limiter = _rate_limiter
    return rate_limiter_middleware


def rate_limit(limit: int = 60, window_seconds: int = 60, key_func=None):
    """Decorator for rate limiting individual routes."""
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if key_func:
                key = key_func()
            else:
                key = f"{f.__name__}:{request.remote_addr}"

            if not _rate_limiter.is_allowed(key, limit, window_seconds):
                return jsonify({
                    "error": "Rate limit exceeded",
                    "retry_after": window_seconds
                }), 429

            return f(*args, **kwargs)
        return wrapper
    return decorator


# ============================================================
# mTLS Authentication
# ============================================================

def create_mtls_middleware():
    """Create mTLS verification before_request handler."""
    try:
        from elysium_mtls import MasterCertificateAuthority, create_mtls_middleware as _create_mtls
        from elysium_crypto_v2 import Ed25519Keypair

        ca_keypair = Ed25519Keypair.generate()
        master_ca = MasterCertificateAuthority(ca_keypair=ca_keypair, master_id="elysium-master")
        mtls_verify = _create_mtls(master_ca)

        logger.info(f"[MIDDLEWARE] mTLS CA initialized (key: {master_ca.get_public_key().hex()[:16]}...)")

        def mtls_middleware():
            # Only enforce mTLS on job and coordinator endpoints
            if request.path.startswith(('/api/job/', '/api/coordinator/')):
                if not request.path.startswith('/api/node/register'):
                    return mtls_verify()
        return mtls_middleware

    except ImportError as e:
        logger.info(f"[MIDDLEWARE] mTLS not available: {e}")
        raise


# ============================================================
# Worker Authentication
# ============================================================

class WorkerTokenStore:
    """Thread-safe store for worker authentication tokens."""

    def __init__(self):
        self._tokens = {}  # worker_id -> token
        self._lock = threading.Lock()

    def generate_token(self, worker_id: str) -> str:
        """Generate or return existing token for a worker."""
        with self._lock:
            if worker_id not in self._tokens:
                self._tokens[worker_id] = secrets.token_hex(32)
            return self._tokens[worker_id]

    def verify_token(self, worker_id: str, token: str) -> bool:
        """Verify a worker's token."""
        with self._lock:
            expected = self._tokens.get(worker_id)
            if expected is None:
                return True  # First contact, no token yet
            return token == expected

    def get_token(self, worker_id: str) -> str:
        """Get token for a worker (or None)."""
        with self._lock:
            return self._tokens.get(worker_id)

    def remove_token(self, worker_id: str):
        """Remove a worker's token."""
        with self._lock:
            self._tokens.pop(worker_id, None)

    def get_all(self) -> dict:
        """Get all tokens (copy)."""
        with self._lock:
            return dict(self._tokens)


# Global worker token store
_worker_tokens = WorkerTokenStore()


def get_worker_token_store() -> WorkerTokenStore:
    """Get the global worker token store."""
    return _worker_tokens


def create_worker_auth_middleware():
    """Create worker auth verification before_request handler."""
    def worker_auth_middleware():
        # Inject token store into request context
        g.worker_tokens = _worker_tokens
    return worker_auth_middleware


def verify_worker(require_token: bool = True):
    """
    Verify worker identity from request headers.

    Returns:
        (worker_id, None) on success
        (None, error_response) on failure
    """
    worker_id = (
        request.headers.get('X-Worker-ID')
        or (request.json or {}).get('worker_id')
    )
    if not worker_id:
        return None, (jsonify({"error": "Worker ID required"}), 401)

    token = request.headers.get('X-Worker-Token')
    expected = _worker_tokens.get_token(worker_id)

    # Registered worker must provide valid token
    if expected:
        if not token or token != expected:
            return None, (jsonify({"error": "Invalid or missing worker token"}), 403)
        return worker_id, None

    # First contact (unregistered): allow, token issued at heartbeat
    logger.info(f"[AUTH] New worker first contact: {worker_id[:12]}...")
    return worker_id, None


# ============================================================
# Forward Secrecy Key Ratcheting
# ============================================================

class ForwardSecrecyManager:
    """
    Manages forward secrecy via key ratcheting for gradient encryption.

    Connects RatchetingKeyChain from elysium_crypto_v3.py to the
    gradient submission pipeline. Ratchets every N steps (default 100).
    """

    def __init__(self, ratchet_interval: int = 100):
        self._ratchet_interval = ratchet_interval
        self._chains = {}  # job_id -> RatchetingKeyChain
        self._step_counters = {}  # job_id -> current_step
        self._lock = threading.Lock()

    def init_chain(self, job_id: str, initial_key: bytes):
        """Initialize a ratcheting key chain for a job."""
        try:
            from elysium_crypto_v3 import RatchetingKeyChain
            with self._lock:
                self._chains[job_id] = RatchetingKeyChain(initial_key)
                self._step_counters[job_id] = 0
                logger.info(f"[FS] Ratcheting chain initialized for job {job_id[:8]}")
        except ImportError:
            logger.warning("[FS] elysium_crypto_v3 not available, forward secrecy disabled")

    def should_ratchet(self, job_id: str, step: int) -> bool:
        """Check if it's time to ratchet the key."""
        with self._lock:
            if job_id not in self._chains:
                return False
            last_step = self._step_counters.get(job_id, 0)
            return (step - last_step) >= self._ratchet_interval

    def ratchet(self, job_id: str, step: int) -> dict:
        """
        Advance the key chain. Returns new epoch info.

        Returns:
            {"ratchet_epoch": int, "new_key_hint": str} or None
        """
        with self._lock:
            chain = self._chains.get(job_id)
            if not chain:
                return None

            epoch, new_key = chain.advance()
            self._step_counters[job_id] = step

            logger.info(f"[FS] Key ratcheted for job {job_id[:8]} at step {step}, epoch {epoch}")
            return {
                "ratchet_epoch": epoch,
                "step": step,
            }

    def get_cipher(self, job_id: str, epoch: int = None):
        """Get the cipher for a specific epoch (or current)."""
        with self._lock:
            chain = self._chains.get(job_id)
            if not chain:
                return None
            return chain.get_cipher(epoch)

    def ratchet_if_needed(self, job_id: str, step: int) -> dict:
        """Atomically check and ratchet if interval has elapsed.

        Returns ratchet info dict if ratcheted, else None.
        Eliminates the TOCTOU race between should_ratchet() and ratchet().
        """
        with self._lock:
            chain = self._chains.get(job_id)
            if not chain:
                return None
            last_step = self._step_counters.get(job_id, 0)
            if (step - last_step) < self._ratchet_interval:
                return None
            epoch, new_key = chain.advance()
            self._step_counters[job_id] = step
            logger.info(f"[FS] Key ratcheted for job {job_id[:8]} at step {step}, epoch {epoch}")
            return {"ratchet_epoch": epoch, "step": step}

    def get_current_epoch(self, job_id: str) -> int:
        """Get current ratchet epoch for a job."""
        with self._lock:
            chain = self._chains.get(job_id)
            return chain.current_step if chain else 0


# Global forward secrecy manager
_fs_manager = ForwardSecrecyManager()


def get_forward_secrecy_manager() -> ForwardSecrecyManager:
    """Get the global forward secrecy manager."""
    return _fs_manager
