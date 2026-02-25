"""
Elysium Raft Consensus API Routes

Handles Raft protocol endpoints:
- AppendEntries RPC
- RequestVote RPC
- Leader discovery
- Cluster status
"""

import logging
from flask import Blueprint, request, jsonify

logger = logging.getLogger(__name__)

raft_bp = Blueprint('raft', __name__)


def _get_raft():
    """Get the Raft node."""
    try:
        from elysium.consensus.raft_node import get_raft
        return get_raft()
    except (ImportError, AttributeError):
        try:
            from elysium_raft import get_raft
            return get_raft()
        except (ImportError, AttributeError):
            return None


@raft_bp.route('/raft/append_entries', methods=['POST'])
def raft_append_entries():
    """Handle AppendEntries RPC from Raft leader."""
    raft = _get_raft()
    if not raft:
        return jsonify({"error": "Raft not initialized"}), 503

    data = request.json
    result = raft.handle_append_entries(data)
    return jsonify(result)


@raft_bp.route('/raft/request_vote', methods=['POST'])
def raft_request_vote():
    """Handle RequestVote RPC from Raft candidate."""
    raft = _get_raft()
    if not raft:
        return jsonify({"error": "Raft not initialized"}), 503

    data = request.json
    result = raft.handle_request_vote(data)
    return jsonify(result)


@raft_bp.route('/api/config/leader')
def api_config_leader():
    """
    Return the current Raft leader URL.
    Workers use this to discover which Master to talk to.
    """
    raft = _get_raft()
    if not raft:
        return jsonify({
            "leader": None,
            "mode": "standalone",
            "message": "Raft not enabled, this is the only master"
        })

    leader_id = raft.get_leader()
    is_leader = raft.is_leader()

    # Find leader URL from peers
    leader_url = None
    if is_leader:
        leader_url = request.host_url.rstrip('/')
    elif leader_id:
        for peer in raft.peers:
            if leader_id in peer:
                leader_url = peer
                break

    return jsonify({
        "leader_id": leader_id,
        "leader_url": leader_url,
        "is_leader": is_leader,
        "mode": "raft",
        "term": raft.current_term,
        "state": raft.state.value,
    })


@raft_bp.route('/api/config/cluster')
def api_cluster_status():
    """Get Raft cluster status."""
    raft = _get_raft()
    if not raft:
        return jsonify({"mode": "standalone", "nodes": 1})

    return jsonify({
        "mode": "raft",
        "stats": raft.get_stats(),
        "peers": raft.peers,
        "node_id": raft.node_id,
    })
