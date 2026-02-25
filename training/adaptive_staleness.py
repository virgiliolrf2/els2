"""
Adaptive Staleness -- Dynamic Inner Loop Depth for DiLoCo

Different workers have different compute/communication ratios.
H_optimal = comm_cost / comp_cost_per_step

Fast GPU + low latency -> fewer inner steps (sync more often, marginal cost is low)
Slow GPU + high latency -> more inner steps (sync is expensive, batch more work)

Uses UCB1 (Upper Confidence Bound) multi-armed bandit to explore optimal H
for each worker class (GPU model + latency bucket).

Range: min 50, max 1000 inner steps.
"""

import math
import time
import logging
import threading
from typing import Dict, Optional, Tuple, List
from collections import defaultdict
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class WorkerProfile:
    """Performance profile for a worker."""
    worker_id: str
    gpu_model: str
    tflops: float
    vram_gb: float
    latency_ms: float  # Round-trip to coordinator
    throughput_tokens_per_sec: float = 0.0
    current_H: int = 500


@dataclass
class ArmStats:
    """Statistics for one arm in the bandit (one H value for one worker class)."""
    H: int
    pulls: int = 0
    total_reward: float = 0.0

    @property
    def mean_reward(self) -> float:
        return self.total_reward / max(1, self.pulls)


# ---------------------------------------------------------------------------
# UCB1 multi-armed bandit
# ---------------------------------------------------------------------------

class UCB1Bandit:
    """
    UCB1 multi-armed bandit for exploring optimal H values.

    Each "arm" is a different H value.
    Reward is: -total_time_per_outer_step (we want to minimize time).
    Higher reward = faster outer step = better.

    UCB1 formula:
        score(arm) = mean_reward(arm) + c * sqrt(ln(N) / n_arm)

    where N = total pulls across all arms, n_arm = pulls for this arm,
    and c = exploration_weight.
    """

    def __init__(self, H_values: List[int], exploration_weight: float = 2.0):
        self.arms: Dict[int, ArmStats] = {H: ArmStats(H=H) for H in H_values}
        self.exploration_weight = exploration_weight
        self.total_pulls = 0

    def select_arm(self) -> int:
        """
        Select next H to try using UCB1.

        Arms that have never been pulled are selected first (round-robin
        through unexplored arms).  Once every arm has been pulled at least
        once, the standard UCB1 score is used.

        Returns
        -------
        int
            The H value to use for the next outer step.
        """
        # Phase 1: pull every arm at least once
        unpulled = [arm for arm in self.arms.values() if arm.pulls == 0]
        if unpulled:
            return unpulled[0].H

        # Phase 2: UCB1 selection
        log_total = math.log(self.total_pulls)
        best_score = -math.inf
        best_H = list(self.arms.keys())[0]

        for arm in self.arms.values():
            exploitation = arm.mean_reward
            exploration = self.exploration_weight * math.sqrt(
                log_total / arm.pulls
            )
            score = exploitation + exploration

            if score > best_score:
                best_score = score
                best_H = arm.H

        return best_H

    def update(self, H: int, reward: float) -> None:
        """
        Update arm statistics with observed reward.

        Parameters
        ----------
        H : int
            The arm (H value) that was pulled.
        reward : float
            The observed reward (negative total time for the outer step).
        """
        if H not in self.arms:
            logger.warning("UCB1: unknown arm H=%d, ignoring update", H)
            return

        self.arms[H].pulls += 1
        self.arms[H].total_reward += reward
        self.total_pulls += 1

    def best_arm(self) -> int:
        """
        Return H with highest mean reward.

        If no arms have been pulled, returns the median H value from
        the available candidates.

        Returns
        -------
        int
            The H value with the best observed mean reward.
        """
        pulled_arms = [arm for arm in self.arms.values() if arm.pulls > 0]
        if not pulled_arms:
            # No data yet -- return the median candidate
            sorted_h = sorted(self.arms.keys())
            return sorted_h[len(sorted_h) // 2]

        return max(pulled_arms, key=lambda a: a.mean_reward).H


# ---------------------------------------------------------------------------
# Adaptive staleness controller
# ---------------------------------------------------------------------------

class AdaptiveStalenessController:
    """
    Controls inner loop depth H for each worker class.

    Worker classes are defined by (gpu_model, latency_bucket).
    Each class has its own UCB1 bandit exploring optimal H.

    Thread-safe: a single lock protects all mutable state so the controller
    can be called from multiple Flask request handlers concurrently.
    """

    H_CANDIDATES = [50, 100, 200, 300, 500, 750, 1000]
    LATENCY_BUCKETS: List[Tuple[float, float]] = [
        (0, 50),
        (50, 100),
        (100, 200),
        (200, 500),
        (500, float('inf')),
    ]

    MIN_H = 50
    MAX_H = 1000

    # Weight factors for the composite reward
    _TIME_WEIGHT = 0.7     # prioritise wall-clock efficiency
    _LOSS_WEIGHT = 0.3     # also reward better loss improvement

    def __init__(self, exploration_weight: float = 2.0):
        self._lock = threading.Lock()
        self._bandits: Dict[str, UCB1Bandit] = {}
        self._worker_profiles: Dict[str, WorkerProfile] = {}
        self._worker_class_map: Dict[str, str] = {}  # worker_id -> class_key
        self._exploration_weight = exploration_weight

        # History for diagnostics: class_key -> list of (H, reward, timestamp)
        self._history: Dict[str, List[Tuple[int, float, float]]] = defaultdict(list)

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register_worker(self, profile: WorkerProfile) -> None:
        """
        Register a worker and assign it to a worker class.

        If the worker class does not yet have a bandit, one is created.
        If the worker was already registered, its profile is updated
        (useful when latency or throughput changes).

        Parameters
        ----------
        profile : WorkerProfile
            The performance profile of the worker to register.
        """
        with self._lock:
            class_key = self._get_worker_class(profile)
            self._worker_profiles[profile.worker_id] = profile
            self._worker_class_map[profile.worker_id] = class_key

            if class_key not in self._bandits:
                self._bandits[class_key] = UCB1Bandit(
                    H_values=self.H_CANDIDATES,
                    exploration_weight=self._exploration_weight,
                )
                logger.info(
                    "Created UCB1 bandit for worker class '%s' "
                    "(GPU=%s, latency_bucket=%s)",
                    class_key,
                    profile.gpu_model,
                    self._get_latency_bucket(profile.latency_ms),
                )

            # Initialise the worker's H from the analytical estimate
            analytical_H = self.compute_analytical_H(profile)
            profile.current_H = analytical_H

            logger.info(
                "Registered worker '%s' -> class '%s', analytical H=%d",
                profile.worker_id,
                class_key,
                analytical_H,
            )

    # ------------------------------------------------------------------
    # H selection
    # ------------------------------------------------------------------

    def get_H(self, worker_id: str) -> int:
        """
        Get recommended H for a worker.

        Uses the UCB1 bandit for the worker's class if it has accumulated
        enough data (every arm pulled at least once).  Otherwise falls back
        to the analytical estimate.

        Parameters
        ----------
        worker_id : str
            The worker to get H for.

        Returns
        -------
        int
            Recommended number of inner steps, clamped to [MIN_H, MAX_H].

        Raises
        ------
        KeyError
            If the worker was not previously registered.
        """
        with self._lock:
            if worker_id not in self._worker_class_map:
                raise KeyError(
                    f"Worker '{worker_id}' not registered. "
                    f"Call register_worker() first."
                )

            class_key = self._worker_class_map[worker_id]
            bandit = self._bandits[class_key]

            # If the bandit has explored every arm at least once, use its
            # recommendation.  Otherwise select the next arm to explore.
            all_explored = all(arm.pulls > 0 for arm in bandit.arms.values())
            if all_explored and bandit.total_pulls >= 2 * len(bandit.arms):
                # Enough data -- exploit the best known arm most of the time
                # but still explore via UCB1 (UCB1 naturally balances this).
                H = bandit.select_arm()
            else:
                # Still in early exploration -- use UCB1 to pick the next
                # unexplored or under-explored arm.
                H = bandit.select_arm()

            H = max(self.MIN_H, min(self.MAX_H, H))

            profile = self._worker_profiles[worker_id]
            profile.current_H = H
            return H

    # ------------------------------------------------------------------
    # Result reporting
    # ------------------------------------------------------------------

    def report_result(
        self,
        worker_id: str,
        H_used: int,
        inner_time_seconds: float,
        sync_time_seconds: float,
        loss_improvement: float,
    ) -> None:
        """
        Report result of an outer step for bandit learning.

        The reward combines wall-clock efficiency with loss improvement
        so the bandit learns to pick H values that are both fast and
        lead to good training progress.

        Parameters
        ----------
        worker_id : str
            The worker that completed the outer step.
        H_used : int
            The H value that was used.
        inner_time_seconds : float
            Wall-clock time for the inner loop (local training).
        sync_time_seconds : float
            Wall-clock time for the synchronisation / outer update.
        loss_improvement : float
            Relative loss decrease during this outer step.
            Positive values mean the loss went down (good).
            E.g. 0.05 means loss decreased by 5%.
        """
        with self._lock:
            if worker_id not in self._worker_class_map:
                logger.warning(
                    "report_result for unregistered worker '%s', ignoring",
                    worker_id,
                )
                return

            class_key = self._worker_class_map[worker_id]
            bandit = self._bandits[class_key]

            # ---------------------------------------------------------------
            # Compute composite reward
            # ---------------------------------------------------------------
            total_time = inner_time_seconds + sync_time_seconds
            if total_time <= 0:
                logger.warning(
                    "report_result: total_time=%.4f <= 0 for worker '%s', "
                    "skipping bandit update",
                    total_time,
                    worker_id,
                )
                return

            # Time efficiency: tokens processed per second of wall-clock
            # (higher is better).  Use H_used as a proxy for tokens when we
            # don't have exact token counts -- each inner step processes one
            # micro-batch so H is proportional to work done.
            time_efficiency = H_used / total_time

            # Normalise time efficiency to roughly [0, 1] by dividing by a
            # generous upper bound.  A fast GPU doing H=1000 in 60s gives
            # ~16.7 steps/s; we use 20 as the normaliser.
            normalised_time = min(time_efficiency / 20.0, 1.0)

            # Loss improvement is already a ratio; clamp to [-1, 1] for
            # stability.
            normalised_loss = max(-1.0, min(1.0, loss_improvement))

            reward = (
                self._TIME_WEIGHT * normalised_time
                + self._LOSS_WEIGHT * normalised_loss
            )

            # Snap H_used to the nearest candidate arm
            nearest_H = self._snap_to_candidate(H_used)
            bandit.update(nearest_H, reward)

            self._history[class_key].append((H_used, reward, time.time()))

            logger.debug(
                "Bandit update: worker='%s' class='%s' H=%d reward=%.4f "
                "(time_eff=%.2f loss_imp=%.4f)",
                worker_id,
                class_key,
                H_used,
                reward,
                time_efficiency,
                loss_improvement,
            )

    # ------------------------------------------------------------------
    # Analytical H computation
    # ------------------------------------------------------------------

    def compute_analytical_H(self, profile: WorkerProfile) -> int:
        """
        Compute H from analytical formula: H = comm_cost / comp_cost_per_step.

        The idea: each outer step has a fixed communication cost (sync_time)
        and a per-inner-step computation cost.  The optimal H amortises the
        communication overhead so that sync_time is a small fraction of the
        total outer-step wall time.

        We estimate:
            comp_cost_per_step ~ 1 / throughput  (or 1 / tflops as proxy)
            comm_cost ~ latency_ms / 1000

        Then H_optimal = comm_cost / comp_cost_per_step, clamped to
        [MIN_H, MAX_H].

        Parameters
        ----------
        profile : WorkerProfile
            Worker performance profile.

        Returns
        -------
        int
            Recommended H value.
        """
        # Estimate per-step computation cost in seconds
        if profile.throughput_tokens_per_sec > 0:
            # Use actual throughput if available.
            # A typical micro-batch is ~2048 tokens; one inner step processes
            # one micro-batch.
            tokens_per_step = 2048
            comp_cost = tokens_per_step / profile.throughput_tokens_per_sec
        elif profile.tflops > 0:
            # Fallback: use TFLOPS as a proxy.  Normalise so that a 100 TFLOPS
            # GPU has a comp_cost of ~0.05s per step (typical for a 1B model).
            comp_cost = 5.0 / profile.tflops
        else:
            # No compute info -- return a conservative default
            return 500

        if comp_cost <= 0:
            return 500

        # Communication cost in seconds
        comm_cost = profile.latency_ms / 1000.0

        # The optimal H makes sync overhead ~10% of total time:
        #   sync_time / (H * comp_cost + sync_time) = 0.1
        #   => H = 9 * sync_time / comp_cost
        # But the simpler ratio also works well as a starting point:
        #   H = comm_cost / comp_cost
        # We use the amortisation formula for a target overhead fraction.
        target_overhead = 0.10  # 10% sync overhead
        if comm_cost > 0:
            H_analytical = int(
                comm_cost * (1.0 - target_overhead) / (comp_cost * target_overhead)
            )
        else:
            # Zero latency -- sync as often as possible
            H_analytical = self.MIN_H

        H_clamped = max(self.MIN_H, min(self.MAX_H, H_analytical))

        logger.debug(
            "Analytical H for worker '%s': comp_cost=%.4fs comm_cost=%.4fs "
            "H_raw=%d H_clamped=%d",
            profile.worker_id,
            comp_cost,
            comm_cost,
            H_analytical if comm_cost > 0 else self.MIN_H,
            H_clamped,
        )

        return H_clamped

    # ------------------------------------------------------------------
    # Worker class mapping
    # ------------------------------------------------------------------

    def _get_worker_class(self, profile: WorkerProfile) -> str:
        """
        Map worker to a class key based on GPU and latency bucket.

        The class key uniquely identifies a group of workers with similar
        hardware and network conditions.

        Parameters
        ----------
        profile : WorkerProfile
            Worker performance profile.

        Returns
        -------
        str
            Class key string, e.g. "RTX_4090__lat_50_100".
        """
        # Normalise GPU model name: lowercase, replace spaces/special chars
        gpu_normalised = (
            profile.gpu_model
            .strip()
            .lower()
            .replace(" ", "_")
            .replace("-", "_")
        )
        latency_bucket = self._get_latency_bucket(profile.latency_ms)
        return f"{gpu_normalised}__lat_{latency_bucket}"

    def _get_latency_bucket(self, latency_ms: float) -> str:
        """
        Classify latency into a bucket.

        Parameters
        ----------
        latency_ms : float
            Round-trip latency in milliseconds.

        Returns
        -------
        str
            Bucket label, e.g. "50_100" for latency in [50, 100) ms.
        """
        for low, high in self.LATENCY_BUCKETS:
            if low <= latency_ms < high:
                # Format infinity as "inf" for readability
                high_str = "inf" if high == float('inf') else str(int(high))
                return f"{int(low)}_{high_str}"

        # Fallback -- should not happen if LATENCY_BUCKETS covers [0, inf)
        return f"unknown_{int(latency_ms)}"

    def _snap_to_candidate(self, H: int) -> int:
        """
        Snap an H value to the nearest candidate arm.

        Parameters
        ----------
        H : int
            Arbitrary H value.

        Returns
        -------
        int
            Nearest value from H_CANDIDATES.
        """
        return min(self.H_CANDIDATES, key=lambda c: abs(c - H))

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        """
        Return statistics for all worker classes.

        Returns
        -------
        dict
            Nested dict with per-class bandit statistics, worker counts,
            and recommendation summaries.
        """
        with self._lock:
            stats: Dict[str, dict] = {}

            for class_key, bandit in self._bandits.items():
                # Workers in this class
                workers_in_class = [
                    wid for wid, ck in self._worker_class_map.items()
                    if ck == class_key
                ]

                # Per-arm statistics
                arm_stats = {}
                for H, arm in sorted(bandit.arms.items()):
                    arm_stats[H] = {
                        "pulls": arm.pulls,
                        "mean_reward": round(arm.mean_reward, 6),
                        "total_reward": round(arm.total_reward, 6),
                    }

                # History summary
                history = self._history.get(class_key, [])
                recent_history = history[-20:] if history else []

                stats[class_key] = {
                    "worker_count": len(workers_in_class),
                    "worker_ids": workers_in_class,
                    "total_pulls": bandit.total_pulls,
                    "best_arm_H": bandit.best_arm(),
                    "arms": arm_stats,
                    "recent_observations": [
                        {"H": h, "reward": round(r, 4), "timestamp": t}
                        for h, r, t in recent_history
                    ],
                }

            return {
                "worker_classes": stats,
                "total_workers": len(self._worker_profiles),
                "total_classes": len(self._bandits),
                "H_candidates": self.H_CANDIDATES,
                "latency_buckets": [
                    (low, "inf" if high == float('inf') else high)
                    for low, high in self.LATENCY_BUCKETS
                ],
            }
