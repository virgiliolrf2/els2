"""
Elysium SwarmAllocator — Intelligent Dynamic Worker Role Allocation

Runs as a daemon thread on the master, monitoring demand signals from:
- Training queue (Scheduler/TaskQueue)
- Inference mesh (InferenceMesh request rate)
- Regional aggregation needs (HierarchicalAggregator)
- Validation requirements (Byzantine detection)
- Preprocessing backlog (dataset tokenization)

Every cycle_interval_s seconds, it computes an optimal allocation of workers
across 7 roles and communicates transitions via heartbeat response.

Roles: TRAINER, INFERENCE, AGGREGATOR, PIPELINE_STAGE, VALIDATOR, PREPROCESSOR, STANDBY
"""

import time
import json
import math
import threading
import logging
from enum import Enum
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Set, Tuple, Any
from collections import defaultdict

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# Enums & Data Structures
# ═══════════════════════════════════════════════════════════════════════════════

class WorkerRole(str, Enum):
    TRAINER = "trainer"
    INFERENCE = "inference"
    AGGREGATOR = "aggregator"
    PIPELINE_STAGE = "pipeline_stage"
    VALIDATOR = "validator"
    PREPROCESSOR = "preprocessor"
    STANDBY = "standby"


class TransitionState(str, Enum):
    STABLE = "stable"
    DRAINING = "draining"
    PRELOADING = "preloading"
    TRANSITIONING = "transitioning"


@dataclass
class AllocatorConfig:
    """Tunable parameters for the SwarmAllocator."""
    cycle_interval_s: float = 10.0
    min_trainers_per_job: int = 1
    min_inference_per_model: int = 1
    validator_ratio: float = 0.05
    aggregator_threshold: int = 3       # Min trainers in a region to warrant an aggregator
    target_utilization: float = 0.90
    idle_threshold_s: float = 30.0
    hysteresis_s: float = 60.0          # Min time between role changes for same worker
    churn_ceiling: float = 0.15         # Max fraction of swarm that changes role per cycle
    transition_lambda: float = 0.3      # Weight of transition cost in solver
    demand_ema_alpha: float = 0.3       # EMA smoothing for inference request rate


@dataclass
class DemandSignal:
    """Demand signal for a single role."""
    raw: float = 0.0                    # Raw demand score
    weighted: float = 0.0              # Priority-weighted demand
    min_required: int = 0              # Hard minimum workers needed
    estimated_needed: int = 0          # Estimated optimal count


@dataclass
class WorkerAllocation:
    """Tracks the current and target role for a single worker."""
    worker_id: str
    current_role: WorkerRole = WorkerRole.STANDBY
    assigned_role: WorkerRole = WorkerRole.STANDBY
    transition_state: TransitionState = TransitionState.STABLE
    fitness_scores: Dict[str, float] = field(default_factory=dict)
    last_assignment_ts: float = 0.0
    drain_deadline: float = 0.0
    idle_since: Optional[float] = None
    preload_instructions: Dict[str, Any] = field(default_factory=dict)

    # Worker hardware cache (from heartbeat)
    compute_score: float = 0.0
    vram_mb: int = 0
    tflops: float = 0.0
    device_type: str = "cpu"
    cpu_cores: int = 1
    ram_mb: int = 4096
    trust_score: float = 0.5
    tee_attested: bool = False
    region: str = "GLOBAL"
    rtt_ms: float = 100.0
    energy_cost: float = 0.5
    gpu_utilization: float = 0.0
    tokens_per_sec: float = 0.0
    steps_per_sec: float = 0.0


@dataclass
class RoleTransition:
    """A planned role change for a worker."""
    worker_id: str
    old_role: WorkerRole
    new_role: WorkerRole
    reason: str = ""
    fitness_gain: float = 0.0


# Drain deadlines per role (seconds)
DRAIN_DEADLINES = {
    WorkerRole.TRAINER: 30.0,
    WorkerRole.INFERENCE: 60.0,
    WorkerRole.AGGREGATOR: 10.0,
    WorkerRole.PIPELINE_STAGE: 120.0,
    WorkerRole.VALIDATOR: 5.0,
    WorkerRole.PREPROCESSOR: 5.0,
    WorkerRole.STANDBY: 0.0,
}

# Transition cost matrix: (from_role, to_role) -> cost [0, 1]
TRANSITION_COSTS = defaultdict(lambda: 0.5)
TRANSITION_COSTS.update({
    (WorkerRole.STANDBY, WorkerRole.TRAINER): 0.1,
    (WorkerRole.STANDBY, WorkerRole.INFERENCE): 0.3,
    (WorkerRole.STANDBY, WorkerRole.AGGREGATOR): 0.1,
    (WorkerRole.STANDBY, WorkerRole.VALIDATOR): 0.05,
    (WorkerRole.STANDBY, WorkerRole.PREPROCESSOR): 0.05,
    (WorkerRole.TRAINER, WorkerRole.INFERENCE): 0.8,
    (WorkerRole.INFERENCE, WorkerRole.TRAINER): 0.8,
    (WorkerRole.TRAINER, WorkerRole.VALIDATOR): 0.3,
    (WorkerRole.TRAINER, WorkerRole.AGGREGATOR): 0.3,
    (WorkerRole.INFERENCE, WorkerRole.AGGREGATOR): 0.4,
    (WorkerRole.AGGREGATOR, WorkerRole.TRAINER): 0.3,
    (WorkerRole.VALIDATOR, WorkerRole.TRAINER): 0.2,
    (WorkerRole.PREPROCESSOR, WorkerRole.TRAINER): 0.2,
    (WorkerRole.PIPELINE_STAGE, WorkerRole.TRAINER): 1.0,
    (WorkerRole.PIPELINE_STAGE, WorkerRole.INFERENCE): 1.0,
})
# Same-role = 0
for role in WorkerRole:
    TRANSITION_COSTS[(role, role)] = 0.0

# Role priority for solver (higher = assigned first)
ROLE_PRIORITY = {
    WorkerRole.TRAINER: 100,
    WorkerRole.INFERENCE: 90,
    WorkerRole.PIPELINE_STAGE: 85,
    WorkerRole.AGGREGATOR: 70,
    WorkerRole.VALIDATOR: 60,
    WorkerRole.PREPROCESSOR: 40,
}


# ═══════════════════════════════════════════════════════════════════════════════
# Demand Collector
# ═══════════════════════════════════════════════════════════════════════════════

class DemandCollector:
    """Reads demand signals from existing master subsystems."""

    def __init__(self, scheduler=None, inference_mesh=None, db=None, config: AllocatorConfig = None):
        self._scheduler = scheduler
        self._mesh = inference_mesh
        self._db = db
        self._config = config or AllocatorConfig()
        self._inference_rate_ema = 0.0
        self._last_inference_count = 0
        self._last_inference_ts = time.time()

    def update_inference_rate(self, total_requests: int):
        """Call periodically to update inference EMA. total_requests = cumulative counter."""
        now = time.time()
        dt = now - self._last_inference_ts
        if dt > 0:
            rate = (total_requests - self._last_inference_count) / dt
            alpha = self._config.demand_ema_alpha
            self._inference_rate_ema = alpha * rate + (1 - alpha) * self._inference_rate_ema
        self._last_inference_count = total_requests
        self._last_inference_ts = now

    def collect(self, current_allocations: Dict[str, WorkerAllocation]) -> Dict[WorkerRole, DemandSignal]:
        """Collect all demand signals. Thread-safe reads from shared state."""
        trainer_count = sum(1 for a in current_allocations.values() if a.current_role == WorkerRole.TRAINER)
        return {
            WorkerRole.TRAINER: self._training_demand(),
            WorkerRole.INFERENCE: self._inference_demand(),
            WorkerRole.AGGREGATOR: self._aggregation_demand(current_allocations),
            WorkerRole.VALIDATOR: self._validation_demand(trainer_count),
            WorkerRole.PREPROCESSOR: self._preprocessing_demand(),
        }

    def _training_demand(self) -> DemandSignal:
        if not self._scheduler:
            return DemandSignal()
        try:
            active_queues = getattr(self._scheduler, 'active_queues', {})
            job_priorities = getattr(self._scheduler, 'job_priorities', {})

            total_pending = 0
            priority_weighted = 0.0
            active_jobs = 0

            for jid, queue in active_queues.items():
                remaining = queue.remaining() if hasattr(queue, 'remaining') else 0
                if remaining > 0:
                    active_jobs += 1
                    total_pending += remaining
                    priority = job_priorities.get(jid, 10)
                    priority_weighted += remaining * priority / 1000.0

            min_required = max(active_jobs * self._config.min_trainers_per_job, 1 if total_pending > 0 else 0)
            estimated = max(min_required, min(total_pending // 10, 50))

            return DemandSignal(
                raw=total_pending,
                weighted=priority_weighted,
                min_required=min_required,
                estimated_needed=estimated,
            )
        except Exception as e:
            logger.warning(f"Training demand collection failed: {e}")
            return DemandSignal()

    def _inference_demand(self) -> DemandSignal:
        if not self._mesh:
            return DemandSignal()
        try:
            active_requests = sum(getattr(self._mesh, '_active_requests', {}).values())
            model_workers = getattr(self._mesh, '_model_workers', {})
            deployed_models = len([m for m, ws in model_workers.items() if ws])

            # Combine active requests + predicted rate
            demand_raw = active_requests + self._inference_rate_ema * 10
            min_required = deployed_models * self._config.min_inference_per_model

            # Scale: 1 worker per ~5 concurrent requests
            estimated = max(min_required, math.ceil(demand_raw / 5))

            return DemandSignal(
                raw=demand_raw,
                weighted=demand_raw * 1.5,  # Inference is latency-sensitive
                min_required=min_required,
                estimated_needed=estimated,
            )
        except Exception as e:
            logger.warning(f"Inference demand collection failed: {e}")
            return DemandSignal()

    def _aggregation_demand(self, allocations: Dict[str, WorkerAllocation]) -> DemandSignal:
        """1 aggregator per region with >= threshold trainers."""
        trainers_per_region: Dict[str, int] = defaultdict(int)
        aggregators_per_region: Dict[str, int] = defaultdict(int)

        for alloc in allocations.values():
            if alloc.current_role == WorkerRole.TRAINER:
                trainers_per_region[alloc.region] += 1
            elif alloc.current_role == WorkerRole.AGGREGATOR:
                aggregators_per_region[alloc.region] += 1

        regions_needing = 0
        for region, count in trainers_per_region.items():
            if count >= self._config.aggregator_threshold and aggregators_per_region.get(region, 0) == 0:
                regions_needing += 1

        return DemandSignal(
            raw=float(regions_needing),
            weighted=float(regions_needing) * 2.0,
            min_required=regions_needing,
            estimated_needed=regions_needing,
        )

    def _validation_demand(self, trainer_count: int) -> DemandSignal:
        required = max(1, math.ceil(trainer_count * self._config.validator_ratio))
        if trainer_count == 0:
            required = 0
        return DemandSignal(
            raw=float(required),
            weighted=float(required),
            min_required=required,
            estimated_needed=required,
        )

    def _preprocessing_demand(self) -> DemandSignal:
        # Check for pending preprocessing tasks in DB
        pending = 0
        if self._db:
            try:
                with self._db.get_cursor() as cur:
                    cur.execute(self._db._fix_query(
                        "SELECT COUNT(*) as cnt FROM client_jobs WHERE status IN ('PENDING', 'QUEUED') AND progress = 0"
                    ))
                    row = cur.fetchone()
                    if row:
                        pending = row['cnt'] if isinstance(row, dict) else row[0]
            except Exception:
                pass

        needed = min(pending, 3)  # Max 3 preprocessors
        return DemandSignal(
            raw=float(pending),
            weighted=float(pending) * 0.5,
            min_required=0,
            estimated_needed=needed,
        )


# ═══════════════════════════════════════════════════════════════════════════════
# Fitness Scorer
# ═══════════════════════════════════════════════════════════════════════════════

class FitnessScorer:
    """Computes fitness score [0,1] for each (worker, role) pair."""

    @staticmethod
    def _norm(value: float, max_val: float) -> float:
        """Normalize to [0, 1]."""
        if max_val <= 0:
            return 0.0
        return min(1.0, max(0.0, value / max_val))

    def compute(self, alloc: WorkerAllocation, all_allocs: Dict[str, WorkerAllocation]) -> Dict[str, float]:
        """Compute fitness scores for all roles."""
        # Compute normalization maxes from the swarm
        max_compute = max((a.compute_score for a in all_allocs.values()), default=1.0) or 1.0
        max_vram = max((a.vram_mb for a in all_allocs.values()), default=1) or 1
        max_tflops = max((a.tflops for a in all_allocs.values()), default=1.0) or 1.0
        max_tps = max((a.tokens_per_sec for a in all_allocs.values()), default=1.0) or 1.0
        max_sps = max((a.steps_per_sec for a in all_allocs.values()), default=1.0) or 1.0
        max_cpu = max((a.cpu_cores for a in all_allocs.values()), default=1) or 1
        max_ram = max((a.ram_mb for a in all_allocs.values()), default=1) or 1
        max_rtt = max((a.rtt_ms for a in all_allocs.values()), default=1.0) or 1.0

        n = self._norm
        cs = n(alloc.compute_score, max_compute)
        vram = n(alloc.vram_mb, max_vram)
        tflops = n(alloc.tflops, max_tflops)
        tps = n(alloc.tokens_per_sec, max_tps)
        sps = n(alloc.steps_per_sec, max_sps)
        cpu = n(alloc.cpu_cores, max_cpu)
        ram = n(alloc.ram_mb, max_ram)
        latency = 1.0 - n(alloc.rtt_ms, max_rtt)  # Lower is better
        energy = 1.0 - alloc.energy_cost            # Lower is better
        trust = alloc.trust_score
        tee = 1.0 if alloc.tee_attested else 0.0
        uptime = 0.8  # Placeholder, could compute from last_seen history

        return {
            WorkerRole.TRAINER.value:        0.40 * cs + 0.30 * vram + 0.15 * sps + 0.15 * energy,
            WorkerRole.INFERENCE.value:      0.35 * tps + 0.30 * vram + 0.20 * latency + 0.15 * (1 - alloc.gpu_utilization),
            WorkerRole.AGGREGATOR.value:     0.40 * latency + 0.25 * cs + 0.20 * uptime + 0.15 * energy,
            WorkerRole.PIPELINE_STAGE.value: 0.50 * vram + 0.30 * tflops + 0.20 * cs,
            WorkerRole.VALIDATOR.value:      0.40 * trust + 0.25 * tee + 0.20 * cs + 0.15 * uptime,
            WorkerRole.PREPROCESSOR.value:   0.50 * cpu + 0.30 * ram + 0.20 * (1.0 - cs),  # Preserve strong GPUs
            WorkerRole.STANDBY.value:        0.0,
        }


# ═══════════════════════════════════════════════════════════════════════════════
# Greedy Solver
# ═══════════════════════════════════════════════════════════════════════════════

class AllocationSolver:
    """Greedy solver that assigns workers to roles by priority-ordered demand."""

    def __init__(self, config: AllocatorConfig):
        self.config = config
        self.scorer = FitnessScorer()

    def solve(
        self,
        allocations: Dict[str, WorkerAllocation],
        demands: Dict[WorkerRole, DemandSignal],
    ) -> List[RoleTransition]:
        """Produce a list of role transitions that minimizes demand gaps."""
        if not allocations:
            return []

        # 1. Compute fitness matrix
        fitness: Dict[str, Dict[str, float]] = {}
        for wid, alloc in allocations.items():
            fitness[wid] = self.scorer.compute(alloc, allocations)

        # 2. Sort roles by priority
        roles_by_priority = sorted(
            [r for r in WorkerRole if r != WorkerRole.STANDBY and r in demands],
            key=lambda r: ROLE_PRIORITY.get(r, 0),
            reverse=True,
        )

        # 3. Greedy assignment
        assigned: Dict[str, WorkerRole] = {}
        unassigned: Set[str] = set(allocations.keys())

        # First: keep workers that are mid-transition — don't reassign them
        for wid, alloc in allocations.items():
            if alloc.transition_state != TransitionState.STABLE:
                assigned[wid] = alloc.assigned_role
                unassigned.discard(wid)

        for role in roles_by_priority:
            demand = demands[role]
            needed = max(demand.min_required, demand.estimated_needed)
            already = sum(1 for r in assigned.values() if r == role)
            deficit = needed - already

            if deficit > 0 and unassigned:
                # Sort candidates by fitness - lambda * transition_cost
                candidates = sorted(
                    unassigned,
                    key=lambda wid: (
                        fitness[wid].get(role.value, 0)
                        - self.config.transition_lambda * TRANSITION_COSTS.get(
                            (allocations[wid].current_role, role), 0.5
                        )
                    ),
                    reverse=True,
                )
                for wid in candidates[:deficit]:
                    assigned[wid] = role
                    unassigned.discard(wid)

        # 4. Remaining workers → STANDBY
        for wid in unassigned:
            assigned[wid] = WorkerRole.STANDBY

        # 5. Determine transitions (respecting hysteresis)
        now = time.time()
        transitions: List[RoleTransition] = []
        for wid, new_role in assigned.items():
            alloc = allocations[wid]
            if new_role != alloc.current_role and alloc.transition_state == TransitionState.STABLE:
                time_since_last = now - alloc.last_assignment_ts
                if time_since_last >= self.config.hysteresis_s:
                    gain = fitness[wid].get(new_role.value, 0) - fitness[wid].get(alloc.current_role.value, 0)
                    transitions.append(RoleTransition(
                        worker_id=wid,
                        old_role=alloc.current_role,
                        new_role=new_role,
                        reason=f"demand: {new_role.value}",
                        fitness_gain=gain,
                    ))

        # 6. Enforce churn ceiling
        max_transitions = max(1, int(len(allocations) * self.config.churn_ceiling))
        if len(transitions) > max_transitions:
            transitions.sort(key=lambda t: t.fitness_gain, reverse=True)
            transitions = transitions[:max_transitions]

        return transitions


# ═══════════════════════════════════════════════════════════════════════════════
# SwarmAllocator (Main Class)
# ═══════════════════════════════════════════════════════════════════════════════

class SwarmAllocator:
    """
    Central brain for dynamic worker role allocation.

    Runs as a daemon thread on the master. Every cycle_interval_s:
    1. Collects demand signals from Scheduler, InferenceMesh, etc.
    2. Computes fitness matrix for all online workers x 7 roles
    3. Solves optimal allocation via greedy solver
    4. Schedules transitions for workers whose role changed
    5. Persists snapshots to DB for dashboard analytics
    """

    def __init__(
        self,
        scheduler=None,
        inference_mesh=None,
        gravity_engine=None,
        geo_router=None,
        db=None,
        config: AllocatorConfig = None,
        log_fn=None,
    ):
        self.config = config or AllocatorConfig()
        self._scheduler = scheduler
        self._mesh = inference_mesh
        self._gravity = gravity_engine
        self._geo = geo_router
        self._db = db
        self._log = log_fn or (lambda msg, **kw: logger.info(msg))

        self.allocations: Dict[str, WorkerAllocation] = {}
        self._lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._cycle_count = 0
        self._total_inference_requests = 0

        self.demand_collector = DemandCollector(
            scheduler=scheduler,
            inference_mesh=inference_mesh,
            db=db,
            config=self.config,
        )
        self.solver = AllocationSolver(self.config)

        # Stats for dashboard
        self._last_demands: Dict[str, DemandSignal] = {}
        self._last_transitions: List[RoleTransition] = []
        self._last_cycle_ts = 0.0
        self._utilization = 0.0

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def start(self):
        """Start the allocator daemon thread."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="SwarmAllocator")
        self._thread.start()
        self._log("🧠 SwarmAllocator started (cycle: {:.0f}s)".format(self.config.cycle_interval_s))

    def stop(self):
        """Stop the allocator."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=self.config.cycle_interval_s + 2)
        self._log("🧠 SwarmAllocator stopped")

    def _run_loop(self):
        """Main daemon loop."""
        while self._running:
            try:
                self._cycle()
            except Exception as e:
                logger.error(f"SwarmAllocator cycle error: {e}", exc_info=True)
            time.sleep(self.config.cycle_interval_s)

    # ── Core Cycle ─────────────────────────────────────────────────────────────

    def _cycle(self):
        """One allocation cycle: collect → solve → apply → persist."""
        with self._lock:
            self._cycle_count += 1

            # Update inference rate EMA
            if self._mesh:
                total = sum(getattr(self._mesh, '_active_requests', {}).values())
                self.demand_collector.update_inference_rate(self._total_inference_requests + total)

            # 1. Collect demand signals
            demands = self.demand_collector.collect(self.allocations)
            self._last_demands = {r.value: d for r, d in demands.items()}

            # 2. Solve allocation
            transitions = self.solver.solve(self.allocations, demands)

            # 3. Apply transitions
            for t in transitions:
                self._apply_transition(t)

            self._last_transitions = transitions

            # 4. Advance FSM for workers in transition
            self._tick_transitions()

            # 5. Compute utilization
            total = len(self.allocations)
            active = sum(1 for a in self.allocations.values() if a.current_role != WorkerRole.STANDBY)
            self._utilization = active / total if total > 0 else 0.0

            # 6. Persist snapshot to DB (every 6 cycles = ~60s)
            if self._cycle_count % 6 == 0:
                self._persist_snapshot(demands)

            self._last_cycle_ts = time.time()

            if transitions:
                roles_summary = defaultdict(int)
                for a in self.allocations.values():
                    roles_summary[a.current_role.value] += 1
                self._log(
                    f"🧠 Allocation cycle #{self._cycle_count}: "
                    f"{len(transitions)} transitions, "
                    f"utilization={self._utilization:.0%}, "
                    f"roles={dict(roles_summary)}"
                )

    def _apply_transition(self, t: RoleTransition):
        """Start a role transition for a worker."""
        alloc = self.allocations.get(t.worker_id)
        if not alloc:
            return
        alloc.assigned_role = t.new_role
        alloc.transition_state = TransitionState.DRAINING
        alloc.drain_deadline = time.time() + DRAIN_DEADLINES.get(alloc.current_role, 30.0)
        alloc.last_assignment_ts = time.time()

        # Set preload instructions based on target role
        alloc.preload_instructions = self._get_preload_instructions(t.new_role, alloc)

        self._log(
            f"  → {t.worker_id[:8]}... : {t.old_role.value} → {t.new_role.value} "
            f"(gain={t.fitness_gain:.3f}, reason={t.reason})"
        )

        # Record in DB history
        self._record_transition(t)

    def _get_preload_instructions(self, role: WorkerRole, alloc: WorkerAllocation) -> Dict[str, Any]:
        """Generate preload instructions for the target role."""
        if role == WorkerRole.INFERENCE and self._mesh:
            # Find a model that needs serving
            model_workers = getattr(self._mesh, '_model_workers', {})
            for model_id, workers in model_workers.items():
                if len(workers) < self.config.min_inference_per_model:
                    return {"model_id": model_id}
            # Default: serve any available model
            if model_workers:
                return {"model_id": next(iter(model_workers))}
        elif role == WorkerRole.TRAINER and self._scheduler:
            active_queues = getattr(self._scheduler, 'active_queues', {})
            for jid, q in active_queues.items():
                if hasattr(q, 'remaining') and q.remaining() > 0:
                    return {"job_id": jid}
        elif role == WorkerRole.AGGREGATOR:
            return {"region_key": alloc.region}
        return {}

    def _tick_transitions(self):
        """Advance FSM state for workers currently in transition."""
        now = time.time()
        for alloc in self.allocations.values():
            if alloc.transition_state == TransitionState.DRAINING:
                if now > alloc.drain_deadline:
                    alloc.transition_state = TransitionState.PRELOADING
            # PRELOADING → TRANSITIONING is driven by node's preload_complete in heartbeat
            # TRANSITIONING → STABLE is driven by node's transition_ack in heartbeat

    # ── Worker Telemetry ───────────────────────────────────────────────────────

    def update_worker(self, worker_id: str, heartbeat: dict):
        """Called from heartbeat handler to update worker state."""
        with self._lock:
            alloc = self.allocations.get(worker_id)
            if not alloc:
                # New worker — default to STANDBY, solver will assign next cycle
                alloc = WorkerAllocation(worker_id=worker_id)
                self.allocations[worker_id] = alloc

            # Update hardware & telemetry from heartbeat
            hw = heartbeat.get('hardware', {})
            alloc.compute_score = hw.get('compute_score', alloc.compute_score)
            alloc.vram_mb = hw.get('vram_mb', alloc.vram_mb)
            alloc.tflops = hw.get('estimated_tflops', alloc.tflops)
            alloc.device_type = hw.get('device_type', alloc.device_type)
            alloc.cpu_cores = hw.get('cpu_cores', alloc.cpu_cores)
            alloc.ram_mb = hw.get('ram_mb', alloc.ram_mb)
            alloc.region = hw.get('region', alloc.region) or "GLOBAL"

            # Telemetry
            alloc.gpu_utilization = heartbeat.get('gpu_utilization', alloc.gpu_utilization)
            alloc.tokens_per_sec = heartbeat.get('inference_capacity', alloc.tokens_per_sec)
            step_dur = heartbeat.get('step_duration_ms', 0)
            if step_dur > 0:
                alloc.steps_per_sec = 1000.0 / step_dur

            # Trust & TEE
            alloc.trust_score = heartbeat.get('trust_score', alloc.trust_score)
            alloc.tee_attested = heartbeat.get('tee_attested', alloc.tee_attested)

            # Energy cost from GeoRouter
            if self._geo:
                try:
                    geo_profile = self._geo.get_worker_profile(worker_id)
                    if geo_profile:
                        alloc.rtt_ms = getattr(geo_profile, 'rtt_ms', alloc.rtt_ms)
                        alloc.energy_cost = getattr(geo_profile, 'energy_cost_score', alloc.energy_cost)
                except Exception:
                    pass

            # Process node's reported role state
            reported_role = heartbeat.get('current_role')
            if reported_role:
                try:
                    alloc.current_role = WorkerRole(reported_role)
                except ValueError:
                    pass

            # Process transition acknowledgments
            transition_ack = heartbeat.get('transition_ack')
            preload_complete = heartbeat.get('preload_complete', False)

            if alloc.transition_state == TransitionState.PRELOADING and preload_complete:
                alloc.transition_state = TransitionState.TRANSITIONING
                # Notify subsystems
                self._notify_subsystems(alloc)

            if alloc.transition_state == TransitionState.TRANSITIONING and transition_ack == "stable":
                alloc.current_role = alloc.assigned_role
                alloc.transition_state = TransitionState.STABLE

            # Idle tracking
            idle_since = heartbeat.get('idle_since')
            alloc.idle_since = idle_since

    def remove_worker(self, worker_id: str):
        """Remove a worker that went offline."""
        with self._lock:
            alloc = self.allocations.pop(worker_id, None)
            if alloc:
                self._log(f"🧠 Worker {worker_id[:8]}... removed (was {alloc.current_role.value})")

    # ── Subsystem Notifications ────────────────────────────────────────────────

    def _notify_subsystems(self, alloc: WorkerAllocation):
        """Notify InferenceMesh, Coordinator, etc. about role changes."""
        # Unregister from old role's subsystem
        if alloc.current_role == WorkerRole.INFERENCE and self._mesh:
            try:
                if hasattr(self._mesh, 'unregister_worker'):
                    self._mesh.unregister_worker(alloc.worker_id)
            except Exception as e:
                logger.warning(f"Failed to unregister inference worker: {e}")

        # Register in new role's subsystem
        if alloc.assigned_role == WorkerRole.INFERENCE and self._mesh:
            try:
                model_id = alloc.preload_instructions.get('model_id', '')
                # Will be fully registered when node starts inference server
                self._log(f"  ⚡ {alloc.worker_id[:8]}... → inference server (model: {model_id})")
            except Exception as e:
                logger.warning(f"Failed to register inference worker: {e}")

    # ── Heartbeat Response ─────────────────────────────────────────────────────

    def get_role_assignment(self, worker_id: str) -> Optional[dict]:
        """Get role assignment for inclusion in heartbeat response."""
        with self._lock:
            alloc = self.allocations.get(worker_id)
            if not alloc:
                return None

            return {
                "assigned_role": alloc.assigned_role.value,
                "transition_state": alloc.transition_state.value,
                "drain_deadline": alloc.drain_deadline,
                "preload_instructions": alloc.preload_instructions,
            }

    # ── Dashboard API ──────────────────────────────────────────────────────────

    def get_allocation_overview(self) -> dict:
        """Summary for GET /api/swarm/allocation."""
        with self._lock:
            role_counts = defaultdict(int)
            for alloc in self.allocations.values():
                role_counts[alloc.current_role.value] += 1

            demand_summary = {}
            for role_key, signal in self._last_demands.items():
                demand_summary[role_key] = {
                    "raw": signal.raw,
                    "weighted": signal.weighted,
                    "min_required": signal.min_required,
                    "estimated_needed": signal.estimated_needed,
                }

            return {
                "total_workers": len(self.allocations),
                "utilization": round(self._utilization, 3),
                "role_distribution": dict(role_counts),
                "demand_signals": demand_summary,
                "cycle_count": self._cycle_count,
                "last_cycle_ts": self._last_cycle_ts,
                "config": asdict(self.config),
            }

    def get_worker_allocations(self) -> list:
        """Per-worker details for GET /api/swarm/allocation/workers."""
        with self._lock:
            result = []
            for wid, alloc in self.allocations.items():
                result.append({
                    "worker_id": wid,
                    "current_role": alloc.current_role.value,
                    "assigned_role": alloc.assigned_role.value,
                    "transition_state": alloc.transition_state.value,
                    "fitness_scores": alloc.fitness_scores,
                    "compute_score": alloc.compute_score,
                    "vram_mb": alloc.vram_mb,
                    "device_type": alloc.device_type,
                    "region": alloc.region,
                    "gpu_utilization": alloc.gpu_utilization,
                    "idle_since": alloc.idle_since,
                })
            return result

    def get_transition_history(self, limit: int = 50) -> list:
        """Recent transitions for GET /api/swarm/allocation/history."""
        if not self._db:
            return []
        try:
            with self._db.get_cursor() as cur:
                cur.execute(self._db._fix_query(
                    "SELECT worker_id, old_role, new_role, reason, timestamp "
                    "FROM allocation_history ORDER BY timestamp DESC LIMIT %s"
                ), (limit,))
                rows = cur.fetchall()
                return [dict(r) if isinstance(r, dict) else {
                    "worker_id": r[0], "old_role": r[1], "new_role": r[2],
                    "reason": r[3], "timestamp": r[4]
                } for r in rows]
        except Exception:
            return []

    def override_worker_role(self, worker_id: str, role: str) -> bool:
        """Admin override for POST /api/swarm/allocation/override."""
        with self._lock:
            alloc = self.allocations.get(worker_id)
            if not alloc:
                return False
            try:
                new_role = WorkerRole(role)
            except ValueError:
                return False
            # Force immediate transition
            alloc.assigned_role = new_role
            alloc.transition_state = TransitionState.DRAINING
            alloc.drain_deadline = time.time() + DRAIN_DEADLINES.get(alloc.current_role, 10.0)
            alloc.last_assignment_ts = time.time()
            alloc.preload_instructions = self._get_preload_instructions(new_role, alloc)
            self._record_transition(RoleTransition(worker_id, alloc.current_role, new_role, "admin_override"))
            return True

    def update_config(self, updates: dict) -> dict:
        """Update config for POST /api/swarm/allocation/config."""
        for key, value in updates.items():
            if hasattr(self.config, key):
                setattr(self.config, key, type(getattr(self.config, key))(value))
        return asdict(self.config)

    # ── Persistence ────────────────────────────────────────────────────────────

    def _record_transition(self, t: RoleTransition):
        """Record a transition to the allocation_history table."""
        if not self._db:
            return
        try:
            with self._db.get_cursor(commit=True) as cur:
                cur.execute(self._db._fix_query(
                    "INSERT INTO allocation_history (worker_id, old_role, new_role, reason, timestamp) "
                    "VALUES (%s, %s, %s, %s, %s)"
                ), (t.worker_id, t.old_role.value, t.new_role.value, t.reason, time.time()))
        except Exception as e:
            logger.warning(f"Failed to record transition: {e}")

    def _persist_snapshot(self, demands: Dict[WorkerRole, DemandSignal]):
        """Persist demand snapshot for dashboard time-series."""
        if not self._db:
            return
        try:
            with self._db.get_cursor(commit=True) as cur:
                cur.execute(self._db._fix_query(
                    "INSERT INTO demand_snapshots "
                    "(timestamp, training_demand, inference_demand, aggregation_demand, "
                    "validation_demand, preprocessing_demand, total_workers, utilization) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
                ), (
                    time.time(),
                    demands.get(WorkerRole.TRAINER, DemandSignal()).raw,
                    demands.get(WorkerRole.INFERENCE, DemandSignal()).raw,
                    demands.get(WorkerRole.AGGREGATOR, DemandSignal()).raw,
                    demands.get(WorkerRole.VALIDATOR, DemandSignal()).raw,
                    demands.get(WorkerRole.PREPROCESSOR, DemandSignal()).raw,
                    len(self.allocations),
                    self._utilization,
                ))
        except Exception as e:
            logger.warning(f"Failed to persist demand snapshot: {e}")
