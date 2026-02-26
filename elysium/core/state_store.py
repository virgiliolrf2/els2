"""
Elysium 2.0 — Redis-Backed Persistent State Store
===================================================
Single source of truth for all runtime state in the Elysium Master cluster.

Design principles:
    * Redis is the canonical store.  AOF persistence is assumed (configured
      externally via ``appendonly yes``).
    * **Critical writes** (job transitions, worker registration) are proposed
      through Raft before being applied to Redis, guaranteeing consistency
      across a multi-master deployment.
    * **Non-critical writes** (heartbeats, transient metrics) go straight to
      Redis for minimal latency.
    * When Redis is unreachable the store falls back to a process-local
      in-memory dictionary so the master can continue operating in a
      degraded mode.  The fallback is *not* durable -- it exists only to
      keep the process alive until Redis recovers.

Usage:
    from elysium.core.config import config
    from elysium.core.state_store import StateStore

    store = StateStore(config.REDIS_URL)
    store.set_mission("job-123", {"status": "running", ...})
    mission = store.get_mission("job-123")
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Optional

logger = logging.getLogger("elysium.state_store")

# ---------------------------------------------------------------------------
# Key-prefix constants
# ---------------------------------------------------------------------------
_PREFIX = "elysium:"
_MISSIONS = f"{_PREFIX}missions:"
_ACTIVE_MISSIONS = f"{_PREFIX}active_missions"
_CURRENT_MISSION = f"{_PREFIX}current_mission"
_WORKER_TOKENS = f"{_PREFIX}worker_tokens:"
_ALL_WORKER_TOKENS = f"{_PREFIX}worker_tokens_index"
_E2E_CHANNELS = f"{_PREFIX}e2e_channels:"
_QUEUE_META = f"{_PREFIX}queue_meta:"


def _full_key(key: str) -> str:
    """Ensure *key* carries the global prefix exactly once."""
    if key.startswith(_PREFIX):
        return key
    return f"{_PREFIX}{key}"


# ---------------------------------------------------------------------------
# StateStore
# ---------------------------------------------------------------------------

class StateStore:
    """Redis-backed persistent state for the Elysium Master cluster.

    All runtime state lives in Redis.  Critical writes (job transitions,
    worker registration) go through Raft for consensus when a
    ``raft_node`` is provided.  Non-critical writes (metrics, heartbeats)
    go directly to Redis for low latency.

    Parameters
    ----------
    redis_url : str | None
        Redis connection string (``redis://host:port/db``).  When *None*
        the store starts in pure in-memory fallback mode.
    raft_node : object | None
        An optional Raft node exposing a ``propose(command: dict) -> bool``
        method.  When supplied, critical writes are routed through Raft
        before being applied to Redis.
    """

    def __init__(
        self,
        redis_url: Optional[str] = None,
        raft_node: Any = None,
    ) -> None:
        self._redis_url = redis_url
        self._raft_node = raft_node

        # In-memory fallback
        self._mem: dict[str, str] = {}
        self._mem_ttls: dict[str, float] = {}  # key -> expiry epoch
        self._mem_lock = threading.Lock()

        # Redis connection pool (lazily created)
        self._redis: Any = None  # redis.Redis instance
        self._pool: Any = None  # redis.ConnectionPool
        self._redis_lock = threading.Lock()
        self._redis_healthy = False

        if redis_url:
            self._connect_redis()

    # ------------------------------------------------------------------
    # Redis connection management
    # ------------------------------------------------------------------

    def _connect_redis(self) -> None:
        """Create (or re-create) the Redis connection pool."""
        try:
            import redis as _redis_lib
        except ImportError:
            logger.warning(
                "redis-py is not installed -- running in memory-only mode"
            )
            return

        try:
            with self._redis_lock:
                self._pool = _redis_lib.ConnectionPool.from_url(
                    self._redis_url,
                    max_connections=50,
                    socket_timeout=5.0,
                    socket_connect_timeout=5.0,
                    retry_on_timeout=True,
                    health_check_interval=30,
                    decode_responses=True,
                )
                self._redis = _redis_lib.Redis(connection_pool=self._pool)
                # Validate the connection immediately
                self._redis.ping()
                self._redis_healthy = True
                logger.info("Redis connection established: %s", self._redis_url)
        except Exception:
            logger.exception("Failed to connect to Redis -- falling back to memory")
            self._redis = None
            self._pool = None
            self._redis_healthy = False

    def _ensure_redis(self) -> bool:
        """Return *True* if a healthy Redis connection is available.

        If the connection is down, attempt a single reconnect.  The lock
        prevents multiple threads from racing into ``_connect_redis()``.
        """
        if self._redis is not None and self._redis_healthy:
            return True
        if not self._redis_url:
            return False
        with self._redis_lock:
            # Double-check after acquiring the lock
            if self._redis is not None and self._redis_healthy:
                return True
            self._connect_redis()
        return self._redis_healthy

    # ------------------------------------------------------------------
    # Raft integration
    # ------------------------------------------------------------------

    def _raft_propose(self, command: dict) -> bool:
        """Propose *command* through Raft consensus.

        Returns *True* if the command was committed by a quorum (or if
        Raft is not attached, in which case the caller proceeds with a
        direct write).
        """
        if self._raft_node is None:
            return True  # No Raft -- always succeed
        try:
            return self._raft_node.propose(command)
        except Exception:
            logger.exception("Raft proposal failed for command: %s", command.get("type"))
            return False

    # ------------------------------------------------------------------
    # Low-level Redis / fallback helpers
    # ------------------------------------------------------------------

    def _redis_get(self, key: str) -> Optional[str]:
        if self._ensure_redis():
            try:
                return self._redis.get(key)
            except Exception:
                logger.warning("Redis GET failed for key=%s, using fallback", key)
                self._redis_healthy = False
        return self._mem_get(key)

    def _redis_set(
        self, key: str, value: str, ttl: Optional[int] = None
    ) -> bool:
        if self._ensure_redis():
            try:
                if ttl is not None and ttl > 0:
                    self._redis.setex(key, ttl, value)
                else:
                    self._redis.set(key, value)
                return True
            except Exception:
                logger.warning("Redis SET failed for key=%s, using fallback", key)
                self._redis_healthy = False
        self._mem_set(key, value, ttl)
        return True

    def _redis_delete(self, key: str) -> bool:
        if self._ensure_redis():
            try:
                self._redis.delete(key)
                return True
            except Exception:
                logger.warning("Redis DELETE failed for key=%s, using fallback", key)
                self._redis_healthy = False
        self._mem_delete(key)
        return True

    def _redis_hset(self, name: str, key: str, value: str) -> bool:
        if self._ensure_redis():
            try:
                self._redis.hset(name, key, value)
                return True
            except Exception:
                logger.warning("Redis HSET failed for %s[%s], using fallback", name, key)
                self._redis_healthy = False
        # Fallback: encode as <name>::<key>
        self._mem_set(f"{name}::{key}", value, None)
        return True

    def _redis_hget(self, name: str, key: str) -> Optional[str]:
        if self._ensure_redis():
            try:
                return self._redis.hget(name, key)
            except Exception:
                logger.warning("Redis HGET failed for %s[%s], using fallback", name, key)
                self._redis_healthy = False
        return self._mem_get(f"{name}::{key}")

    def _redis_hgetall(self, name: str) -> dict[str, str]:
        if self._ensure_redis():
            try:
                return self._redis.hgetall(name) or {}
            except Exception:
                logger.warning("Redis HGETALL failed for %s, using fallback", name)
                self._redis_healthy = False
        return self._mem_hgetall(name)

    def _redis_hdel(self, name: str, key: str) -> bool:
        if self._ensure_redis():
            try:
                self._redis.hdel(name, key)
                return True
            except Exception:
                logger.warning("Redis HDEL failed for %s[%s], using fallback", name, key)
                self._redis_healthy = False
        self._mem_delete(f"{name}::{key}")
        return True

    # ------------------------------------------------------------------
    # In-memory fallback primitives
    # ------------------------------------------------------------------

    def _mem_get(self, key: str) -> Optional[str]:
        with self._mem_lock:
            expiry = self._mem_ttls.get(key)
            if expiry is not None and time.time() > expiry:
                self._mem.pop(key, None)
                self._mem_ttls.pop(key, None)
                return None
            return self._mem.get(key)

    def _mem_set(self, key: str, value: str, ttl: Optional[int]) -> None:
        with self._mem_lock:
            self._mem[key] = value
            if ttl is not None and ttl > 0:
                self._mem_ttls[key] = time.time() + ttl
            else:
                self._mem_ttls.pop(key, None)

    def _mem_delete(self, key: str) -> None:
        with self._mem_lock:
            self._mem.pop(key, None)
            self._mem_ttls.pop(key, None)

    def _mem_hgetall(self, name: str) -> dict[str, str]:
        """Simulate HGETALL from the flat ``_mem`` dict."""
        prefix = f"{name}::"
        result: dict[str, str] = {}
        with self._mem_lock:
            for k, v in self._mem.items():
                if k.startswith(prefix):
                    field = k[len(prefix):]
                    expiry = self._mem_ttls.get(k)
                    if expiry is not None and time.time() > expiry:
                        continue
                    result[field] = v
        return result

    # ------------------------------------------------------------------
    # Serialization helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize(value: Any) -> str:
        """Serialize *value* to a JSON string."""
        if isinstance(value, str):
            return value
        return json.dumps(value, separators=(",", ":"), default=str)

    @staticmethod
    def _deserialize(raw: Optional[str]) -> Any:
        """Deserialize a JSON string, returning *None* for missing data."""
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return raw

    # ==================================================================
    # PUBLIC API — Mission / Job state
    # ==================================================================

    def get_mission(self, job_id: str) -> Optional[dict]:
        """Retrieve the full mission document for *job_id*."""
        raw = self._redis_get(f"{_MISSIONS}{job_id}")
        return self._deserialize(raw)

    def set_mission(self, job_id: str, mission: dict, critical: bool = True) -> bool:
        """Persist a mission document.

        Parameters
        ----------
        job_id : str
            Unique job identifier.
        mission : dict
            Full mission payload.
        critical : bool
            When *True* (the default) the write is proposed through Raft
            before being applied to Redis.
        """
        payload = self._serialize(mission)

        if critical:
            ok = self._raft_propose({
                "type": "SET_MISSION",
                "job_id": job_id,
                "payload": payload,
            })
            if not ok:
                logger.error("Raft rejected SET_MISSION for job_id=%s", job_id)
                return False

        self._redis_set(f"{_MISSIONS}{job_id}", payload)
        # Also maintain the active-missions hash when status is active
        status = mission.get("status", "")
        if status in ("pending", "running", "queued"):
            self._redis_hset(_ACTIVE_MISSIONS, job_id, payload)
        else:
            self._redis_hdel(_ACTIVE_MISSIONS, job_id)
        return True

    def get_active_missions(self) -> dict[str, dict]:
        """Return all missions with an active status."""
        raw_map = self._redis_hgetall(_ACTIVE_MISSIONS)
        return {k: self._deserialize(v) for k, v in raw_map.items()}

    def set_current_mission(self, mission: dict) -> bool:
        """Mark *mission* as the globally current mission."""
        payload = self._serialize(mission)
        ok = self._raft_propose({
            "type": "SET_CURRENT_MISSION",
            "payload": payload,
        })
        if not ok:
            logger.error("Raft rejected SET_CURRENT_MISSION")
            return False
        self._redis_set(_CURRENT_MISSION, payload)
        return True

    def get_current_mission(self) -> Optional[dict]:
        """Return the globally current mission, if any."""
        raw = self._redis_get(_CURRENT_MISSION)
        return self._deserialize(raw)

    def load_all(self) -> dict[str, dict]:
        """Return all persisted jobs as ``{job_id: data_dict}``.

        Used by ``JobLifecycle._hydrate()`` to restore state on startup.
        Reads from the active-missions hash first, then scans for any
        mission keys that might have been moved out of the active set.
        """
        result: dict[str, dict] = {}

        # 1. Active missions hash (fast)
        active = self._redis_hgetall(_ACTIVE_MISSIONS)
        for job_id, raw in active.items():
            data = self._deserialize(raw)
            if isinstance(data, dict):
                result[job_id] = data

        # 2. Scan mission keys for completed/failed jobs not in the hash
        if self._ensure_redis():
            try:
                cursor = 0
                while True:
                    cursor, keys = self._redis.scan(
                        cursor=cursor, match=f"{_MISSIONS}*", count=200
                    )
                    # Filter to keys not already loaded from active set
                    missing_keys = []
                    for key in keys:
                        job_id = key.replace(_MISSIONS, "", 1) if isinstance(key, str) else key.decode().replace(_MISSIONS, "", 1)
                        if job_id not in result:
                            missing_keys.append((key, job_id))
                    # Batch fetch with MGET
                    if missing_keys:
                        raw_vals = self._redis.mget([k for k, _ in missing_keys])
                        for (key, job_id), raw in zip(missing_keys, raw_vals):
                            if raw is not None:
                                data = self._deserialize(raw)
                                if isinstance(data, dict):
                                    result[job_id] = data
                    if cursor == 0:
                        break
            except Exception:
                logger.debug("Redis SCAN for missions failed, using active set only")
        else:
            # Fallback: scan in-memory store
            prefix = _MISSIONS
            with self._mem_lock:
                for k, v in self._mem.items():
                    if k.startswith(prefix):
                        job_id = k[len(prefix):]
                        if job_id not in result:
                            data = self._deserialize(v)
                            if isinstance(data, dict):
                                result[job_id] = data

        return result

    # ==================================================================
    # PUBLIC API — Worker state
    # ==================================================================

    def register_worker_token(self, worker_id: str, token: str) -> bool:
        """Register an authentication token for *worker_id*.

        This is a critical write: the token registry must be consistent
        across all masters so that any master can validate a worker.
        """
        ok = self._raft_propose({
            "type": "REGISTER_WORKER_TOKEN",
            "worker_id": worker_id,
        })
        if not ok:
            logger.error(
                "Raft rejected REGISTER_WORKER_TOKEN for worker_id=%s",
                worker_id,
            )
            return False

        self._redis_set(f"{_WORKER_TOKENS}{worker_id}", token)
        self._redis_hset(_ALL_WORKER_TOKENS, worker_id, token)
        return True

    def get_worker_token(self, worker_id: str) -> Optional[str]:
        """Return the stored token for *worker_id*, or *None*."""
        return self._redis_get(f"{_WORKER_TOKENS}{worker_id}")

    def get_all_worker_tokens(self) -> dict[str, str]:
        """Return ``{worker_id: token}`` for every registered worker."""
        return self._redis_hgetall(_ALL_WORKER_TOKENS)

    def remove_worker_token(self, worker_id: str) -> bool:
        """De-register a worker's token (critical write)."""
        ok = self._raft_propose({
            "type": "REMOVE_WORKER_TOKEN",
            "worker_id": worker_id,
        })
        if not ok:
            logger.error(
                "Raft rejected REMOVE_WORKER_TOKEN for worker_id=%s",
                worker_id,
            )
            return False

        self._redis_delete(f"{_WORKER_TOKENS}{worker_id}")
        self._redis_hdel(_ALL_WORKER_TOKENS, worker_id)
        return True

    # ==================================================================
    # PUBLIC API — End-to-end encrypted channels
    # ==================================================================

    def store_e2e_channel(self, worker_id: str, channel_data: dict) -> bool:
        """Persist the E2E channel state for *worker_id*."""
        payload = self._serialize(channel_data)
        self._redis_set(f"{_E2E_CHANNELS}{worker_id}", payload)
        return True

    def get_e2e_channel(self, worker_id: str) -> Optional[dict]:
        """Return the E2E channel state for *worker_id*."""
        raw = self._redis_get(f"{_E2E_CHANNELS}{worker_id}")
        return self._deserialize(raw)

    # ==================================================================
    # PUBLIC API — Scheduler queue metadata
    # ==================================================================

    def store_queue_metadata(self, job_id: str, metadata: dict) -> bool:
        """Persist scheduler queue metadata for *job_id*."""
        payload = self._serialize(metadata)
        self._redis_set(f"{_QUEUE_META}{job_id}", payload)
        return True

    def get_queue_metadata(self, job_id: str) -> Optional[dict]:
        """Return scheduler queue metadata for *job_id*."""
        raw = self._redis_get(f"{_QUEUE_META}{job_id}")
        return self._deserialize(raw)

    # ==================================================================
    # PUBLIC API — Generic key/value operations
    # ==================================================================

    def get(self, key: str) -> Any:
        """Retrieve an arbitrary value by key."""
        raw = self._redis_get(_full_key(key))
        return self._deserialize(raw)

    def set(
        self,
        key: str,
        value: Any,
        ttl: Optional[int] = None,
        critical: bool = False,
    ) -> bool:
        """Store an arbitrary value.

        Parameters
        ----------
        key : str
            Logical key (will be auto-prefixed).
        value : any
            JSON-serializable value.
        ttl : int | None
            Optional time-to-live in seconds.
        critical : bool
            Route through Raft when *True*.
        """
        fk = _full_key(key)
        payload = self._serialize(value)

        if critical:
            ok = self._raft_propose({
                "type": "SET_KEY",
                "key": fk,
                "payload": payload,
            })
            if not ok:
                logger.error("Raft rejected SET_KEY for key=%s", fk)
                return False

        self._redis_set(fk, payload, ttl)
        return True

    def delete(self, key: str) -> bool:
        """Remove a key."""
        return self._redis_delete(_full_key(key))

    # ==================================================================
    # PUBLIC API — Health & diagnostics
    # ==================================================================

    def ping(self) -> bool:
        """Return *True* if the underlying Redis connection is alive."""
        if self._ensure_redis():
            try:
                return self._redis.ping()
            except Exception:
                self._redis_healthy = False
        return False

    def get_stats(self) -> dict:
        """Return diagnostic information about the state store."""
        stats: dict[str, Any] = {
            "redis_healthy": self._redis_healthy,
            "redis_url_configured": self._redis_url is not None,
            "raft_attached": self._raft_node is not None,
            "fallback_keys": len(self._mem),
        }

        if self._ensure_redis():
            try:
                info = self._redis.info(section="memory")
                stats["redis_used_memory_human"] = info.get(
                    "used_memory_human", "unknown"
                )
                stats["redis_connected_clients"] = self._redis.info(
                    section="clients"
                ).get("connected_clients", -1)

                dbinfo = self._redis.info(section="keyspace")
                total_keys = 0
                for db_section in dbinfo.values():
                    if isinstance(db_section, dict):
                        total_keys += db_section.get("keys", 0)
                stats["redis_total_keys"] = total_keys
            except Exception:
                logger.debug("Could not fetch Redis INFO for stats")

        return stats

    # ==================================================================
    # Apply callback (for Raft state machine)
    # ==================================================================

    def apply_raft_command(self, command: dict) -> None:
        """Apply a committed Raft command directly to Redis.

        This method is intended to be passed as the ``apply_callback``
        when constructing the ``RaftNode``, so that replicated commands
        from the leader are applied on followers as well.
        """
        cmd_type = command.get("type", "")

        if cmd_type == "SET_MISSION":
            job_id = command["job_id"]
            payload = command["payload"]
            self._redis_set(f"{_MISSIONS}{job_id}", payload)
            mission = self._deserialize(payload)
            status = mission.get("status", "") if isinstance(mission, dict) else ""
            if status in ("pending", "running", "queued"):
                self._redis_hset(_ACTIVE_MISSIONS, job_id, payload)
            else:
                self._redis_hdel(_ACTIVE_MISSIONS, job_id)

        elif cmd_type == "SET_CURRENT_MISSION":
            self._redis_set(_CURRENT_MISSION, command["payload"])

        elif cmd_type == "REGISTER_WORKER_TOKEN":
            worker_id = command["worker_id"]
            token = command.get("token", "")
            self._redis_set(f"{_WORKER_TOKENS}{worker_id}", token)
            self._redis_hset(_ALL_WORKER_TOKENS, worker_id, token)

        elif cmd_type == "REMOVE_WORKER_TOKEN":
            worker_id = command["worker_id"]
            self._redis_delete(f"{_WORKER_TOKENS}{worker_id}")
            self._redis_hdel(_ALL_WORKER_TOKENS, worker_id)

        elif cmd_type == "SET_KEY":
            self._redis_set(command["key"], command["payload"])

        else:
            logger.warning("Unknown Raft command type: %s", cmd_type)
