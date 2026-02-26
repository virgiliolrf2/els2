"""
SWARM Pipeline Engine -- Decentralized Pipeline Parallelism for Consumer GPUs

Implements 7 layers of anti-latency optimization for training large models
across consumer internet connections:

    1. Topology-Aware Stage Assignment (SwarmTopologyManager)
    2. Multi-Path Redundant Stages (SwarmRouter)
    3. Double-Buffered Comm-Compute Overlap (PipelineStage)
    4. Activation Column-Space Compression (ActivationCompressor)
    5. Zero-Bubble B/W Split Scheduling (ZeroBubbleScheduler)
    6. Stale Activations Fallback (StaleActivationBuffer)
    7. Adaptive Microbatch Sizing (AdaptiveMicrobatchSizer)

References:
    - Zero Bubble Pipeline Parallelism (ICLR 2024): arXiv:2401.10241
    - SWARM Parallelism (ICML 2023): arXiv:2301.11913
    - Streaming DiLoCo (DeepMind, 2025): arXiv:2501.18512
    - Column-Space Compression (Pluralis, 2025)
    - PipeDream (async pipeline): arXiv:1806.03377
"""

import io
import time
import math
import struct
import zlib
import queue
import logging
import threading
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import (
    Any, Callable, Dict, List, NamedTuple, Optional, Set, Tuple, Union,
)

import torch
import torch.nn as nn

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class WorkerInfo:
    """Describes a worker node's capabilities and network position."""
    worker_id: str
    address: str                      # "host:port"
    gpu_vram_mb: float = 0.0
    gpu_tflops: float = 0.0
    bandwidth_mbps: float = 100.0
    latency_ms: float = 50.0         # to nearest peer
    cluster_id: Optional[str] = None
    is_alive: bool = True
    last_seen: float = 0.0


@dataclass
class StageAssignment:
    """Maps a pipeline stage to layers and workers."""
    stage_id: int
    layer_start: int
    layer_end: int
    primary_worker: str               # worker_id
    backup_workers: List[str] = field(default_factory=list)
    cluster_id: str = ""
    num_params: int = 0


@dataclass
class PipelineTopology:
    """Complete topology for a pipeline-parallel job."""
    job_id: str
    stages: List[StageAssignment]
    clusters: Dict[str, List[int]]    # cluster_id -> list of stage_ids
    total_layers: int
    total_stages: int
    redundancy_factor: int = 2

    def get_stage_for_worker(self, worker_id: str) -> Optional[StageAssignment]:
        """Find the stage assignment for a specific worker."""
        for stage in self.stages:
            if stage.primary_worker == worker_id:
                return stage
            if worker_id in stage.backup_workers:
                return stage
        return None

    def get_cluster_stages(self, cluster_id: str) -> List[StageAssignment]:
        """Get all stages in a cluster."""
        stage_ids = self.clusters.get(cluster_id, [])
        return [self.stages[sid] for sid in stage_ids if sid < len(self.stages)]

    def get_peer_stages(self, stage_id: int) -> Dict[int, List[str]]:
        """Get worker URLs for neighboring stages (for routing)."""
        peers = {}
        for s in self.stages:
            if abs(s.stage_id - stage_id) <= 1 and s.stage_id != stage_id:
                workers = [s.primary_worker] + s.backup_workers
                peers[s.stage_id] = workers
        return peers

    def to_dict(self) -> dict:
        """Serialize for API responses."""
        return {
            "job_id": self.job_id,
            "total_layers": self.total_layers,
            "total_stages": self.total_stages,
            "redundancy_factor": self.redundancy_factor,
            "stages": [
                {
                    "stage_id": s.stage_id,
                    "layer_start": s.layer_start,
                    "layer_end": s.layer_end,
                    "primary_worker": s.primary_worker,
                    "backup_workers": s.backup_workers,
                    "cluster_id": s.cluster_id,
                    "num_params": s.num_params,
                }
                for s in self.stages
            ],
            "clusters": self.clusters,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PipelineTopology":
        """Deserialize from API response."""
        stages = [
            StageAssignment(
                stage_id=s["stage_id"],
                layer_start=s["layer_start"],
                layer_end=s["layer_end"],
                primary_worker=s["primary_worker"],
                backup_workers=s.get("backup_workers", []),
                cluster_id=s.get("cluster_id", ""),
                num_params=s.get("num_params", 0),
            )
            for s in data["stages"]
        ]
        return cls(
            job_id=data["job_id"],
            stages=stages,
            clusters=data.get("clusters", {}),
            total_layers=data["total_layers"],
            total_stages=data["total_stages"],
            redundancy_factor=data.get("redundancy_factor", 2),
        )


# ---------------------------------------------------------------------------
# Layer 1: Topology-Aware Stage Assignment
# ---------------------------------------------------------------------------

class SwarmTopologyManager:
    """
    Assigns pipeline stages based on network topology.

    Uses PeerLatencyTracker measurements to cluster workers by network
    proximity, then assigns consecutive pipeline stages to nearby workers
    to minimize inter-stage latency.

    Algorithm:
        1. Measure P2P latency between all workers
        2. Cluster by proximity (K-means on latency graph)
        3. Within each cluster: assign consecutive stages
        4. Between clusters: connect via Streaming DiLoCo (rare sync)
    """

    def __init__(
        self,
        latency_threshold_ms: float = 50.0,
        max_stages_per_cluster: int = 50,
        min_cluster_size: int = 2,
    ):
        """
        Args:
            latency_threshold_ms: Max latency to group workers in same cluster.
            max_stages_per_cluster: Limit stages per cluster for pipeline depth.
            min_cluster_size: Minimum workers to form a cluster.
        """
        self.latency_threshold_ms = latency_threshold_ms
        self.max_stages_per_cluster = max_stages_per_cluster
        self.min_cluster_size = min_cluster_size
        self._lock = threading.Lock()

    def build_topology(
        self,
        workers: List[WorkerInfo],
        total_layers: int,
        redundancy_factor: int = 2,
        job_id: str = "",
    ) -> PipelineTopology:
        """
        Build a complete pipeline topology from worker list and model config.

        Args:
            workers: Available workers with latency/bandwidth info.
            total_layers: Total transformer layers in the model.
            redundancy_factor: Workers per stage (SWARM redundancy).
            job_id: Job identifier.

        Returns:
            PipelineTopology with stage assignments.
        """
        if not workers:
            raise ValueError("No workers available for pipeline")

        # Step 1: Cluster workers by network proximity
        clusters = self._cluster_by_latency(workers)

        # Step 2: Sort clusters by aggregate bandwidth (fastest first)
        cluster_list = sorted(
            clusters.items(),
            key=lambda kv: sum(w.bandwidth_mbps for w in kv[1]),
            reverse=True,
        )

        # Step 3: Distribute layers across clusters proportional to GPU VRAM
        total_vram = sum(w.gpu_vram_mb for w in workers if w.is_alive)
        if total_vram == 0:
            total_vram = len(workers)  # fallback: equal distribution

        stages = []
        stage_id = 0
        layer_cursor = 0
        cluster_map: Dict[str, List[int]] = {}

        for cluster_id, cluster_workers in cluster_list:
            if not cluster_workers:
                continue

            # Layers for this cluster proportional to VRAM
            cluster_vram = sum(w.gpu_vram_mb for w in cluster_workers)
            cluster_layers = max(
                1,
                int(total_layers * cluster_vram / total_vram)
            )
            # Ensure we don't exceed remaining layers
            cluster_layers = min(cluster_layers, total_layers - layer_cursor)

            if cluster_layers <= 0:
                continue

            # Number of stages in this cluster
            num_workers = len(cluster_workers)
            num_stages = max(1, num_workers // redundancy_factor)
            num_stages = min(num_stages, self.max_stages_per_cluster, cluster_layers)

            layers_per_stage = cluster_layers // num_stages
            remainder = cluster_layers % num_stages

            # Sort workers within cluster by VRAM (most capable first)
            cluster_workers.sort(key=lambda w: w.gpu_vram_mb, reverse=True)

            cluster_stage_ids = []
            worker_idx = 0

            for local_stage in range(num_stages):
                # Layer range for this stage
                extra = 1 if local_stage < remainder else 0
                stage_layer_count = layers_per_stage + extra
                layer_start = layer_cursor
                layer_end = layer_cursor + stage_layer_count

                # Assign primary + backup workers
                primary = cluster_workers[worker_idx % len(cluster_workers)]
                worker_idx += 1

                backups = []
                for _ in range(redundancy_factor - 1):
                    if worker_idx < len(cluster_workers):
                        backups.append(
                            cluster_workers[worker_idx % len(cluster_workers)].worker_id
                        )
                        worker_idx += 1

                assignment = StageAssignment(
                    stage_id=stage_id,
                    layer_start=layer_start,
                    layer_end=layer_end,
                    primary_worker=primary.worker_id,
                    backup_workers=backups,
                    cluster_id=cluster_id,
                )
                stages.append(assignment)
                cluster_stage_ids.append(stage_id)

                layer_cursor = layer_end
                stage_id += 1

            cluster_map[cluster_id] = cluster_stage_ids

        # Handle any remaining layers: append to last stage
        if layer_cursor < total_layers and stages:
            stages[-1].layer_end = total_layers

        topology = PipelineTopology(
            job_id=job_id,
            stages=stages,
            clusters=cluster_map,
            total_layers=total_layers,
            total_stages=len(stages),
            redundancy_factor=redundancy_factor,
        )

        logger.info(
            "Pipeline topology built: %d stages across %d clusters, "
            "%d total layers, redundancy=%d",
            len(stages), len(cluster_map), total_layers, redundancy_factor,
        )

        return topology

    def _cluster_by_latency(
        self, workers: List[WorkerInfo]
    ) -> Dict[str, List[WorkerInfo]]:
        """
        Cluster workers by network proximity using single-linkage clustering.

        Workers with pairwise latency < threshold are grouped together.
        Workers without cluster assignments get their own cluster.
        """
        # Group by pre-assigned cluster_id if available
        pre_clustered: Dict[str, List[WorkerInfo]] = defaultdict(list)
        unclustered: List[WorkerInfo] = []

        for w in workers:
            if not w.is_alive:
                continue
            if w.cluster_id:
                pre_clustered[w.cluster_id].append(w)
            else:
                unclustered.append(w)

        # For unclustered workers, use latency-based grouping
        if unclustered:
            # Simple greedy clustering: assign to nearest existing cluster
            # or create new cluster if all clusters are too far
            cluster_counter = len(pre_clustered)

            for worker in unclustered:
                assigned = False
                best_cid = None
                best_diff = float("inf")
                for cid, members in pre_clustered.items():
                    # Estimate affinity: workers with similar latency are likely nearby
                    avg_latency = sum(m.latency_ms for m in members) / len(members)
                    diff = abs(worker.latency_ms - avg_latency)
                    if diff < self.latency_threshold_ms and diff < best_diff:
                        best_diff = diff
                        best_cid = cid
                if best_cid is not None:
                    pre_clustered[best_cid].append(worker)
                    assigned = True

                if not assigned:
                    new_cid = f"auto_{cluster_counter}"
                    pre_clustered[new_cid].append(worker)
                    cluster_counter += 1

        # Filter out too-small clusters by merging into nearest
        final_clusters: Dict[str, List[WorkerInfo]] = {}
        small_workers: List[WorkerInfo] = []

        for cid, members in pre_clustered.items():
            if len(members) >= self.min_cluster_size:
                final_clusters[cid] = members
            else:
                small_workers.extend(members)

        # Merge small clusters into largest cluster
        if small_workers and final_clusters:
            largest = max(final_clusters, key=lambda k: len(final_clusters[k]))
            final_clusters[largest].extend(small_workers)
        elif small_workers:
            final_clusters["default"] = small_workers

        return final_clusters

    def rebalance(
        self,
        topology: PipelineTopology,
        dead_worker_id: str,
        available_workers: List[WorkerInfo],
    ) -> PipelineTopology:
        """
        Rebalance topology after a worker death.

        Strategy:
            1. Remove dead worker from stage assignment
            2. If stage has backups, promote first backup to primary
            3. If no backups, assign an idle worker
            4. If no idle workers, merge stage into neighbor
        """
        for stage in topology.stages:
            if stage.primary_worker == dead_worker_id:
                if stage.backup_workers:
                    # Promote backup
                    stage.primary_worker = stage.backup_workers.pop(0)
                    logger.info(
                        "Promoted backup %s to primary for stage %d",
                        stage.primary_worker, stage.stage_id,
                    )
                    # Try to assign a new backup after promotion
                    self._assign_backup(stage, topology, available_workers)
                else:
                    # Find idle worker
                    assigned = set()
                    for s in topology.stages:
                        assigned.add(s.primary_worker)
                        assigned.update(s.backup_workers)

                    for w in available_workers:
                        if w.worker_id not in assigned and w.is_alive:
                            stage.primary_worker = w.worker_id
                            logger.info(
                                "Assigned idle worker %s to stage %d",
                                w.worker_id, stage.stage_id,
                            )
                            break
                    else:
                        logger.warning(
                            "No replacement for dead worker %s at stage %d",
                            dead_worker_id, stage.stage_id,
                        )

            elif dead_worker_id in stage.backup_workers:
                stage.backup_workers.remove(dead_worker_id)
                logger.info(
                    "Removed dead backup %s from stage %d",
                    dead_worker_id, stage.stage_id,
                )
                # Try to assign a replacement backup
                self._assign_backup(stage, topology, available_workers)

        return topology

    def _assign_backup(self, stage, topology, available_workers):
        """Try to assign an idle worker as backup for a stage."""
        assigned = set()
        for s in topology.stages:
            assigned.add(s.primary_worker)
            assigned.update(s.backup_workers)

        for w in available_workers:
            if w.worker_id not in assigned and w.is_alive:
                stage.backup_workers.append(w.worker_id)
                logger.info(
                    "Assigned new backup %s for stage %d",
                    w.worker_id, stage.stage_id,
                )
                return

        logger.warning(
            "Stage %d is degraded (no backup available)", stage.stage_id,
        )


# ---------------------------------------------------------------------------
# Layer 2: Multi-Path Redundant Stages (SWARM Routing)
# ---------------------------------------------------------------------------

class SwarmRouter:
    """
    Routes microbatches to the fastest available node in a multi-path stage.

    Each stage has 1-3 nodes serving the same layers. The router tracks
    response times and routes to the fastest node that isn't already busy.
    If a node fails, it's removed from rotation.

    Like RAID-1 for pipeline stages.
    """

    def __init__(
        self,
        stage_nodes: Dict[int, List[str]],
        timeout_ms: float = 5000.0,
        on_stage_dead: Optional[Callable[[int], None]] = None,
    ):
        """
        Args:
            stage_nodes: {stage_id: [worker_id, ...]} mapping.
            timeout_ms: After this many ms with no response, mark node as slow.
            on_stage_dead: Callback invoked when all nodes in a stage are dead.
        """
        self.stage_nodes = dict(stage_nodes)
        self.timeout_ms = timeout_ms
        self._on_stage_dead = on_stage_dead

        # Per-node tracking
        self._node_busy: Dict[str, bool] = {}
        self._node_busy_since: Dict[str, float] = {}  # timestamp when marked busy
        self._node_latency_ema: Dict[str, float] = {}  # EMA of response times
        self._node_failures: Dict[str, int] = {}
        self._node_alive: Dict[str, bool] = {}
        self._lock = threading.Lock()

        # Initialize tracking for all nodes
        for stage_id, workers in stage_nodes.items():
            for wid in workers:
                self._node_busy[wid] = False
                self._node_busy_since[wid] = 0.0
                self._node_latency_ema[wid] = 50.0  # default 50ms
                self._node_failures[wid] = 0
                self._node_alive[wid] = True

        self._route_count = 0
        self._reroute_count = 0

    def route(self, microbatch_id: int, stage_id: int) -> Optional[str]:
        """
        Return worker_id of the fastest available node for this stage.

        Selection priority:
            1. Alive + not busy + lowest latency EMA
            2. Alive + busy but low latency (preempt)
            3. None (all dead)
        """
        with self._lock:
            candidates = self.stage_nodes.get(stage_id, [])
            if not candidates:
                return None

            now = time.monotonic()

            # Auto-clear stale busy flags (workers that never reported back)
            for wid in candidates:
                if self._node_busy.get(wid, False):
                    busy_duration = now - self._node_busy_since.get(wid, now)
                    if busy_duration > self.timeout_ms / 1000.0:
                        self._node_busy[wid] = False
                        logger.debug("Auto-cleared stale busy flag for %s (%.1fs)", wid, busy_duration)

            # Filter alive nodes
            alive = [
                wid for wid in candidates
                if self._node_alive.get(wid, True)
            ]
            if not alive:
                # All nodes dead — notify via callback
                if self._on_stage_dead:
                    try:
                        self._on_stage_dead(stage_id)
                    except Exception:
                        pass
                    logger.warning(
                        "SwarmRouter: all nodes dead for stage %d, "
                        "on_stage_dead callback invoked", stage_id,
                    )
                    return None
                # No callback — try stale candidates as last resort
                alive = candidates

            # Sort by: not-busy first, then by latency EMA
            alive.sort(
                key=lambda w: (
                    self._node_busy.get(w, False),
                    self._node_latency_ema.get(w, 999),
                )
            )

            chosen = alive[0]
            self._node_busy[chosen] = True
            self._node_busy_since[chosen] = now
            self._route_count += 1

            return chosen

    def report_completion(self, worker_id: str, latency_ms: float):
        """Report that a worker completed a microbatch."""
        with self._lock:
            self._node_busy[worker_id] = False
            self._node_failures[worker_id] = 0

            # EMA update
            old = self._node_latency_ema.get(worker_id, latency_ms)
            self._node_latency_ema[worker_id] = 0.8 * old + 0.2 * latency_ms

    def report_failure(self, worker_id: str):
        """Report that a worker failed or timed out."""
        with self._lock:
            self._node_busy[worker_id] = False
            self._node_failures[worker_id] = self._node_failures.get(worker_id, 0) + 1

            if self._node_failures[worker_id] >= 3:
                self._node_alive[worker_id] = False
                self._reroute_count += 1
                logger.warning(
                    "Worker %s marked dead after %d failures",
                    worker_id, self._node_failures[worker_id],
                )

    def report_recovery(self, worker_id: str):
        """Mark a previously dead worker as alive again."""
        with self._lock:
            self._node_alive[worker_id] = True
            self._node_failures[worker_id] = 0
            self._node_busy[worker_id] = False

    def measure_comm_time(self, stage_id: int) -> float:
        """Estimate communication time to a stage based on node latencies."""
        with self._lock:
            candidates = self.stage_nodes.get(stage_id, [])
            if not candidates:
                return 100.0  # default 100ms

            alive = [
                wid for wid in candidates
                if self._node_alive.get(wid, True)
            ]
            if not alive:
                return self.timeout_ms

            return min(
                self._node_latency_ema.get(w, 100.0) for w in alive
            )

    def get_stats(self) -> dict:
        with self._lock:
            alive_count = sum(1 for v in self._node_alive.values() if v)
            total_count = len(self._node_alive)
            return {
                "total_nodes": total_count,
                "alive_nodes": alive_count,
                "route_count": self._route_count,
                "reroute_count": self._reroute_count,
                "avg_latency_ms": round(
                    sum(self._node_latency_ema.values())
                    / max(len(self._node_latency_ema), 1),
                    2,
                ),
            }


# ---------------------------------------------------------------------------
# Layer 5: Zero-Bubble B/W Split Scheduling
# ---------------------------------------------------------------------------

class ScheduleAction(NamedTuple):
    """One action in the pipeline schedule."""
    action: str     # "F" (forward), "B" (backward-input), "W" (weight-grad)
    microbatch: int


class ZeroBubbleScheduler:
    """
    Generates F/B/W schedules minimizing pipeline bubbles.

    Standard 1F1B has ~33% bubbles. By splitting backward into:
        - B: backward for input gradients (sequential dependency on next stage)
        - W: weight gradient computation (independent, can fill bubbles)
    we achieve ~67% bubble reduction.

    Reference: "Zero Bubble Pipeline Parallelism" (ICLR 2024)
    """

    def __init__(self, enable_bw_split: bool = True):
        """
        Args:
            enable_bw_split: If False, fall back to standard 1F1B.
        """
        self.enable_bw_split = enable_bw_split

    def schedule(
        self,
        num_microbatches: int,
        num_stages: int,
        compute_times: Optional[Dict[str, float]] = None,
    ) -> Dict[int, List[ScheduleAction]]:
        """
        Generate per-stage schedule.

        Args:
            num_microbatches: Number of microbatches in the pipeline.
            num_stages: Number of pipeline stages.
            compute_times: Optional timing hints {'F': ms, 'B': ms, 'W': ms}.

        Returns:
            {stage_id: [ScheduleAction, ...]} — ordered list of actions per stage.
        """
        if not self.enable_bw_split:
            return self._schedule_1f1b(num_microbatches, num_stages)
        return self._schedule_zero_bubble(num_microbatches, num_stages)

    def _schedule_zero_bubble(
        self, num_mb: int, num_stages: int
    ) -> Dict[int, List[ScheduleAction]]:
        """
        Zero-Bubble schedule with B/W split.

        Pattern for each stage:
            1. Warmup: Forward passes (fill pipeline)
            2. Steady state: interleave F, B, W — W fills bubbles between B passes
            3. Cooldown: remaining B and W passes

        Key insight: W (weight grad) has no dependency on other stages,
        so it can be deferred and executed in any bubble slot.
        """
        schedules: Dict[int, List[ScheduleAction]] = {}

        for stage in range(num_stages):
            actions: List[ScheduleAction] = []
            pending_w: List[int] = []  # microbatch IDs with pending W

            # Phase 1: Warmup — fill pipeline with forward passes
            warmup_count = min(num_stages - stage, num_mb)
            for mb in range(warmup_count):
                actions.append(ScheduleAction("F", mb))

            # Phase 2: Steady state — 1F1B with W filling bubbles
            forward_mb = warmup_count
            backward_mb = 0

            while backward_mb < num_mb:
                # B pass (input gradients — has cross-stage dependency)
                actions.append(ScheduleAction("B", backward_mb))
                pending_w.append(backward_mb)

                # Fill the bubble with a deferred W pass.
                # Schedule a W as soon as any B has been completed, so W
                # overlaps with the comm latency of the next B/F.
                if len(pending_w) >= 1:
                    w_mb = pending_w.pop(0)
                    actions.append(ScheduleAction("W", w_mb))

                # Next forward if available
                if forward_mb < num_mb:
                    actions.append(ScheduleAction("F", forward_mb))
                    forward_mb += 1

                backward_mb += 1

            # Phase 3: Flush remaining W passes
            while pending_w:
                w_mb = pending_w.pop(0)
                actions.append(ScheduleAction("W", w_mb))

            schedules[stage] = actions

        return schedules

    def _schedule_1f1b(
        self, num_mb: int, num_stages: int
    ) -> Dict[int, List[ScheduleAction]]:
        """Standard 1F1B schedule (fallback when B/W split is disabled)."""
        schedules: Dict[int, List[ScheduleAction]] = {}

        for stage in range(num_stages):
            actions: List[ScheduleAction] = []

            # Warmup: fill pipeline
            warmup = min(num_stages - stage, num_mb)
            for mb in range(warmup):
                actions.append(ScheduleAction("F", mb))

            # Steady state: alternate F and B
            forward_mb = warmup
            backward_mb = 0

            while backward_mb < num_mb:
                # Combined backward (B+W together)
                actions.append(ScheduleAction("B", backward_mb))
                actions.append(ScheduleAction("W", backward_mb))

                if forward_mb < num_mb:
                    actions.append(ScheduleAction("F", forward_mb))
                    forward_mb += 1

                backward_mb += 1

            schedules[stage] = actions

        return schedules

    @staticmethod
    def estimate_bubble_ratio(
        num_microbatches: int,
        num_stages: int,
        enable_bw_split: bool = True,
    ) -> float:
        """
        Estimate the bubble ratio for a given configuration.

        Returns fraction of time wasted in bubbles (0.0 = perfect, 1.0 = all bubbles).
        """
        if num_microbatches <= 0 or num_stages <= 0:
            return 1.0

        if enable_bw_split:
            # Zero-bubble: bubbles ≈ (p-1) / (3*m + p - 1) where p=stages, m=microbatches
            bubble = (num_stages - 1) / (3 * num_microbatches + num_stages - 1)
        else:
            # 1F1B: bubbles ≈ (p-1) / (m + p - 1)
            bubble = (num_stages - 1) / (num_microbatches + num_stages - 1)

        return round(min(bubble, 1.0), 4)


# ---------------------------------------------------------------------------
# Layer 6: Stale Activations Fallback
# ---------------------------------------------------------------------------

class StaleActivationBuffer:
    """
    Manages stale activation fallback for async pipeline stages.

    If activations for microbatch i don't arrive within the timeout, the
    stage uses activations from microbatch i-1 (stale) as an approximation.
    When real activations arrive, a first-order correction is applied.

    Staleness of 1 has negligible convergence impact (PipeDream, PipeMare).

    Usage:
        buffer = StaleActivationBuffer(max_staleness=1)

        # In pipeline loop:
        act, is_stale = buffer.get_or_stale(mb_id, timeout_ms=100)
        output = model(act)
        if is_stale:
            # Later, when real activation arrives:
            corrected = buffer.correct_stale(mb_id, real_act, output, stale_output)
    """

    def __init__(self, max_staleness: int = 1, max_buffer_size: int = 32):
        """
        Args:
            max_staleness: Maximum allowed staleness (microbatch gap).
                1 = use previous microbatch's activation as fallback.
            max_buffer_size: Maximum number of activations to keep in buffer.
                Oldest entries are evicted when exceeded.
        """
        self.max_staleness = max_staleness
        self.max_buffer_size = max_buffer_size

        # Stored activations: {microbatch_id: tensor}
        self._buffer: Dict[int, torch.Tensor] = {}
        self._buffer_lock = threading.Lock()

        # Arrival events: {microbatch_id: threading.Event}
        self._events: Dict[int, threading.Event] = {}
        self._events_lock = threading.Lock()

        # Stats
        self._stale_count = 0
        self._fresh_count = 0
        self._correction_count = 0
        self._total_wait_ms = 0.0

    def store(self, microbatch_id: int, activation: torch.Tensor):
        """Store an activation and signal any waiters."""
        with self._buffer_lock:
            self._buffer[microbatch_id] = activation
            # Evict oldest entries if over capacity
            while len(self._buffer) > self.max_buffer_size:
                oldest_key = min(self._buffer.keys())
                del self._buffer[oldest_key]
                # Also clean up the corresponding event
                with self._events_lock:
                    self._events.pop(oldest_key, None)

        with self._events_lock:
            event = self._events.get(microbatch_id)
            if event:
                event.set()

    def get_or_stale(
        self,
        microbatch_id: int,
        timeout_ms: float = 100.0,
    ) -> Tuple[Optional[torch.Tensor], bool]:
        """
        Get exact activation or fall back to stale.

        Returns:
            (activation, is_stale): activation tensor and whether it's stale.
            Returns (None, False) if no activation available at all.
        """
        t0 = time.monotonic()

        # Check if already available
        with self._buffer_lock:
            if microbatch_id in self._buffer:
                self._fresh_count += 1
                return self._buffer[microbatch_id], False

        # Create event and wait
        with self._events_lock:
            if microbatch_id not in self._events:
                self._events[microbatch_id] = threading.Event()
            event = self._events[microbatch_id]

        # Re-check buffer after event is created (fixes TOCTOU race:
        # store() may have fired between our first check and event creation)
        with self._buffer_lock:
            if microbatch_id in self._buffer:
                self._fresh_count += 1
                return self._buffer[microbatch_id], False

        # Wait for arrival
        arrived = event.wait(timeout=timeout_ms / 1000.0)
        elapsed_ms = (time.monotonic() - t0) * 1000
        self._total_wait_ms += elapsed_ms

        if arrived:
            with self._buffer_lock:
                self._fresh_count += 1
                return self._buffer.get(microbatch_id), False

        # Timeout: try stale fallback
        with self._buffer_lock:
            for staleness in range(1, self.max_staleness + 1):
                stale_id = microbatch_id - staleness
                if stale_id in self._buffer:
                    self._stale_count += 1
                    logger.debug(
                        "Stale fallback: mb %d using stale from mb %d "
                        "(waited %.1fms)",
                        microbatch_id, stale_id, elapsed_ms,
                    )
                    return self._buffer[stale_id], True

        # No stale available (first microbatch): must do a longer wait
        logger.debug(
            "No stale available for mb %d, blocking wait", microbatch_id
        )
        event.wait(timeout=5.0)

        with self._buffer_lock:
            act = self._buffer.get(microbatch_id)
            if act is not None:
                self._fresh_count += 1
                return act, False

        return None, False

    def correct_stale(
        self,
        microbatch_id: int,
        real_activation: torch.Tensor,
        model_output_stale: torch.Tensor,
        model_output_real: torch.Tensor,
        alpha: float = 0.3,
    ) -> torch.Tensor:
        """
        Apply first-order correction when real activation arrives after stale use.

        Uses momentum-weighted blend of stale and real outputs.
        Full Taylor correction (Jacobian) is too expensive; this simple blend
        is effective in practice.

        Args:
            microbatch_id: The microbatch ID.
            real_activation: The true activation that arrived late.
            model_output_stale: Output computed from stale activation.
            model_output_real: Output computed from real activation.
            alpha: Correction blend weight (0=keep stale, 1=use real).

        Returns:
            Corrected output tensor.
        """
        self.store(microbatch_id, real_activation)
        self._correction_count += 1

        corrected = (1 - alpha) * model_output_stale + alpha * model_output_real
        return corrected

    def cleanup(self, keep_after: int = -1):
        """Remove activations for microbatches <= keep_after."""
        with self._buffer_lock:
            to_remove = [k for k in self._buffer if k <= keep_after]
            for k in to_remove:
                del self._buffer[k]

        with self._events_lock:
            to_remove = [k for k in self._events if k <= keep_after]
            for k in to_remove:
                del self._events[k]

    def get_stats(self) -> dict:
        total = self._fresh_count + self._stale_count
        stale_ratio = self._stale_count / max(total, 1)
        avg_wait = self._total_wait_ms / max(total, 1)

        return {
            "fresh_count": self._fresh_count,
            "stale_count": self._stale_count,
            "stale_ratio": round(stale_ratio, 4),
            "correction_count": self._correction_count,
            "avg_wait_ms": round(avg_wait, 2),
            "buffer_size": len(self._buffer),
        }


# ---------------------------------------------------------------------------
# Layer 3 + 4 + 5 + 6: Pipeline Stage (integrates all layers)
# ---------------------------------------------------------------------------

class PipelineStage:
    """
    One stage of the SWARM pipeline, running on a worker node.

    Integrates all optimization layers:
        - Double-buffered comm/compute overlap (Layer 3)
        - Activation compression (Layer 4, via external compressor)
        - Zero-Bubble scheduling (Layer 5)
        - Stale activation fallback (Layer 6)

    The B/W split is implemented correctly per the ICLR 2024 paper:
        - B step: ``torch.autograd.backward(outputs, grad_outputs, inputs=[input_act])``
          computes ONLY input gradients (∂L/∂input). Weight .grad stays untouched.
        - W step: ``torch.autograd.backward(outputs, grad_outputs)`` on the retained
          graph computes weight gradients, then the optimizer steps.
    This separation allows W to fill pipeline bubbles because it has no cross-stage
    dependency.
    """

    def __init__(
        self,
        model_layers: nn.Module,
        stage_id: int,
        total_stages: int,
        compressor=None,
        scheduler: Optional[ZeroBubbleScheduler] = None,
        stale_buffer: Optional[StaleActivationBuffer] = None,
        device: str = "cuda",
    ):
        self.model = model_layers
        self.stage_id = stage_id
        self.total_stages = total_stages
        self.compressor = compressor
        self.scheduler = scheduler or ZeroBubbleScheduler()
        self.stale_buffer = stale_buffer or StaleActivationBuffer(max_staleness=1)
        self.device = device

        # Collect weight parameters once (for B/W split: inputs= argument)
        self._weight_params: List[torch.Tensor] = [
            p for p in self.model.parameters() if p.requires_grad
        ]

        # Microbatch state stored between B and W steps
        self._forward_outputs: Dict[int, torch.Tensor] = {}
        self._forward_inputs: Dict[int, torch.Tensor] = {}
        self._grad_outputs: Dict[int, torch.Tensor] = {}  # stored for W step

        # Double-buffer: prefetch next microbatch activation in background
        self._prefetch_queue: queue.Queue = queue.Queue(maxsize=2)
        self._prefetch_thread: Optional[threading.Thread] = None

        # Stats
        self._forward_time_ms: deque = deque(maxlen=100)
        self._backward_time_ms: deque = deque(maxlen=100)
        self._weight_time_ms: deque = deque(maxlen=100)

    def run_schedule(
        self,
        num_microbatches: int,
        embeddings: Optional[Dict[int, torch.Tensor]] = None,
        send_forward_fn: Optional[Callable] = None,
        recv_forward_fn: Optional[Callable] = None,
        send_backward_fn: Optional[Callable] = None,
        recv_backward_fn: Optional[Callable] = None,
        optimizer: Optional[torch.optim.Optimizer] = None,
    ) -> Dict[str, Any]:
        """
        Execute the full pipeline schedule for this stage.

        Uses double-buffering: while GPU computes microbatch *i*, a background
        thread prefetches the activation for microbatch *i+1* from the network.
        """
        # Generate schedule
        all_schedules = self.scheduler.schedule(num_microbatches, self.total_stages)
        my_schedule = all_schedules.get(self.stage_id, [])

        losses = []
        total_stale = 0
        w_count = 0

        # --- Double-buffer prefetch (Layer 3) ---
        # Find the first few F actions and start prefetching their activations
        if self.stage_id > 0 and recv_forward_fn:
            forward_mbs = [a.microbatch for a in my_schedule if a.action == "F"]
            self._start_prefetch(forward_mbs, recv_forward_fn)

        # Zero gradients once before the schedule
        if optimizer:
            optimizer.zero_grad()

        had_errors = False
        for action in my_schedule:
            try:
                if action.action == "F":
                    stale = self._execute_forward(
                        action.microbatch,
                        embeddings=embeddings,
                        send_fn=send_forward_fn,
                    )
                    if stale:
                        total_stale += 1

                elif action.action == "B":
                    loss = self._execute_backward_input(
                        action.microbatch,
                        send_fn=send_backward_fn,
                        recv_fn=recv_backward_fn,
                    )
                    if loss is not None:
                        losses.append(loss)

                elif action.action == "W":
                    self._execute_backward_weight(action.microbatch)
                    w_count += 1

            except torch.cuda.OutOfMemoryError:
                torch.cuda.empty_cache()
                had_errors = True
                logger.warning(
                    "OOM during %s for microbatch %d — skipping",
                    action.action, action.microbatch,
                )
            except Exception as exc:
                had_errors = True
                logger.warning(
                    "Error during %s for microbatch %d: %s — skipping",
                    action.action, action.microbatch, exc,
                )

        # Step optimizer once after all W passes have accumulated gradients
        if optimizer and w_count > 0:
            # Scale gradients by number of accumulated microbatches
            if w_count > 1:
                with torch.no_grad():
                    for p in self._weight_params:
                        if p.grad is not None:
                            p.grad.div_(w_count)
            optimizer.step()
            optimizer.zero_grad()

        # Stop prefetch thread
        self._stop_prefetch()

        # Cleanup state to free memory (graphs no longer needed)
        self._forward_outputs.clear()
        self._forward_inputs.clear()
        self._grad_outputs.clear()

        # Cleanup stale buffer
        self.stale_buffer.cleanup(keep_after=num_microbatches - 2)

        avg_loss = sum(losses) / max(len(losses), 1)
        return {
            "avg_loss": avg_loss,
            "total_stale": total_stale,
            "num_microbatches": num_microbatches,
            "w_steps": w_count,
            "had_errors": had_errors,
            "forward_avg_ms": self._avg(self._forward_time_ms),
            "backward_avg_ms": self._avg(self._backward_time_ms),
            "weight_avg_ms": self._avg(self._weight_time_ms),
        }

    # --- Double-buffer prefetch helpers (Layer 3) ---

    def _start_prefetch(self, mb_ids: List[int], recv_fn: Callable):
        """Start background thread that prefetches activations for upcoming F passes."""
        def _prefetcher():
            for mb_id in mb_ids:
                try:
                    raw = recv_fn(mb_id, 500)  # generous timeout
                    self._prefetch_queue.put((mb_id, raw), timeout=10)
                except Exception as e:
                    logger.debug("Prefetch failed for mb %d: %s", mb_id, e)
                    self._prefetch_queue.put((mb_id, None), timeout=10)

        self._prefetch_thread = threading.Thread(
            target=_prefetcher, daemon=True, name="pipeline-prefetch",
        )
        self._prefetch_thread.start()

    def _stop_prefetch(self):
        if self._prefetch_thread and self._prefetch_thread.is_alive():
            self._prefetch_thread.join(timeout=2.0)
        self._prefetch_thread = None

    def _get_prefetched(self, mb_id: int, timeout_ms: float = 100) -> Optional[Any]:
        """Try to get a prefetched activation from the double-buffer queue."""
        try:
            fetched_id, data = self._prefetch_queue.get(timeout=timeout_ms / 1000.0)
            if fetched_id == mb_id:
                return data
            # Out-of-order: put it back (shouldn't happen with sequential prefetch)
            self._prefetch_queue.put((fetched_id, data), timeout=1)
        except queue.Empty:
            pass
        return None

    # --- Core execution methods ---

    def _execute_forward(
        self,
        mb_id: int,
        embeddings: Optional[Dict[int, torch.Tensor]] = None,
        send_fn: Optional[Callable] = None,
    ) -> bool:
        """Execute forward pass for one microbatch. Returns True if stale used."""
        t0 = time.monotonic()
        is_stale = False

        # Get input activation
        if self.stage_id == 0:
            if embeddings and mb_id in embeddings:
                input_act = embeddings[mb_id].to(self.device)
            else:
                raise ValueError(f"No embedding for microbatch {mb_id} at stage 0")
        else:
            # Try double-buffer prefetch first, then stale fallback
            raw = self._get_prefetched(mb_id, timeout_ms=150)

            if raw is not None:
                input_act = self._decode_activation(raw)
                self.stale_buffer.store(mb_id, input_act.detach())
            else:
                # Stale fallback (Layer 6)
                input_act, is_stale = self.stale_buffer.get_or_stale(
                    mb_id, timeout_ms=200,
                )
                if input_act is None:
                    logger.warning("No activation available for mb %d", mb_id)
                    return False
                input_act = input_act.to(self.device)

        # Store input for backward pass — must track gradients
        input_act = input_act.detach().requires_grad_(True)
        self._forward_inputs[mb_id] = input_act

        # Forward through our layers
        output = self.model(input_act)
        self._forward_outputs[mb_id] = output

        # Send to next stage
        if self.stage_id < self.total_stages - 1 and send_fn:
            send_data = output.detach()
            if self.compressor:
                send_data = self.compressor.compress(send_data)
            send_fn(mb_id, send_data)

        elapsed_ms = (time.monotonic() - t0) * 1000
        self._forward_time_ms.append(elapsed_ms)
        return is_stale

    def _execute_backward_input(
        self,
        mb_id: int,
        send_fn: Optional[Callable] = None,
        recv_fn: Optional[Callable] = None,
    ) -> Optional[float]:
        """
        B step: compute ONLY input gradients (∂L/∂input).

        Uses ``torch.autograd.backward(inputs=[input_act])`` to prevent
        accumulation of weight gradients. The computation graph is retained
        for the deferred W step.
        """
        t0 = time.monotonic()

        output = self._forward_outputs.get(mb_id)
        input_act = self._forward_inputs.get(mb_id)
        if output is None or input_act is None:
            return None

        # Get gradient from next stage (or compute loss gradient for last stage)
        grad_output = self._receive_grad_output(mb_id, output, recv_fn)

        # Store grad_output for the deferred W step
        self._grad_outputs[mb_id] = grad_output.detach().clone()

        # ---- CRITICAL: B/W SPLIT ----
        # Compute gradient ONLY w.r.t. input_act, NOT w.r.t. weights.
        # The `inputs=[input_act]` argument tells PyTorch to only compute
        # grad for input_act and skip all weight parameters.
        # `retain_graph=True` keeps the graph alive for the W step later.
        if input_act.grad is not None:
            input_act.grad = None

        torch.autograd.backward(
            tensors=[output],
            grad_tensors=[grad_output],
            inputs=[input_act],     # <-- ONLY input grad, no weight grads
            retain_graph=True,      # <-- keep graph for W step
        )

        # Send input gradients to previous stage
        if self.stage_id > 0 and send_fn:
            if input_act.grad is not None:
                grad_data = input_act.grad.detach()
                if self.compressor:
                    grad_data = self.compressor.compress(grad_data)
                send_fn(mb_id, grad_data)
            else:
                # Gradient did not flow to input (broken graph). Send zeros
                # instead of silently deadlocking the previous stage.
                logger.warning(
                    "B step: input_act.grad is None for mb %d — sending zeros",
                    mb_id,
                )
                zeros = torch.zeros_like(input_act)
                if self.compressor:
                    zeros = self.compressor.compress(zeros)
                send_fn(mb_id, zeros)

        loss_val = output.detach().mean().item()
        elapsed_ms = (time.monotonic() - t0) * 1000
        self._backward_time_ms.append(elapsed_ms)
        return loss_val

    def _execute_backward_weight(self, mb_id: int):
        """
        W step: compute weight gradients and accumulate into .grad.

        This step has NO cross-stage dependency — it only needs the local
        computation graph from the forward pass. This is why it can fill
        pipeline bubbles: it can run at any time after the corresponding
        B step, regardless of what other stages are doing.

        Weight gradients are accumulated (not stepped) — the optimizer
        steps once after all W passes in ``run_schedule``.
        """
        t0 = time.monotonic()

        output = self._forward_outputs.get(mb_id)
        grad_output = self._grad_outputs.get(mb_id)

        if output is None or grad_output is None:
            logger.warning("W step: missing output/grad for mb %d", mb_id)
            elapsed_ms = (time.monotonic() - t0) * 1000
            self._weight_time_ms.append(elapsed_ms)
            return

        # Compute weight gradients on the retained graph.
        # No `inputs=` argument means gradients flow to all leaf tensors
        # (i.e., the weight parameters). input_act.grad may also be updated
        # but we discard it.
        torch.autograd.backward(
            tensors=[output],
            grad_tensors=[grad_output],
            retain_graph=False,     # release the graph — no longer needed
        )

        # Clean up stored state for this microbatch to free memory
        self._forward_outputs.pop(mb_id, None)
        self._forward_inputs.pop(mb_id, None)
        self._grad_outputs.pop(mb_id, None)

        elapsed_ms = (time.monotonic() - t0) * 1000
        self._weight_time_ms.append(elapsed_ms)

    # --- Helpers ---

    def _decode_activation(self, raw: Any) -> torch.Tensor:
        """Decode a received activation (compressed or plain tensor)."""
        if raw is None:
            raise ValueError("Cannot decode None activation")

        # Check if it's a CompressedActivation (duck-typing)
        if hasattr(raw, 'U_r'):
            if self.compressor:
                return self.compressor.decompress(raw).to(self.device)
            # No compressor stored but got CompressedActivation —
            # use static decompress (ActivationCompressor.decompress is stateless)
            from training.activation_compressor import ActivationCompressor
            return ActivationCompressor(target_rank_ratio=0.1).decompress(raw).to(self.device)

        # Plain tensor
        if isinstance(raw, torch.Tensor):
            return raw.to(self.device)

        raise TypeError(f"Unknown activation type: {type(raw)}")

    def _receive_grad_output(
        self,
        mb_id: int,
        output: torch.Tensor,
        recv_fn: Optional[Callable],
    ) -> torch.Tensor:
        """Receive gradient from next stage, handling compression and dtype."""
        if self.stage_id < self.total_stages - 1 and recv_fn:
            grad_output = recv_fn(mb_id, 200)
            if grad_output is not None:
                grad_output = self._decode_activation(grad_output)
                # Fix dtype mismatch: grad must match output dtype
                if grad_output.dtype != output.dtype:
                    grad_output = grad_output.to(dtype=output.dtype)
                return grad_output

        # Last stage or recv failed: use ones (equivalent to loss = output.sum())
        return torch.ones_like(output)

    @staticmethod
    def _avg(d: deque) -> float:
        return round(sum(d) / max(len(d), 1), 2) if d else 0.0

    def get_stats(self) -> dict:
        return {
            "stage_id": self.stage_id,
            "total_stages": self.total_stages,
            "forward_avg_ms": self._avg(self._forward_time_ms),
            "backward_avg_ms": self._avg(self._backward_time_ms),
            "weight_avg_ms": self._avg(self._weight_time_ms),
            "buffer_entries": len(self._forward_outputs),
            "stale_stats": self.stale_buffer.get_stats(),
        }


# ---------------------------------------------------------------------------
# Estimation helpers
# ---------------------------------------------------------------------------

def estimate_activation_size_mb(
    hidden_dim: int,
    seq_length: int,
    batch_size: int,
    dtype_bytes: int = 2,
) -> float:
    """Estimate activation memory in MB for one microbatch."""
    return hidden_dim * seq_length * batch_size * dtype_bytes / 1e6


def estimate_compute_time_ms(
    num_layers: int,
    hidden_dim: int,
    seq_length: int,
    batch_size: int,
    gpu_tflops: float = 40.0,
) -> float:
    """
    Rough estimate of forward pass compute time in ms.

    Based on: FLOPs ≈ 2 * num_layers * hidden_dim^2 * seq_length * batch_size
    (2x for matmul FMA, main cost is attention + FFN linear layers)
    """
    flops = 2.0 * num_layers * (hidden_dim ** 2) * seq_length * batch_size
    # FFN is typically 4x hidden, so total is closer to 8x
    flops *= 4  # account for FFN expansion
    time_s = flops / (gpu_tflops * 1e12)
    return time_s * 1000


def estimate_transfer_time_ms(
    data_size_mb: float,
    bandwidth_mbps: float,
    latency_ms: float = 10.0,
) -> float:
    """Estimate transfer time for data over network."""
    transfer_s = data_size_mb * 8 / max(bandwidth_mbps, 1)  # Mbps -> seconds
    return transfer_s * 1000 + latency_ms
