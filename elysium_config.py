"""
Elysium Centralized Configuration
Single source of truth for all configurable parameters.
Loads from environment variables with sensible defaults.
"""

import os


def _env(key, default=None, cast=None):
    """Read env var with optional type casting."""
    val = os.environ.get(key, default)
    if val is None:
        return None
    if cast is not None:
        return cast(val)
    return val


def _env_bool(key, default="false"):
    return _env(key, default, lambda v: v.lower() in ("true", "1", "yes"))


class Config:
    """Central configuration loaded from environment."""

    # --- Server ---
    HOST = _env("ELYSIUM_HOST", "0.0.0.0")
    PORT = _env("ELYSIUM_PORT", "5000", int)
    DEBUG = _env_bool("ELYSIUM_DEBUG", "false")
    BASE_URL = _env("ELYSIUM_BASE_URL", "http://localhost:5000")
    SECRET_KEY = _env("ELYSIUM_SECRET_KEY")

    # --- Database ---
    DATABASE_URL = _env("DATABASE_URL")
    DB_POOL_MIN = _env("ELYSIUM_DB_POOL_MIN", "5", int)
    DB_POOL_MAX = _env("ELYSIUM_DB_POOL_MAX", "50", int)

    # --- Redis ---
    REDIS_URL = _env("REDIS_URL")

    # --- Authentication ---
    JWT_EXPIRY_HOURS = _env("ELYSIUM_JWT_EXPIRY_HOURS", "24", int)
    JWT_ALGORITHM = "HS256"

    # --- Worker ---
    WORKER_HEARTBEAT_TIMEOUT = _env("ELYSIUM_WORKER_TIMEOUT", "300", int)
    WORKER_AUTH_ENABLED = _env_bool("ELYSIUM_WORKER_AUTH", "false")

    # --- Scheduler ---
    LEASE_TIMEOUT = _env("ELYSIUM_LEASE_TIMEOUT", "60", int)
    REDIS_RECONNECT_INTERVAL = _env("ELYSIUM_REDIS_RECONNECT_INTERVAL", "30", int)

    # --- Distributed Training ---
    P2P_PORT = _env("ELYSIUM_P2P_PORT")
    INITIAL_PEERS = _env("ELYSIUM_INITIAL_PEERS", "")
    KEY_PATH = _env("ELYSIUM_KEY_PATH")
    BATCH_SIZE_PER_STEP = _env("ELYSIUM_BATCH_SIZE_PER_STEP", "32", int)
    AVERAGING_TIMEOUT = _env("ELYSIUM_AVERAGING_TIMEOUT", "10.0", float)
    MATCHMAKING_TIME = _env("ELYSIUM_MATCHMAKING_TIME", "5.0", float)
    DHT_CLIENT_MODE = _env_bool("ELYSIUM_DHT_CLIENT_MODE", "true")

    # --- Payments ---
    STRIPE_SECRET_KEY = _env("STRIPE_SECRET_KEY")
    STRIPE_PUBLIC_KEY = _env("STRIPE_PUBLIC_KEY")
    STRIPE_WEBHOOK_SECRET = _env("STRIPE_WEBHOOK_SECRET")
    STRIPE_LIVE_MODE = _env_bool("STRIPE_LIVE_MODE", "false")
    POLYGON_RPC_URL = _env("POLYGON_RPC_URL", "https://polygon-rpc.com")
    POLYGON_ADMIN_WALLET = _env("POLYGON_ADMIN_WALLET")
    POLYGON_ADMIN_KEY = _env("POLYGON_ADMIN_PRIVATE_KEY")
    MIN_PAYOUT_USD = _env("MIN_PAYOUT_USD", "10.0", float)
    AUTO_WITHDRAW_THRESHOLD = _env("AUTO_WITHDRAW_THRESHOLD", "50.0", float)

    # --- Security ---
    KEY_PASSPHRASE = _env("ELYSIUM_KEY_PASSPHRASE")
    RSA_PRIVATE_KEY_PATH = _env("ELYSIUM_RSA_PRIVATE_PATH", "master_payment_private.pem")
    RSA_PUBLIC_KEY_PATH = _env("ELYSIUM_RSA_PUBLIC_PATH", "master_payment_public.pem")

    # --- SMTP ---
    SMTP_HOST = _env("SMTP_HOST", "smtp.gmail.com")
    SMTP_PORT = _env("SMTP_PORT", "587", int)
    SMTP_USER = _env("SMTP_USER")
    SMTP_PASS = _env("SMTP_PASS")

    # --- Rate Limiting ---
    RATE_LIMIT_GET_TASK = _env("ELYSIUM_RL_GET_TASK", "20", int)
    RATE_LIMIT_TASK_COMPLETE = _env("ELYSIUM_RL_TASK_COMPLETE", "60", int)
    RATE_LIMIT_GRADIENT = _env("ELYSIUM_RL_GRADIENT", "30", int)

    # --- Circuit Breaker ---
    CIRCUIT_BREAKER_THRESHOLD = _env("ELYSIUM_CB_THRESHOLD", "5", int)
    CIRCUIT_BREAKER_TIMEOUT = _env("ELYSIUM_CB_TIMEOUT", "300", int)

    # --- Auto-Scaling ---
    AUTOSCALE_ENABLED = _env_bool("ELYSIUM_AUTOSCALE_ENABLED", "false")
    AUTOSCALE_MIN_WORKERS = _env("ELYSIUM_AUTOSCALE_MIN", "1", int)
    AUTOSCALE_MAX_WORKERS = _env("ELYSIUM_AUTOSCALE_MAX", "100", int)
    AUTOSCALE_QUEUE_THRESHOLD = _env("ELYSIUM_AUTOSCALE_QUEUE_THRESHOLD", "50", int)

    # --- Observability ---
    LOG_FORMAT = _env("ELYSIUM_LOG_FORMAT", "json")  # "json" or "text"
    LOG_LEVEL = _env("ELYSIUM_LOG_LEVEL", "INFO")
    OTEL_ENABLED = _env_bool("OTEL_ENABLED", "false")
    OTEL_ENDPOINT = _env("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")


# Singleton instance
config = Config()
