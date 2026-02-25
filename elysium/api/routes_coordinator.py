"""
Elysium Coordinator API Routes

Handles coordinator management endpoints:
- Register/unregister regional coordinators
- Coordinator heartbeat
- Topology queries
- Coordinator election
- Hierarchical gradient aggregation
"""

import time
import json
import logging
from flask import Blueprint, request, jsonify

logger = logging.getLogger(__name__)

coordinator_bp = Blueprint('coordinator', __name__, url_prefix='/api/coordinator')


def _get_topology():
    """Get coordinator topology from master."""
    try:
        import elysium_master
        return elysium_master.COORDINATOR_TOPOLOGY
    except (ImportError, AttributeError):
        return None


def _get_aggregator():
    """Get hierarchical aggregator from master."""
    try:
        import elysium_master
        return elysium_master.HIERARCHICAL_AGGREGATOR
    except (ImportError, AttributeError):
        return None


@coordinator_bp.route('/register', methods=['POST'])
def api_coordinator_register():
    """Register a regional coordinator."""
    d = request.json
    region = d.get('region')
    coordinator_id = d.get('coordinator_id')
    url = d.get('url')
    level = d.get('level', 'STATE')

    if not region or not coordinator_id or not url:
        return jsonify({"error": "region, coordinator_id, and url required"}), 400

    topology = _get_topology()
    if not topology:
        return jsonify({"error": "Topology not available"}), 503

    topology.register_coordinator(region, coordinator_id, url, level)
    logger.info(f"Coordinator registered: {coordinator_id[:12]} for region {region}")

    return jsonify({
        "success": True,
        "region": region,
        "coordinator_id": coordinator_id
    })


@coordinator_bp.route('/unregister', methods=['POST'])
def api_coordinator_unregister():
    """Unregister a regional coordinator."""
    d = request.json
    region = d.get('region')

    if not region:
        return jsonify({"error": "region required"}), 400

    topology = _get_topology()
    if topology:
        topology.remove_coordinator(region)
        return jsonify({"success": True})
    return jsonify({"error": "Topology not available"}), 503


@coordinator_bp.route('/topology')
def api_coordinator_topology():
    """Get the full coordinator topology."""
    topology = _get_topology()
    if topology:
        return jsonify(topology.to_dict())
    return jsonify({"regions": {}})


@coordinator_bp.route('/heartbeat', methods=['POST'])
def api_coordinator_heartbeat():
    """Coordinator heartbeat to maintain registration."""
    d = request.json
    region = d.get('region')
    coordinator_id = d.get('coordinator_id')
    stats = d.get('stats', {})

    if not region or not coordinator_id:
        return jsonify({"error": "region and coordinator_id required"}), 400

    topology = _get_topology()
    if topology:
        coord = topology.get_coordinator(region)
        if coord and coord.get('coordinator_id') == coordinator_id:
            coord['last_heartbeat'] = time.time()
            coord['stats'] = stats
            return jsonify({"success": True, "acknowledged": True})
        return jsonify({"success": False, "error": "Coordinator not registered"}), 404
    return jsonify({"error": "Topology not available"}), 503


@coordinator_bp.route('/find')
def api_coordinator_find():
    """Find the best coordinator for a worker's region."""
    region = request.args.get('region')
    worker_id = request.args.get('worker_id')

    if not region:
        return jsonify({"error": "region required"}), 400

    topology = _get_topology()
    if not topology:
        return jsonify({"coordinator": None, "fallback": "MASTER"})

    coord = topology.get_coordinator(region)
    if coord:
        return jsonify({
            "coordinator": coord,
            "region": region,
        })

    # Try parent region
    parent_coord = topology.get_nearest_coordinator(region)
    if parent_coord:
        return jsonify({
            "coordinator": parent_coord,
            "region": region,
            "note": "Using nearest coordinator"
        })

    return jsonify({"coordinator": None, "fallback": "MASTER"})


@coordinator_bp.route('/elect', methods=['POST'])
def api_coordinator_elect():
    """Trigger coordinator election for a region."""
    d = request.json
    region = d.get('region')

    if not region:
        return jsonify({"error": "region required"}), 400

    try:
        import elysium_master
        import elysium_coordinator

        workers = elysium_master.DB.get_all_workers()
        region_workers = [w for w in workers if w.get('region') == region]

        if len(region_workers) < 2:
            return jsonify({"elected": False, "reason": "Not enough workers in region"})

        elected = elysium_coordinator.elect_coordinator(region_workers, region)
        if elected:
            topology = _get_topology()
            if topology:
                topology.register_coordinator(region, elected, f"pending-{elected}", "STATE")
            return jsonify({"elected": True, "coordinator_id": elected})
        return jsonify({"elected": False, "reason": "Election failed"})
    except Exception as e:
        return jsonify({"elected": False, "error": str(e)}), 500


# ─── Hierarchical Gradient Aggregation ──────────────────────

@coordinator_bp.route('/gradient', methods=['POST'])
def api_hierarchical_gradient():
    """
    Receive pre-aggregated gradients from regional coordinators.
    Part of the hierarchical aggregation tree.
    """
    d = request.json
    region = d.get('region')
    coordinator_id = d.get('coordinator_id')
    gradient_b64 = d.get('gradient')
    step = d.get('step', 0)
    worker_count = d.get('worker_count', 1)

    aggregator = _get_aggregator()
    if not aggregator:
        return jsonify({"error": "No aggregator available"}), 503

    try:
        aggregator.receive_gradient(
            source_id=coordinator_id,
            gradient_b64=gradient_b64,
            step=step,
            weight=worker_count,
        )
        return jsonify({"success": True, "step": step})
    except Exception as e:
        logger.error(f"Hierarchical gradient failed: {e}")
        return jsonify({"success": False, "error": str(e)}), 500
