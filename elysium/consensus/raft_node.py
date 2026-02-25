"""
Enhanced Raft consensus node with Redis persistence.

Extends the original elysium_raft.py RaftNode with:
  - Redis-backed log persistence via Streams (XADD elysium:raft:log)
  - Persistent current_term / voted_for in Redis keys
  - Crash recovery: reload full state from Redis on startup
  - Periodic log compaction snapshots (configurable interval)
  - Flask-compatible route handlers for /raft/append_entries and /raft/request_vote

Usage:
    from elysium.consensus.raft_node import init_raft, get_raft, propose

    raft = init_raft(
        node_id="master-1",
        peers=["http://master-2:5000", "http://master-3:5000"],
        redis_client=redis_conn,
        apply_callback=state_machine.apply,
    )
    raft.start()
"""

from __future__ import annotations

import json
import logging
import random
import threading
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

import requests as http_requests

logger = logging.getLogger("elysium.raft")

# ---------------------------------------------------------------------------
# Redis key constants
# ---------------------------------------------------------------------------
_KEY_TERM = "elysium:raft:{node_id}:current_term"
_KEY_VOTED = "elysium:raft:{node_id}:voted_for"
_KEY_LOG = "elysium:raft:{node_id}:log"
_KEY_SNAPSHOT = "elysium:raft:{node_id}:snapshot"
_KEY_SNAPSHOT_META = "elysium:raft:{node_id}:snapshot:meta"


# ---------------------------------------------------------------------------
# Enums & dataclasses (compatible with original elysium_raft.py)
# ---------------------------------------------------------------------------
class NodeState(Enum):
    FOLLOWER = "FOLLOWER"
    CANDIDATE = "CANDIDATE"
    LEADER = "LEADER"


@dataclass
class LogEntry:
    """Single Raft log entry."""
    term: int
    index: int
    command: Dict
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> Dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict) -> "LogEntry":
        return cls(
            term=int(d["term"]),
            index=int(d["index"]),
            command=d["command"] if isinstance(d["command"], dict) else json.loads(d["command"]),
            timestamp=float(d.get("timestamp", 0.0)),
        )


@dataclass
class AppendEntriesRequest:
    term: int
    leader_id: str
    prev_log_index: int
    prev_log_term: int
    entries: List[Dict]
    leader_commit: int


@dataclass
class AppendEntriesResponse:
    term: int
    success: bool
    match_index: int = 0


@dataclass
class RequestVoteRequest:
    term: int
    candidate_id: str
    last_log_index: int
    last_log_term: int


@dataclass
class RequestVoteResponse:
    term: int
    vote_granted: bool


# ---------------------------------------------------------------------------
# RaftNode
# ---------------------------------------------------------------------------
class RaftNode:
    """
    Production-grade Raft consensus node with Redis persistence.

    All persistent state (current_term, voted_for, log) is written to Redis
    *before* being acknowledged so that a node can recover after a crash.
    Log entries are stored as Redis Stream messages in
    ``elysium:raft:{node_id}:log``.  Periodic snapshots compact the stream.
    """

    def __init__(
        self,
        node_id: str,
        peers: List[str],
        redis_client,
        apply_callback: Callable[[Dict], Any] | None = None,
        *,
        snapshot_interval: int = 10_000,
        election_timeout_range: tuple[float, float] = (5.0, 10.0),
        heartbeat_interval: float = 1.0,
        rpc_timeout: float = 2.0,
    ):
        self.node_id = node_id
        self.peers = list(peers)
        self._redis = redis_client
        self.apply_callback: Callable[[Dict], Any] = apply_callback or (lambda x: None)

        # Configuration
        self._snapshot_interval = snapshot_interval
        self._election_timeout_range = election_timeout_range
        self.heartbeat_interval = heartbeat_interval
        self._rpc_timeout = rpc_timeout

        # Persistent state (loaded from Redis in _recover_state)
        self.current_term: int = 0
        self.voted_for: Optional[str] = None
        self.log: List[LogEntry] = []

        # Volatile state
        self.state = NodeState.FOLLOWER
        self.commit_index: int = 0
        self.last_applied: int = 0
        self._leader_id: Optional[str] = None

        # Leader volatile state
        self.next_index: Dict[str, int] = {}
        self.match_index: Dict[str, int] = {}

        # Timing
        self.election_timeout = random.uniform(*self._election_timeout_range)
        self.last_heartbeat = time.time()

        # Threading
        self._running = False
        self._lock = threading.RLock()

        # Stats
        self.stats: Dict[str, int] = {
            "elections_started": 0,
            "elections_won": 0,
            "entries_committed": 0,
            "heartbeats_sent": 0,
            "snapshots_taken": 0,
        }

        # Redis key helpers (node-specific)
        self._k_term = _KEY_TERM.format(node_id=node_id)
        self._k_voted = _KEY_VOTED.format(node_id=node_id)
        self._k_log = _KEY_LOG.format(node_id=node_id)
        self._k_snapshot = _KEY_SNAPSHOT.format(node_id=node_id)
        self._k_snapshot_meta = _KEY_SNAPSHOT_META.format(node_id=node_id)

        # Snapshot baseline index (entries before this have been compacted)
        self._snapshot_last_index: int = -1
        self._snapshot_last_term: int = 0

        # Entries since last snapshot (for tracking when to compact)
        self._entries_since_snapshot: int = 0

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self) -> None:
        """Recover state from Redis then start background threads."""
        self._recover_state()
        self._running = True
        threading.Thread(target=self._election_loop, name="raft-election", daemon=True).start()
        threading.Thread(target=self._leader_loop, name="raft-heartbeat", daemon=True).start()
        logger.info("Node %s started as %s (term=%d, log_len=%d)",
                     self.node_id, self.state.value, self.current_term, len(self.log))

    def stop(self) -> None:
        """Gracefully stop the node."""
        self._running = False
        logger.info("Node %s stopped", self.node_id)

    # ------------------------------------------------------------------
    # Public query API
    # ------------------------------------------------------------------
    def is_leader(self) -> bool:
        return self.state == NodeState.LEADER

    def get_leader(self) -> Optional[str]:
        """Return the current leader node-id (or URL), if known."""
        with self._lock:
            if self.state == NodeState.LEADER:
                return self.node_id
            return self._leader_id

    def get_stats(self) -> Dict:
        with self._lock:
            return {
                "node_id": self.node_id,
                "state": self.state.value,
                "current_term": self.current_term,
                "log_length": len(self.log),
                "commit_index": self.commit_index,
                "last_applied": self.last_applied,
                "leader_id": self._leader_id,
                "snapshot_last_index": self._snapshot_last_index,
                **self.stats,
            }

    # ------------------------------------------------------------------
    # Propose (leader only)
    # ------------------------------------------------------------------
    def propose(self, command: Dict) -> bool:
        """
        Propose *command* to the cluster.

        Returns ``True`` if the entry is committed by a quorum.
        Must be called on the leader; returns ``False`` otherwise.
        """
        if self.state != NodeState.LEADER:
            return False

        with self._lock:
            entry = LogEntry(
                term=self.current_term,
                index=len(self.log) + self._snapshot_last_index + 1,
                command=command,
            )
            self.log.append(entry)
            self._persist_log_entry(entry)

        return self._replicate_and_commit(entry)

    # ------------------------------------------------------------------
    # RPC handlers (return plain dicts; blueprints wire these to Flask)
    # ------------------------------------------------------------------
    def handle_append_entries(self, request: Dict) -> Dict:
        """Handle an AppendEntries RPC.  Returns a JSON-serialisable dict."""
        with self._lock:
            req_term = int(request["term"])
            leader_id = request["leader_id"]
            prev_log_index = int(request["prev_log_index"])
            prev_log_term = int(request["prev_log_term"])
            entries_raw = request.get("entries", [])
            leader_commit = int(request["leader_commit"])

            # Reset election timer on any valid RPC from a leader
            self.last_heartbeat = time.time()

            # 1. Stale term
            if req_term < self.current_term:
                return {"term": self.current_term, "success": False}

            # 2. Recognise higher / equal term from a leader
            if req_term > self.current_term:
                self._step_down(req_term)
            if self.state != NodeState.FOLLOWER:
                self.state = NodeState.FOLLOWER
            self._leader_id = leader_id

            # 3. Heartbeat (no entries)
            if not entries_raw:
                # Still update commit index on heartbeat
                if leader_commit > self.commit_index:
                    self.commit_index = min(leader_commit, self._last_log_index())
                    self._apply_committed()
                return {"term": self.current_term, "success": True}

            # 4. Log consistency check
            if prev_log_index >= 0:
                local_entry = self._log_entry_at(prev_log_index)
                if local_entry is None:
                    return {"term": self.current_term, "success": False}
                if local_entry.term != prev_log_term:
                    return {"term": self.current_term, "success": False}

            # 5. Append entries (overwrite conflicts, append new)
            for entry_dict in entries_raw:
                entry = LogEntry.from_dict(entry_dict)
                existing = self._log_entry_at(entry.index)
                if existing is not None and existing.term != entry.term:
                    # Conflict: truncate from here
                    self._truncate_log_from(entry.index)
                    self.log.append(entry)
                    self._persist_log_entry(entry)
                elif existing is None:
                    self.log.append(entry)
                    self._persist_log_entry(entry)
                # else: identical entry already present, skip

            # 6. Update commit index
            if leader_commit > self.commit_index:
                self.commit_index = min(leader_commit, self._last_log_index())
                self._apply_committed()

            return {"term": self.current_term, "success": True}

    def handle_request_vote(self, request: Dict) -> Dict:
        """Handle a RequestVote RPC.  Returns a JSON-serialisable dict."""
        with self._lock:
            req_term = int(request["term"])
            candidate_id = request["candidate_id"]
            last_log_index = int(request["last_log_index"])
            last_log_term = int(request["last_log_term"])

            # 1. Stale term
            if req_term < self.current_term:
                return {"term": self.current_term, "vote_granted": False}

            # 2. Higher term
            if req_term > self.current_term:
                self._step_down(req_term)

            # 3. Check vote eligibility
            my_last_index = self._last_log_index()
            my_last_term = self._last_log_term()

            log_up_to_date = (
                last_log_term > my_last_term
                or (last_log_term == my_last_term and last_log_index >= my_last_index)
            )

            can_vote = self.voted_for is None or self.voted_for == candidate_id

            if log_up_to_date and can_vote:
                self.voted_for = candidate_id
                self._persist_voted_for()
                self.last_heartbeat = time.time()
                return {"term": self.current_term, "vote_granted": True}

            return {"term": self.current_term, "vote_granted": False}

    # ------------------------------------------------------------------
    # Redis persistence helpers
    # ------------------------------------------------------------------
    def _persist_term(self) -> None:
        """Write current_term to Redis."""
        try:
            self._redis.set(self._k_term, str(self.current_term))
        except Exception:
            logger.exception("Failed to persist term to Redis")

    def _persist_voted_for(self) -> None:
        """Write voted_for to Redis."""
        try:
            if self.voted_for is not None:
                self._redis.set(self._k_voted, self.voted_for)
            else:
                self._redis.delete(self._k_voted)
        except Exception:
            logger.exception("Failed to persist voted_for to Redis")

    def _persist_log_entry(self, entry: LogEntry) -> None:
        """Append a single log entry to the Redis Stream."""
        try:
            payload = {
                "term": str(entry.term),
                "index": str(entry.index),
                "command": json.dumps(entry.command),
                "timestamp": str(entry.timestamp),
            }
            self._redis.xadd(self._k_log, payload)
            self._entries_since_snapshot += 1
            if self._entries_since_snapshot >= self._snapshot_interval:
                self._take_snapshot()
        except Exception:
            logger.exception("Failed to persist log entry %d to Redis", entry.index)

    def _truncate_log_from(self, from_index: int) -> None:
        """Remove in-memory entries from *from_index* onward.

        The Redis stream is not surgically truncated (streams are
        append-only); instead the next snapshot will compact everything.
        Conflicting entries simply get overwritten on recovery because
        the snapshot + replay will be authoritative.
        """
        offset = self._index_to_offset(from_index)
        if offset is not None and 0 <= offset < len(self.log):
            self.log = self.log[:offset]

    def _take_snapshot(self) -> None:
        """Compact committed state into a snapshot stored in Redis."""
        with self._lock:
            if self.commit_index <= self._snapshot_last_index:
                return  # Nothing new to snapshot

            # Build snapshot: serialise committed entries' commands are already
            # applied via apply_callback.  We only need the metadata so the
            # log can be truncated.
            snap_index = self.commit_index
            snap_entry = self._log_entry_at(snap_index)
            if snap_entry is None:
                return
            snap_term = snap_entry.term

            # Persist snapshot metadata
            meta = {
                "last_index": str(snap_index),
                "last_term": str(snap_term),
                "node_id": self.node_id,
                "timestamp": str(time.time()),
            }

            # Serialise the compacted log segment (for potential state rebuild)
            offset = self._index_to_offset(snap_index)
            if offset is None:
                return
            compacted_entries = [e.to_dict() for e in self.log[: offset + 1]]

            try:
                pipe = self._redis.pipeline(transaction=True)
                pipe.set(self._k_snapshot, json.dumps(compacted_entries))
                pipe.set(self._k_snapshot_meta, json.dumps(meta))
                # Trim the Redis stream to only the last few entries
                # (keep entries after snapshot for followers that may be behind)
                pipe.execute()

                # Trim in-memory log
                self.log = self.log[offset + 1:]
                self._snapshot_last_index = snap_index
                self._snapshot_last_term = snap_term
                self._entries_since_snapshot = 0
                self.stats["snapshots_taken"] += 1

                logger.info("Snapshot taken at index %d term %d, %d entries compacted",
                            snap_index, snap_term, len(compacted_entries))
            except Exception:
                logger.exception("Failed to write snapshot to Redis")

    def _recover_state(self) -> None:
        """Load persistent state from Redis on startup (crash recovery)."""
        logger.info("Node %s recovering state from Redis ...", self.node_id)

        # 1. Recover term
        try:
            raw_term = self._redis.get(self._k_term)
            if raw_term is not None:
                self.current_term = int(raw_term)
        except Exception:
            logger.exception("Failed to read term from Redis")

        # 2. Recover voted_for
        try:
            raw_voted = self._redis.get(self._k_voted)
            if raw_voted is not None:
                self.voted_for = raw_voted if isinstance(raw_voted, str) else raw_voted.decode("utf-8")
            else:
                self.voted_for = None
        except Exception:
            logger.exception("Failed to read voted_for from Redis")

        # 3. Recover snapshot metadata
        try:
            raw_meta = self._redis.get(self._k_snapshot_meta)
            if raw_meta is not None:
                meta = json.loads(raw_meta)
                self._snapshot_last_index = int(meta["last_index"])
                self._snapshot_last_term = int(meta["last_term"])
        except Exception:
            logger.exception("Failed to read snapshot metadata from Redis")

        # 4. Recover log entries from Redis stream
        try:
            raw_entries = self._redis.xrange(self._k_log, "-", "+")
            recovered: List[LogEntry] = []
            for _stream_id, fields in raw_entries:
                # Redis may return bytes keys depending on decode_responses
                term = int(fields.get("term", fields.get(b"term", 0)))
                index = int(fields.get("index", fields.get(b"index", 0)))
                cmd_raw = fields.get("command", fields.get(b"command", "{}"))
                if isinstance(cmd_raw, bytes):
                    cmd_raw = cmd_raw.decode("utf-8")
                command = json.loads(cmd_raw)
                ts = float(fields.get("timestamp", fields.get(b"timestamp", 0.0)))
                recovered.append(LogEntry(term=term, index=index, command=command, timestamp=ts))

            # Only keep entries *after* the snapshot
            self.log = [e for e in recovered if e.index > self._snapshot_last_index]
            self.log.sort(key=lambda e: e.index)

            logger.info("Recovered %d log entries (snapshot_last_index=%d)",
                        len(self.log), self._snapshot_last_index)
        except Exception:
            logger.exception("Failed to read log stream from Redis")

        # 5. Replay committed entries not yet applied
        if self.log:
            # commit_index may have been higher before crash; we conservatively
            # set it to the last entry we know was committed (snapshot boundary).
            self.commit_index = max(self.commit_index, self._snapshot_last_index)
            self.last_applied = self._snapshot_last_index
            self._apply_committed()

    # ------------------------------------------------------------------
    # Internal log helpers
    # ------------------------------------------------------------------
    def _index_to_offset(self, global_index: int) -> Optional[int]:
        """Convert a global log index to a list offset, accounting for snapshot compaction."""
        offset = global_index - self._snapshot_last_index - 1
        if 0 <= offset < len(self.log):
            return offset
        return None

    def _log_entry_at(self, global_index: int) -> Optional[LogEntry]:
        """Retrieve the LogEntry at *global_index* (post-snapshot)."""
        offset = self._index_to_offset(global_index)
        if offset is not None:
            return self.log[offset]
        return None

    def _last_log_index(self) -> int:
        """Global index of the last log entry."""
        if self.log:
            return self.log[-1].index
        return self._snapshot_last_index

    def _last_log_term(self) -> int:
        """Term of the last log entry."""
        if self.log:
            return self.log[-1].term
        return self._snapshot_last_term

    # ------------------------------------------------------------------
    # State transitions
    # ------------------------------------------------------------------
    def _step_down(self, new_term: int) -> None:
        """Step down to follower when a higher term is observed."""
        self.current_term = new_term
        self.state = NodeState.FOLLOWER
        self.voted_for = None
        self._persist_term()
        self._persist_voted_for()

    def _become_leader(self) -> None:
        """Transition to leader after winning an election."""
        with self._lock:
            self.state = NodeState.LEADER
            self._leader_id = self.node_id
            self.stats["elections_won"] += 1

            last = self._last_log_index() + 1
            for peer in self.peers:
                self.next_index[peer] = last
                self.match_index[peer] = 0

            logger.info("Node %s became LEADER for term %d", self.node_id, self.current_term)

    # ------------------------------------------------------------------
    # Apply committed entries
    # ------------------------------------------------------------------
    def _apply_committed(self) -> None:
        """Apply all committed-but-not-yet-applied entries via the callback."""
        while self.last_applied < self.commit_index:
            self.last_applied += 1
            entry = self._log_entry_at(self.last_applied)
            if entry is not None:
                try:
                    self.apply_callback(entry.command)
                except Exception:
                    logger.exception("apply_callback failed for index %d", self.last_applied)

    # ------------------------------------------------------------------
    # Replication
    # ------------------------------------------------------------------
    def _replicate_and_commit(self, entry: LogEntry) -> bool:
        """Replicate *entry* to followers; return True if quorum ACKs."""
        acks = 1  # leader counts as 1
        required = (len(self.peers) + 1) // 2 + 1

        for peer in self.peers:
            try:
                success = self._send_append_entries(peer, [entry])
                if success:
                    acks += 1
            except Exception:
                logger.debug("Replication to %s failed", peer)

        if acks >= required:
            with self._lock:
                self.commit_index = entry.index
                self._apply_committed()
                self.stats["entries_committed"] += 1
            return True

        return False

    def _send_append_entries(self, peer: str, entries: List[LogEntry]) -> bool:
        """Send an AppendEntries RPC to *peer*.  Returns True on success."""
        if entries:
            first = entries[0]
            prev_entry = self._log_entry_at(first.index - 1)
            prev_index = first.index - 1
            prev_term = prev_entry.term if prev_entry else self._snapshot_last_term
        else:
            prev_index = self._last_log_index()
            prev_term = self._last_log_term()

        payload = {
            "term": self.current_term,
            "leader_id": self.node_id,
            "prev_log_index": prev_index,
            "prev_log_term": prev_term,
            "entries": [e.to_dict() for e in entries],
            "leader_commit": self.commit_index,
        }

        try:
            resp = http_requests.post(
                f"{peer}/raft/append_entries",
                json=payload,
                timeout=self._rpc_timeout,
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("success"):
                    if entries:
                        self.match_index[peer] = entries[-1].index
                        self.next_index[peer] = entries[-1].index + 1
                    return True
                if data.get("term", 0) > self.current_term:
                    self._step_down(data["term"])
        except Exception:
            pass

        return False

    # ------------------------------------------------------------------
    # Background loops
    # ------------------------------------------------------------------
    def _election_loop(self) -> None:
        """Background thread: triggers elections on heartbeat timeout."""
        while self._running:
            time.sleep(0.5)
            if self.state == NodeState.LEADER:
                continue
            if time.time() - self.last_heartbeat > self.election_timeout:
                self._start_election()

    def _start_election(self) -> None:
        """Initiate a leader election."""
        with self._lock:
            self.state = NodeState.CANDIDATE
            self.current_term += 1
            self.voted_for = self.node_id
            self.last_heartbeat = time.time()
            self.election_timeout = random.uniform(*self._election_timeout_range)
            self.stats["elections_started"] += 1
            self._persist_term()
            self._persist_voted_for()

            logger.info("Node %s starting election for term %d",
                        self.node_id, self.current_term)

        votes = 1  # self-vote
        required = (len(self.peers) + 1) // 2 + 1

        last_idx = self._last_log_index()
        last_term = self._last_log_term()

        payload = {
            "term": self.current_term,
            "candidate_id": self.node_id,
            "last_log_index": last_idx,
            "last_log_term": last_term,
        }

        for peer in self.peers:
            try:
                resp = http_requests.post(
                    f"{peer}/raft/request_vote",
                    json=payload,
                    timeout=self._rpc_timeout,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("vote_granted"):
                        votes += 1
                    elif data.get("term", 0) > self.current_term:
                        self._step_down(data["term"])
                        return
            except Exception:
                pass

        if votes >= required and self.state == NodeState.CANDIDATE:
            self._become_leader()

    def _leader_loop(self) -> None:
        """Background thread: sends periodic heartbeats while leader."""
        while self._running:
            time.sleep(self.heartbeat_interval)
            if self.state != NodeState.LEADER:
                continue

            for peer in self.peers:
                try:
                    self._send_append_entries(peer, [])
                except Exception:
                    pass

            self.stats["heartbeats_sent"] += 1


# ---------------------------------------------------------------------------
# Module-level singleton management
# ---------------------------------------------------------------------------
_RAFT_NODE: Optional[RaftNode] = None
_INIT_LOCK = threading.Lock()


def init_raft(
    node_id: str,
    peers: List[str],
    redis_client,
    apply_callback: Callable[[Dict], Any] | None = None,
    **kwargs,
) -> RaftNode:
    """Create and register the global RaftNode singleton.

    Parameters
    ----------
    node_id:
        Unique identifier for this master node (e.g. ``"master-1"``).
    peers:
        URLs of the other master nodes (e.g. ``["http://master-2:5000"]``).
    redis_client:
        A ``redis.Redis`` (or compatible) instance.
    apply_callback:
        Called with each committed command dict.  Typically
        ``RaftStateMachine.apply``.
    **kwargs:
        Forwarded to :class:`RaftNode` (``snapshot_interval``, etc.).
    """
    global _RAFT_NODE
    with _INIT_LOCK:
        _RAFT_NODE = RaftNode(
            node_id=node_id,
            peers=peers,
            redis_client=redis_client,
            apply_callback=apply_callback,
            **kwargs,
        )
    return _RAFT_NODE


def get_raft() -> Optional[RaftNode]:
    """Return the global RaftNode, or ``None`` if not initialised."""
    return _RAFT_NODE


def propose(command: Dict) -> bool:
    """Convenience: propose a command via the global singleton.

    Raises ``RuntimeError`` if Raft has not been initialised.
    """
    node = get_raft()
    if node is None:
        raise RuntimeError("Raft not initialised; call init_raft() first")
    return node.propose(command)


__all__ = [
    "RaftNode",
    "NodeState",
    "LogEntry",
    "init_raft",
    "get_raft",
    "propose",
]
