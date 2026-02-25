"""
Raft state machine -- applies committed log entries to Redis state.

Each command flowing through the Raft log has the shape::

    {
        "type": "<COMMAND_TYPE>",
        "data": { ... }
    }

The ``RaftStateMachine`` dispatches each command to a typed handler which
writes the corresponding keys into Redis so that every master node
(leader *and* followers) converges on identical state.

Redis key conventions
---------------------
* ``elysium:missions:{job_id}``       -- Hash of job metadata
* ``elysium:missions:index``           -- Sorted-set of job_ids by create time
* ``elysium:worker_tokens``            -- Hash  worker_id -> token
* ``elysium:workers:{worker_id}``      -- Hash of worker metadata
* ``elysium:workers:index``            -- Set of registered worker_ids
* ``elysium:tasks:{task_id}``          -- Hash of task metadata
* ``elysium:checkpoints:{job_id}``     -- Hash of checkpoint metadata
* ``elysium:gradients:{job_id}:{round}`` -- Hash of aggregated-gradient info

Usage:
    from elysium.consensus.raft_state_machine import RaftStateMachine
    sm = RaftStateMachine(redis_client)
    # Wire into Raft:
    raft = init_raft(..., apply_callback=sm.apply)
"""

from __future__ import annotations

import json
import logging
import time
import threading
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger("elysium.raft.state_machine")


class RaftStateMachine:
    """Applies Raft log entries to Redis state.

    Command types
    -------------
    START_JOB           Create job/mission in Redis.
    COMPLETE_JOB        Mark a job as complete.
    REGISTER_WORKER     Store a worker and its auth token.
    DEREGISTER_WORKER   Remove a worker from the registry.
    COMPLETE_TASK       Mark a task as complete, update job progress.
    UPDATE_CHECKPOINT   Store/update checkpoint metadata for a job.
    GRADIENT_AGGREGATED Store the result of a gradient aggregation round.
    """

    def __init__(self, redis_client) -> None:
        self._redis = redis_client
        self._lock = threading.Lock()

        self._handlers: Dict[str, Callable[[Dict], Any]] = {
            "START_JOB": self._handle_start_job,
            "COMPLETE_JOB": self._handle_complete_job,
            "REGISTER_WORKER": self._handle_register_worker,
            "DEREGISTER_WORKER": self._handle_deregister_worker,
            "COMPLETE_TASK": self._handle_complete_task,
            "UPDATE_CHECKPOINT": self._handle_update_checkpoint,
            "GRADIENT_AGGREGATED": self._handle_gradient_aggregated,
        }

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------
    def apply(self, command: Dict) -> Any:
        """Apply a single command from the Raft log.

        This is the callback wired into ``RaftNode.apply_callback``.
        It is called strictly in log order with the node lock held,
        so no external locking is required.

        Parameters
        ----------
        command:
            ``{"type": "<CMD>", "data": { ... }}``.

        Returns
        -------
        The handler's return value (typically ``None`` or a small status dict).

        Raises
        ------
        ValueError
            If *command["type"]* is not recognised.
        """
        cmd_type = command.get("type")
        if cmd_type is None:
            raise ValueError("Command missing 'type' field")

        handler = self._handlers.get(cmd_type)
        if handler is None:
            raise ValueError(f"Unknown command type: {cmd_type}")

        data = command.get("data", {})
        try:
            result = handler(data)
            logger.debug("Applied %s: %s", cmd_type, _truncate(data))
            return result
        except Exception:
            logger.exception("Handler for %s raised an exception", cmd_type)
            raise

    def register_handler(self, cmd_type: str, handler: Callable[[Dict], Any]) -> None:
        """Register (or override) a handler for *cmd_type*.

        This allows downstream code to extend the state machine without
        subclassing.
        """
        self._handlers[cmd_type] = handler

    # ------------------------------------------------------------------
    # Handlers
    # ------------------------------------------------------------------
    def _handle_start_job(self, data: Dict) -> None:
        """Create a new job/mission in Redis.

        Expected *data* keys:
            job_id, model, dataset, owner, config (optional dict),
            num_tasks (optional int).
        """
        job_id = data["job_id"]
        key = f"elysium:missions:{job_id}"
        now = time.time()

        fields = {
            "job_id": job_id,
            "status": "RUNNING",
            "model": data.get("model", ""),
            "dataset": data.get("dataset", ""),
            "owner": data.get("owner", ""),
            "config": json.dumps(data.get("config", {})),
            "num_tasks": str(data.get("num_tasks", 0)),
            "completed_tasks": "0",
            "created_at": str(now),
            "updated_at": str(now),
        }

        with self._lock:
            pipe = self._redis.pipeline(transaction=True)
            pipe.hset(key, mapping=fields)
            pipe.zadd("elysium:missions:index", {job_id: now})
            pipe.execute()

        logger.info("START_JOB job_id=%s", job_id)

    def _handle_complete_job(self, data: Dict) -> None:
        """Mark a job as completed (or failed).

        Expected *data* keys:
            job_id, status (optional, default "COMPLETED"),
            result (optional dict/str).
        """
        job_id = data["job_id"]
        key = f"elysium:missions:{job_id}"
        now = str(time.time())
        status = data.get("status", "COMPLETED")
        result = data.get("result")

        updates: Dict[str, str] = {
            "status": status,
            "updated_at": now,
            "completed_at": now,
        }
        if result is not None:
            updates["result"] = json.dumps(result) if isinstance(result, dict) else str(result)

        with self._lock:
            self._redis.hset(key, mapping=updates)

        logger.info("COMPLETE_JOB job_id=%s status=%s", job_id, status)

    def _handle_register_worker(self, data: Dict) -> None:
        """Register a worker node.

        Expected *data* keys:
            worker_id, token, gpu_model (optional), vram_mb (optional),
            hostname (optional), url (optional).
        """
        worker_id = data["worker_id"]
        token = data["token"]
        now = str(time.time())

        worker_fields = {
            "worker_id": worker_id,
            "status": "ONLINE",
            "gpu_model": data.get("gpu_model", "unknown"),
            "vram_mb": str(data.get("vram_mb", 0)),
            "hostname": data.get("hostname", ""),
            "url": data.get("url", ""),
            "registered_at": now,
            "last_seen": now,
        }

        with self._lock:
            pipe = self._redis.pipeline(transaction=True)
            pipe.hset(f"elysium:workers:{worker_id}", mapping=worker_fields)
            pipe.hset("elysium:worker_tokens", worker_id, token)
            pipe.sadd("elysium:workers:index", worker_id)
            pipe.execute()

        logger.info("REGISTER_WORKER worker_id=%s", worker_id)

    def _handle_deregister_worker(self, data: Dict) -> None:
        """Remove a worker from the registry.

        Expected *data* keys:
            worker_id.
        """
        worker_id = data["worker_id"]

        with self._lock:
            pipe = self._redis.pipeline(transaction=True)
            pipe.delete(f"elysium:workers:{worker_id}")
            pipe.hdel("elysium:worker_tokens", worker_id)
            pipe.srem("elysium:workers:index", worker_id)
            pipe.execute()

        logger.info("DEREGISTER_WORKER worker_id=%s", worker_id)

    def _handle_complete_task(self, data: Dict) -> None:
        """Mark a single task as complete, increment job progress.

        Expected *data* keys:
            task_id, job_id, worker_id, result (optional dict).
        """
        task_id = data["task_id"]
        job_id = data["job_id"]
        worker_id = data.get("worker_id", "")
        now = str(time.time())

        task_fields = {
            "task_id": task_id,
            "job_id": job_id,
            "worker_id": worker_id,
            "status": "COMPLETED",
            "completed_at": now,
        }
        result = data.get("result")
        if result is not None:
            task_fields["result"] = json.dumps(result) if isinstance(result, dict) else str(result)

        job_key = f"elysium:missions:{job_id}"

        with self._lock:
            pipe = self._redis.pipeline(transaction=True)
            pipe.hset(f"elysium:tasks:{task_id}", mapping=task_fields)
            pipe.hincrby(job_key, "completed_tasks", 1)
            pipe.hset(job_key, "updated_at", now)
            pipe.execute()

            # Check if all tasks are done (auto-complete job)
            job_data = self._redis.hgetall(job_key)
            num_tasks = int(job_data.get("num_tasks", job_data.get(b"num_tasks", 0)))
            completed = int(job_data.get("completed_tasks", job_data.get(b"completed_tasks", 0)))
            if num_tasks > 0 and completed >= num_tasks:
                self._redis.hset(job_key, mapping={
                    "status": "COMPLETED",
                    "completed_at": now,
                    "updated_at": now,
                })
                logger.info("Job %s auto-completed (all %d tasks done)", job_id, num_tasks)

        logger.info("COMPLETE_TASK task_id=%s job_id=%s", task_id, job_id)

    def _handle_update_checkpoint(self, data: Dict) -> None:
        """Store or update checkpoint metadata for a job.

        Expected *data* keys:
            job_id, epoch (int), step (int), path (str),
            loss (optional float), metrics (optional dict).
        """
        job_id = data["job_id"]
        now = str(time.time())
        key = f"elysium:checkpoints:{job_id}"

        fields = {
            "job_id": job_id,
            "epoch": str(data.get("epoch", 0)),
            "step": str(data.get("step", 0)),
            "path": data.get("path", ""),
            "updated_at": now,
        }
        loss = data.get("loss")
        if loss is not None:
            fields["loss"] = str(loss)
        metrics = data.get("metrics")
        if metrics is not None:
            fields["metrics"] = json.dumps(metrics)

        with self._lock:
            self._redis.hset(key, mapping=fields)

        logger.info("UPDATE_CHECKPOINT job_id=%s epoch=%s step=%s",
                     job_id, fields["epoch"], fields["step"])

    def _handle_gradient_aggregated(self, data: Dict) -> None:
        """Record the result of a gradient aggregation round.

        Expected *data* keys:
            job_id, round (int), participants (list[str]),
            aggregation_method (optional str), checksum (optional str).
        """
        job_id = data["job_id"]
        round_num = data.get("round", 0)
        now = str(time.time())
        key = f"elysium:gradients:{job_id}:{round_num}"

        participants = data.get("participants", [])
        fields = {
            "job_id": job_id,
            "round": str(round_num),
            "participants": json.dumps(participants),
            "num_participants": str(len(participants)),
            "aggregation_method": data.get("aggregation_method", "mean"),
            "checksum": data.get("checksum", ""),
            "created_at": now,
        }

        with self._lock:
            self._redis.hset(key, mapping=fields)

        logger.info("GRADIENT_AGGREGATED job_id=%s round=%d participants=%d",
                     job_id, round_num, len(participants))


# ------------------------------------------------------------------
# Utility
# ------------------------------------------------------------------
def _truncate(d: Any, max_len: int = 120) -> str:
    """Return a truncated string representation for logging."""
    s = str(d)
    return s if len(s) <= max_len else s[:max_len] + "..."


__all__ = ["RaftStateMachine"]
