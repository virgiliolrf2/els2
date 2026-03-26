"""
Elysium SwarmAllocator REST API Routes

Endpoints:
  GET  /api/swarm/allocation          — Role distribution + utilization overview
  GET  /api/swarm/allocation/workers  — Per-worker allocation details
  GET  /api/swarm/allocation/history  — Recent role transitions
  GET  /api/swarm/allocation/demand   — Demand signal time-series
  POST /api/swarm/allocation/override — Admin force-assign a worker to a role
  POST /api/swarm/allocation/config   — Update allocator parameters
"""

from flask import jsonify, request


def init_allocation_routes(app, swarm_allocator, log_fn=None):
    """Register SwarmAllocator API routes on the Flask app."""
    log = log_fn or (lambda msg, **kw: print(f"[ALLOC-API] {msg}", flush=True))

    # ── GET /api/swarm/allocation ──────────────────────────────────────────

    @app.route("/api/swarm/allocation", methods=["GET"])
    def api_swarm_allocation():
        """Overview: role distribution, utilization, demand signals."""
        if not swarm_allocator:
            return jsonify({"error": "SwarmAllocator not initialized"}), 503
        return jsonify(swarm_allocator.get_allocation_overview())

    # ── GET /api/swarm/allocation/workers ──────────────────────────────────

    @app.route("/api/swarm/allocation/workers", methods=["GET"])
    def api_swarm_allocation_workers():
        """Per-worker details: role, fitness, transition state."""
        if not swarm_allocator:
            return jsonify({"error": "SwarmAllocator not initialized"}), 503
        return jsonify(swarm_allocator.get_worker_allocations())

    # ── GET /api/swarm/allocation/history ──────────────────────────────────

    @app.route("/api/swarm/allocation/history", methods=["GET"])
    def api_swarm_allocation_history():
        """Recent role transitions log."""
        if not swarm_allocator:
            return jsonify({"error": "SwarmAllocator not initialized"}), 503
        limit = request.args.get("limit", 50, type=int)
        return jsonify(swarm_allocator.get_transition_history(limit=limit))

    # ── GET /api/swarm/allocation/demand ───────────────────────────────────

    @app.route("/api/swarm/allocation/demand", methods=["GET"])
    def api_swarm_allocation_demand():
        """Demand signal time-series from snapshots table."""
        if not swarm_allocator or not swarm_allocator._db:
            return jsonify([])
        try:
            limit = request.args.get("limit", 100, type=int)
            db = swarm_allocator._db
            with db.get_cursor() as cur:
                cur.execute(db._fix_query(
                    "SELECT timestamp, training_demand, inference_demand, "
                    "aggregation_demand, validation_demand, preprocessing_demand, "
                    "total_workers, utilization "
                    "FROM demand_snapshots ORDER BY timestamp DESC LIMIT %s"
                ), (limit,))
                rows = cur.fetchall()
                result = []
                for r in rows:
                    if isinstance(r, dict):
                        result.append(r)
                    else:
                        result.append({
                            "timestamp": r[0], "training_demand": r[1],
                            "inference_demand": r[2], "aggregation_demand": r[3],
                            "validation_demand": r[4], "preprocessing_demand": r[5],
                            "total_workers": r[6], "utilization": r[7],
                        })
                return jsonify(list(reversed(result)))
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ── POST /api/swarm/allocation/override ────────────────────────────────

    @app.route("/api/swarm/allocation/override", methods=["POST"])
    def api_swarm_allocation_override():
        """Admin: force-assign a worker to a specific role."""
        if not swarm_allocator:
            return jsonify({"error": "SwarmAllocator not initialized"}), 503
        d = request.get_json(silent=True) or {}
        worker_id = d.get("worker_id", "")
        role = d.get("role", "")
        if not worker_id or not role:
            return jsonify({"error": "worker_id and role required"}), 400
        ok = swarm_allocator.override_worker_role(worker_id, role)
        if not ok:
            return jsonify({"error": f"Worker {worker_id} not found or invalid role"}), 404
        log(f"Admin override: {worker_id[:8]}... → {role}")
        return jsonify({"success": True, "worker_id": worker_id, "role": role})

    # ── POST /api/swarm/allocation/config ──────────────────────────────────

    @app.route("/api/swarm/allocation/config", methods=["POST"])
    def api_swarm_allocation_config():
        """Update allocator config parameters."""
        if not swarm_allocator:
            return jsonify({"error": "SwarmAllocator not initialized"}), 503
        d = request.get_json(silent=True) or {}
        updated = swarm_allocator.update_config(d)
        return jsonify({"success": True, "config": updated})

    log("SwarmAllocator API routes registered")
