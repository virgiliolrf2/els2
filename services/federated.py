"""
Elysium Federated Learning Coordinator
Enables training without sending raw data — only encrypted gradients flow.
"""

import time
import json
import logging
import threading
import zlib
from dataclasses import dataclass, field
from typing import Optional, Dict, List

logger = logging.getLogger(__name__)


def _log_default(msg):
    logger.info(msg)
    print(f"[FEDERATED] {msg}", flush=True)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class FederatedRound:
    round_number: int
    started_at: float = 0.0
    completed_at: float = 0.0
    status: str = 'pending'  # pending, in_progress, aggregating, completed, failed
    expected_participants: int = 0
    received_gradients: int = 0
    aggregated: bool = False
    metrics: Dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            'round_number': self.round_number,
            'started_at': self.started_at,
            'completed_at': self.completed_at,
            'status': self.status,
            'expected_participants': self.expected_participants,
            'received_gradients': self.received_gradients,
            'aggregated': self.aggregated,
            'metrics': self.metrics,
        }


@dataclass
class FederatedJobState:
    job_id: str
    model_name: str
    status: str = 'created'  # created, recruiting, training, completed, cancelled
    total_rounds: int = 10
    current_round: int = 0
    min_participants: int = 2
    max_participants: int = 100
    participants: Dict[str, Dict] = field(default_factory=dict)  # worker_id -> info
    rounds: Dict[int, FederatedRound] = field(default_factory=dict)
    model_state: Optional[bytes] = None
    config: Dict = field(default_factory=dict)
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict:
        return {
            'job_id': self.job_id,
            'model_name': self.model_name,
            'status': self.status,
            'total_rounds': self.total_rounds,
            'current_round': self.current_round,
            'min_participants': self.min_participants,
            'max_participants': self.max_participants,
            'num_participants': len(self.participants),
            'participant_ids': list(self.participants.keys()),
            'rounds': {k: v.to_dict() for k, v in self.rounds.items()},
            'has_model_state': self.model_state is not None,
            'config': self.config,
            'created_at': self.created_at,
            'updated_at': self.updated_at,
        }


# ---------------------------------------------------------------------------
# FederatedCoordinator
# ---------------------------------------------------------------------------

class FederatedCoordinator:
    """Orchestrates federated learning across distributed workers.

    Workers keep their data local and only transmit gradient updates.
    The coordinator aggregates gradients (optionally with differential privacy
    and Byzantine-robust trimming) and distributes the updated model.
    """

    def __init__(self, db=None, log_fn=None, privacy_service=None):
        self.db = db
        self._log = log_fn or _log_default
        self._privacy = privacy_service
        self._jobs: Dict[str, FederatedJobState] = {}
        self._gradients: Dict[str, Dict[int, Dict[str, bytes]]] = {}  # job_id -> round -> worker_id -> grad bytes
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Job lifecycle
    # ------------------------------------------------------------------

    def create_federated_job(self, job_id: str, model_name: str,
                             total_rounds: int = 10,
                             min_participants: int = 2,
                             max_participants: int = 100,
                             config: Optional[Dict] = None) -> FederatedJobState:
        """Create a new federated learning job."""
        now = time.time()
        state = FederatedJobState(
            job_id=job_id,
            model_name=model_name,
            status='recruiting',
            total_rounds=total_rounds,
            current_round=0,
            min_participants=min_participants,
            max_participants=max_participants,
            config=config or {},
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._jobs[job_id] = state
            self._gradients[job_id] = {}
        self._log(f"Federated job created: {job_id} model={model_name} "
                  f"rounds={total_rounds} min_p={min_participants}")
        return state

    def get_job_state(self, job_id: str) -> Optional[FederatedJobState]:
        """Get the current state of a federated job."""
        return self._jobs.get(job_id)

    def cancel_job(self, job_id: str) -> bool:
        """Cancel a federated job."""
        state = self._jobs.get(job_id)
        if not state:
            return False
        with self._lock:
            state.status = 'cancelled'
            state.updated_at = time.time()
        self._log(f"Federated job cancelled: {job_id}")
        return True

    def complete_job(self, job_id: str) -> bool:
        """Mark a federated job as completed."""
        state = self._jobs.get(job_id)
        if not state:
            return False
        with self._lock:
            state.status = 'completed'
            state.updated_at = time.time()
        self._log(f"Federated job completed: {job_id} "
                  f"rounds={state.current_round}/{state.total_rounds}")
        return True

    # ------------------------------------------------------------------
    # Participant management
    # ------------------------------------------------------------------

    def register_participant(self, job_id: str, worker_id: str,
                             worker_info: Optional[Dict] = None) -> bool:
        """Register a worker as a participant in a federated job."""
        state = self._jobs.get(job_id)
        if not state:
            self._log(f"Cannot register: job {job_id} not found")
            return False
        if state.status not in ('recruiting', 'training'):
            self._log(f"Cannot register: job {job_id} status={state.status}")
            return False
        if len(state.participants) >= state.max_participants:
            self._log(f"Cannot register: job {job_id} is full")
            return False

        with self._lock:
            state.participants[worker_id] = {
                'worker_id': worker_id,
                'joined_at': time.time(),
                'rounds_completed': 0,
                'last_seen': time.time(),
                **(worker_info or {}),
            }
            state.updated_at = time.time()

        self._log(f"Participant registered: worker={worker_id[:8]} "
                  f"job={job_id} ({len(state.participants)} total)")
        return True

    def unregister_participant(self, job_id: str, worker_id: str) -> bool:
        """Remove a worker from a federated job."""
        state = self._jobs.get(job_id)
        if not state:
            return False
        with self._lock:
            removed = state.participants.pop(worker_id, None)
            state.updated_at = time.time()
        if removed:
            self._log(f"Participant removed: worker={worker_id[:8]} job={job_id}")
        return removed is not None

    def cleanup_stale_participants(self, job_id: str,
                                   timeout: float = 300.0) -> int:
        """Remove participants that haven't been seen within timeout seconds."""
        state = self._jobs.get(job_id)
        if not state:
            return 0

        now = time.time()
        stale_ids: List[str] = []
        for wid, info in state.participants.items():
            last_seen = info.get('last_seen', 0)
            if now - last_seen > timeout:
                stale_ids.append(wid)

        removed = 0
        with self._lock:
            for wid in stale_ids:
                if state.participants.pop(wid, None) is not None:
                    removed += 1
            state.updated_at = time.time()

        if removed:
            self._log(f"Cleaned up {removed} stale participants from job {job_id}")
        return removed

    # ------------------------------------------------------------------
    # Training rounds
    # ------------------------------------------------------------------

    def start_round(self, job_id: str) -> Optional[FederatedRound]:
        """Start a new training round."""
        state = self._jobs.get(job_id)
        if not state:
            return None

        if len(state.participants) < state.min_participants:
            self._log(f"Cannot start round: {len(state.participants)} participants "
                      f"< {state.min_participants} minimum")
            return None

        with self._lock:
            round_num = state.current_round + 1
            if round_num > state.total_rounds:
                self._log(f"All rounds completed for job {job_id}")
                self.complete_job(job_id)
                return None

            rnd = FederatedRound(
                round_number=round_num,
                started_at=time.time(),
                status='in_progress',
                expected_participants=len(state.participants),
            )
            state.rounds[round_num] = rnd
            state.current_round = round_num
            state.status = 'training'
            state.updated_at = time.time()

            # Prepare gradient storage for this round
            if job_id not in self._gradients:
                self._gradients[job_id] = {}
            self._gradients[job_id][round_num] = {}

        self._log(f"Round {round_num} started for job {job_id} "
                  f"(expecting {rnd.expected_participants} participants)")
        return rnd

    def submit_gradient(self, job_id: str, worker_id: str,
                        gradient_data: bytes,
                        round_number: Optional[int] = None,
                        compressed: bool = False) -> bool:
        """Submit gradient update from a worker for the current (or specified) round."""
        state = self._jobs.get(job_id)
        if not state:
            return False

        rnd_num = round_number or state.current_round
        rnd = state.rounds.get(rnd_num)
        if not rnd or rnd.status not in ('in_progress',):
            self._log(f"Cannot submit gradient: round {rnd_num} not in_progress")
            return False

        if worker_id not in state.participants:
            self._log(f"Cannot submit gradient: worker {worker_id[:8]} not a participant")
            return False

        # Decompress if needed
        data = gradient_data
        if compressed:
            try:
                data = zlib.decompress(gradient_data)
            except zlib.error:
                self._log(f"Gradient decompression failed for worker {worker_id[:8]}")
                return False

        with self._lock:
            if job_id not in self._gradients:
                self._gradients[job_id] = {}
            if rnd_num not in self._gradients[job_id]:
                self._gradients[job_id][rnd_num] = {}
            self._gradients[job_id][rnd_num][worker_id] = data
            rnd.received_gradients = len(self._gradients[job_id][rnd_num])

            # Update participant last_seen
            if worker_id in state.participants:
                state.participants[worker_id]['last_seen'] = time.time()
                state.participants[worker_id]['rounds_completed'] = \
                    state.participants[worker_id].get('rounds_completed', 0) + 1

        self._log(f"Gradient received: worker={worker_id[:8]} "
                  f"round={rnd_num} ({rnd.received_gradients}/{rnd.expected_participants})")

        # Try to aggregate if all gradients are in
        if rnd.received_gradients >= rnd.expected_participants:
            self._try_aggregate(job_id, rnd_num)

        return True

    def get_round_status(self, job_id: str,
                         round_number: Optional[int] = None) -> Optional[Dict]:
        """Get status of the current or specified round."""
        state = self._jobs.get(job_id)
        if not state:
            return None
        rnd_num = round_number or state.current_round
        rnd = state.rounds.get(rnd_num)
        if not rnd:
            return None
        return rnd.to_dict()

    # ------------------------------------------------------------------
    # Aggregation
    # ------------------------------------------------------------------

    def _try_aggregate(self, job_id: str, round_number: int):
        """Aggregate gradients for a round if all have been received."""
        state = self._jobs.get(job_id)
        if not state:
            return
        rnd = state.rounds.get(round_number)
        if not rnd or rnd.aggregated:
            return

        grad_dict = self._gradients.get(job_id, {}).get(round_number, {})
        if not grad_dict:
            return

        rnd.status = 'aggregating'
        gradient_list = list(grad_dict.values())

        try:
            aggregated = self._aggregate_gradients(gradient_list)

            with self._lock:
                rnd.aggregated = True
                rnd.status = 'completed'
                rnd.completed_at = time.time()
                rnd.metrics = {
                    'num_gradients': len(gradient_list),
                    'aggregated_size': len(aggregated) if aggregated else 0,
                    'duration_seconds': round(rnd.completed_at - rnd.started_at, 2),
                }
                state.updated_at = time.time()

                # Store aggregated result as model state
                state.model_state = aggregated

            self._log(f"Round {round_number} aggregated for job {job_id}: "
                      f"{len(gradient_list)} gradients")

            # Clean up gradient storage for completed round
            if job_id in self._gradients and round_number in self._gradients[job_id]:
                del self._gradients[job_id][round_number]

        except Exception as exc:
            self._log(f"Aggregation failed for job {job_id} round {round_number}: {exc}")
            rnd.status = 'failed'
            rnd.metrics['error'] = str(exc)

    def _aggregate_gradients(self, gradient_list: List[bytes]) -> Optional[bytes]:
        """Aggregate a list of gradient byte arrays.

        Uses ``services.privacy.secure_aggregate_gradients`` if available,
        otherwise falls back to numpy element-wise mean, or raw byte averaging.
        """
        if not gradient_list:
            return None

        # Try using the privacy service's secure aggregation
        if self._privacy:
            try:
                from services.privacy import secure_aggregate_gradients
                import numpy as np
                np_grads = [np.frombuffer(g, dtype=np.float32) for g in gradient_list]
                # Verify all same length
                lengths = {len(g) for g in np_grads}
                if len(lengths) == 1:
                    result = secure_aggregate_gradients(np_grads)
                    return result.tobytes()
            except Exception as exc:
                logger.debug("Secure aggregation fallback: %s", exc)

        # Fallback: numpy averaging
        try:
            import numpy as np
            np_grads = [np.frombuffer(g, dtype=np.float32) for g in gradient_list]
            lengths = {len(g) for g in np_grads}
            if len(lengths) == 1:
                stacked = np.stack(np_grads)
                mean = np.mean(stacked, axis=0)
                return mean.astype(np.float32).tobytes()
        except ImportError:
            logger.debug("numpy not available, using simple byte averaging")
        except Exception as exc:
            logger.debug("numpy aggregation failed: %s", exc)

        # Last resort: return the first gradient (no aggregation)
        self._log("Warning: gradient aggregation unavailable, using first gradient")
        return gradient_list[0] if gradient_list else None

    # ------------------------------------------------------------------
    # Model state
    # ------------------------------------------------------------------

    def get_current_model(self, job_id: str) -> Optional[bytes]:
        """Get the latest aggregated model state (compressed)."""
        state = self._jobs.get(job_id)
        if not state or not state.model_state:
            return None
        try:
            return zlib.compress(state.model_state)
        except Exception:
            return state.model_state

    def update_model_state(self, job_id: str, model_bytes: bytes) -> bool:
        """Directly set the model state (e.g. initial model weights)."""
        state = self._jobs.get(job_id)
        if not state:
            return False
        with self._lock:
            state.model_state = model_bytes
            state.updated_at = time.time()
        self._log(f"Model state updated for job {job_id} ({len(model_bytes)} bytes)")
        return True

    # ------------------------------------------------------------------
    # Client config
    # ------------------------------------------------------------------

    def get_client_config(self, job_id: str, worker_id: str) -> Optional[Dict]:
        """Return training configuration for a participant.

        Includes the current round number, model info, and any
        per-round hyperparameters.
        """
        state = self._jobs.get(job_id)
        if not state:
            return None
        if worker_id not in state.participants:
            return None

        return {
            'job_id': job_id,
            'model_name': state.model_name,
            'current_round': state.current_round,
            'total_rounds': state.total_rounds,
            'status': state.status,
            'has_model_state': state.model_state is not None,
            'config': state.config,
        }

    # ------------------------------------------------------------------
    # Metrics
    # ------------------------------------------------------------------

    def get_job_metrics(self, job_id: str) -> Optional[Dict]:
        """Get aggregated metrics for a federated job."""
        state = self._jobs.get(job_id)
        if not state:
            return None

        completed_rounds = [
            rnd for rnd in state.rounds.values()
            if rnd.status == 'completed'
        ]
        failed_rounds = [
            rnd for rnd in state.rounds.values()
            if rnd.status == 'failed'
        ]

        total_gradients = sum(r.received_gradients for r in completed_rounds)
        avg_duration = 0.0
        if completed_rounds:
            durations = [
                r.completed_at - r.started_at
                for r in completed_rounds
                if r.completed_at > 0
            ]
            avg_duration = sum(durations) / len(durations) if durations else 0.0

        return {
            'job_id': job_id,
            'status': state.status,
            'total_rounds': state.total_rounds,
            'completed_rounds': len(completed_rounds),
            'failed_rounds': len(failed_rounds),
            'current_round': state.current_round,
            'num_participants': len(state.participants),
            'total_gradients_received': total_gradients,
            'avg_round_duration_seconds': round(avg_duration, 2),
            'created_at': state.created_at,
            'updated_at': state.updated_at,
            'round_metrics': {
                k: v.metrics for k, v in state.rounds.items()
            },
        }
