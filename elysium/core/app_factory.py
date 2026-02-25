"""
Elysium App Factory — Flask Application Builder

Creates and configures the Flask application with all blueprints,
middleware, and services. Replaces the monolithic elysium_master.py
initialization.
"""

import os
import sys
import time
import json
import logging
import threading
import secrets
from pathlib import Path

from flask import Flask, jsonify, request

logger = logging.getLogger(__name__)


def create_app(config=None, testing=False):
    """
    Flask application factory.

    Args:
        config: Optional Config object (uses default if None)
        testing: Enable testing mode

    Returns:
        Configured Flask app
    """
    from elysium.core.config import config as default_config
    cfg = config or default_config

    app = Flask(__name__, template_folder='../../templates',
                static_folder='../../static')

    # --- Secret Key ---
    secret_key_file = Path(__file__).resolve().parent.parent.parent / ".flask_secret_key"
    if cfg.SECRET_KEY:
        app.secret_key = cfg.SECRET_KEY
    elif secret_key_file.exists():
        app.secret_key = secret_key_file.read_bytes()
    else:
        app.secret_key = os.urandom(32)
        try:
            secret_key_file.write_bytes(app.secret_key)
        except OSError:
            pass

    app.config['TESTING'] = testing
    app.config['ELYSIUM_CONFIG'] = cfg
    app.jinja_env.filters['from_json'] = json.loads

    # --- CORS ---
    _configure_cors(app, cfg)

    # --- Security Headers ---
    _configure_security_headers(app)

    # --- Register Middleware ---
    _register_middleware(app, cfg)

    # --- Register Blueprints ---
    _register_blueprints(app, cfg)

    # --- Store start time ---
    app.config['START_TIME'] = time.time()

    logger.info("[APP] Flask application created via factory")
    return app


def _configure_cors(app, cfg):
    """Configure CORS with proper origin validation."""
    allowed_origins = os.environ.get('ALLOWED_ORIGINS', '').split(',')
    if not allowed_origins or allowed_origins == ['']:
        allowed_origins = [
            'http://localhost:5000', 'http://127.0.0.1:5000',
            'http://localhost:5173', 'http://127.0.0.1:5173',
            'https://app.elysium.ai', 'https://elysium.ai'
        ]

    @app.after_request
    def after_request(response):
        origin = request.headers.get('Origin', '')

        # Worker API endpoints: token-authenticated, restricted CORS
        if request.path.startswith(('/api/job/', '/api/storage/')):
            if origin in allowed_origins:
                response.headers['Access-Control-Allow-Origin'] = origin
                response.headers['Vary'] = 'Origin'
            elif not origin:
                pass  # Same-origin
            elif request.headers.get('X-Worker-Token'):
                response.headers['Access-Control-Allow-Origin'] = origin
                response.headers['Vary'] = 'Origin'
        elif origin in allowed_origins:
            response.headers['Access-Control-Allow-Origin'] = origin
            response.headers['Vary'] = 'Origin'

        response.headers['Access-Control-Allow-Headers'] = (
            'Content-Type,Authorization,X-API-Key,X-Worker-ID,X-Worker-Token'
        )
        response.headers['Access-Control-Allow-Methods'] = 'GET,PUT,POST,DELETE,OPTIONS'
        response.headers['Access-Control-Allow-Credentials'] = 'true'
        return response


def _configure_security_headers(app):
    """Add security headers to all responses."""
    @app.after_request
    def security_headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['X-XSS-Protection'] = '1; mode=block'
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
        response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        return response


def _register_middleware(app, cfg):
    """Register request middleware (rate limiting, mTLS, worker auth)."""
    from elysium.api.middleware import (
        create_rate_limiter_middleware,
        create_mtls_middleware,
        create_worker_auth_middleware,
    )

    # Rate limiter
    rate_limiter_mw = create_rate_limiter_middleware()
    app.before_request(rate_limiter_mw)

    # mTLS (optional)
    if cfg.WORKER_AUTH_ENABLED:
        try:
            mtls_mw = create_mtls_middleware()
            app.before_request(mtls_mw)
        except Exception as e:
            logger.warning(f"[APP] mTLS middleware not available: {e}")

    # Worker auth injection
    worker_auth_mw = create_worker_auth_middleware()
    app.before_request(worker_auth_mw)


def _register_blueprints(app, cfg):
    """Register all API blueprints."""
    # Core worker routes
    try:
        from elysium.api.routes_worker import worker_bp
        app.register_blueprint(worker_bp)
        logger.info("[APP] Worker routes registered")
    except Exception as e:
        logger.warning(f"[APP] Worker routes failed: {e}")

    # Coordinator routes
    try:
        from elysium.api.routes_coordinator import coordinator_bp
        app.register_blueprint(coordinator_bp)
        logger.info("[APP] Coordinator routes registered")
    except Exception as e:
        logger.warning(f"[APP] Coordinator routes failed: {e}")

    # Raft consensus routes
    if cfg.RAFT_ENABLED:
        try:
            from elysium.api.routes_raft import raft_bp
            app.register_blueprint(raft_bp)
            logger.info("[APP] Raft consensus routes registered")
        except Exception as e:
            logger.warning(f"[APP] Raft routes failed: {e}")

    # Legacy routes from routes/ directory
    _register_legacy_blueprints(app)


def _register_legacy_blueprints(app):
    """Register existing route blueprints from routes/ directory."""
    legacy_routes = [
        ('routes.auth', 'init_auth_routes'),
        ('routes.worker', 'init_worker_routes'),
        ('routes.billing', 'init_billing_routes'),
        ('routes.datasets', 'init_dataset_routes'),
        ('routes.registry', 'init_registry_routes'),
        ('routes.experiments', 'init_experiment_routes'),
        ('routes.tuning', 'init_tuning_routes'),
        ('routes.monitoring', 'init_monitoring_routes'),
        ('routes.ab_testing', 'init_ab_testing_routes'),
        ('routes.pipelines', 'init_pipeline_routes'),
        ('routes.fairness', 'init_fairness_routes'),
        ('routes.ai_chat', 'init_ai_chat_routes'),
        ('routes.cloud_accounts', 'init_cloud_account_routes'),
        ('routes.features', 'init_feature_routes'),
        ('routes.node_auth', 'init_node_auth_routes'),
    ]

    for module_path, init_fn_name in legacy_routes:
        try:
            import importlib
            module = importlib.import_module(module_path)
            # These routes use init_*_routes(app, ...) pattern
            # They'll be initialized later in the boot sequence
            # when all services are available
            logger.debug(f"[APP] Legacy module available: {module_path}")
        except ImportError:
            logger.debug(f"[APP] Legacy module not found: {module_path}")


def init_services(app):
    """
    Initialize all services after app creation.
    Called during boot sequence when DB, Redis, etc. are available.

    Returns dict of initialized services for injection into routes.
    """
    import elysium_db
    import elysium_bank
    from elysium.core.config import config as cfg

    services = {}

    # Database
    db = elysium_db.ElysiumDB()
    db.init_db()
    services['db'] = db

    # Redis
    redis_client = _init_redis(cfg)
    services['redis'] = redis_client

    # State store
    try:
        from elysium.core.state_store import StateStore
        redis_url = cfg.REDIS_URL or os.environ.get("REDIS_URL", "redis://localhost:6379/0")
        state_store = StateStore(redis_url=redis_url)
        services['state_store'] = state_store
    except Exception as e:
        logger.warning(f"[APP] StateStore init failed: {e}")
        services['state_store'] = None

    # Bank
    real_money = os.environ.get('REAL_MONEY', 'false').lower() == 'true'
    bank = elysium_bank.ElysiumBank(db, real_money=real_money)
    services['bank'] = bank

    # Gradient aggregator
    try:
        from elysium.orchestration.gradient_aggregator import AsyncGradientAggregator
        aggregator = AsyncGradientAggregator(
            min_workers=cfg.GRADIENT_MIN_WORKERS,
            timeout_seconds=cfg.GRADIENT_TIMEOUT,
            batch_size=cfg.GRADIENT_BATCH_SIZE,
        )
        services['gradient_aggregator'] = aggregator
    except Exception as e:
        logger.warning(f"[APP] Gradient aggregator init failed: {e}")
        services['gradient_aggregator'] = None

    # Job lifecycle
    try:
        from elysium.orchestration.job_lifecycle import JobLifecycle
        lifecycle = JobLifecycle(state_store=services.get('state_store'))
        services['job_lifecycle'] = lifecycle
    except Exception as e:
        logger.warning(f"[APP] Job lifecycle init failed: {e}")
        services['job_lifecycle'] = None

    # Raft consensus
    if cfg.RAFT_ENABLED:
        try:
            from elysium.consensus.raft_node import init_raft
            from elysium.consensus.raft_state_machine import RaftStateMachine

            state_machine = RaftStateMachine(redis_client)
            raft = init_raft(
                node_id=cfg.RAFT_NODE_ID,
                peers=cfg.RAFT_PEERS.split(',') if cfg.RAFT_PEERS else [],
                apply_callback=state_machine.apply,
                redis_client=redis_client,
            )
            raft.start()
            services['raft'] = raft
            services['raft_state_machine'] = state_machine
            logger.info("[APP] Raft consensus initialized and started")
        except Exception as e:
            logger.warning(f"[APP] Raft init failed: {e}")
            services['raft'] = None

    # Store services in app config for access from routes
    app.config['SERVICES'] = services
    return services


def _init_redis(cfg):
    """Initialize Redis connection with fallback."""
    try:
        import redis
        redis_url = cfg.REDIS_URL or os.environ.get("REDIS_URL", "redis://localhost:6379/0")

        # Resolve hostname
        if "redis" in redis_url and "localhost" not in redis_url:
            import socket
            try:
                host = redis_url.split("//")[1].split(":")[0]
                socket.gethostbyname(host)
            except (socket.gaierror, socket.herror, OSError, IndexError):
                redis_url = redis_url.replace(f"//{host}:", "//localhost:")

        client = redis.from_url(redis_url, decode_responses=False)
        client.ping()
        logger.info("[APP] Redis connected")
        return client
    except Exception as e:
        logger.warning(f"[APP] Redis unavailable: {e}. Using memory fallback.")
        return None
