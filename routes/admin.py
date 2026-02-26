"""
Elysium Admin Routes
Admin dashboard and management endpoints.
"""

import os
import json
import time
import logging
from flask import Blueprint, jsonify, request
import flask
from pathlib import Path

logger = logging.getLogger(__name__)

admin_bp = Blueprint('admin', __name__)


def init_admin_routes(app, db, log_fn, storage_dir):
    """Register admin routes."""

    def log_master(msg, **kwargs):
        log_fn(msg, **kwargs)

    def _require_admin(f):
        from functools import wraps
        @wraps(f)
        def decorated(*args, **kwargs):
            if 'admin_id' not in flask.session:
                return jsonify({"error": "Admin authentication required"}), 403
            return f(*args, **kwargs)
        return decorated

    @app.route('/api/admin/workers')
    @_require_admin
    def admin_list_workers():
        """List all registered workers with status."""
        workers = db.get_all_workers()
        active = db.get_active_workers(timeout=300)
        active_ids = {w['worker_id'] for w in active} if active else set()
        result = []
        for w in workers:
            wd = dict(w) if not isinstance(w, dict) else w
            wd['online'] = wd.get('worker_id', '') in active_ids
            result.append(wd)
        return jsonify({"workers": result, "total": len(result), "online": len(active_ids)})

    @app.route('/api/admin/workers/<worker_id>/ban', methods=['POST'])
    @_require_admin
    def admin_ban_worker(worker_id):
        """Ban a worker from the network."""
        try:
            with db.get_cursor(commit=True) as cur:
                cur.execute(db._fix_query(
                    "UPDATE workers SET banned=1 WHERE worker_id=%s"
                ), (worker_id,))
            log_master(f"Admin banned worker {worker_id[:12]}", type="WARN")
            return jsonify({"success": True})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/admin/jobs')
    @_require_admin
    def admin_list_jobs():
        """List all client jobs with stats."""
        try:
            from services.state import CLIENT_JOBS
            jobs = list(CLIENT_JOBS.values())
            return jsonify({
                "jobs": jobs,
                "total": len(jobs),
                "active": sum(1 for j in jobs if j.get('status') == 'ACTIVE'),
                "completed": sum(1 for j in jobs if j.get('status') == 'COMPLETED'),
            })
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/admin/system')
    @_require_admin
    def admin_system_info():
        """System information and health."""
        import psutil
        return jsonify({
            "cpu_percent": psutil.cpu_percent(),
            "memory": {
                "total_gb": round(psutil.virtual_memory().total / (1024**3), 1),
                "used_percent": psutil.virtual_memory().percent,
            },
            "disk": {
                "total_gb": round(psutil.disk_usage('/').total / (1024**3), 1),
                "used_percent": psutil.disk_usage('/').percent,
            },
            "uptime_seconds": time.time() - psutil.boot_time(),
        })
