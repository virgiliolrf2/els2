"""
Elysium 2.0 — Centralized Configuration
========================================
Single source of truth for every configurable parameter across all modules.
Loads from environment variables with production-safe defaults.

Usage:
    from elysium.core.config import config

    print(config.REDIS_URL)
    print(config.RAFT_ENABLED)
"""

from __future__ import annotations

import os
import secrets
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _env(key: str, default: Optional[str] = None, cast: Any = None) -> Any:
    """Read an environment variable with optional type casting.

    Parameters
    ----------
    key : str
        Name of the environment variable.
    default : str | None
        Fallback value when the variable is not set.
    cast : callable | None
        A callable applied to the raw string value before returning.

    Returns
    -------
    The (optionally cast) value, or *None* when both the variable and the
    default are absent.
    """
    val = os.environ.get(key, default)
    if val is None:
        return None
    if cast is not None:
        return cast(val)
    return val


def _env_bool(key: str, default: str = "false") -> bool:
    """Convenience wrapper that casts to ``bool``."""
    return _env(key, default, lambda v: v.lower() in ("true", "1", "yes"))


def _env_list(key: str, default: str = "", sep: str = ",") -> list[str]:
    """Parse a comma-separated (or custom-sep) env var into a list.

    Empty / whitespace-only items are silently dropped.
    """
    raw = _env(key, default)
    if not raw:
        return []
    return [item.strip() for item in raw.split(sep) if item.strip()]


# ---------------------------------------------------------------------------
# Config class
# ---------------------------------------------------------------------------

class Config:
    """Central configuration loaded from the environment.

    Every public attribute maps to an environment variable.  The naming
    convention is ``ELYSIUM_<SECTION>_<PARAM>`` for Elysium-specific
    settings, or the conventional name for third-party integrations
    (``REDIS_URL``, ``DATABASE_URL``, ``STRIPE_*``, etc.).
    """

    # ── Server ────────────────────────────────────────────────────────────
    HOST: str = _env("ELYSIUM_HOST", "0.0.0.0")
    PORT: int = _env("ELYSIUM_PORT", "5000", int)
    DEBUG: bool = _env_bool("ELYSIUM_DEBUG", "false")
    BASE_URL: str = _env("ELYSIUM_BASE_URL", "http://localhost:5000")
    SECRET_KEY: str = _env("ELYSIUM_SECRET_KEY", secrets.token_hex(32))

    # ── Database ──────────────────────────────────────────────────────────
    DATABASE_URL: Optional[str] = _env("DATABASE_URL")
    DB_POOL_MIN: int = _env("ELYSIUM_DB_POOL_MIN", "5", int)
    DB_POOL_MAX: int = _env("ELYSIUM_DB_POOL_MAX", "50", int)

    # ── Redis ─────────────────────────────────────────────────────────────
    REDIS_URL: Optional[str] = _env("REDIS_URL")
    REDIS_MAX_CONNECTIONS: int = _env("ELYSIUM_REDIS_MAX_CONNECTIONS", "50", int)
    REDIS_SOCKET_TIMEOUT: float = _env("ELYSIUM_REDIS_SOCKET_TIMEOUT", "5.0", float)
    REDIS_SOCKET_CONNECT_TIMEOUT: float = _env(
        "ELYSIUM_REDIS_SOCKET_CONNECT_TIMEOUT", "5.0", float
    )
    REDIS_RETRY_ON_TIMEOUT: bool = _env_bool("ELYSIUM_REDIS_RETRY_ON_TIMEOUT", "true")
    REDIS_RECONNECT_INTERVAL: int = _env("ELYSIUM_REDIS_RECONNECT_INTERVAL", "30", int)
    REDIS_HEALTH_CHECK_INTERVAL: int = _env(
        "ELYSIUM_REDIS_HEALTH_CHECK_INTERVAL", "30", int
    )

    # ── Authentication ────────────────────────────────────────────────────
    JWT_EXPIRY_HOURS: int = _env("ELYSIUM_JWT_EXPIRY_HOURS", "24", int)
    JWT_ALGORITHM: str = "HS256"

    # ── Worker ────────────────────────────────────────────────────────────
    WORKER_HEARTBEAT_TIMEOUT: int = _env("ELYSIUM_WORKER_TIMEOUT", "300", int)
    WORKER_AUTH_ENABLED: bool = _env_bool("ELYSIUM_WORKER_AUTH", "false")

    # ── Scheduler ─────────────────────────────────────────────────────────
    LEASE_TIMEOUT: int = _env("ELYSIUM_LEASE_TIMEOUT", "60", int)

    # ── Distributed Training (legacy hivemind) ────────────────────────────
    P2P_PORT: Optional[str] = _env("ELYSIUM_P2P_PORT")
    INITIAL_PEERS: str = _env("ELYSIUM_INITIAL_PEERS", "")
    KEY_PATH: Optional[str] = _env("ELYSIUM_KEY_PATH")
    BATCH_SIZE_PER_STEP: int = _env("ELYSIUM_BATCH_SIZE_PER_STEP", "32", int)
    AVERAGING_TIMEOUT: float = _env("ELYSIUM_AVERAGING_TIMEOUT", "10.0", float)
    MATCHMAKING_TIME: float = _env("ELYSIUM_MATCHMAKING_TIME", "5.0", float)
    DHT_CLIENT_MODE: bool = _env_bool("ELYSIUM_DHT_CLIENT_MODE", "true")

    # ── Raft Consensus ────────────────────────────────────────────────────
    RAFT_ENABLED: bool = _env_bool("ELYSIUM_RAFT_ENABLED", "false")
    RAFT_NODE_ID: str = _env("ELYSIUM_RAFT_NODE_ID", "master-1")
    RAFT_PEERS: list[str] = _env_list("ELYSIUM_RAFT_PEERS")
    RAFT_SNAPSHOT_INTERVAL: int = _env("ELYSIUM_RAFT_SNAPSHOT_INTERVAL", "1000", int)
    RAFT_ELECTION_TIMEOUT_MIN: float = _env(
        "ELYSIUM_RAFT_ELECTION_TIMEOUT_MIN", "5.0", float
    )
    RAFT_ELECTION_TIMEOUT_MAX: float = _env(
        "ELYSIUM_RAFT_ELECTION_TIMEOUT_MAX", "10.0", float
    )
    RAFT_HEARTBEAT_INTERVAL: float = _env(
        "ELYSIUM_RAFT_HEARTBEAT_INTERVAL", "1.0", float
    )

    # ── Gradient Aggregation ──────────────────────────────────────────────
    GRADIENT_MIN_WORKERS: int = _env("ELYSIUM_GRADIENT_MIN_WORKERS", "2", int)
    GRADIENT_TIMEOUT: float = _env("ELYSIUM_GRADIENT_TIMEOUT", "60.0", float)
    GRADIENT_BATCH_SIZE: int = _env("ELYSIUM_GRADIENT_BATCH_SIZE", "32", int)

    # ── DiLoCo (Distributed Local Correction) ─────────────────────────────
    DILOCO_ENABLED: bool = _env_bool("ELYSIUM_DILOCO_ENABLED", "false")
    DILOCO_INNER_STEPS: int = _env("ELYSIUM_DILOCO_INNER_STEPS", "500", int)
    DILOCO_OUTER_LR: float = _env("ELYSIUM_DILOCO_OUTER_LR", "0.7", float)
    DILOCO_OUTER_MOMENTUM: float = _env("ELYSIUM_DILOCO_OUTER_MOMENTUM", "0.9", float)

    # ── DisTrO (Distributed Training Optimization) ────────────────────────
    DISTRO_ENABLED: bool = _env_bool("ELYSIUM_DISTRO_ENABLED", "false")
    DISTRO_RANK: int = _env("ELYSIUM_DISTRO_RANK", "64", int)
    DISTRO_UPDATE_FREQ: int = _env("ELYSIUM_DISTRO_UPDATE_FREQ", "100", int)

    # ── GaLore (Gradient Low-Rank Projection) ─────────────────────────────
    GALORE_ENABLED: bool = _env_bool("ELYSIUM_GALORE_ENABLED", "false")
    GALORE_RANK: int = _env("ELYSIUM_GALORE_RANK", "128", int)
    GALORE_UPDATE_FREQ: int = _env("ELYSIUM_GALORE_UPDATE_FREQ", "200", int)

    # ── Verification / Byzantine Tolerance ────────────────────────────────
    ANGULAR_COSINE_THRESHOLD: float = _env(
        "ELYSIUM_ANGULAR_COSINE_THRESHOLD", "0.5", float
    )
    ANGULAR_RMSE_THRESHOLD: float = _env(
        "ELYSIUM_ANGULAR_RMSE_THRESHOLD", "2.0", float
    )
    AUDIT_RATE_NEW: float = _env("ELYSIUM_AUDIT_RATE_NEW", "1.0", float)
    AUDIT_RATE_ESTABLISHED: float = _env(
        "ELYSIUM_AUDIT_RATE_ESTABLISHED", "0.3", float
    )
    AUDIT_RATE_TRUSTED: float = _env("ELYSIUM_AUDIT_RATE_TRUSTED", "0.05", float)

    # ── Forward Secrecy / Key Ratcheting ──────────────────────────────────
    RATCHET_INTERVAL_STEPS: int = _env(
        "ELYSIUM_RATCHET_INTERVAL_STEPS", "100", int
    )

    # ── Payments ──────────────────────────────────────────────────────────
    STRIPE_SECRET_KEY: Optional[str] = _env("STRIPE_SECRET_KEY")
    STRIPE_PUBLIC_KEY: Optional[str] = _env("STRIPE_PUBLIC_KEY")
    STRIPE_WEBHOOK_SECRET: Optional[str] = _env("STRIPE_WEBHOOK_SECRET")
    STRIPE_LIVE_MODE: bool = _env_bool("STRIPE_LIVE_MODE", "false")
    POLYGON_RPC_URL: str = _env("POLYGON_RPC_URL", "https://polygon-rpc.com")
    POLYGON_ADMIN_WALLET: Optional[str] = _env("POLYGON_ADMIN_WALLET")
    POLYGON_ADMIN_KEY: Optional[str] = _env("POLYGON_ADMIN_PRIVATE_KEY")
    MIN_PAYOUT_USD: float = _env("MIN_PAYOUT_USD", "10.0", float)
    AUTO_WITHDRAW_THRESHOLD: float = _env("AUTO_WITHDRAW_THRESHOLD", "50.0", float)

    # ── Security ──────────────────────────────────────────────────────────
    KEY_PASSPHRASE: Optional[str] = _env("ELYSIUM_KEY_PASSPHRASE")
    RSA_PRIVATE_KEY_PATH: str = _env(
        "ELYSIUM_RSA_PRIVATE_PATH", "master_payment_private.pem"
    )
    RSA_PUBLIC_KEY_PATH: str = _env(
        "ELYSIUM_RSA_PUBLIC_PATH", "master_payment_public.pem"
    )

    # ── SMTP ──────────────────────────────────────────────────────────────
    SMTP_HOST: str = _env("SMTP_HOST", "smtp.gmail.com")
    SMTP_PORT: int = _env("SMTP_PORT", "587", int)
    SMTP_USER: Optional[str] = _env("SMTP_USER")
    SMTP_PASS: Optional[str] = _env("SMTP_PASS")

    # ── Rate Limiting ─────────────────────────────────────────────────────
    RATE_LIMIT_GET_TASK: int = _env("ELYSIUM_RL_GET_TASK", "20", int)
    RATE_LIMIT_TASK_COMPLETE: int = _env("ELYSIUM_RL_TASK_COMPLETE", "60", int)
    RATE_LIMIT_GRADIENT: int = _env("ELYSIUM_RL_GRADIENT", "30", int)

    # ── Circuit Breaker ───────────────────────────────────────────────────
    CIRCUIT_BREAKER_THRESHOLD: int = _env("ELYSIUM_CB_THRESHOLD", "5", int)
    CIRCUIT_BREAKER_TIMEOUT: int = _env("ELYSIUM_CB_TIMEOUT", "300", int)

    # ── Auto-Scaling ──────────────────────────────────────────────────────
    AUTOSCALE_ENABLED: bool = _env_bool("ELYSIUM_AUTOSCALE_ENABLED", "false")
    AUTOSCALE_MIN_WORKERS: int = _env("ELYSIUM_AUTOSCALE_MIN", "1", int)
    AUTOSCALE_MAX_WORKERS: int = _env("ELYSIUM_AUTOSCALE_MAX", "100", int)
    AUTOSCALE_QUEUE_THRESHOLD: int = _env(
        "ELYSIUM_AUTOSCALE_QUEUE_THRESHOLD", "50", int
    )

    # ── Observability ─────────────────────────────────────────────────────
    LOG_FORMAT: str = _env("ELYSIUM_LOG_FORMAT", "json")
    LOG_LEVEL: str = _env("ELYSIUM_LOG_LEVEL", "INFO")
    OTEL_ENABLED: bool = _env_bool("OTEL_ENABLED", "false")
    OTEL_ENDPOINT: str = _env(
        "OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317"
    )

    # ------------------------------------------------------------------
    # Derived / computed helpers
    # ------------------------------------------------------------------

    @property
    def raft_peer_list(self) -> list[str]:
        """Return ``RAFT_PEERS`` already split into a list (convenience)."""
        return self.RAFT_PEERS

    @property
    def redis_available(self) -> bool:
        """Quick check whether a Redis URL has been configured."""
        return self.REDIS_URL is not None and self.REDIS_URL != ""

    def as_dict(self) -> dict[str, Any]:
        """Return all public settings as a plain dictionary.

        Sensitive keys (anything containing ``KEY``, ``SECRET``, ``PASS``,
        ``PRIVATE``, ``TOKEN``) are redacted.
        """
        redact_tokens = ("KEY", "SECRET", "PASS", "PRIVATE", "TOKEN")
        out: dict[str, Any] = {}
        for attr in sorted(dir(self)):
            if attr.startswith("_"):
                continue
            val = getattr(self, attr)
            if callable(val) and not isinstance(val, property):
                continue
            if any(tok in attr for tok in redact_tokens):
                out[attr] = "***REDACTED***"
            else:
                out[attr] = val
        return out

    def validate(self) -> list[str]:
        """Validate configuration at startup. Returns list of warnings.
        Raises ValueError for critical misconfigurations.
        """
        warnings = []
        # Raft requires Redis
        if self.RAFT_ENABLED and not self.redis_available:
            raise ValueError(
                "RAFT_ENABLED=true requires REDIS_URL to be set. "
                "Raft consensus uses Redis for state synchronization."
            )
        # Raft requires node ID and peers
        if self.RAFT_ENABLED:
            if not self.RAFT_NODE_ID:
                raise ValueError("RAFT_ENABLED=true requires RAFT_NODE_ID")
            if not self.RAFT_PEERS:
                warnings.append("RAFT_ENABLED=true but RAFT_PEERS is empty — single-node Raft")
        # DiLoCo momentum sanity
        if hasattr(self, 'DILOCO_OUTER_MOMENTUM'):
            mom = getattr(self, 'DILOCO_OUTER_MOMENTUM', 0.9)
            if not (0.0 <= mom <= 1.0):
                warnings.append(f"DILOCO_OUTER_MOMENTUM={mom} outside [0,1] range")
        # Default secret key warning
        if hasattr(self, 'SECRET_KEY') and 'change_me' in str(getattr(self, 'SECRET_KEY', '')):
            warnings.append("SECRET_KEY contains default value — rotate before production")
        return warnings

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"<Config host={self.HOST} port={self.PORT} "
            f"raft={self.RAFT_ENABLED} redis={self.redis_available}>"
        )


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
config = Config()
