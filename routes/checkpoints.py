"""
Elysium Checkpoint Routes
Manages model checkpoint storage, listing, and retrieval.
"""

import json
import time
import logging
from flask import Blueprint, jsonify, request, send_file
from pathlib import Path

logger = logging.getLogger(__name__)

checkpoints_bp = Blueprint('checkpoints', __name__)


def init_checkpoint_routes(app, db, scheduler, log_fn, storage_dir):
    """Register checkpoint management routes."""

    STORAGE_DIR = Path(storage_dir)

    def log_master(msg, **kwargs):
        log_fn(msg, **kwargs)

    @app.route('/api/v1/jobs/<job_id>/checkpoints')
    def api_list_checkpoints(job_id):
        """List available checkpoints for a job."""
        ckpt_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"
        if not ckpt_dir.exists():
            return jsonify({"checkpoints": []})

        checkpoints = []
        for f in sorted(ckpt_dir.iterdir()):
            if f.is_file():
                checkpoints.append({
                    "name": f.name,
                    "size": f.stat().st_size,
                    "created": f.stat().st_mtime,
                })
        return jsonify({"checkpoints": checkpoints, "total": len(checkpoints)})

    @app.route('/api/v1/jobs/<job_id>/checkpoints/<filename>')
    def api_download_checkpoint(job_id, filename):
        """Download a specific checkpoint file."""
        from werkzeug.utils import secure_filename as sf
        safe_name = sf(filename)
        ckpt_path = STORAGE_DIR / "jobs" / job_id / "checkpoints" / safe_name
        if not ckpt_path.exists():
            return jsonify({"error": "Checkpoint not found"}), 404
        # Verify path doesn't escape
        if not str(ckpt_path.resolve()).startswith(str(STORAGE_DIR.resolve())):
            return jsonify({"error": "Invalid path"}), 400
        return send_file(str(ckpt_path), as_attachment=True)

    @app.route('/api/v1/jobs/<job_id>/checkpoints/latest')
    def api_latest_checkpoint(job_id):
        """Get the latest checkpoint for a job."""
        ckpt_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"
        if not ckpt_dir.exists():
            return jsonify({"error": "No checkpoints found"}), 404

        files = sorted(ckpt_dir.iterdir(), key=lambda f: f.stat().st_mtime, reverse=True)
        if not files:
            return jsonify({"error": "No checkpoints found"}), 404

        latest = files[0]
        return jsonify({
            "name": latest.name,
            "size": latest.stat().st_size,
            "created": latest.stat().st_mtime,
            "download_url": f"/api/v1/jobs/{job_id}/checkpoints/{latest.name}",
        })
