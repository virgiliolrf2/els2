"""
Elysium Job Routes Blueprint
Extracted from elysium_master.py for maintainability.

Routes:
    POST /api/job/start — Submit new training job
    GET /api/job/current — Get current active job
    GET /api/job/status/<job_id> — Get job status
    POST /api/job/complete — Mark job complete
    POST /api/job/checkpoint — Upload checkpoint
    GET /api/job/metrics — Get training metrics
"""

import os
import json
import time
import logging
from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)

jobs_bp = Blueprint('jobs', __name__)


def init_job_routes(app, db, scheduler, bank, log_fn, storage_dir):
    """
    Register job management routes.

    This is a transitional module — routes will be incrementally moved here
    from elysium_master.py to reduce the monolith from 10,946 lines.

    Args:
        app: Flask application
        db: ElysiumDB instance
        scheduler: Orchestrator instance
        bank: ElysiumBank instance
        log_fn: Logging function
        storage_dir: Path to storage directory
    """

    def log_master(msg, **kwargs):
        log_fn(msg, **kwargs)

    STORAGE_DIR = storage_dir

    # Routes will be incrementally moved here from elysium_master.py
    # Start by moving the simplest, most self-contained routes first

    @app.route('/api/job/list')
    def api_job_list():
        """List all jobs with pagination."""
        limit = min(int(request.args.get('limit', 50)), 200)
        offset = int(request.args.get('offset', 0))
        status_filter = request.args.get('status')

        try:
            with db.get_cursor() as cur:
                if status_filter:
                    cur.execute(db._fix_query("""
                        SELECT job_id, model, dataset, status, progress, current_loss,
                               created_at, completed_at
                        FROM client_jobs
                        WHERE status = %s
                        ORDER BY created_at DESC
                        LIMIT %s OFFSET %s
                    """), (status_filter, limit, offset))
                else:
                    cur.execute(db._fix_query("""
                        SELECT job_id, model, dataset, status, progress, current_loss,
                               created_at, completed_at
                        FROM client_jobs
                        ORDER BY created_at DESC
                        LIMIT %s OFFSET %s
                    """), (limit, offset))
                rows = cur.fetchall()
                return jsonify({"jobs": [dict(r) for r in rows], "count": len(rows)})
        except Exception as e:
            log_master(f"Job list error: {e}")
            return jsonify({"error": "Failed to list jobs"}), 500
