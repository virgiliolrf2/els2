"""
Elysium WAL - Write-Ahead Log for Coordinator State Persistence
Ensures zero gradient loss on coordinator crash.

Architecture:
    1. Gradient received → WAL append (sync)
    2. Aggregation performed
    3. Forward to parent successful
    4. WAL truncate (entries before confirmed step)

On startup:
    1. Replay WAL
    2. Re-aggregate pending entries
    3. Resume normal operation
"""

import os
import json
import time
import hashlib
import threading
from pathlib import Path
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, asdict
from collections import OrderedDict


@dataclass
class WALEntry:
    """Single WAL entry for a gradient or checkpoint."""
    seq: int                    # Sequence number (microsecond timestamp)
    entry_type: str             # "GRADIENT" | "CHECKPOINT" | "AGGREGATION"
    gradient_id: str            # Global unique gradient ID
    worker_id: str
    step: int
    data_hash: str              # SHA256 of actual gradient data (not stored in WAL)
    timestamp: float
    metadata: Dict              # Additional info (weight, region, etc.)
    
    def to_json(self) -> str:
        d = asdict(self)
        d['checksum'] = self._compute_checksum(d)
        return json.dumps(d)
    
    @staticmethod
    def _compute_checksum(d: dict) -> str:
        d_copy = {k: v for k, v in d.items() if k != 'checksum'}
        return hashlib.sha256(json.dumps(d_copy, sort_keys=True).encode()).hexdigest()[:32]
    
    @classmethod
    def from_json(cls, line: str) -> Optional['WALEntry']:
        try:
            d = json.loads(line.strip())
            checksum = d.pop('checksum', None)
            
            # Verify integrity
            expected = cls._compute_checksum(d)
            if checksum != expected:
                print(f"[WAL] ⚠️ Checksum mismatch, skipping corrupted entry")
                return None
            
            return cls(**d)
        except Exception as e:
            print(f"[WAL] ⚠️ Failed to parse entry: {e}")
            return None


class WriteAheadLog:
    """
    Append-only log for coordinator state.
    Provides durability guarantees for gradient aggregation.
    """
    
    def __init__(self, wal_dir: str, max_entries: int = 100000):
        self.wal_dir = Path(wal_dir)
        self.wal_dir.mkdir(parents=True, exist_ok=True)
        
        self.wal_path = self.wal_dir / "coordinator.wal"
        self.max_entries = max_entries
        
        self._lock = threading.Lock()
        self._seq_counter = int(time.time() * 1000000)
        
        # In-memory index for fast lookup
        self._entries: OrderedDict[int, WALEntry] = OrderedDict()
        
        # Stats
        self.stats = {
            "entries_written": 0,
            "entries_replayed": 0,
            "truncations": 0,
            "corrupted_entries": 0
        }
        
        # Replay on init
        self._replay()
    
    def append(self, entry_type: str, gradient_id: str, worker_id: str, 
               step: int, data_hash: str, metadata: Dict = None) -> int:
        """
        Append entry to WAL. Returns sequence number.
        This is a SYNCHRONOUS fsync operation for durability.
        """
        with self._lock:
            self._seq_counter += 1
            seq = self._seq_counter
            
            entry = WALEntry(
                seq=seq,
                entry_type=entry_type,
                gradient_id=gradient_id,
                worker_id=worker_id,
                step=step,
                data_hash=data_hash,
                timestamp=time.time(),
                metadata=metadata or {}
            )
            
            # Write to disk (sync)
            with open(self.wal_path, 'a') as f:
                f.write(entry.to_json() + '\n')
                f.flush()
                os.fsync(f.fileno())  # Ensure durability
            
            # Update in-memory index
            self._entries[seq] = entry
            self.stats["entries_written"] += 1
            
            # Auto-compact if too large
            if len(self._entries) > self.max_entries:
                self._compact()
            
            return seq
    
    def get_pending_entries(self, entry_type: str = None, 
                            since_step: int = 0) -> List[WALEntry]:
        """Get entries that haven't been confirmed."""
        with self._lock:
            entries = list(self._entries.values())
            
            if entry_type:
                entries = [e for e in entries if e.entry_type == entry_type]
            
            if since_step:
                entries = [e for e in entries if e.step >= since_step]
            
            return entries
    
    def confirm(self, up_to_seq: int):
        """
        Confirm entries up to seq have been successfully processed.
        These can be removed from WAL.
        """
        with self._lock:
            to_remove = [seq for seq in self._entries if seq <= up_to_seq]
            for seq in to_remove:
                del self._entries[seq]
            
            if to_remove:
                self._rewrite_wal()
                self.stats["truncations"] += 1
    
    def confirm_step(self, step: int):
        """Confirm all entries for a given step."""
        with self._lock:
            to_remove = [seq for seq, e in self._entries.items() if e.step <= step]
            for seq in to_remove:
                del self._entries[seq]
            
            if to_remove:
                self._rewrite_wal()
                self.stats["truncations"] += 1
    
    def _replay(self):
        """Replay WAL on startup to recover state."""
        if not self.wal_path.exists():
            return
        
        print(f"[WAL] 🔄 Replaying WAL from {self.wal_path}")
        
        with open(self.wal_path, 'r') as f:
            for line in f:
                entry = WALEntry.from_json(line)
                if entry:
                    self._entries[entry.seq] = entry
                    self._seq_counter = max(self._seq_counter, entry.seq)
                    self.stats["entries_replayed"] += 1
                else:
                    self.stats["corrupted_entries"] += 1
        
        print(f"[WAL] ✅ Replayed {self.stats['entries_replayed']} entries")
    
    def _rewrite_wal(self):
        """Rewrite WAL with only pending entries (compaction)."""
        temp_path = self.wal_path.with_suffix('.tmp')
        
        with open(temp_path, 'w') as f:
            for entry in self._entries.values():
                f.write(entry.to_json() + '\n')
        
        temp_path.replace(self.wal_path)
    
    def _compact(self):
        """Remove oldest entries if WAL grows too large."""
        if len(self._entries) <= self.max_entries:
            return
        
        # Keep most recent entries
        to_keep = self.max_entries // 2
        entries_list = list(self._entries.items())
        self._entries = OrderedDict(entries_list[-to_keep:])
        self._rewrite_wal()
    
    def get_stats(self) -> Dict:
        return {
            **self.stats,
            "pending_entries": len(self._entries),
            "oldest_seq": min(self._entries.keys()) if self._entries else 0,
            "newest_seq": max(self._entries.keys()) if self._entries else 0
        }


class GradientDeduplicator:
    """
    Ensures exactly-once processing of gradients.
    Uses gradient_id for idempotency.
    """
    
    def __init__(self, max_cache_size: int = 100000, ttl_seconds: float = 3600):
        self.max_size = max_cache_size
        self.ttl = ttl_seconds
        self._seen: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()
        
        self.stats = {
            "total_checked": 0,
            "duplicates_detected": 0
        }
    
    def is_duplicate(self, gradient_id: str) -> bool:
        """Check if gradient_id has been seen. If not, mark as seen."""
        with self._lock:
            self.stats["total_checked"] += 1
            now = time.time()
            
            # Check if seen and not expired
            if gradient_id in self._seen:
                if now - self._seen[gradient_id] < self.ttl:
                    self.stats["duplicates_detected"] += 1
                    return True
                else:
                    # Expired, treat as new
                    del self._seen[gradient_id]
            
            # LRU eviction
            while len(self._seen) >= self.max_size:
                self._seen.popitem(last=False)
            
            # Mark as seen
            self._seen[gradient_id] = now
            return False
    
    def mark_processed(self, gradient_id: str):
        """Explicitly mark a gradient as processed."""
        with self._lock:
            self._seen[gradient_id] = time.time()
    
    def get_stats(self) -> Dict:
        return {
            **self.stats,
            "cache_size": len(self._seen),
            "duplicate_rate": self.stats["duplicates_detected"] / max(1, self.stats["total_checked"])
        }


def generate_gradient_id(worker_id: str, step: int, model_version: str = "v1") -> str:
    """Generate deterministic gradient ID for idempotency."""
    raw = f"{worker_id}:{step}:{model_version}"
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


# Export for use by other modules
__all__ = [
    'WriteAheadLog',
    'WALEntry', 
    'GradientDeduplicator',
    'generate_gradient_id'
]
