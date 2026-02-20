"""
Elysium High Availability (4.3)
Multi-master support using Raft consensus.
Integrates elysium_raft.py with the Flask application.
"""

import os
import json
import time
import threading
from typing import Dict, List, Optional, Callable
from flask import Flask, jsonify, request


class HAManager:
    """
    High Availability manager for multi-master Elysium deployments.

    Usage:
        ha = HAManager(app, db, node_id="master-1", peers=["http://master-2:5000", "http://master-3:5000"])
        ha.start()

        # Check if this node is the leader before performing writes
        if ha.is_leader():
            do_write_operation()
        else:
            # Forward to leader
            ha.forward_to_leader(request)
    """

    def __init__(self, app: Flask, db, node_id: str = None, peers: List[str] = None):
        self.app = app
        self.db = db
        self.node_id = node_id or os.environ.get('ELYSIUM_NODE_ID', 'master-1')
        self.peers = peers or self._parse_peers()
        self.raft_node = None
        self.enabled = len(self.peers) >= 2
        self._state_callbacks = {}

        if self.enabled:
            print(f"[HA] Multi-master mode: node={self.node_id}, peers={self.peers}")
        else:
            print(f"[HA] Single-master mode (need 2+ peers for HA)")

    def _parse_peers(self) -> List[str]:
        """Parse peer URLs from environment."""
        peers_str = os.environ.get('ELYSIUM_PEERS', '')
        if not peers_str:
            return []
        return [p.strip() for p in peers_str.split(',') if p.strip()]

    def start(self):
        """Start the HA system with Raft consensus."""
        if not self.enabled:
            print("[HA] Not enough peers for HA. Running in standalone mode.")
            return

        try:
            from elysium_raft import init_raft, RaftNode
        except ImportError:
            print("[HA] elysium_raft module not found. HA disabled.")
            self.enabled = False
            return

        # Initialize Raft with state machine callback
        self.raft_node = init_raft(
            node_id=self.node_id,
            peers=self.peers,
            apply_callback=self._apply_state_change
        )
        self.raft_node.start()

        # Register Raft HTTP endpoints
        self._register_raft_routes()

        # Start state sync thread
        threading.Thread(target=self._state_sync_loop, daemon=True).start()

        print(f"[HA] Raft consensus started. Node: {self.node_id}")

    def stop(self):
        """Stop the HA system."""
        if self.raft_node:
            self.raft_node.stop()

    def is_leader(self) -> bool:
        """Check if this node is the current leader."""
        if not self.enabled or not self.raft_node:
            return True  # Single master is always "leader"
        return self.raft_node.is_leader()

    def get_leader(self) -> Optional[str]:
        """Get the current leader node ID."""
        if not self.enabled or not self.raft_node:
            return self.node_id
        return self.raft_node.get_leader()

    def propose_change(self, change_type: str, data: Dict) -> bool:
        """
        Propose a state change to the cluster.
        Only succeeds if this node is leader and quorum agrees.

        Args:
            change_type: Type of change (e.g., "START_JOB", "UPDATE_WORKER", "CREATE_USER")
            data: Change data

        Returns:
            True if committed to quorum
        """
        if not self.enabled or not self.raft_node:
            # Single master: apply directly
            self._apply_state_change({"type": change_type, "data": data})
            return True

        return self.raft_node.propose({
            "type": change_type,
            "data": data,
            "node_id": self.node_id,
            "timestamp": time.time()
        })

    def forward_to_leader(self, path: str, method: str = 'POST', data: Dict = None) -> Optional[Dict]:
        """Forward a request to the leader node."""
        leader = self.get_leader()
        if not leader or leader == self.node_id:
            return None  # We are the leader or no leader known

        # Find leader URL from peers
        leader_url = None
        for peer in self.peers:
            if leader in peer:
                leader_url = peer
                break

        if not leader_url:
            return None

        try:
            import requests
            if method.upper() == 'POST':
                resp = requests.post(f"{leader_url}{path}", json=data, timeout=5)
            else:
                resp = requests.get(f"{leader_url}{path}", params=data, timeout=5)
            return resp.json()
        except Exception as e:
            print(f"[HA] Failed to forward to leader {leader_url}: {e}")
            return None

    def register_state_callback(self, change_type: str, callback: Callable):
        """Register a callback for a specific state change type."""
        self._state_callbacks[change_type] = callback

    def _apply_state_change(self, command: Dict):
        """
        Apply a committed state change from the Raft log.
        This is called on ALL nodes when a change is committed.
        """
        change_type = command.get("type", "")
        data = command.get("data", {})

        # Call registered callback
        callback = self._state_callbacks.get(change_type)
        if callback:
            try:
                callback(data)
            except Exception as e:
                print(f"[HA] State change callback error ({change_type}): {e}")
            return

        # Default handlers for common operations
        if change_type == "START_JOB":
            print(f"[HA] Replicating: Job start {data.get('job_id', 'unknown')}")
        elif change_type == "UPDATE_WORKER":
            print(f"[HA] Replicating: Worker update {data.get('worker_id', 'unknown')[:8]}")
        elif change_type == "CREATE_USER":
            print(f"[HA] Replicating: User create {data.get('email', 'unknown')}")
        elif change_type == "UPDATE_JOB_STATUS":
            job_id = data.get('job_id', '')
            status = data.get('status', '')
            print(f"[HA] Replicating: Job {job_id} -> {status}")
        else:
            print(f"[HA] Unknown state change: {change_type}")

    def _register_raft_routes(self):
        """Register HTTP endpoints for Raft RPCs."""

        @self.app.route('/raft/append_entries', methods=['POST'])
        def raft_append_entries():
            if not self.raft_node:
                return jsonify({"error": "Raft not initialized"}), 503
            result = self.raft_node.handle_append_entries(request.json)
            return jsonify(result)

        @self.app.route('/raft/request_vote', methods=['POST'])
        def raft_request_vote():
            if not self.raft_node:
                return jsonify({"error": "Raft not initialized"}), 503
            result = self.raft_node.handle_request_vote(request.json)
            return jsonify(result)

        @self.app.route('/raft/status')
        def raft_status():
            if not self.raft_node:
                return jsonify({"enabled": False, "mode": "standalone"})
            stats = self.raft_node.get_stats()
            stats["enabled"] = True
            stats["peers"] = self.peers
            return jsonify(stats)

        @self.app.route('/raft/propose', methods=['POST'])
        def raft_propose():
            """External proposal endpoint (for cross-node communication)."""
            if not self.raft_node or not self.is_leader():
                return jsonify({"error": "Not leader", "leader": self.get_leader()}), 307
            data = request.json or {}
            success = self.propose_change(data.get('type', ''), data.get('data', {}))
            return jsonify({"success": success})

        # Health check endpoint
        @self.app.route('/health')
        def health_check():
            health = {
                "status": "healthy",
                "node_id": self.node_id,
                "is_leader": self.is_leader(),
                "ha_enabled": self.enabled,
                "uptime": time.time(),
            }
            if self.raft_node:
                health["raft"] = self.raft_node.get_stats()
            return jsonify(health)

        @self.app.route('/ready')
        def readiness_check():
            """Readiness probe - only ready if leader or can reach leader."""
            if not self.enabled:
                return jsonify({"ready": True}), 200

            if self.is_leader():
                return jsonify({"ready": True, "role": "leader"}), 200

            # Followers are ready if they have a leader
            leader = self.get_leader()
            if leader:
                return jsonify({"ready": True, "role": "follower", "leader": leader}), 200

            return jsonify({"ready": False, "reason": "No leader elected"}), 503

    def _state_sync_loop(self):
        """Background thread to periodically sync state with peers."""
        while True:
            try:
                if self.is_leader() and self.raft_node:
                    # Leader: broadcast current state snapshot periodically
                    pass  # Raft handles this via log replication
                else:
                    # Follower: ensure we're caught up
                    pass  # Raft handles this via AppendEntries
            except Exception:
                pass
            time.sleep(10)

    def get_status(self) -> Dict:
        """Get HA status for dashboard."""
        status = {
            "enabled": self.enabled,
            "node_id": self.node_id,
            "is_leader": self.is_leader(),
            "peers": self.peers,
        }
        if self.raft_node:
            status.update(self.raft_node.get_stats())
        return status


class LoadBalancerConfig:
    """Generate load balancer configuration for multi-master setup."""

    @staticmethod
    def generate_nginx_config(masters: List[str], port: int = 80) -> str:
        """Generate nginx config for load balancing across masters."""
        upstream_block = "\n".join(f"        server {m};" for m in masters)

        return f"""
# Elysium Multi-Master Load Balancer
# Generated by elysium HA manager

upstream elysium_masters {{
    least_conn;
{upstream_block}
}}

server {{
    listen {port};
    server_name _;

    # Health check
    location /health {{
        proxy_pass http://elysium_masters;
        proxy_connect_timeout 2s;
        proxy_read_timeout 5s;
    }}

    # Readiness check
    location /ready {{
        proxy_pass http://elysium_masters;
        proxy_connect_timeout 2s;
        proxy_read_timeout 5s;
    }}

    # API routes
    location /api/ {{
        proxy_pass http://elysium_masters;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_connect_timeout 5s;
        proxy_read_timeout 30s;
    }}

    # Raft endpoints (internal)
    location /raft/ {{
        proxy_pass http://elysium_masters;
        proxy_connect_timeout 2s;
        proxy_read_timeout 5s;
    }}

    # Client/Admin UI
    location / {{
        proxy_pass http://elysium_masters;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }}
}}
"""

    @staticmethod
    def generate_haproxy_config(masters: List[str], port: int = 80) -> str:
        """Generate HAProxy config for load balancing."""
        backends = "\n".join(
            f"    server {f'master-{i+1}'} {m} check inter 5s fall 3 rise 2"
            for i, m in enumerate(masters)
        )

        return f"""
# Elysium Multi-Master Load Balancer (HAProxy)
global
    daemon
    maxconn 4096

defaults
    mode http
    timeout connect 5s
    timeout client 30s
    timeout server 30s
    option httpchk GET /health

frontend elysium_front
    bind *:{port}
    default_backend elysium_masters

backend elysium_masters
    balance leastconn
    option httpchk GET /ready
    http-check expect status 200
{backends}
"""
