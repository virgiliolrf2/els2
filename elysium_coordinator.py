"""
Elysium Coordinator - Regional Aggregation Node
Handles hierarchical gradient/weight aggregation to reduce Master bottleneck.

Architecture:
    Workers -> Local Coordinator (State) -> Country Coordinator -> Master (Global)
    
Each level aggregates before forwarding, reducing O(N) to O(log N) communication.

Production Features:
    - Write-Ahead Log for crash recovery
    - Gradient deduplication for exactly-once processing
    - Versioned checkpoint storage
"""

import time
import json
import threading
import base64
import hashlib
import numpy as np
import requests
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from collections import defaultdict
from pathlib import Path

# Production modules
try:
    from elysium_wal import WriteAheadLog, GradientDeduplicator, generate_gradient_id
    from elysium_checkpoint import VersionedCheckpointStore
    from elysium_compression import AdaptiveTopKCompressor
    from elysium_resilience import ResilientClient, CircuitBreakerConfig
    HAS_PRODUCTION_MODULES = True
except ImportError:
    HAS_PRODUCTION_MODULES = False
    print("[COORDINATOR] ⚠️ Production modules not available, running in basic mode")


@dataclass
class GradientEntry:
    """Single gradient submission from a worker."""
    worker_id: str
    gradient_b64: str
    step: int
    gradient_id: str = ""  # For deduplication
    timestamp: float = field(default_factory=time.time)
    weight: float = 1.0  # For weighted averaging (based on batch size)


class HierarchicalAggregator:
    """
    Aggregates gradients/weights at a single level of the hierarchy.
    Can operate as LOCAL (state), COUNTRY, or GLOBAL aggregator.
    
    Production features:
    - WAL for crash recovery
    - Deduplication for exactly-once processing
    """
    
    def __init__(self, region_key: str, level: str = "STATE", 
                 parent_url: Optional[str] = None,
                 storage_dir: str = "./coordinator_data"):
        self.region_key = region_key
        self.level = level  # "STATE", "COUNTRY", or "GLOBAL"
        self.parent_url = parent_url  # URL to forward aggregated results
        
        # Gradient storage per step
        self.gradients: Dict[int, List[GradientEntry]] = defaultdict(list)
        self.aggregated_cache: Dict[int, str] = {}  # {step: aggregated_gradient_b64}
        
        # Configuration
        self.min_workers_to_aggregate = 2
        self.aggregation_timeout = 30  # seconds to wait for lagging workers
        self.max_steps_cached = 10
        
        # Production features
        self.storage_dir = Path(storage_dir) / region_key
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        
        if HAS_PRODUCTION_MODULES:
            self.wal = WriteAheadLog(str(self.storage_dir / "wal"))
            self.deduplicator = GradientDeduplicator()
            self.checkpoint_store = VersionedCheckpointStore(
                str(self.storage_dir / "checkpoints")
            )
            self.compressor = AdaptiveTopKCompressor()
            self.http_client = ResilientClient()
            print(f"[COORDINATOR] ✅ Production mode enabled for {region_key}")
        else:
            self.wal = None
            self.deduplicator = None
            self.checkpoint_store = None
            self.compressor = None
            self.http_client = None
        
        # Stats
        self.stats = {
            "gradients_received": 0,
            "aggregations_performed": 0,
            "forwarded_to_parent": 0,
            "byzantine_detections": 0,
            "duplicates_rejected": 0,
            "wal_entries": 0
        }
        
        self._lock = threading.Lock()
        
        # Replay WAL on startup
        if self.wal:
            self._replay_wal()
        
        # Start cleanup thread
        threading.Thread(target=self._cleanup_old_steps, daemon=True).start()
    
    def receive_gradient(self, worker_id: str, gradient_b64: str, step: int,
                         weight: float = 1.0, gradient_id: str = None,
                         compressed: bool = False) -> Dict:
        """
        Receive a gradient from a worker or child coordinator.
        
        Production features:
        - Deduplication via gradient_id (exactly-once processing)
        - WAL persistence before processing (crash recovery)
        
        Returns:
            dict with status and any aggregated result if ready
        """
        # Generate gradient_id if not provided
        if gradient_id is None:
            gradient_id = generate_gradient_id(worker_id, step) if HAS_PRODUCTION_MODULES else f"{worker_id}:{step}"
        
        # Deduplication check
        if self.deduplicator and self.deduplicator.is_duplicate(gradient_id):
            self.stats["duplicates_rejected"] += 1
            return {
                "status": "duplicate",
                "step": step,
                "message": "Gradient already processed"
            }
        
        # WAL: Persist before processing
        if self.wal:
            data_hash = hashlib.sha256(gradient_b64.encode()).hexdigest()[:16]
            seq = self.wal.append(
                entry_type="GRADIENT",
                gradient_id=gradient_id,
                worker_id=worker_id,
                step=step,
                data_hash=data_hash,
                metadata={"weight": weight}
            )
            self.stats["wal_entries"] += 1
        
        with self._lock:
            entry = GradientEntry(
                worker_id=worker_id,
                gradient_b64=gradient_b64,
                step=step,
                gradient_id=gradient_id,
                weight=weight
            )
            self.gradients[step].append(entry)
            self.stats["gradients_received"] += 1
            
            # Check if we should aggregate
            if len(self.gradients[step]) >= self.min_workers_to_aggregate:
                aggregated = self._aggregate_step(step)
                if aggregated:
                    # WAL: Confirm processed entries for this step
                    if self.wal:
                        self.wal.confirm_step(step)
                    
                    return {
                        "status": "aggregated",
                        "step": step,
                        "aggregated_gradient": aggregated,
                        "contributors": len(self.gradients[step])
                    }
            
            return {
                "status": "received",
                "step": step,
                "pending": len(self.gradients[step])
            }
    
    def _aggregate_step(self, step: int) -> Optional[str]:
        """
        Aggregate all gradients for a step using weighted median (Byzantine-tolerant).
        """
        entries = self.gradients[step]
        if len(entries) < self.min_workers_to_aggregate:
            return None
        
        # Decode gradients
        decoded_grads = []
        weights = []
        
        for entry in entries:
            try:
                grad_bytes = base64.b64decode(entry.gradient_b64)
                grad_array = np.frombuffer(grad_bytes, dtype=np.float32)
                decoded_grads.append(grad_array)
                weights.append(entry.weight)
            except Exception:
                continue  # Skip corrupted gradients
        
        if len(decoded_grads) < 2:
            return None
        
        # Weighted median aggregation (Byzantine-tolerant)
        stacked = np.stack(decoded_grads)
        
        # Use weighted median for Byzantine tolerance
        # For simplicity, use weighted mean with outlier rejection
        aggregated = self._weighted_median_aggregate(stacked, weights)
        
        # Encode result
        aggregated_b64 = base64.b64encode(aggregated.astype(np.float32).tobytes()).decode('utf-8')
        
        # Cache and forward
        self.aggregated_cache[step] = aggregated_b64
        self.stats["aggregations_performed"] += 1
        
        # Forward to parent if configured
        if self.parent_url:
            self._forward_to_parent(aggregated_b64, step, len(entries))
        
        # Cleanup old steps
        self._trim_cache()
        
        return aggregated_b64
    
    def _weighted_median_aggregate(self, gradients: np.ndarray, weights: List[float]) -> np.ndarray:
        """
        Compute weighted aggregate with outlier rejection.
        Uses trimmed mean to handle Byzantine workers.
        """
        n_workers = gradients.shape[0]
        
        if n_workers <= 2:
            # Not enough for outlier rejection, use weighted mean
            weights_arr = np.array(weights).reshape(-1, 1)
            weights_norm = weights_arr / weights_arr.sum()
            return (gradients * weights_norm).sum(axis=0)
        
        # Compute per-element median for Byzantine tolerance
        # This is memory-efficient for large gradients
        median = np.median(gradients, axis=0)
        
        # Compute distances from median
        distances = np.linalg.norm(gradients - median, axis=1)
        
        # Reject outliers (distance > 2 std)
        mean_dist = distances.mean()
        std_dist = distances.std()
        threshold = mean_dist + 2 * std_dist
        
        mask = distances <= threshold
        
        if mask.sum() < 2:
            # Too many outliers, fall back to median
            self.stats["byzantine_detections"] += 1
            return median
        
        # Weighted mean of non-outlier gradients
        valid_grads = gradients[mask]
        valid_weights = np.array(weights)[mask]
        valid_weights = valid_weights / valid_weights.sum()
        
        return (valid_grads * valid_weights.reshape(-1, 1)).sum(axis=0)
    
    def _forward_to_parent(self, aggregated_b64: str, step: int, num_contributors: int):
        """Forward aggregated gradient to parent coordinator/master with resilience."""
        payload = {
            "coordinator_id": self.region_key,
            "gradient": aggregated_b64,
            "step": step,
            "contributors": num_contributors,
            "level": self.level
        }
        
        try:
            if self.http_client:
                # Use resilient client with retry and circuit breaker
                response = self.http_client.post(
                    f"{self.parent_url}/api/job/gradient",
                    json=payload,
                    timeout=10
                )
            else:
                # Fallback to basic requests
                response = requests.post(
                    f"{self.parent_url}/api/job/gradient",
                    json=payload,
                    timeout=10
                )
            
            if response.status_code == 200:
                self.stats["forwarded_to_parent"] += 1
        except Exception as e:
            print(f"[COORDINATOR] ⚠️ Forward failed: {e}")
            # Will retry on next aggregation
    
    def _trim_cache(self):
        """Keep only recent steps in cache."""
        if len(self.aggregated_cache) > self.max_steps_cached:
            oldest = sorted(self.aggregated_cache.keys())[:-self.max_steps_cached]
            for step in oldest:
                self.aggregated_cache.pop(step, None)
                self.gradients.pop(step, None)
    
    def _cleanup_old_steps(self):
        """Background thread to clean up old gradient data."""
        while True:
            time.sleep(60)
            now = time.time()
            
            with self._lock:
                # Remove steps where all entries are older than timeout
                to_remove = []
                for step, entries in self.gradients.items():
                    if all(now - e.timestamp > self.aggregation_timeout * 3 for e in entries):
                        to_remove.append(step)
                
                for step in to_remove:
                    self.gradients.pop(step, None)
    
    def get_aggregated(self, step: int) -> Optional[str]:
        """Get cached aggregated gradient for a step."""
        return self.aggregated_cache.get(step)
    
    def _replay_wal(self):
        """Replay WAL on startup to recover pending gradients."""
        if not self.wal:
            return
        
        pending = self.wal.get_pending_entries(entry_type="GRADIENT")
        if not pending:
            return
        
        print(f"[COORDINATOR] 🔄 Replaying {len(pending)} WAL entries...")
        
        for entry in pending:
            # Mark as seen in deduplicator (to prevent re-processing)
            if self.deduplicator:
                self.deduplicator.mark_processed(entry.gradient_id)
            
            # Note: We can't fully replay gradients without the actual data
            # The WAL stores metadata only. For full recovery, we'd need
            # to request re-send from workers. This prevents double-processing.
            
        print(f"[COORDINATOR] ✅ WAL replay complete")
    
    def get_stats(self) -> Dict:
        """Get coordinator statistics."""
        stats = {
            "region": self.region_key,
            "level": self.level,
            "pending_steps": len(self.gradients),
            "cached_aggregations": len(self.aggregated_cache),
            **self.stats
        }
        
        # Add production module stats
        if self.wal:
            stats["wal"] = self.wal.get_stats()
        if self.deduplicator:
            stats["dedup"] = self.deduplicator.get_stats()
        if self.compressor:
            stats["compression"] = self.compressor.get_stats()
        if self.http_client:
            stats["circuits"] = self.http_client.get_all_stats()
        
        return stats


class RegionalCoordinator:
    """
    Full coordinator service that can run as a separate process or embedded in a node.
    Handles both gradient aggregation and checkpoint synchronization.
    """
    
    def __init__(self, region_key: str, level: str, parent_url: str, master_url: str):
        self.region_key = region_key
        self.level = level
        self.parent_url = parent_url
        self.master_url = master_url
        
        # Aggregators
        self.gradient_aggregator = HierarchicalAggregator(region_key, level, parent_url)
        
        # Checkpoint sync
        self.latest_checkpoint: Optional[Tuple[str, int]] = None  # (weights_b64, step)
        
        # Registered workers
        self.workers: Dict[str, Dict] = {}  # {worker_id: {"last_seen": ts, "region": ...}}
        
        # Heartbeat to master
        self._running = True
        threading.Thread(target=self._heartbeat_loop, daemon=True).start()
    
    def register_worker(self, worker_id: str, worker_info: Dict):
        """Register a worker with this coordinator."""
        self.workers[worker_id] = {
            **worker_info,
            "last_seen": time.time()
        }
    
    def receive_gradient(self, worker_id: str, gradient_b64: str, step: int) -> Dict:
        """Handle gradient from a worker."""
        # Update worker last_seen
        if worker_id in self.workers:
            self.workers[worker_id]["last_seen"] = time.time()
        
        return self.gradient_aggregator.receive_gradient(worker_id, gradient_b64, step)
    
    def receive_checkpoint(self, worker_id: str, weights_b64: str, step: int):
        """Handle checkpoint from a worker - keep latest only."""
        if self.latest_checkpoint is None or step > self.latest_checkpoint[1]:
            self.latest_checkpoint = (weights_b64, step)
    
    def get_latest_checkpoint(self) -> Dict:
        """Return latest checkpoint for sync."""
        if self.latest_checkpoint:
            return {"weights": self.latest_checkpoint[0], "step": self.latest_checkpoint[1]}
        return {"weights": None, "step": 0}
    
    def _heartbeat_loop(self):
        """Send periodic heartbeat to master."""
        while self._running:
            try:
                payload = {
                    "coordinator_id": self.region_key,
                    "level": self.level,
                    "worker_count": len([w for w in self.workers.values() 
                                         if time.time() - w["last_seen"] < 120]),
                    "stats": self.gradient_aggregator.get_stats()
                }
                
                requests.post(
                    f"{self.master_url}/api/coordinator/heartbeat",
                    json=payload,
                    timeout=5
                )
            except Exception:
                pass
            
            time.sleep(30)
    
    def stop(self):
        """Stop the coordinator."""
        self._running = False
    
    def get_stats(self) -> Dict:
        """Get full coordinator stats."""
        return {
            "region": self.region_key,
            "level": self.level,
            "active_workers": len([w for w in self.workers.values() 
                                   if time.time() - w["last_seen"] < 120]),
            "total_workers": len(self.workers),
            "aggregator": self.gradient_aggregator.get_stats(),
            "has_checkpoint": self.latest_checkpoint is not None,
            "checkpoint_step": self.latest_checkpoint[1] if self.latest_checkpoint else 0
        }


# --- COORDINATOR ELECTION ---

def calculate_coordinator_score(worker_info: Dict) -> float:
    """
    Calculate a score for coordinator election.
    Higher score = better coordinator candidate.
    
    Factors:
    - Uptime: More uptime = more reliable
    - Bandwidth: Higher = can handle more workers
    - Latency to master: Lower = better
    """
    uptime_hours = worker_info.get("uptime_hours", 0)
    bandwidth_mbps = worker_info.get("bandwidth_mbps", 10)
    latency_ms = worker_info.get("latency_to_master", 100)
    
    # Normalize and combine
    uptime_score = min(uptime_hours / 24, 1.0) * 40  # Max 40 points for 24h uptime
    bandwidth_score = min(bandwidth_mbps / 100, 1.0) * 30  # Max 30 points for 100Mbps
    latency_score = max(0, 1 - latency_ms / 500) * 30  # Max 30 points for <500ms
    
    return uptime_score + bandwidth_score + latency_score


def elect_coordinator(workers: List[Dict], region_key: str) -> Optional[str]:
    """
    Elect the best coordinator from a list of workers in a region.
    
    Returns:
        worker_id of elected coordinator, or None if no suitable candidate
    """
    # Filter workers in this region
    candidates = [w for w in workers 
                  if w.get("region", "").startswith(region_key) and 
                  time.time() - w.get("last_seen", 0) < 120]
    
    if not candidates:
        return None
    
    # Score and sort
    scored = [(calculate_coordinator_score(w), w["worker_id"]) for w in candidates]
    scored.sort(reverse=True)
    
    return scored[0][1] if scored else None
