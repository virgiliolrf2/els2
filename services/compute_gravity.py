"""
Gravitational Compute Engine — Proportional workload distribution by device power.

The core insight: a worker's "gravitational mass" determines how much work it attracts.
Mass = measured_throughput * capability_score, updated in real-time via heartbeat telemetry.

Features:
  - Real-time throughput tracking (steps/sec, tokens/sec) per worker
  - Proportional task sizing: faster devices get more steps per task
  - Capacity-weighted inference routing (replaces blind round-robin)
  - Elastic rebalancing: auto-steals tasks from slow workers to fast ones
  - Momentum prediction: estimates completion time and pre-fetches next task

Architecture:
  Master heartbeat → update_telemetry() → recalculate gravity → next get_task/select_worker
  uses gravity weights to proportionally distribute work.
"""

import time
import math
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Any


@dataclass
class WorkerGravity:
    """Real-time performance profile for a worker."""
    worker_id: str
    # ── Static specs (from heartbeat hardware) ──
    device_type: str = "cpu"
    gpu_name: str = ""
    vram_mb: int = 0
    tflops_fp16: float = 1.0
    compute_score: float = 1.0
    # ── Dynamic telemetry (measured, not estimated) ──
    steps_per_second: float = 0.0       # Training throughput
    tokens_per_second: float = 0.0      # Inference throughput
    samples_per_second: float = 0.0     # Data processing throughput
    last_step_duration_ms: float = 0.0  # Latest step timing
    # ── Derived gravity ──
    gravity_mass: float = 1.0           # Normalized 0-100 scale
    task_weight: float = 1.0            # Multiplier for steps_per_task
    # ── State ──
    active_tasks: int = 0
    completed_tasks: int = 0
    total_steps_done: int = 0
    total_tokens_done: int = 0
    last_seen: float = field(default_factory=time.time)
    last_task_started: float = 0.0
    estimated_finish: float = 0.0
    # ── History for momentum ──
    _throughput_history: list = field(default_factory=list)  # Last N measurements


@dataclass
class GravityConfig:
    """Tunable parameters for gravitational distribution."""
    # Weight allocation: what percentage of gravity comes from each source
    measured_throughput_weight: float = 0.60   # Real speed matters most
    static_tflops_weight: float = 0.25         # Hardware specs as baseline
    reliability_weight: float = 0.15           # Completion rate
    # Task sizing
    min_steps_per_task: int = 2
    max_steps_per_task: int = 100
    base_steps_per_task: int = 10              # Default before any measurement
    # Rebalancing
    rebalance_threshold: float = 2.0           # Steal if worker is 2x slower than average
    throughput_history_size: int = 20           # Rolling window
    # Inference
    capacity_weight_in_routing: float = 0.40   # 40% of routing score from throughput
    # Momentum prediction
    enable_prefetch: bool = True
    prefetch_threshold_pct: float = 0.80       # Pre-fetch when 80% done


class GravitationalComputeEngine:
    """
    Distributes workload proportionally to each device's real processing power.

    Instead of giving every worker the same 10 steps:
    - RTX 4090 (130 TFLOPS, 50 steps/sec) → gets 40 steps per task
    - RTX 3090 (36 TFLOPS, 15 steps/sec) → gets 12 steps per task
    - Apple M2 (10 TFLOPS, 6 steps/sec) → gets 5 steps per task
    - CPU (1 TFLOPS, 0.5 steps/sec) → gets 2 steps per task

    Gravity mass is recalculated every heartbeat based on measured throughput.
    """

    def __init__(self, config: GravityConfig = None, log_fn=None):
        self.config = config or GravityConfig()
        self.log = log_fn or (lambda msg, **kw: print(f"[GRAVITY] {msg}", flush=True))
        self._workers: Dict[str, WorkerGravity] = {}
        self._lock = threading.Lock()
        # Cached network-wide stats
        self._total_gravity = 0.0
        self._avg_throughput = 0.0
        self._network_tflops = 0.0

    # ── Telemetry Ingestion ─────────────────────────────────────────

    def update_telemetry(self, worker_id: str, hardware: dict = None,
                          step_duration_ms: float = None,
                          steps_done: int = None,
                          tokens_processed: int = None,
                          active_tasks: int = None):
        """
        Called on every heartbeat or progress report.
        Updates worker's gravity based on real measured performance.
        """
        with self._lock:
            if worker_id not in self._workers:
                self._workers[worker_id] = WorkerGravity(worker_id=worker_id)

            w = self._workers[worker_id]
            w.last_seen = time.time()

            # Update static specs from hardware
            if hardware:
                w.device_type = hardware.get('device_type', w.device_type)
                w.gpu_name = hardware.get('gpu_name', w.gpu_name)
                w.vram_mb = hardware.get('vram_mb', w.vram_mb)
                w.tflops_fp16 = hardware.get('tflops', hardware.get('estimated_tflops', w.tflops_fp16))
                w.compute_score = hardware.get('compute_score', w.compute_score)

            # Update measured throughput
            if step_duration_ms and step_duration_ms > 0:
                w.last_step_duration_ms = step_duration_ms
                w.steps_per_second = 1000.0 / step_duration_ms
                w._throughput_history.append(w.steps_per_second)
                if len(w._throughput_history) > self.config.throughput_history_size:
                    w._throughput_history.pop(0)

            if steps_done is not None:
                w.total_steps_done += steps_done

            if tokens_processed and tokens_processed > 0:
                w.total_tokens_done += tokens_processed
                # Estimate tokens/sec from last step
                if step_duration_ms:
                    w.tokens_per_second = tokens_processed / (step_duration_ms / 1000)

            if active_tasks is not None:
                w.active_tasks = active_tasks

        # Recalculate all gravities (outside lock to avoid blocking)
        self._recalculate_gravities()

    def worker_completed_task(self, worker_id: str):
        """Mark a worker as having completed a task."""
        with self._lock:
            w = self._workers.get(worker_id)
            if w:
                w.completed_tasks += 1
                w.active_tasks = max(0, w.active_tasks - 1)

    def remove_worker(self, worker_id: str):
        """Remove a worker from the gravity system."""
        with self._lock:
            self._workers.pop(worker_id, None)
        self._recalculate_gravities()

    # ── Gravity Calculation ─────────────────────────────────────────

    def _recalculate_gravities(self):
        """
        Recalculate gravity mass for all workers.

        gravity_mass = w_throughput * norm_throughput +
                       w_tflops * norm_tflops +
                       w_reliability * completion_rate

        Normalized to 0-100 scale.
        """
        with self._lock:
            active = {wid: w for wid, w in self._workers.items()
                      if time.time() - w.last_seen < 120}

            if not active:
                return

            # Find maximums for normalization
            max_throughput = max((w.steps_per_second for w in active.values()), default=1.0) or 1.0
            max_tflops = max((w.tflops_fp16 for w in active.values()), default=1.0) or 1.0

            total_gravity = 0.0
            total_throughput = 0.0

            for wid, w in active.items():
                # Measured throughput (averaged over history)
                if w._throughput_history:
                    avg_throughput = sum(w._throughput_history) / len(w._throughput_history)
                else:
                    # No measurements yet — estimate from TFLOPS
                    avg_throughput = w.tflops_fp16 * 0.3  # rough: 1 TFLOP ≈ 0.3 steps/sec

                norm_throughput = avg_throughput / max_throughput

                # Static hardware score
                norm_tflops = w.tflops_fp16 / max_tflops

                # Reliability (completion rate)
                total_attempted = w.completed_tasks + w.active_tasks
                reliability = w.completed_tasks / max(total_attempted, 1)

                # Combined gravity
                gravity = (
                    self.config.measured_throughput_weight * norm_throughput +
                    self.config.static_tflops_weight * norm_tflops +
                    self.config.reliability_weight * reliability
                )

                w.gravity_mass = round(gravity * 100, 2)  # 0-100 scale
                total_gravity += w.gravity_mass
                total_throughput += avg_throughput

            # Calculate task weights (proportional to gravity)
            self._total_gravity = total_gravity
            self._avg_throughput = total_throughput / max(len(active), 1)
            self._network_tflops = sum(w.tflops_fp16 for w in active.values())

            if total_gravity > 0:
                mean_gravity = total_gravity / len(active)
                for w in active.values():
                    w.task_weight = max(0.1, w.gravity_mass / mean_gravity)

    # ── Proportional Task Sizing ────────────────────────────────────

    def get_task_config(self, worker_id: str, base_steps: int = None) -> Dict[str, Any]:
        """
        Returns per-worker training configuration scaled by gravitational mass.

        A worker with 2x gravity gets 2x steps per task, 2x batch_size, etc.
        This means all workers finish their task in roughly the same wall-clock time.

        :param worker_id: Worker requesting task config
        :param base_steps: Base steps_per_task (before scaling)
        :returns: Dict with scaled training params
        """
        base = base_steps or self.config.base_steps_per_task

        with self._lock:
            w = self._workers.get(worker_id)
            if not w:
                return {
                    "steps_per_task": base,
                    "gravity_mass": 0,
                    "task_weight": 1.0,
                    "estimated_duration_s": 0,
                }

            # Scale steps proportionally to gravity
            scaled_steps = int(base * w.task_weight)
            scaled_steps = max(self.config.min_steps_per_task,
                              min(self.config.max_steps_per_task, scaled_steps))

            # Estimate duration
            if w.steps_per_second > 0:
                est_duration = scaled_steps / w.steps_per_second
            elif w.tflops_fp16 > 0:
                est_duration = scaled_steps / (w.tflops_fp16 * 0.3)
            else:
                est_duration = scaled_steps * 2.0  # 2s/step fallback

            # Scale gradient accumulation inversely with VRAM
            grad_accum = 4
            if w.vram_mb >= 40000:
                grad_accum = 1
            elif w.vram_mb >= 20000:
                grad_accum = 2
            elif w.vram_mb >= 10000:
                grad_accum = 4
            elif w.vram_mb >= 6000:
                grad_accum = 8
            else:
                grad_accum = 16  # Low VRAM = more accumulation

            return {
                "steps_per_task": scaled_steps,
                "gradient_accumulation_steps": grad_accum,
                "gravity_mass": w.gravity_mass,
                "task_weight": round(w.task_weight, 3),
                "device_type": w.device_type,
                "estimated_duration_s": round(est_duration, 1),
                "measured_steps_per_sec": round(w.steps_per_second, 3),
                "measured_tokens_per_sec": round(w.tokens_per_second, 1),
            }

    # ── Capacity-Weighted Inference Routing ─────────────────────────

    def select_inference_worker(self, candidates: List[str],
                                  active_requests: Dict[str, int] = None) -> Optional[str]:
        """
        Select best worker for inference using capacity-weighted scoring.

        Unlike round-robin (equal chance), this gives more requests to
        workers with higher tokens/sec throughput.

        Score = capacity_weight * norm_throughput + (1-capacity_weight) * (1 - load_ratio)

        :param candidates: List of healthy worker_ids
        :param active_requests: Dict of worker_id → current active request count
        :returns: Best worker_id or None
        """
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]

        active_requests = active_requests or {}

        with self._lock:
            scored = []
            max_tps = 0.0
            max_active = 1

            for wid in candidates:
                w = self._workers.get(wid)
                tps = w.tokens_per_second if w else 0.0
                # If no measurement, estimate from TFLOPS
                if tps <= 0 and w:
                    tps = w.tflops_fp16 * 5.0  # rough: 1 TFLOP ≈ 5 tok/s
                elif tps <= 0:
                    tps = 1.0  # absolute minimum
                max_tps = max(max_tps, tps)
                max_active = max(max_active, active_requests.get(wid, 0) + 1)
                scored.append((wid, tps, active_requests.get(wid, 0)))

            if max_tps <= 0:
                max_tps = 1.0

            best_wid = None
            best_score = -1

            cw = self.config.capacity_weight_in_routing  # 0.40

            for wid, tps, active in scored:
                throughput_score = tps / max_tps
                load_score = 1.0 - (active / max_active)

                score = cw * throughput_score + (1 - cw) * load_score

                if score > best_score:
                    best_score = score
                    best_wid = wid

            return best_wid

    # ── Elastic Rebalancing ─────────────────────────────────────────

    def detect_imbalance(self) -> List[Dict[str, Any]]:
        """
        Detect workers that are significantly slower than average.
        Returns list of recommended task transfers.
        """
        transfers = []
        threshold = self.config.rebalance_threshold

        with self._lock:
            all_online = {wid: w for wid, w in self._workers.items()
                          if time.time() - w.last_seen < 120}
            busy = {wid: w for wid, w in all_online.items() if w.active_tasks > 0}

            if not busy:
                return []

            avg_sps = self._avg_throughput
            if avg_sps <= 0:
                return []

            slow = []
            fast = []

            for wid, w in busy.items():
                sps = w.steps_per_second if w.steps_per_second > 0 else (w.tflops_fp16 * 0.3)
                if sps < avg_sps / threshold and w.active_tasks > 0:
                    slow.append((wid, w, sps))

            # Fast idle workers can receive transferred tasks
            for wid, w in all_online.items():
                sps = w.steps_per_second if w.steps_per_second > 0 else (w.tflops_fp16 * 0.3)
                if sps > avg_sps * 1.2 and w.active_tasks == 0:
                    fast.append((wid, w, sps))

            # Recommend transfers: slow → fast
            for s_wid, s_w, s_sps in slow:
                for f_wid, f_w, f_sps in fast:
                    if f_w.active_tasks == 0:
                        transfers.append({
                            "from_worker": s_wid,
                            "to_worker": f_wid,
                            "reason": f"{s_wid} @ {s_sps:.1f} sps << avg {avg_sps:.1f} sps; "
                                      f"{f_wid} idle @ {f_sps:.1f} sps",
                            "speedup_estimate": round(f_sps / max(s_sps, 0.01), 1),
                        })
                        break

        return transfers

    # ── Momentum Prediction ─────────────────────────────────────────

    def should_prefetch(self, worker_id: str, current_step: int,
                         total_steps: int) -> bool:
        """
        Predict if worker will finish soon and should pre-fetch next task.
        Returns True when worker is ~80% done (configurable).
        """
        if not self.config.enable_prefetch or total_steps <= 0:
            return False

        progress = current_step / total_steps
        return progress >= self.config.prefetch_threshold_pct

    def estimate_completion(self, worker_id: str, remaining_steps: int) -> float:
        """Estimate seconds until worker completes remaining steps."""
        with self._lock:
            w = self._workers.get(worker_id)
            if not w:
                return remaining_steps * 2.0  # 2s/step fallback

            sps = w.steps_per_second if w.steps_per_second > 0 else (w.tflops_fp16 * 0.3)
            return remaining_steps / max(sps, 0.01)

    # ── Network Stats ───────────────────────────────────────────────

    def get_network_stats(self) -> Dict[str, Any]:
        """Return network-wide compute gravity statistics."""
        with self._lock:
            active = {wid: w for wid, w in self._workers.items()
                      if time.time() - w.last_seen < 120}

            workers_by_device = defaultdict(int)
            workers_by_gravity = {"high": 0, "medium": 0, "low": 0}

            for w in active.values():
                workers_by_device[w.device_type] += 1
                if w.gravity_mass >= 60:
                    workers_by_gravity["high"] += 1
                elif w.gravity_mass >= 25:
                    workers_by_gravity["medium"] += 1
                else:
                    workers_by_gravity["low"] += 1

            return {
                "total_workers": len(active),
                "total_gravity": round(self._total_gravity, 1),
                "network_tflops": round(self._network_tflops, 1),
                "avg_throughput_sps": round(self._avg_throughput, 2),
                "workers_by_device": dict(workers_by_device),
                "workers_by_gravity": workers_by_gravity,
                "workers": [
                    {
                        "worker_id": w.worker_id,
                        "device_type": w.device_type,
                        "gpu_name": w.gpu_name,
                        "gravity_mass": w.gravity_mass,
                        "task_weight": round(w.task_weight, 3),
                        "steps_per_second": round(w.steps_per_second, 3),
                        "tokens_per_second": round(w.tokens_per_second, 1),
                        "tflops_fp16": w.tflops_fp16,
                        "active_tasks": w.active_tasks,
                        "completed_tasks": w.completed_tasks,
                    }
                    for w in sorted(active.values(), key=lambda x: -x.gravity_mass)
                ],
            }

    def get_worker_gravity(self, worker_id: str) -> Optional[WorkerGravity]:
        """Get a worker's current gravity profile."""
        with self._lock:
            return self._workers.get(worker_id)
