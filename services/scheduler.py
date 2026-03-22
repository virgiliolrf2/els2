"""
Elysium Scheduler Service
Extracted from elysium_master.py - orchestration, task queue, checkpoint management.
"""

import json
import math
import time
import base64
import threading
import logging
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)


class TaskQueue:
    def __init__(self, job_id, total_items, batch_size=1000, redis_client=None, log_fn=None, update_cache_fn=None):
        self.job_id = job_id
        self.queue_key = f"job:{job_id}:tasks"
        self.lease_key_prefix = f"job:{job_id}:lease:"
        self.total_items = total_items
        self.batch_size = batch_size
        self.redis = redis_client
        self.log_fn = log_fn or (lambda msg, **kw: print(f"[SCHEDULER] {msg}"))
        self.update_cache_fn = update_cache_fn or (lambda: None)

        # Tracking
        self.total_tasks = 0
        self.completed_tasks = 0
        self.start_time = time.time()
        self.task_times = []

        # Memory-based lease tracking (when no Redis)
        self.memory_queue = []
        self.memory_leases = {}
        self.worker_tasks = {}
        self.lock = threading.Lock()

        # Redis reconnection state
        self._redis_config = None
        self._redis_reconnecting = False
        if self.redis:
            # Store connection info for reconnection
            try:
                self._redis_config = self.redis.connection_pool.connection_kwargs.copy()
            except Exception:
                self._redis_config = None

        # Populate
        self._populate()

        # Reaper Thread
        self._current_mission_ref = None  # Set externally
        threading.Thread(target=self._lease_reaper, daemon=True).start()

    def set_mission_ref(self, mission_ref):
        self._current_mission_ref = mission_ref

    def _handle_redis_failure(self, error):
        """Handle Redis failure: fallback to memory and start reconnection."""
        if self._redis_reconnecting or not self.redis:
            return
        self.log_fn(f"Redis failure: {error}. Falling back to memory mode.", type="ERROR")
        # Preserve current state in memory
        with self.lock:
            if self.redis:
                try:
                    # Try to drain remaining tasks from Redis queue
                    while True:
                        task_json = self.redis.rpop(self.queue_key)
                        if not task_json:
                            break
                        self.memory_queue.append(task_json if isinstance(task_json, str) else task_json.decode())
                except Exception:
                    pass
                self.redis = None
                if self._redis_config and not self._redis_reconnecting:
                    self._redis_reconnecting = True
                    threading.Thread(target=self._redis_reconnect, daemon=True).start()

    def _redis_reconnect(self):
        """Background thread: attempt to reconnect to Redis every 30 seconds."""
        import redis as redis_lib
        self.log_fn("Redis reconnection thread started.", type="WARN")
        while self._redis_reconnecting:
            time.sleep(30)
            try:
                new_client = redis_lib.Redis(**self._redis_config)
                new_client.ping()
                self.log_fn("Redis reconnected successfully!", type="INFO")
                with self.lock:
                    self.redis = new_client
                    # Re-populate queue from memory state
                    if self.memory_queue:
                        try:
                            self.redis.delete(self.queue_key)
                            self.redis.lpush(self.queue_key, *self.memory_queue)
                            self.memory_queue = []
                        except Exception as e:
                            self.log_fn(f"Redis re-populate failed: {e}", type="ERROR")
                            self.redis = None
                            continue
                    # Restore worker task tracking
                    for wid, tasks in self.worker_tasks.items():
                        if tasks:
                            try:
                                key = f"job:{self.job_id}:worker:{wid}:tasks"
                                self.redis.sadd(key, *tasks)
                            except Exception:
                                pass
                self._redis_reconnecting = False
                return
            except Exception as e:
                self.log_fn(f"Redis reconnect attempt failed: {e}", type="WARN")
        self.log_fn("Redis reconnection thread stopped.", type="INFO")

    def _populate(self):
        num_batches = math.ceil(self.total_items / self.batch_size)
        self.total_tasks = num_batches
        self.log_fn(f"Creating {num_batches} tasks (Batch Size: {self.batch_size}) for {self.total_items} items.")

        tasks = []
        for i in range(num_batches):
            start = i * self.batch_size
            end = min((i + 1) * self.batch_size, self.total_items)
            task = json.dumps({"start": start, "count": end - start, "id": i})
            tasks.append(task)

        if self.redis:
            try:
                self.redis.delete(self.queue_key)
                keys = self.redis.keys(f"{self.lease_key_prefix}*")
                if keys:
                    self.redis.delete(*keys)
                self.redis.lpush(self.queue_key, *tasks)
                self.redis.set(f"job:{self.job_id}:completed_count", 0)
            except Exception as e:
                self.log_fn(f"Redis Error during populate: {e}. Switching to Memory.", type="ERROR")
                self.memory_queue = tasks
                self._handle_redis_failure(e)
        else:
            self.memory_queue = tasks

    def _lease_reaper(self):
        LEASE_TIMEOUT = 60
        while True:
            if self._current_mission_ref and self._current_mission_ref.get("status") != "ACTIVE":
                time.sleep(5)
                continue
            try:
                now = time.time()
                if self.redis:
                    processing_set = f"job:{self.job_id}:processing"
                    processing_ids = self.redis.smembers(processing_set)
                    for tid_bytes in processing_ids:
                        tid = tid_bytes.decode()
                        if not self.redis.exists(f"{self.lease_key_prefix}{tid}"):
                            self.log_fn(f"Task {tid} lease expired. Re-queuing.", type="WARN")
                            idx = int(tid)
                            start = idx * self.batch_size
                            end = min((idx + 1) * self.batch_size, self.total_items)
                            task_data = json.dumps({"start": start, "count": end - start, "id": idx})
                            self.redis.lpush(self.queue_key, task_data)
                            self.redis.srem(processing_set, tid)
                else:
                    with self.lock:
                        expired = []
                        for tid, lease in list(self.memory_leases.items()):
                            if now > lease['expires']:
                                expired.append(tid)
                        for tid in expired:
                            lease = self.memory_leases.pop(tid, None)
                            if lease:
                                worker_id = lease['worker']
                                self.log_fn(f"Task {tid} from worker {worker_id[:6]} expired. Re-queuing.", type="WARN")
                                if worker_id in self.worker_tasks:
                                    self.worker_tasks[worker_id] = [t for t in self.worker_tasks[worker_id] if t != tid]
                                idx = int(tid)
                                start = idx * self.batch_size
                                end = min((idx + 1) * self.batch_size, self.total_items)
                                task_data = json.dumps({"start": start, "count": end - start, "id": idx})
                                self.memory_queue.insert(0, task_data)
            except Exception:
                pass
            time.sleep(5)

    def get_task(self, worker_id):
        LEASE_TIMEOUT = 60
        task = None

        if self.redis:
            try:
                task_json = self.redis.rpop(self.queue_key)
                if task_json:
                    task = json.loads(task_json)
                    tid = str(task['id'])
                    self.redis.setex(f"{self.lease_key_prefix}{tid}", LEASE_TIMEOUT, worker_id)
                    self.redis.sadd(f"job:{self.job_id}:processing", tid)
                    # Track tasks per worker for work stealing
                    self.redis.sadd(f"job:{self.job_id}:worker:{worker_id}:tasks", tid)
            except Exception as e:
                logger.error(f"Redis get_task error: {e}")
                self._handle_redis_failure(e)
        else:
            with self.lock:
                if worker_id in self.worker_tasks and len(self.worker_tasks[worker_id]) > 0:
                    tid = self.worker_tasks[worker_id][0]
                    if tid in self.memory_leases:
                        self.memory_leases[tid]['expires'] = time.time() + LEASE_TIMEOUT
                    idx = int(tid)
                    start = idx * self.batch_size
                    end = min((idx + 1) * self.batch_size, self.total_items)
                    task = {"start": start, "count": end - start, "id": idx}
                elif self.memory_queue:
                    task = json.loads(self.memory_queue.pop(0))
                    tid = str(task['id'])
                    self.memory_leases[tid] = {
                        'worker': worker_id,
                        'expires': time.time() + LEASE_TIMEOUT
                    }
                    if worker_id not in self.worker_tasks:
                        self.worker_tasks[worker_id] = []
                    self.worker_tasks[worker_id].append(tid)

        if task:
            task['assigned_at'] = time.time()
        return task

    def mark_complete(self, task_id, worker_id):
        tid = str(task_id)
        if self.redis:
            try:
                self.redis.srem(f"job:{self.job_id}:processing", tid)
                self.redis.delete(f"{self.lease_key_prefix}{tid}")
                self.redis.incr(f"job:{self.job_id}:completed_count")
                # Remove from worker task set
                self.redis.srem(f"job:{self.job_id}:worker:{worker_id}:tasks", tid)
            except Exception as e:
                logger.error(f"Redis mark_complete error: {e}")
                self._handle_redis_failure(e)
        else:
            with self.lock:
                self.memory_leases.pop(tid, None)
                if worker_id in self.worker_tasks:
                    self.worker_tasks[worker_id] = [t for t in self.worker_tasks[worker_id] if t != tid]
        self.completed_tasks += 1

    def remaining(self):
        if self.redis:
            try:
                return self.redis.llen(self.queue_key)
            except Exception:
                return 0
        return len(self.memory_queue)

    def get_stats(self):
        completed = 0
        if self.redis:
            try:
                completed = int(self.redis.get(f"job:{self.job_id}:completed_count") or 0)
            except Exception:
                pass
        else:
            completed = self.completed_tasks
        progress = (completed / self.total_tasks * 100) if self.total_tasks > 0 else 0
        return {
            "total": self.total_tasks,
            "completed": completed,
            "remaining": self.remaining(),
            "progress": progress
        }

    def get_worker_stats(self, exclude_worker=None):
        if self.redis:
            try:
                worker_stats = []
                # Scan for worker task sets
                pattern = f"job:{self.job_id}:worker:*:tasks"
                cursor = 0
                while True:
                    cursor, keys = self.redis.scan(cursor, match=pattern, count=100)
                    for key in keys:
                        key_str = key.decode() if isinstance(key, bytes) else key
                        # Extract worker_id from key pattern
                        parts = key_str.split(':')
                        # Pattern: job:{job_id}:worker:{worker_id}:tasks
                        if len(parts) >= 5:
                            wid = parts[3]
                            if wid != exclude_worker:
                                task_ids = self.redis.smembers(key)
                                task_list = [t.decode() if isinstance(t, bytes) else t for t in task_ids]
                                if task_list:
                                    worker_stats.append({
                                        'worker_id': wid,
                                        'tasks_remaining': len(task_list),
                                        'task_ids': task_list
                                    })
                    if cursor == 0:
                        break
                worker_stats.sort(key=lambda x: x['tasks_remaining'], reverse=True)
                return worker_stats
            except Exception as e:
                logger.error(f"Redis get_worker_stats error: {e}")
                self._handle_redis_failure(e)
                return []
        else:
            with self.lock:
                worker_stats = []
                for wid, tasks in self.worker_tasks.items():
                    if wid != exclude_worker and len(tasks) > 0:
                        worker_stats.append({
                            'worker_id': wid,
                            'tasks_remaining': len(tasks),
                            'task_ids': tasks.copy()
                        })
                worker_stats.sort(key=lambda x: x['tasks_remaining'], reverse=True)
                return worker_stats

    def transfer_tasks(self, from_worker, to_worker, task_ids):
        LEASE_TIMEOUT = 60
        transferred = []
        if self.redis:
            try:
                pipe = self.redis.pipeline()
                for tid in task_ids:
                    tid = str(tid)
                    # Update lease ownership
                    pipe.setex(f"{self.lease_key_prefix}{tid}", LEASE_TIMEOUT, to_worker)
                    # Move between worker task sets
                    pipe.srem(f"job:{self.job_id}:worker:{from_worker}:tasks", tid)
                    pipe.sadd(f"job:{self.job_id}:worker:{to_worker}:tasks", tid)
                pipe.execute()
                transferred = [str(tid) for tid in task_ids]
            except Exception as e:
                logger.error(f"Redis transfer_tasks error: {e}")
                self._handle_redis_failure(e)
        else:
            with self.lock:
                for tid in task_ids:
                    tid = str(tid)
                    if tid in self.memory_leases and self.memory_leases[tid]['worker'] == from_worker:
                        self.memory_leases[tid] = {
                            'worker': to_worker,
                            'expires': time.time() + LEASE_TIMEOUT
                        }
                        if from_worker in self.worker_tasks:
                            self.worker_tasks[from_worker] = [t for t in self.worker_tasks[from_worker] if t != tid]
                        if to_worker not in self.worker_tasks:
                            self.worker_tasks[to_worker] = []
                        self.worker_tasks[to_worker].append(tid)
                        transferred.append(tid)
        return transferred


class CheckpointManager:
    def __init__(self, checkpoint_ttl=600, gradient_ttl=300):
        self.checkpoints = {}
        self.gradients = {}
        self.merged_checkpoint = None
        self.merged_step = 0
        self.lock = threading.Lock()
        self.encryption_key = None
        self._checkpoint_ttl = checkpoint_ttl  # D2: TTL for checkpoint cache
        self._gradient_ttl = gradient_ttl      # D2: TTL for gradient cache
        # Start cache cleanup thread
        threading.Thread(target=self._cache_cleanup, daemon=True).start()

    def init_encryption(self):
        from elysium_crypto import ElysiumCrypto
        crypto = ElysiumCrypto()
        self.encryption_key = crypto.get_key_b64()
        return self.encryption_key

    def _cache_cleanup(self):
        """D2: Periodically evict stale checkpoints and gradients."""
        while True:
            time.sleep(60)
            now = time.time()
            with self.lock:
                # Evict old checkpoints
                stale_workers = [
                    wid for wid, ckpt in self.checkpoints.items()
                    if now - ckpt.get('timestamp', 0) > self._checkpoint_ttl
                ]
                for wid in stale_workers:
                    del self.checkpoints[wid]
                if stale_workers:
                    logger.debug(f"Evicted {len(stale_workers)} stale checkpoints")

                # Evict old gradients (keep only recent steps)
                stale_steps = [
                    step for step, grads in self.gradients.items()
                    if grads and now - grads[-1].get('timestamp', 0) > self._gradient_ttl
                ]
                for step in stale_steps:
                    del self.gradients[step]
                if stale_steps:
                    logger.debug(f"Evicted gradients for {len(stale_steps)} stale steps")

    def receive_checkpoint(self, worker_id, weights_b64, step, metadata=None):
        """Accept a checkpoint with optional metadata for merge validation.

        metadata may contain: model_name, lora_r, param_keys_hash
        """
        with self.lock:
            self.checkpoints[worker_id] = {
                'weights': weights_b64,
                'step': step,
                'timestamp': time.time(),
                'metadata': metadata or {},
            }
            if len(self.checkpoints) >= 2:
                self._merge_checkpoints()

    def _merge_checkpoints(self):
        """Merge checkpoints using weighted average by step count.

        Validates metadata compatibility and checks for NaN/Inf post-merge.
        """
        try:
            entries = list(self.checkpoints.values())
            if not entries:
                return

            if len(entries) == 1:
                self.merged_checkpoint = entries[0]['weights']
                self.merged_step = entries[0]['step']
                return

            # Filter by metadata compatibility — all must share same model/arch
            ref_meta = entries[0].get('metadata', {})
            ref_model = ref_meta.get('model_name', '')
            ref_lora_r = ref_meta.get('lora_r', '')
            ref_keys_hash = ref_meta.get('param_keys_hash', '')

            compatible_entries = []
            for entry in entries:
                meta = entry.get('metadata', {})
                # If metadata present, validate it matches reference
                if ref_model and meta.get('model_name', '') and meta['model_name'] != ref_model:
                    logger.warning("Checkpoint merge: rejecting %s (model mismatch: %s vs %s)",
                                   meta.get('worker_id', '?'), meta['model_name'], ref_model)
                    continue
                if ref_lora_r and meta.get('lora_r', '') and str(meta['lora_r']) != str(ref_lora_r):
                    logger.warning("Checkpoint merge: rejecting worker (lora_r mismatch: %s vs %s)",
                                   meta['lora_r'], ref_lora_r)
                    continue
                if ref_keys_hash and meta.get('param_keys_hash', '') and meta['param_keys_hash'] != ref_keys_hash:
                    logger.warning("Checkpoint merge: rejecting worker (param keys hash mismatch)")
                    continue
                compatible_entries.append(entry)

            if not compatible_entries:
                compatible_entries = entries  # Fallback: merge all if no metadata

            if len(compatible_entries) == 1:
                self.merged_checkpoint = compatible_entries[0]['weights']
                self.merged_step = compatible_entries[0]['step']
                return

            # Decode all checkpoint weights to numpy arrays
            decoded = []
            steps = []
            for entry in compatible_entries:
                try:
                    raw = base64.b64decode(entry['weights'])
                    arr = np.frombuffer(raw, dtype=np.float32).copy()
                    decoded.append(arr)
                    steps.append(max(entry['step'], 1))
                except Exception:
                    continue

            if not decoded:
                latest = max(compatible_entries, key=lambda x: x['step'])
                self.merged_checkpoint = latest['weights']
                self.merged_step = latest['step']
                return

            # Ensure all arrays have the same shape; if not, fallback to latest
            ref_len = len(decoded[0])
            compatible = [d for d in decoded if len(d) == ref_len]
            comp_steps = [s for d, s in zip(decoded, steps) if len(d) == ref_len]

            if len(compatible) < 2:
                latest = max(compatible_entries, key=lambda x: x['step'])
                self.merged_checkpoint = latest['weights']
                self.merged_step = latest['step']
                return

            # Weighted average by step count
            total_steps = sum(comp_steps)
            weights = [s / total_steps for s in comp_steps]
            merged_arr = np.zeros_like(compatible[0])
            for arr, w in zip(compatible, weights):
                merged_arr += arr * w

            # Post-merge NaN/Inf check
            if np.any(np.isnan(merged_arr)) or np.any(np.isinf(merged_arr)):
                logger.error("Checkpoint merge produced NaN/Inf — falling back to latest")
                latest = max(compatible_entries, key=lambda x: x['step'])
                self.merged_checkpoint = latest['weights']
                self.merged_step = latest['step']
                return

            self.merged_checkpoint = base64.b64encode(merged_arr.tobytes()).decode('utf-8')
            self.merged_step = max(comp_steps)
        except Exception as e:
            logger.error(f"Checkpoint merge failed: {e}")
            latest = max(self.checkpoints.values(), key=lambda x: x['step'])
            self.merged_checkpoint = latest['weights']
            self.merged_step = latest['step']

    def get_merged_checkpoint(self):
        with self.lock:
            return {
                'weights': self.merged_checkpoint,
                'step': self.merged_step
            }

    def receive_gradient(self, worker_id, gradient_b64, step):
        with self.lock:
            if step not in self.gradients:
                self.gradients[step] = []
            self.gradients[step].append({
                'worker_id': worker_id,
                'gradient': gradient_b64,
                'timestamp': time.time()
            })

    def validate_and_aggregate_gradients(self, step, min_workers=2, max_norm=100.0):
        """Aggregate gradients using coordinate-wise median (Byzantine-tolerant up to 49%).

        Validates each gradient for NaN/Inf and norm before aggregation.
        Runs outlier detection when enough contributors are available.
        """
        with self.lock:
            if step not in self.gradients or len(self.gradients[step]) < min_workers:
                return None
            grads = self.gradients[step]

            # Decode base64 gradients to numpy arrays, with NaN/Inf filtering
            decoded = []
            worker_ids = []
            for g in grads:
                try:
                    raw = base64.b64decode(g['gradient'])
                    arr = np.frombuffer(raw, dtype=np.float32).copy()
                    # NaN/Inf check
                    if np.any(np.isnan(arr)) or np.any(np.isinf(arr)):
                        logger.warning(
                            "Gradient from %s step %d has NaN/Inf — discarding",
                            g.get('worker_id', '?'), step,
                        )
                        continue
                    # Norm check
                    norm = np.linalg.norm(arr)
                    if norm > max_norm:
                        logger.warning(
                            "Gradient from %s step %d has norm %.2f > max_norm %.2f — discarding",
                            g.get('worker_id', '?'), step, norm, max_norm,
                        )
                        continue
                    decoded.append(arr)
                    worker_ids.append(g.get('worker_id', '?'))
                except Exception:
                    continue

            if not decoded:
                # All decodes failed — return first raw gradient as fallback
                return grads[0]['gradient']

            # Single gradient — already validated above
            if len(decoded) == 1:
                return base64.b64encode(decoded[0].tobytes()).decode('utf-8')

            # All arrays must have same length
            ref_len = len(decoded[0])
            decoded = [d for d in decoded if len(d) == ref_len]

            if len(decoded) < min_workers:
                if decoded:
                    return base64.b64encode(decoded[0].tobytes()).decode('utf-8')
                return grads[0]['gradient']

            # Run outlier detection (wire detect_outliers logic inline)
            if len(decoded) >= 3:
                norms = np.array([np.linalg.norm(d) for d in decoded])
                median_norm = np.median(norms)
                std_norm = np.std(norms)
                if std_norm > 1e-8:
                    keep = []
                    for i, (d, wid) in enumerate(zip(decoded, worker_ids)):
                        deviation = abs(norms[i] - median_norm) / std_norm
                        if deviation > 3.0:
                            logger.warning(
                                "Outlier gradient from %s step %d "
                                "(deviation=%.1f) — excluding from aggregation",
                                wid, step, deviation,
                            )
                        else:
                            keep.append(d)
                    if len(keep) >= min_workers:
                        decoded = keep

            # Coordinate-wise median (robust aggregation)
            stacked = np.stack(decoded, axis=0)
            median_grad = np.median(stacked, axis=0).astype(np.float32)

            return base64.b64encode(median_grad.tobytes()).decode('utf-8')

    def aggregate_batch(self, steps, min_workers=2):
        """D3: Aggregate gradients across multiple steps in batch."""
        results = {}
        for step in steps:
            aggregated = self.validate_and_aggregate_gradients(step, min_workers)
            if aggregated:
                results[step] = aggregated
        return results

    def detect_outliers(self, step):
        """Detect outlier gradients using L2 norm deviation (>3 std from median)."""
        with self.lock:
            if step not in self.gradients or len(self.gradients[step]) < 3:
                return []

            grads = self.gradients[step]
            norms = []
            worker_ids = []

            for g in grads:
                try:
                    raw = base64.b64decode(g['gradient'])
                    arr = np.frombuffer(raw, dtype=np.float32)
                    norms.append(np.linalg.norm(arr))
                    worker_ids.append(g['worker_id'])
                except Exception:
                    continue

            if len(norms) < 3:
                return []

            norms_arr = np.array(norms)
            median_norm = np.median(norms_arr)
            std_norm = np.std(norms_arr)

            if std_norm < 1e-8:
                return []

            outliers = []
            for i, (norm, wid) in enumerate(zip(norms, worker_ids)):
                deviation = abs(norm - median_norm) / std_norm
                if deviation > 3.0:
                    outliers.append({
                        'worker_id': wid,
                        'deviation': float(deviation),
                        'norm': float(norm),
                        'median_norm': float(median_norm)
                    })

            return outliers


class JobPriorityQueue:
    """B4: Priority queue for jobs based on user plan tier."""

    PLAN_PRIORITY = {
        'enterprise': 0,  # highest
        'pro': 1,
        'free': 2,        # lowest
    }

    def __init__(self):
        self._queue = []  # list of (priority, timestamp, job_spec, mission)
        self._lock = threading.Lock()

    def enqueue(self, job_spec, mission, plan='free'):
        """Add a job to the priority queue."""
        priority = self.PLAN_PRIORITY.get(plan, 3)
        with self._lock:
            self._queue.append((priority, time.time(), job_spec, mission))
            self._queue.sort(key=lambda x: (x[0], x[1]))

    def dequeue(self):
        """Get the highest-priority job."""
        with self._lock:
            if self._queue:
                return self._queue.pop(0)
        return None

    def peek(self):
        """Look at the next job without removing it."""
        with self._lock:
            if self._queue:
                return self._queue[0]
        return None

    def size(self):
        with self._lock:
            return len(self._queue)

    def get_all(self):
        """Get all queued jobs (for inspection)."""
        with self._lock:
            return [(p, t, s.get('job_id', ''), m.get('job_id', ''))
                    for p, t, s, m in self._queue]


class Orchestrator:
    def __init__(self, db, redis_client=None, storage_dir=None, log_fn=None, update_cache_fn=None):
        self.db = db
        self.redis_client = redis_client
        self.storage_dir = storage_dir or Path.home() / ".elysium_storage"
        self.log_fn = log_fn or (lambda msg, **kw: print(f"[SCHEDULER] {msg}"))
        self.update_cache_fn = update_cache_fn or (lambda: None)
        self.topology_map = {}
        self.lock = threading.Lock()
        self.active_queues = {}
        self.checkpoint_mgr = CheckpointManager()
        self.job_priority_queue = JobPriorityQueue()

    def _get_eligible_workers(self, privacy_level='standard'):
        """Filter workers based on privacy-level trust requirements."""
        try:
            from services.privacy import get_privacy_requirements
            reqs = get_privacy_requirements(privacy_level)
        except ImportError:
            reqs = {'min_trust_score': 0.0, 'require_tee': False, 'min_jobs_completed': 0}

        if privacy_level == 'standard':
            return self.db.get_active_workers()

        # Use trust-filtered query
        try:
            workers = self.db.get_trusted_workers(
                min_trust=reqs.get('min_trust_score', 0.0),
                require_tee=reqs.get('require_tee', False),
                min_jobs=reqs.get('min_jobs_completed', 0),
            )
            if workers:
                self.log_fn(
                    f"Privacy-aware scheduling ({privacy_level}): "
                    f"{len(workers)} eligible workers (trust>={reqs.get('min_trust_score', 0)}, "
                    f"tee={reqs.get('require_tee', False)})"
                )
                return workers
            else:
                self.log_fn(
                    f"No workers meet {privacy_level} requirements, falling back to all active workers",
                    type="WARN"
                )
                return self.db.get_active_workers()
        except Exception as e:
            self.log_fn(f"Trust-filtered query failed: {e}, using all workers", type="WARN")
            return self.db.get_active_workers()

    def schedule_job(self, job_spec, current_mission, coordinator_topology, get_dataset_info_fn):
        import elysium_coordinator
        import elysium_geo

        self.log_fn("Orchestrator: Initializing Work Stealing Swarm...")

        job_id = current_mission["job_id"]
        hyperparams = job_spec.get("HyperParameters", {})
        dataset_name = hyperparams.get("dataset")
        model_name = hyperparams.get("model") or job_spec.get("model")

        total_rows = 10000
        if dataset_name:
            total_rows = get_dataset_info_fn(dataset_name)

        # Privacy-aware worker filtering
        privacy_level = hyperparams.get("privacy_level", "standard")
        workers = self._get_eligible_workers(privacy_level)
        num_workers = max(len(workers), 1)
        adaptive_batch = max(50, min(500, total_rows // (num_workers * 10)))
        self.log_fn(f"Adaptive sharding: {total_rows} items, {num_workers} workers -> batch_size={adaptive_batch}")

        queue = TaskQueue(
            job_id, total_rows, batch_size=adaptive_batch,
            redis_client=self.redis_client, log_fn=self.log_fn
        )
        queue.set_mission_ref(current_mission)
        self.active_queues[job_id] = queue

        # Initialize hierarchical aggregator
        hierarchical_aggregator = elysium_coordinator.HierarchicalAggregator(
            region_key="GLOBAL",
            level="GLOBAL",
            parent_url=None,
        )
        hierarchical_aggregator.min_workers_to_aggregate = max(1, num_workers // 3)

        # Geo-aware scheduling
        workers_by_region = self.db.get_active_workers_by_region()
        for rgn, rworkers in workers_by_region.items():
            coord = coordinator_topology.get_coordinator(rgn)
            coord_url = coord['url'] if coord else None
            self.log_fn(f"Region {rgn}: {len(rworkers)} workers, coordinator: {coord_url or 'MASTER'}")

        # Create JSON Config
        job_dir = self.storage_dir / "jobs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        config_path = job_dir / "job_config.json"

        job_credentials = {}
        for cred_key in ('hf_token', 'credentials'):
            if hyperparams.get(cred_key):
                job_credentials[cred_key] = hyperparams.pop(cred_key)

        job_config = {
            "job_id": job_id,
            "mode": "work_stealing",
            "model_id": model_name,
            "dataset": dataset_name,
            "hyperparameters": hyperparams,
            "credentials": job_credentials,
            "coordinator_url": None
        }

        if workers_by_region:
            largest_region = max(workers_by_region, key=lambda r: len(workers_by_region[r]))
            coord = coordinator_topology.get_coordinator(largest_region)
            job_config["coordinator_url"] = coord['url'] if coord else None

        with open(config_path, 'w') as f:
            json.dump(job_config, f, indent=2)

        self.log_fn(f"Saved job configuration to {config_path}")

        with self.lock:
            for w in workers:
                worker_spec = job_spec.copy()
                worker_spec['ConfigUrl'] = f"/api/storage/jobs/{job_id}/job_config.json"
                worker_spec['HyperParameters']['mode'] = 'work_stealing'
                
                # Expose credentials as Environment Variables for SandboxedProcess
                if 'Environment' not in worker_spec:
                    worker_spec['Environment'] = {}
                if 'hf_token' in job_credentials:
                    worker_spec['Environment']['HF_TOKEN'] = job_credentials['hf_token']

                self.topology_map[w['worker_id']] = worker_spec

        self.log_fn(f"Job {job_id} ready. {queue.remaining()} tasks queued.")
        self.update_cache_fn()

        return hierarchical_aggregator

    def schedule_pipeline_job(self, job_spec, current_mission, coordinator_topology,
                              get_dataset_info_fn, pipeline_topology=None):
        """
        Schedule a SWARM pipeline-parallel job.

        Instead of work-stealing (data-parallel shards), this assigns each worker
        a pipeline stage (model shard). Workers receive only their layer range
        and communicate activations/gradients with neighboring stages.

        Args:
            job_spec: Job specification dict.
            current_mission: Mission state dict.
            coordinator_topology: Coordinator topology object.
            get_dataset_info_fn: Callable to get dataset size.
            pipeline_topology: Pre-computed PipelineTopology (optional).
        """
        self.log_fn("Orchestrator: Initializing SWARM Pipeline...")

        job_id = current_mission["job_id"]
        hyperparams = job_spec.get("HyperParameters", {})
        dataset_name = hyperparams.get("dataset")
        model_name = hyperparams.get("model") or job_spec.get("model")
        pipeline_params = hyperparams.get("pipeline", {})

        workers = self.db.get_active_workers()
        num_workers = max(len(workers), 1)

        # Build pipeline topology if not provided
        if pipeline_topology is None:
            try:
                from training.swarm_pipeline_engine import (
                    SwarmTopologyManager, WorkerInfo, PipelineTopology,
                )

                # Convert DB workers to WorkerInfo
                worker_infos = []
                for w in workers:
                    hw = w.get('hardware', {}) or {}
                    worker_infos.append(WorkerInfo(
                        worker_id=w['worker_id'],
                        address=w.get('address', ''),
                        gpu_vram_mb=hw.get('vram_mb', 24000),
                        gpu_tflops=hw.get('tflops', 40),
                        bandwidth_mbps=hw.get('bandwidth_mbps', 100),
                        latency_ms=hw.get('latency_ms', 50),
                        cluster_id=w.get('region', ''),
                        is_alive=True,
                    ))

                # Estimate total layers from model config
                total_layers = pipeline_params.get('total_layers', 32)
                redundancy = pipeline_params.get('redundancy_factor', 2)

                topo_mgr = SwarmTopologyManager(
                    latency_threshold_ms=pipeline_params.get('latency_threshold_ms', 50.0),
                )
                pipeline_topology = topo_mgr.build_topology(
                    workers=worker_infos,
                    total_layers=total_layers,
                    redundancy_factor=redundancy,
                    job_id=job_id,
                )

                self.log_fn(
                    f"Pipeline topology: {pipeline_topology.total_stages} stages "
                    f"across {len(pipeline_topology.clusters)} clusters"
                )

            except Exception as e:
                self.log_fn(f"Pipeline topology build failed: {e}, falling back to equal split")
                # Fallback: equal layer split across workers
                total_layers = pipeline_params.get('total_layers', 32)
                layers_per_worker = max(1, total_layers // num_workers)
                pipeline_topology = None

        # Create job config for each worker
        job_dir = self.storage_dir / "jobs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        job_credentials = {}
        for cred_key in ('hf_token', 'credentials'):
            if hyperparams.get(cred_key):
                job_credentials[cred_key] = hyperparams.pop(cred_key)

        # Save topology for workers to fetch
        if pipeline_topology:
            topo_path = job_dir / "pipeline_topology.json"
            with open(topo_path, 'w') as f:
                json.dump(pipeline_topology.to_dict(), f, indent=2)
            self.log_fn(f"Pipeline topology saved to {topo_path}")

        with self.lock:
            for w in workers:
                wid = w['worker_id']
                worker_spec = job_spec.copy()

                # Find this worker's stage assignment
                stage_info = {}
                if pipeline_topology:
                    assignment = pipeline_topology.get_stage_for_worker(wid)
                    if assignment:
                        stage_info = {
                            'stage_id': assignment.stage_id,
                            'layer_start': assignment.layer_start,
                            'layer_end': assignment.layer_end,
                            'cluster_id': assignment.cluster_id,
                            'total_stages': pipeline_topology.total_stages,
                            'peer_stages': pipeline_topology.get_peer_stages(assignment.stage_id),
                        }

                # Build pipeline-specific job config
                pipeline_config = {
                    "job_id": job_id,
                    "mode": "swarm_pipeline",
                    "model_id": model_name,
                    "dataset": dataset_name,
                    "hyperparameters": {
                        **hyperparams,
                        "pipeline": pipeline_params,
                    },
                    "pipeline_stage": stage_info,
                    "credentials": job_credentials,
                }

                config_path = job_dir / f"job_config_{wid}.json"
                with open(config_path, 'w') as f:
                    json.dump(pipeline_config, f, indent=2)

                worker_spec['ConfigUrl'] = f"/api/storage/jobs/{job_id}/job_config_{wid}.json"
                worker_spec['HyperParameters']['mode'] = 'swarm_pipeline'

                if 'Environment' not in worker_spec:
                    worker_spec['Environment'] = {}
                if 'hf_token' in job_credentials:
                    worker_spec['Environment']['HF_TOKEN'] = job_credentials['hf_token']
                if stage_info:
                    worker_spec['Environment']['ELYSIUM_PIPELINE_STAGE'] = str(
                        stage_info.get('stage_id', 0)
                    )

                self.topology_map[wid] = worker_spec

        self.log_fn(
            f"Pipeline job {job_id} scheduled: {num_workers} workers, "
            f"model={model_name}"
        )
        self.update_cache_fn()
