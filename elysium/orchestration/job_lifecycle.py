"""
Job Lifecycle State Machine for Elysium 2.0

Replaces the ad-hoc status string mutations scattered throughout
elysium_master.py (e.g. ``ACTIVE_MISSIONS[job_id]["status"] = "COMPLETED"``)
with a proper state machine that enforces valid transitions and fires
callbacks on each state change.

State diagram::

    PENDING --> QUEUED --> SCHEDULING --> RUNNING
       |          |           |            |  |  |
       v          v           v            v  |  v
    CANCELLED  CANCELLED   CANCELLED/   AGGR  | CHKPT
                            FAILED       |    |   |
                                         v    |   v
                                       RUNNING<+  RUNNING
                                         |         |
                                         v         v
                                      COMPLETED  COMPLETED
                                      FAILED     FAILED

    FAILED --> PENDING  (retry)
"""

import time
import threading
import logging
from enum import Enum
from typing import Dict, List, Optional, Callable, Any
from collections import defaultdict
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


class JobState(Enum):
    """All possible states a training job can occupy."""
    PENDING = "PENDING"
    QUEUED = "QUEUED"
    SCHEDULING = "SCHEDULING"
    RUNNING = "RUNNING"
    AGGREGATING = "AGGREGATING"
    CHECKPOINTING = "CHECKPOINTING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


# Maps each state to the set of states it can legally transition to.
VALID_TRANSITIONS: Dict[JobState, set] = {
    JobState.PENDING:       {JobState.QUEUED, JobState.CANCELLED},
    JobState.QUEUED:        {JobState.SCHEDULING, JobState.CANCELLED},
    JobState.SCHEDULING:    {JobState.RUNNING, JobState.FAILED, JobState.CANCELLED},
    JobState.RUNNING:       {JobState.AGGREGATING, JobState.CHECKPOINTING,
                             JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED},
    JobState.AGGREGATING:   {JobState.RUNNING, JobState.COMPLETED, JobState.FAILED},
    JobState.CHECKPOINTING: {JobState.RUNNING, JobState.COMPLETED, JobState.FAILED},
    JobState.COMPLETED:     set(),  # terminal
    JobState.FAILED:        {JobState.PENDING},  # allow retry
    JobState.CANCELLED:     set(),  # terminal
}

# Convenience set used for queries.
TERMINAL_STATES = frozenset({JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED})
ACTIVE_STATES = frozenset({
    JobState.QUEUED, JobState.SCHEDULING, JobState.RUNNING,
    JobState.AGGREGATING, JobState.CHECKPOINTING,
})


@dataclass
class _TransitionRecord:
    """Immutable record of a single state transition."""
    from_state: JobState
    to_state: JobState
    timestamp: float
    metadata: Optional[dict] = None


@dataclass
class _JobEntry:
    """Internal bookkeeping for a tracked job."""
    state: JobState
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    history: List[_TransitionRecord] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


class InvalidTransitionError(Exception):
    """Raised when a caller attempts a state transition that violates the
    state machine rules defined in ``VALID_TRANSITIONS``."""


class JobLifecycle:
    """Manages job state transitions with validation, callbacks, and optional
    persistence.

    Thread safety
    -------------
    All public methods acquire ``self._lock`` so the instance is safe to share
    across Flask request threads and the background aggregation thread.

    Persistence
    -----------
    If a ``state_store`` is supplied it must expose:

    * ``save(job_id: str, state: str, metadata: dict) -> None``
    * ``load(job_id: str) -> Optional[dict]``   (returns ``{"state": str, "metadata": dict}`` or None)
    * ``load_all() -> Dict[str, dict]``

    This allows plugging in SQLite / PostgreSQL / Redis without coupling
    the state machine to any specific backend.

    Parameters
    ----------
    state_store : object, optional
        Backend for durable state persistence (see above).
    max_history : int
        Maximum transition records retained per job.  Default 100.
    """

    def __init__(self, state_store: Any = None, max_history: int = 100):
        self._jobs: Dict[str, _JobEntry] = {}
        self._callbacks: Dict[JobState, List[Callable]] = defaultdict(list)
        self._state_store = state_store
        self._max_history = max_history
        self._lock = threading.Lock()

        # Hydrate from persistent store on startup.
        if self._state_store is not None:
            self._hydrate()

        logger.info("JobLifecycle initialized (store=%s)", type(state_store).__name__)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def create_job(
        self,
        job_id: str,
        initial_state: JobState = JobState.PENDING,
        metadata: Optional[dict] = None,
    ) -> bool:
        """Register a new job.  Returns ``True`` on success, ``False`` if
        the ``job_id`` already exists."""
        with self._lock:
            if job_id in self._jobs:
                logger.warning("create_job called for existing job_id=%s", job_id)
                return False

            entry = _JobEntry(
                state=initial_state,
                metadata=metadata or {},
            )
            self._jobs[job_id] = entry
            self._persist(job_id, entry)

            logger.info(
                "Job created: job_id=%s state=%s", job_id, initial_state.value
            )
            return True

    def transition(
        self,
        job_id: str,
        new_state: JobState,
        metadata: Optional[dict] = None,
    ) -> bool:
        """Attempt to transition ``job_id`` to ``new_state``.

        Parameters
        ----------
        job_id : str
        new_state : JobState
        metadata : dict, optional
            Arbitrary context attached to this transition (e.g. error message,
            worker that triggered it).

        Returns
        -------
        bool
            ``True`` if the transition succeeded.

        Raises
        ------
        KeyError
            If ``job_id`` has not been registered via ``create_job``.
        InvalidTransitionError
            If the transition violates ``VALID_TRANSITIONS``.
        """
        callbacks_to_fire: List[Callable] = []

        with self._lock:
            entry = self._jobs.get(job_id)
            if entry is None:
                raise KeyError(f"Unknown job_id: {job_id}")

            old_state = entry.state
            allowed = VALID_TRANSITIONS.get(old_state, set())

            if new_state not in allowed:
                raise InvalidTransitionError(
                    f"Cannot transition job {job_id} from "
                    f"{old_state.value} -> {new_state.value}. "
                    f"Allowed targets: {sorted(s.value for s in allowed)}"
                )

            # Record the transition.
            now = time.time()
            record = _TransitionRecord(
                from_state=old_state,
                to_state=new_state,
                timestamp=now,
                metadata=metadata,
            )
            entry.history.append(record)

            # Trim history if it exceeds the cap.
            if len(entry.history) > self._max_history:
                entry.history = entry.history[-self._max_history:]

            entry.state = new_state
            entry.updated_at = now
            if metadata:
                entry.metadata.update(metadata)

            self._persist(job_id, entry)

            # Snapshot callbacks while still under lock (list is copied so
            # the lock is not held during execution).
            callbacks_to_fire = list(self._callbacks.get(new_state, []))

        logger.info(
            "Job transition: job_id=%s %s -> %s%s",
            job_id,
            old_state.value,
            new_state.value,
            f" (meta={metadata})" if metadata else "",
        )

        # Fire callbacks outside the lock to avoid deadlocks in user code.
        for cb in callbacks_to_fire:
            try:
                cb(job_id, new_state, metadata)
            except Exception:
                logger.exception(
                    "Callback error on %s -> %s for job %s",
                    old_state.value, new_state.value, job_id,
                )

        return True

    def get_state(self, job_id: str) -> Optional[JobState]:
        """Return the current state, or ``None`` if the job is not tracked."""
        with self._lock:
            entry = self._jobs.get(job_id)
            return entry.state if entry is not None else None

    def get_job_info(self, job_id: str) -> Optional[dict]:
        """Return a read-only snapshot of a job's full state and history."""
        with self._lock:
            entry = self._jobs.get(job_id)
            if entry is None:
                return None
            return {
                "job_id": job_id,
                "state": entry.state.value,
                "created_at": entry.created_at,
                "updated_at": entry.updated_at,
                "metadata": dict(entry.metadata),
                "history": [
                    {
                        "from": r.from_state.value,
                        "to": r.to_state.value,
                        "timestamp": r.timestamp,
                        "metadata": r.metadata,
                    }
                    for r in entry.history
                ],
            }

    def on_transition(self, state: JobState, callback: Callable) -> None:
        """Register a callback to be invoked whenever *any* job enters
        ``state``.

        The callback signature is ``(job_id: str, state: JobState, metadata: dict | None) -> None``.
        Callbacks execute outside the internal lock so they may safely call
        other ``JobLifecycle`` methods, but they should be lightweight to avoid
        delaying subsequent transitions.
        """
        with self._lock:
            self._callbacks[state].append(callback)
        logger.debug("Registered callback for state %s", state.value)

    def get_all_jobs(self) -> Dict[str, JobState]:
        """Return a snapshot mapping every tracked job_id to its current state."""
        with self._lock:
            return {jid: entry.state for jid, entry in self._jobs.items()}

    def get_jobs_by_state(self, state: JobState) -> List[str]:
        """Return a list of job_ids currently in the given state."""
        with self._lock:
            return [
                jid for jid, entry in self._jobs.items()
                if entry.state == state
            ]

    def get_active_jobs(self) -> List[str]:
        """Return job_ids that are in a non-terminal active state."""
        with self._lock:
            return [
                jid for jid, entry in self._jobs.items()
                if entry.state in ACTIVE_STATES
            ]

    def get_history(self, job_id: str) -> List[dict]:
        """Return the transition history for a job as a list of dicts.

        Raises ``KeyError`` if the job is not tracked.
        """
        with self._lock:
            entry = self._jobs.get(job_id)
            if entry is None:
                raise KeyError(f"Unknown job_id: {job_id}")
            return [
                {
                    "from": r.from_state.value,
                    "to": r.to_state.value,
                    "timestamp": r.timestamp,
                    "metadata": r.metadata,
                }
                for r in entry.history
            ]

    def remove_job(self, job_id: str) -> bool:
        """Remove a job from tracking.  Returns ``True`` if the job existed.

        Only jobs in terminal states (COMPLETED, FAILED, CANCELLED) may be
        removed.  Raises ``InvalidTransitionError`` otherwise.
        """
        with self._lock:
            entry = self._jobs.get(job_id)
            if entry is None:
                return False
            if entry.state not in TERMINAL_STATES:
                raise InvalidTransitionError(
                    f"Cannot remove job {job_id} in non-terminal state {entry.state.value}"
                )
            del self._jobs[job_id]
        logger.info("Job removed: job_id=%s", job_id)
        return True

    def get_stats(self) -> dict:
        """Return a summary of tracked jobs by state."""
        with self._lock:
            counts: Dict[str, int] = defaultdict(int)
            for entry in self._jobs.values():
                counts[entry.state.value] += 1
            return {
                "total_jobs": len(self._jobs),
                "by_state": dict(counts),
                "active": sum(
                    1 for e in self._jobs.values() if e.state in ACTIVE_STATES
                ),
                "terminal": sum(
                    1 for e in self._jobs.values() if e.state in TERMINAL_STATES
                ),
            }

    # ------------------------------------------------------------------
    # Persistence helpers
    # ------------------------------------------------------------------

    def _persist(self, job_id: str, entry: _JobEntry) -> None:
        """Persist a job entry to the state store (if configured).

        Must be called while holding ``self._lock``.
        """
        if self._state_store is None:
            return
        try:
            self._state_store.save(
                job_id,
                entry.state.value,
                {
                    "created_at": entry.created_at,
                    "updated_at": entry.updated_at,
                    "metadata": entry.metadata,
                },
            )
        except Exception:
            logger.exception("Failed to persist state for job %s", job_id)

    def _hydrate(self) -> None:
        """Load all jobs from the state store on startup.

        Must be called during ``__init__`` (before the instance is shared).
        """
        if self._state_store is None:
            return
        try:
            all_jobs = self._state_store.load_all()
        except Exception:
            logger.exception("Failed to hydrate jobs from state store")
            return

        for job_id, data in all_jobs.items():
            try:
                state = JobState(data["state"])
            except (KeyError, ValueError):
                logger.warning("Skipping job %s with invalid state: %s", job_id, data)
                continue
            meta = data.get("metadata", {})
            entry = _JobEntry(
                state=state,
                created_at=meta.get("created_at", time.time()),
                updated_at=meta.get("updated_at", time.time()),
                metadata=meta.get("metadata", {}),
            )
            self._jobs[job_id] = entry

        logger.info("Hydrated %d jobs from state store", len(self._jobs))
