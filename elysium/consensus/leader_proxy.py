"""
Leader proxy -- forwards write operations to the Raft leader.

On a follower node, any mutating operation (job creation, worker
registration, etc.) must go through the Raft log.  The ``LeaderProxy``
transparently handles this: if the local node is the leader it proposes
the command directly; otherwise it forwards the command via HTTP to the
current leader.

Usage:
    from elysium.consensus.leader_proxy import LeaderProxy

    proxy = LeaderProxy(raft_node)
    result = proxy.propose_or_forward(
        {"type": "START_JOB", "data": {"job_id": "j-123", ...}},
        timeout=5.0,
    )
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, Optional

import requests as http_requests

logger = logging.getLogger("elysium.raft.leader_proxy")

# Re-exported status constants for callers
STATUS_OK = "ok"
STATUS_NOT_LEADER = "not_leader"
STATUS_LEADER_UNKNOWN = "leader_unknown"
STATUS_FORWARD_FAILED = "forward_failed"
STATUS_TIMEOUT = "timeout"


class LeaderProxy:
    """Forwards write operations to the Raft leader node.

    On follower nodes, intercepted critical writes are serialised to JSON
    and POSTed to the leader's ``/raft/propose`` endpoint.  The leader
    proposes the command through its local ``RaftNode.propose()`` and
    returns the result.

    Thread-safe: multiple Flask request threads may call
    ``propose_or_forward`` concurrently.
    """

    def __init__(
        self,
        raft_node,
        *,
        leader_url_map: Dict[str, str] | None = None,
        max_retries: int = 2,
        retry_backoff: float = 0.3,
    ) -> None:
        """
        Parameters
        ----------
        raft_node:
            The local ``RaftNode`` instance.
        leader_url_map:
            Optional mapping from node-id to base URL
            (e.g. ``{"master-2": "http://master-2:5000"}``).
            If not provided, ``get_leader()`` is expected to return a URL
            directly (as is the case when peers are stored as URLs).
        max_retries:
            Number of times to retry forwarding on transient failure.
        retry_backoff:
            Base delay (seconds) between retries (doubled each attempt).
        """
        self._raft = raft_node
        self._leader_url_map: Dict[str, str] = leader_url_map or {}
        self._max_retries = max_retries
        self._retry_backoff = retry_backoff
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def propose_or_forward(self, command: Dict, timeout: float = 5.0) -> Dict[str, Any]:
        """Propose *command* locally if leader, or forward to the leader.

        Parameters
        ----------
        command:
            Raft command dict, e.g. ``{"type": "START_JOB", "data": {...}}``.
        timeout:
            HTTP timeout in seconds when forwarding to the leader.

        Returns
        -------
        A result dict with at least a ``"status"`` key:

        * ``{"status": "ok"}`` -- committed successfully.
        * ``{"status": "not_leader", "leader": "<url>"}`` -- caller
          should redirect (should not normally happen when using this proxy).
        * ``{"status": "leader_unknown"}`` -- no leader currently known.
        * ``{"status": "forward_failed", "error": "..."}`` -- HTTP error
          forwarding to the leader.
        * ``{"status": "timeout"}`` -- leader did not respond in time.
        """
        # Fast path: we are the leader
        if self.is_leader():
            return self._propose_local(command)

        # Slow path: forward to leader
        leader_url = self.get_leader_url()
        if not leader_url:
            logger.warning("Cannot forward command: leader unknown")
            return {"status": STATUS_LEADER_UNKNOWN}

        return self._forward_to_leader(leader_url, command, timeout)

    def get_leader_url(self) -> Optional[str]:
        """Return the current leader's base URL, or ``None``."""
        leader_id = self._raft.get_leader()
        if leader_id is None:
            return None

        # If the leader is us, return None (shouldn't be used for forwarding)
        if leader_id == self._raft.node_id:
            return None

        # Check the explicit URL map first
        if leader_id in self._leader_url_map:
            return self._leader_url_map[leader_id]

        # The peers list may already be URLs; if leader_id looks like a URL
        # return it directly.
        if leader_id.startswith("http://") or leader_id.startswith("https://"):
            return leader_id

        # Try to find the leader among the peers list by substring match
        for peer_url in self._raft.peers:
            if leader_id in peer_url:
                return peer_url

        logger.warning("Leader id '%s' could not be resolved to a URL", leader_id)
        return None

    def is_leader(self) -> bool:
        """Return ``True`` if the local node is the current Raft leader."""
        return self._raft.is_leader()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------
    def _propose_local(self, command: Dict) -> Dict[str, Any]:
        """Propose the command on the local (leader) node."""
        try:
            committed = self._raft.propose(command)
            if committed:
                return {"status": STATUS_OK}
            else:
                # propose() returns False if we lost leadership mid-call
                leader_url = self.get_leader_url()
                if leader_url:
                    return {"status": STATUS_NOT_LEADER, "leader": leader_url}
                return {"status": STATUS_NOT_LEADER, "leader": None}
        except Exception as exc:
            logger.exception("Local propose failed")
            return {"status": STATUS_FORWARD_FAILED, "error": str(exc)}

    def _forward_to_leader(
        self, leader_url: str, command: Dict, timeout: float
    ) -> Dict[str, Any]:
        """POST *command* to the leader's ``/raft/propose`` endpoint."""
        url = f"{leader_url.rstrip('/')}/raft/propose"
        last_error: Optional[str] = None
        backoff = self._retry_backoff

        for attempt in range(1, self._max_retries + 2):  # +2 because range is exclusive & first attempt
            try:
                resp = http_requests.post(url, json=command, timeout=timeout)

                if resp.status_code == 200:
                    body = resp.json()
                    # The leader's /raft/propose endpoint should return
                    # {"status": "ok"} on commit.
                    return body

                if resp.status_code == 503:
                    # Leader might be stepping down; retry after backoff
                    logger.info(
                        "Leader returned 503 on attempt %d/%d, retrying ...",
                        attempt, self._max_retries + 1,
                    )
                    last_error = f"HTTP 503 from leader"
                    time.sleep(backoff)
                    backoff *= 2
                    # Refresh leader URL in case leadership changed
                    new_url = self.get_leader_url()
                    if new_url:
                        url = f"{new_url.rstrip('/')}/raft/propose"
                    continue

                # Non-retryable HTTP error
                body_text = resp.text[:200]
                logger.error("Leader returned HTTP %d: %s", resp.status_code, body_text)
                return {
                    "status": STATUS_FORWARD_FAILED,
                    "error": f"HTTP {resp.status_code}: {body_text}",
                }

            except http_requests.exceptions.Timeout:
                logger.warning("Timeout forwarding to leader (%s) on attempt %d", url, attempt)
                last_error = "timeout"
                if attempt <= self._max_retries:
                    time.sleep(backoff)
                    backoff *= 2
                    new_url = self.get_leader_url()
                    if new_url:
                        url = f"{new_url.rstrip('/')}/raft/propose"
                    continue
                return {"status": STATUS_TIMEOUT, "error": "Leader did not respond in time"}

            except http_requests.exceptions.ConnectionError as exc:
                logger.warning("Connection error forwarding to leader (%s): %s", url, exc)
                last_error = str(exc)
                if attempt <= self._max_retries:
                    time.sleep(backoff)
                    backoff *= 2
                    new_url = self.get_leader_url()
                    if new_url:
                        url = f"{new_url.rstrip('/')}/raft/propose"
                    continue
                return {"status": STATUS_FORWARD_FAILED, "error": last_error}

            except Exception as exc:
                logger.exception("Unexpected error forwarding to leader")
                return {"status": STATUS_FORWARD_FAILED, "error": str(exc)}

        # Exhausted retries
        return {"status": STATUS_FORWARD_FAILED, "error": last_error or "max retries exceeded"}


__all__ = [
    "LeaderProxy",
    "STATUS_OK",
    "STATUS_NOT_LEADER",
    "STATUS_LEADER_UNKNOWN",
    "STATUS_FORWARD_FAILED",
    "STATUS_TIMEOUT",
]
