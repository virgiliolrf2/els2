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
            elif request.headers.get('X-Worker-Token') and not origin:
                pass  # Worker API calls without Origin header (server-to-server)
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


def init_services(app, register_routes=True):
    """
    Initialize all services after app creation.
    Called during boot sequence when DB, Redis, etc. are available.

    Args:
        app: Flask application
        register_routes: If True, register legacy routes. Set to False when
            the caller (e.g. elysium_master_v2) registers routes itself with
            engine-specific params that _init_legacy_routes does not have.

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

    # Initialize legacy routes now that services are available
    if register_routes:
        _init_legacy_routes(app, services)

    return services


def _init_legacy_routes(app, services):
    """Call init_*_routes() for each legacy route module.

    Each init function has a different signature; we pass what is available
    and rely on the functions' own defaults for optional params.
    """
    import importlib

    db = services.get('db')
    log_fn = lambda msg, **kw: logger.info(msg)
    storage_dir = os.environ.get('ELYSIUM_STORAGE_DIR', './storage')

    route_calls = {
        'routes.auth': lambda m: m.init_auth_routes(app, db, log_fn, logo_svg=''),
        'routes.node_auth': lambda m: m.init_node_auth_routes(app, db, log_fn),
        'routes.experiments': lambda m: m.init_experiment_routes(app, db, log_fn),
        'routes.tuning': lambda m: m.init_tuning_routes(app, db, log_fn),
        'routes.monitoring': lambda m: m.init_monitoring_routes(app, db, log_fn),
        'routes.ab_testing': lambda m: m.init_ab_testing_routes(app, db, log_fn),
        'routes.pipelines': lambda m: m.init_pipeline_routes(app, db, log_fn),
        'routes.fairness': lambda m: m.init_fairness_routes(app, db, log_fn),
        'routes.ai_chat': lambda m: m.init_ai_chat_routes(app, db, log_fn),
        'routes.registry': lambda m: m.init_registry_routes(app, db, log_fn),
        'routes.dashboard_api': lambda m: m.init_dashboard_api_routes(app, db, log_fn),
        'routes.datasets': lambda m: m.init_dataset_routes(app, db, log_fn, storage_dir),
        'routes.cloud_accounts': lambda m: m.init_cloud_account_routes(app, db, log_fn, storage_dir),
        'routes.billing': lambda m: m.init_billing_routes(app, db, log_fn, logo_svg='', client_jobs_ref={}),
        'routes.admin': lambda m: m.init_admin_routes(app, db, log_fn, storage_dir),
    }

    for module_path, init_call in route_calls.items():
        try:
            module = importlib.import_module(module_path)
            init_call(module)
            logger.info(f"[APP] Legacy routes initialized: {module_path}")
        except ImportError:
            logger.debug(f"[APP] Legacy module not found: {module_path}")
        except Exception as e:
            logger.warning(f"[APP] Legacy route init failed for {module_path}: {e}")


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
