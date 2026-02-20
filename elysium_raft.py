"""
Elysium Raft - Consensus Protocol for Master High Availability
Implements simplified Raft for state replication across Master nodes.

╔══════════════════════════════════════════════════════════════════╗
║  NOTA: Este módulo está PRONTO mas NÃO ATIVO.                   ║
║  Requer 3 nodes Master para funcionar.                           ║
║  Ative quando tiver infraestrutura de 3 nodes disponível.        ║
╚══════════════════════════════════════════════════════════════════╝

Architecture:
    Master-1 (Leader)  ←→  Master-2 (Follower)  ←→  Master-3 (Follower)
    
State Machine:
    - Task queue
    - Worker registry  
    - Checkpoint metadata
    - Job status

All writes go through leader and are replicated to quorum before ACK.

Usage (when ready):
    # In elysium_master.py
    from elysium_raft import init_raft, get_raft
    
    raft = init_raft(
        node_id="master-1",
        peers=["http://master-2:5000", "http://master-3:5000"],
        apply_callback=apply_state_change
    )
    raft.start()
"""

import json
import time
import random
import threading
import requests
from enum import Enum
from typing import Dict, List, Optional, Callable, Any
from dataclasses import dataclass, asdict, field
from collections import deque


class NodeState(Enum):
    FOLLOWER = "FOLLOWER"
    CANDIDATE = "CANDIDATE"
    LEADER = "LEADER"


@dataclass
class LogEntry:
    """Single Raft log entry."""
    term: int
    index: int
    command: Dict  # {"type": "...", "data": {...}}
    timestamp: float = field(default_factory=time.time)
    
    def to_dict(self) -> Dict:
        return asdict(self)
    
    @classmethod
    def from_dict(cls, d: Dict) -> 'LogEntry':
        return cls(**d)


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


class RaftNode:
    """
    Simplified Raft consensus node.
    
    Usage:
        node = RaftNode("master-1", ["master-2:5001", "master-3:5002"])
        node.start()
        
        # Propose a command (only works on leader)
        success = node.propose({"type": "START_JOB", "data": {...}})
    """
    
    def __init__(self, node_id: str, peers: List[str], 
                 apply_callback: Callable[[Dict], Any] = None):
        self.node_id = node_id
        self.peers = peers  # List of peer URLs
        self.apply_callback = apply_callback or (lambda x: None)
        
        # Persistent state
        self.current_term = 0
        self.voted_for: Optional[str] = None
        self.log: List[LogEntry] = []
        
        # Volatile state
        self.state = NodeState.FOLLOWER
        self.commit_index = 0
        self.last_applied = 0
        
        # Leader state
        self.next_index: Dict[str, int] = {}
        self.match_index: Dict[str, int] = {}
        
        # Timing
        self.election_timeout = random.uniform(5.0, 10.0)
        self.heartbeat_interval = 1.0
        self.last_heartbeat = time.time()
        
        # Threading
        self._running = False
        self._lock = threading.RLock()
        
        # Stats
        self.stats = {
            "elections_started": 0,
            "elections_won": 0,
            "entries_committed": 0,
            "heartbeats_sent": 0
        }
    
    def start(self):
        """Start Raft node."""
        self._running = True
        threading.Thread(target=self._election_loop, daemon=True).start()
        threading.Thread(target=self._leader_loop, daemon=True).start()
        print(f"[RAFT] 🚀 Node {self.node_id} started as {self.state.value}")
    
    def stop(self):
        """Stop Raft node."""
        self._running = False
    
    def is_leader(self) -> bool:
        return self.state == NodeState.LEADER
    
    def get_leader(self) -> Optional[str]:
        """Get current leader ID (may be self or another node)."""
        if self.state == NodeState.LEADER:
            return self.node_id
        return self.voted_for  # Approximate - leader was last voted for
    
    def propose(self, command: Dict) -> bool:
        """
        Propose a command to the cluster.
        Only works if this node is leader.
        Returns True if committed to quorum.
        """
        if self.state != NodeState.LEADER:
            return False
        
        with self._lock:
            entry = LogEntry(
                term=self.current_term,
                index=len(self.log),
                command=command
            )
            self.log.append(entry)
            
            # Replicate to followers
            return self._replicate_and_commit(entry)
    
    def _replicate_and_commit(self, entry: LogEntry) -> bool:
        """Replicate entry to followers and wait for quorum."""
        acks = 1  # Self
        required = (len(self.peers) + 1) // 2 + 1  # Majority
        
        for peer in self.peers:
            try:
                success = self._send_append_entries(peer, [entry])
                if success:
                    acks += 1
            except Exception:
                pass
        
        if acks >= required:
            self.commit_index = entry.index
            self._apply_committed()
            self.stats["entries_committed"] += 1
            return True
        
        return False
    
    def _send_append_entries(self, peer: str, entries: List[LogEntry]) -> bool:
        """Send AppendEntries RPC to a peer."""
        prev_index = len(self.log) - len(entries) - 1
        prev_term = self.log[prev_index].term if prev_index >= 0 else 0
        
        request = AppendEntriesRequest(
            term=self.current_term,
            leader_id=self.node_id,
            prev_log_index=prev_index,
            prev_log_term=prev_term,
            entries=[e.to_dict() for e in entries],
            leader_commit=self.commit_index
        )
        
        try:
            resp = requests.post(
                f"{peer}/raft/append_entries",
                json=asdict(request),
                timeout=2
            )
            
            if resp.status_code == 200:
                data = resp.json()
                if data.get("success"):
                    self.match_index[peer] = len(self.log) - 1
                    return True
                elif data.get("term", 0) > self.current_term:
                    self._step_down(data["term"])
                    
        except Exception:
            pass
        
        return False
    
    def handle_append_entries(self, request: Dict) -> Dict:
        """Handle AppendEntries RPC from leader."""
        with self._lock:
            req = AppendEntriesRequest(**request)
            
            # Reset election timer
            self.last_heartbeat = time.time()
            
            # Stale term
            if req.term < self.current_term:
                return {"term": self.current_term, "success": False}
            
            # Update term if newer
            if req.term > self.current_term:
                self._step_down(req.term)
            
            # Heartbeat (no entries)
            if not req.entries:
                return {"term": self.current_term, "success": True}
            
            # Log consistency check
            if req.prev_log_index >= 0:
                if len(self.log) <= req.prev_log_index:
                    return {"term": self.current_term, "success": False}
                if self.log[req.prev_log_index].term != req.prev_log_term:
                    return {"term": self.current_term, "success": False}
            
            # Append entries
            for entry_dict in req.entries:
                entry = LogEntry.from_dict(entry_dict)
                if entry.index < len(self.log):
                    self.log[entry.index] = entry
                else:
                    self.log.append(entry)
            
            # Update commit index
            if req.leader_commit > self.commit_index:
                self.commit_index = min(req.leader_commit, len(self.log) - 1)
                self._apply_committed()
            
            return {"term": self.current_term, "success": True}
    
    def handle_request_vote(self, request: Dict) -> Dict:
        """Handle RequestVote RPC from candidate."""
        with self._lock:
            req = RequestVoteRequest(**request)
            
            # Stale term
            if req.term < self.current_term:
                return {"term": self.current_term, "vote_granted": False}
            
            # Update term if newer
            if req.term > self.current_term:
                self._step_down(req.term)
            
            # Check if we can vote
            last_log_index = len(self.log) - 1
            last_log_term = self.log[-1].term if self.log else 0
            
            log_ok = (req.last_log_term > last_log_term or
                      (req.last_log_term == last_log_term and 
                       req.last_log_index >= last_log_index))
            
            vote_ok = (self.voted_for is None or 
                       self.voted_for == req.candidate_id)
            
            if log_ok and vote_ok:
                self.voted_for = req.candidate_id
                self.last_heartbeat = time.time()
                return {"term": self.current_term, "vote_granted": True}
            
            return {"term": self.current_term, "vote_granted": False}
    
    def _step_down(self, new_term: int):
        """Step down to follower when higher term is seen."""
        self.current_term = new_term
        self.state = NodeState.FOLLOWER
        self.voted_for = None
    
    def _apply_committed(self):
        """Apply committed log entries to state machine."""
        while self.last_applied < self.commit_index:
            self.last_applied += 1
            if self.last_applied < len(self.log):
                entry = self.log[self.last_applied]
                try:
                    self.apply_callback(entry.command)
                except Exception as e:
                    print(f"[RAFT] ⚠️ Apply failed: {e}")
    
    def _election_loop(self):
        """Background thread for election timeout."""
        while self._running:
            time.sleep(0.5)
            
            if self.state == NodeState.LEADER:
                continue
            
            if time.time() - self.last_heartbeat > self.election_timeout:
                self._start_election()
    
    def _start_election(self):
        """Start leader election."""
        with self._lock:
            self.state = NodeState.CANDIDATE
            self.current_term += 1
            self.voted_for = self.node_id
            self.last_heartbeat = time.time()
            self.election_timeout = random.uniform(5.0, 10.0)
            self.stats["elections_started"] += 1
            
            print(f"[RAFT] 🗳️ Node {self.node_id} starting election for term {self.current_term}")
        
        # Request votes
        votes = 1  # Vote for self
        required = (len(self.peers) + 1) // 2 + 1
        
        last_log_index = len(self.log) - 1
        last_log_term = self.log[-1].term if self.log else 0
        
        request = RequestVoteRequest(
            term=self.current_term,
            candidate_id=self.node_id,
            last_log_index=last_log_index,
            last_log_term=last_log_term
        )
        
        for peer in self.peers:
            try:
                resp = requests.post(
                    f"{peer}/raft/request_vote",
                    json=asdict(request),
                    timeout=2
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
    
    def _become_leader(self):
        """Transition to leader state."""
        with self._lock:
            self.state = NodeState.LEADER
            self.stats["elections_won"] += 1
            
            # Initialize leader state
            for peer in self.peers:
                self.next_index[peer] = len(self.log)
                self.match_index[peer] = 0
            
            print(f"[RAFT] 👑 Node {self.node_id} became LEADER for term {self.current_term}")
    
    def _leader_loop(self):
        """Background thread for leader heartbeats."""
        while self._running:
            time.sleep(self.heartbeat_interval)
            
            if self.state != NodeState.LEADER:
                continue
            
            # Send heartbeats
            for peer in self.peers:
                try:
                    request = AppendEntriesRequest(
                        term=self.current_term,
                        leader_id=self.node_id,
                        prev_log_index=len(self.log) - 1,
                        prev_log_term=self.log[-1].term if self.log else 0,
                        entries=[],
                        leader_commit=self.commit_index
                    )
                    
                    requests.post(
                        f"{peer}/raft/append_entries",
                        json=asdict(request),
                        timeout=1
                    )
                    
                except Exception:
                    pass
            
            self.stats["heartbeats_sent"] += 1
    
    def get_stats(self) -> Dict:
        return {
            "node_id": self.node_id,
            "state": self.state.value,
            "current_term": self.current_term,
            "log_length": len(self.log),
            "commit_index": self.commit_index,
            "last_applied": self.last_applied,
            **self.stats
        }


# Singleton for global access
_RAFT_NODE: Optional[RaftNode] = None


def init_raft(node_id: str, peers: List[str], apply_callback: Callable = None) -> RaftNode:
    """Initialize global Raft node."""
    global _RAFT_NODE
    _RAFT_NODE = RaftNode(node_id, peers, apply_callback)
    return _RAFT_NODE


def get_raft() -> Optional[RaftNode]:
    """Get global Raft node."""
    return _RAFT_NODE


__all__ = [
    'RaftNode',
    'NodeState',
    'LogEntry',
    'init_raft',
    'get_raft'
]
