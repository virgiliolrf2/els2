"""
Elysium Scheduler — Unified Task Queue and Orchestrator

Combines TaskQueue, Orchestrator, and JobPriorityQueue from the
master/services into a single module with GPU-aware scheduling.
"""

import json
import math
import time
import threading
import logging
from pathlib import Path
from typing import Dict, Optional, List

import numpy as np

from elysium.orchestration.checkpoint_manager import CheckpointManager

logger = logging.getLogger(__name__)


# GPU TFLOPS lookup table
GPU_TFLOPS = {
    "NVIDIA H100": 3958, "NVIDIA A100": 312, "NVIDIA A100 80GB": 312,
    "NVIDIA A10G": 125, "NVIDIA L4": 121,
    "NVIDIA GeForce RTX 5090": 500, "NVIDIA GeForce RTX 5080": 380,
    "NVIDIA GeForce RTX 5070 Ti": 340, "NVIDIA GeForce RTX 5070": 290,
    "NVIDIA GeForce RTX 5060 Ti": 200, "NVIDIA GeForce RTX 5060": 150,
    "NVIDIA GeForce RTX 4090": 330, "NVIDIA GeForce RTX 4080 SUPER": 248,
    "NVIDIA GeForce RTX 4080": 248, "NVIDIA GeForce RTX 4070 Ti SUPER": 200,
    "NVIDIA GeForce RTX 4070 Ti": 200, "NVIDIA GeForce RTX 4070 SUPER": 178,
    "NVIDIA GeForce RTX 4070": 178, "NVIDIA GeForce RTX 4060 Ti": 110,
    "NVIDIA GeForce RTX 4060": 85,
    "NVIDIA GeForce RTX 3090 Ti": 160, "NVIDIA GeForce RTX 3090": 142,
    "NVIDIA GeForce RTX 3080 Ti": 136, "NVIDIA GeForce RTX 3080": 119,
    "NVIDIA GeForce RTX 3070 Ti": 95, "NVIDIA GeForce RTX 3070": 81,
    "NVIDIA GeForce RTX 3060 Ti": 65, "NVIDIA GeForce RTX 3060": 51,
    "CPU": 0.5,
}


def lookup_gpu_tflops(gpu_name: str) -> float:
    """Fuzzy lookup of GPU TFLOPS by name (longest match wins)."""
    if not gpu_name:
        return 0.5
    if gpu_name in GPU_TFLOPS:
        return GPU_TFLOPS[gpu_name]
    gpu_lower = gpu_name.lower()
    best_key = None
    best_len = 0
    for key in GPU_TFLOPS:
        key_lower = key.lower()
        if key_lower in gpu_lower or gpu_lower in key_lower:
            if len(key) > best_len:
                best_key = key
                best_len = len(key)
    return GPU_TFLOPS.get(best_key, 10.0)


class GPUAwareAllocator:
    """
    Phase 4.2: GPU-aware work allocation.

    Distributes work proportionally to GPU compute power.
    Monitors actual throughput and recalibrates dynamically.
    """

    def __init__(self):
        self._worker_tflops: Dict[str, float] = {}
        self._worker_throughput: Dict[str, float] = {}  # tokens/s actual
        self._calibration_step = 0
        self._lock = threading.Lock()

    def register_worker(self, worker_id: str, gpu_name: str, gpu_count: int = 1):
        """Register worker GPU capability."""
        tflops = lookup_gpu_tflops(gpu_name) * gpu_count
        with self._lock:
            self._worker_tflops[worker_id] = tflops
        logger.debug(f"Worker {worker_id[:8]} registered: {gpu_name} = {tflops} TFLOPS")

    def update_throughput(self, worker_id: str, tokens_per_sec: float):
        """Update actual measured throughput for a worker."""
        with self._lock:
            self._worker_throughput[worker_id] = tokens_per_sec

    def compute_allocation(self, total_work: int, workers: List[str]) -> Dict[str, int]:
        """
        Compute work allocation proportional to GPU capability.

        Uses actual throughput if available, falls back to TFLOPS estimate.
        """
        with self._lock:
            capacities = {}
            for wid in workers:
                # Prefer actual throughput over theoretical TFLOPS
                if wid in self._worker_throughput and self._worker_throughput[wid] > 0:
                    capacities[wid] = self._worker_throughput[wid]
                else:
                    capacities[wid] = self._worker_tflops.get(wid, 10.0)

        total_capacity = sum(capacities.values())
        if total_capacity <= 0:
            # Equal allocation fallback
            per_worker = max(1, total_work // len(workers))
            return {wid: per_worker for wid in workers}

        allocation = {}
        allocated = 0
        for i, wid in enumerate(workers):
            if i == len(workers) - 1:
                # Last worker gets remainder
                allocation[wid] = total_work - allocated
            else:
                share = int(total_work * capacities[wid] / total_capacity)
                share = max(1, share)  # At least 1 unit
                allocation[wid] = share
                allocated += share

        return allocation

    def should_recalibrate(self, worker_id: str, actual_time: float,
                           expected_time: float) -> bool:
        """Check if worker is performing 3x slower than expected."""
        if expected_time <= 0:
            return False
        ratio = actual_time / expected_time
        return ratio > 3.0

    def get_stats(self) -> dict:
        with self._lock:
            return {
                "workers": len(self._worker_tflops),
                "total_tflops": sum(self._worker_tflops.values()),
                "throughput_calibrated": len(self._worker_throughput),
            }


class JobPriorityQueue:
    """Priority queue for jobs based on user plan tier."""

    PLAN_PRIORITY = {
        'enterprise': 0,
        'pro': 1,
        'starter': 2,
        'free': 3,
    }

    def __init__(self):
        self._queue = []
        self._lock = threading.Lock()

    def enqueue(self, job_spec: dict, mission: dict, plan: str = 'free'):
        priority = self.PLAN_PRIORITY.get(plan.lower(), 3)
        with self._lock:
            self._queue.append((priority, time.time(), job_spec, mission))
            self._queue.sort(key=lambda x: (x[0], x[1]))

    def dequeue(self):
        with self._lock:
            return self._queue.pop(0) if self._queue else None

    def peek(self):
        with self._lock:
            return self._queue[0] if self._queue else None

    def size(self) -> int:
        with self._lock:
            return len(self._queue)

    def get_all(self) -> list:
        with self._lock:
            return [(p, t, s.get('job_id', ''), m.get('job_id', ''))
                    for p, t, s, m in self._queue]


class Orchestrator:
    """
    Unified scheduler combining TaskQueue management, checkpoint management,
    job prioritization, and GPU-aware allocation.
    """

    PLAN_PRIORITIES = {
        'enterprise': 100,
        'pro': 50,
        'starter': 25,
        'free': 10,
    }

    def __init__(self, db=None, redis_client=None, storage_dir=None):
        self.db = db
        self.redis_client = redis_client
        self.storage_dir = storage_dir or Path.home() / ".elysium_storage"
        self.topology_map = {}
        self.lock = threading.Lock()
        self.active_queues = {}
        self.checkpoint_mgr = CheckpointManager()
        self.job_priorities = {}
        self.job_priority_queue = JobPriorityQueue()
        self.gpu_allocator = GPUAwareAllocator()

    def schedule_job(self, job_spec: dict, current_mission: dict = None,
                     coordinator_topology=None, get_dataset_info_fn=None):
        """Schedule a training job with GPU-aware allocation."""
        job_id = job_spec.get("TrainingJobName") or (current_mission or {}).get("job_id")

        hyperparams = job_spec.get("HyperParameters", {})
        dataset_name = hyperparams.get("dataset")
        model_name = hyperparams.get("model") or job_spec.get("model")

        # Get dataset size
        total_rows = 10000
        if dataset_name and get_dataset_info_fn:
            total_rows = get_dataset_info_fn(dataset_name)

        # Get workers and compute adaptive batch size
        workers = self.db.get_active_workers() if self.db else []
        num_workers = max(len(workers), 1)
        adaptive_batch = max(50, min(500, total_rows // (num_workers * 10)))

        logger.info(f"Scheduling job {job_id}: {total_rows} items, "
                     f"{num_workers} workers, batch_size={adaptive_batch}")

        # Register GPU capabilities
        for w in workers:
            try:
                specs = json.loads(w.get('hardware_specs', '{}'))
                gpu_name = specs.get('gpu_name', 'CPU')
                gpu_count = specs.get('gpu_count', 1)
                self.gpu_allocator.register_worker(w['worker_id'], gpu_name, gpu_count)
            except Exception:
                pass

        # Import TaskQueue from services (or use inline)
        from services.scheduler import TaskQueue
        queue = TaskQueue(
            job_id, total_rows, batch_size=adaptive_batch,
            redis_client=self.redis_client,
            log_fn=lambda msg, **kw: logger.info(f"[SCHEDULER] {msg}"),
        )
        if current_mission:
            queue.set_mission_ref(current_mission)
        self.active_queues[job_id] = queue

        # Calculate job priority
        user_plan = hyperparams.get('user_plan', 'free').lower()
        priority = self.PLAN_PRIORITIES.get(user_plan, 10)
        priority_score = priority * 1000 + (10000 - (int(time.time()) % 10000))
        self.job_priorities[job_id] = priority_score

        # Save job config
        job_dir = self.storage_dir / "jobs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        job_credentials = {}
        for cred_key in ('hf_token', 'credentials'):
            if hyperparams.get(cred_key):
                job_credentials[cred_key] = hyperparams.pop(cred_key)

        job_config = {
            "job_id": job_id,
            "mode": hyperparams.get('mode', 'work_stealing'),
            "training_mode": hyperparams.get('training_mode', 'data_parallel'),
            "model_id": model_name,
            "dataset": dataset_name,
            "hyperparameters": hyperparams,
            "credentials": job_credentials,
            "priority": priority_score,
        }

        config_path = job_dir / "job_config.json"
        with open(config_path, 'w') as f:
            json.dump(job_config, f, indent=2)

        # Map workers to job
        with self.lock:
            for w in workers:
                worker_spec = job_spec.copy()
                worker_spec['ConfigUrl'] = f"/api/storage/jobs/{job_id}/job_config.json"
                worker_spec['HyperParameters']['mode'] = 'work_stealing'
                self.topology_map[w['worker_id']] = worker_spec

        logger.info(f"Job {job_id} ready. {queue.remaining()} tasks queued (priority: {priority_score})")
        return queue
