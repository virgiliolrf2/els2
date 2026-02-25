"""
Stochastic Audit — Game-Theoretic Verification

Makes cheating economically irrational regardless of the strategy.

Economics:
- Worker earns R per honest step
- If caught cheating, loses S (staked bond)
- Audit probability: p
- Cheating profitable only if: R > p * S
- We set S = (R/p) * multiplier -> cheating ALWAYS unprofitable

Audit rates by reputation:
- New workers (0-100 verified steps): p = 5%
- Established (100-1000): p = 2%
- Trusted (1000+): p = 1%

The expected penalty for a cheating worker is:
    E[penalty] = p * S = p * (R/p) * multiplier = R * multiplier
Since multiplier > 1, the expected loss from cheating always exceeds
the reward, making honest computation the dominant strategy.
"""

import random
import time
import logging
import numpy as np
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)


class ReputationTier(Enum):
    NEW = "NEW"                    # 0-100 verified steps
    ESTABLISHED = "ESTABLISHED"    # 100-1000 verified steps
    TRUSTED = "TRUSTED"            # 1000+ verified steps


@dataclass
class WorkerAuditProfile:
    worker_id: str
    verified_steps: int = 0
    failed_audits: int = 0
    passed_audits: int = 0
    staked_amount: float = 0.0
    total_earned: float = 0.0
    last_audit_step: int = 0
    tier: ReputationTier = ReputationTier.NEW
    slashed: bool = False
    # Timestamps for tracking
    registered_at: float = field(default_factory=time.time)
    last_activity_at: float = field(default_factory=time.time)


@dataclass
class AuditResult:
    worker_id: str
    step: int
    passed: bool
    fraud_type: Optional[str] = None
    penalty_amount: float = 0.0
    details: str = ""
    timestamp: float = field(default_factory=time.time)


class StochasticAuditor:
    """Game-theoretic stochastic audit system.

    Each worker stakes a bond when registering.  At each training step, the
    auditor probabilistically decides whether to run a full verification
    (using the AngularVerifier).  The audit probability is tiered by
    reputation: new workers are audited more frequently.

    If a worker fails an audit, a portion of its stake is slashed.  The
    slash amount is calibrated so that the *expected* penalty for any
    cheating attempt exceeds the reward, making cheating a losing
    proposition regardless of strategy.

    Workers that accumulate verified steps are promoted to higher tiers
    with lower audit rates, reducing overhead for the honest majority.
    """

    AUDIT_RATES: Dict[ReputationTier, float] = {
        ReputationTier.NEW: 0.05,            # 5%
        ReputationTier.ESTABLISHED: 0.02,    # 2%
        ReputationTier.TRUSTED: 0.01,        # 1%
    }

    TIER_THRESHOLDS: Dict[ReputationTier, int] = {
        ReputationTier.NEW: 0,
        ReputationTier.ESTABLISHED: 100,
        ReputationTier.TRUSTED: 1000,
    }

    SLASH_MULTIPLIER: float = 2.0  # Penalty = 2x potential gains from cheating

    # After this many consecutive failed audits, slash the entire stake
    MAX_CONSECUTIVE_FAILURES: int = 3

    def __init__(self, angular_verifier=None):
        self._profiles: Dict[str, WorkerAuditProfile] = {}
        self._verifier = angular_verifier
        self._audit_log: List[AuditResult] = []
        # Track consecutive failures per worker
        self._consecutive_failures: Dict[str, int] = {}

    # ------------------------------------------------------------------
    # Worker registration
    # ------------------------------------------------------------------

    def register_worker(self, worker_id: str, stake_amount: float) -> bool:
        """Register worker with initial stake/bond.

        The stake must be positive to participate.  If the worker was
        previously registered and slashed, they must re-stake a fresh
        amount (the old profile is replaced).

        Args:
            worker_id: Unique worker identifier.
            stake_amount: Amount of bond to stake (credits/tokens).

        Returns:
            True if registration succeeded, False otherwise.
        """
        if stake_amount <= 0:
            logger.warning("Worker %s attempted to register with non-positive stake: %.4f",
                           worker_id[:12], stake_amount)
            return False

        existing = self._profiles.get(worker_id)
        if existing and not existing.slashed:
            logger.info("Worker %s re-registering (adding %.4f to existing stake %.4f)",
                        worker_id[:12], stake_amount, existing.staked_amount)
            existing.staked_amount += stake_amount
            existing.last_activity_at = time.time()
            return True

        # New registration (or re-registration after slash)
        profile = WorkerAuditProfile(
            worker_id=worker_id,
            staked_amount=stake_amount,
        )
        self._profiles[worker_id] = profile
        self._consecutive_failures[worker_id] = 0

        logger.info("Worker %s registered with stake=%.4f", worker_id[:12], stake_amount)
        return True

    # ------------------------------------------------------------------
    # Tier management
    # ------------------------------------------------------------------

    def _update_tier(self, profile: WorkerAuditProfile) -> None:
        """Update worker tier based on verified step count."""
        old_tier = profile.tier

        if profile.verified_steps >= self.TIER_THRESHOLDS[ReputationTier.TRUSTED]:
            profile.tier = ReputationTier.TRUSTED
        elif profile.verified_steps >= self.TIER_THRESHOLDS[ReputationTier.ESTABLISHED]:
            profile.tier = ReputationTier.ESTABLISHED
        else:
            profile.tier = ReputationTier.NEW

        if profile.tier != old_tier:
            logger.info("Worker %s promoted from %s to %s (verified_steps=%d)",
                        profile.worker_id[:12], old_tier.value, profile.tier.value,
                        profile.verified_steps)

    # ------------------------------------------------------------------
    # Audit decision
    # ------------------------------------------------------------------

    def should_audit(self, worker_id: str, step: int) -> bool:
        """Determine if this step should be audited based on worker's tier.

        Uses a cryptographically-seeded PRNG keyed on (worker_id, step) for
        deterministic but unpredictable audit selection.  This means re-running
        the same (worker, step) pair always gives the same decision, which is
        useful for audit replay/verification.

        Workers with recent failures are audited at 2x the normal rate.

        Args:
            worker_id: Worker identifier.
            step: Current training step.

        Returns:
            True if this step should be audited.
        """
        profile = self._profiles.get(worker_id)
        if not profile:
            logger.warning("should_audit called for unregistered worker %s", worker_id[:12])
            return True  # Always audit unknown workers

        if profile.slashed:
            return False  # Slashed workers shouldn't be computing at all

        # Base audit rate from tier
        audit_rate = self.AUDIT_RATES.get(profile.tier, 0.05)

        # Increase rate for workers with recent failures
        consecutive = self._consecutive_failures.get(worker_id, 0)
        if consecutive > 0:
            # Double the rate for each consecutive failure, capped at 50%
            audit_rate = min(0.50, audit_rate * (2 ** consecutive))

        # Deterministic but unpredictable: seed PRNG with (worker_id, step)
        # This ensures the same (worker, step) always produces the same decision
        import hashlib
        seed_data = f"{worker_id}:{step}".encode("utf-8")
        seed_hash = hashlib.sha256(seed_data).digest()
        # Use first 8 bytes as a 64-bit seed
        seed_int = int.from_bytes(seed_hash[:8], byteorder="big")
        rng = random.Random(seed_int)

        return rng.random() < audit_rate

    # ------------------------------------------------------------------
    # Audit execution
    # ------------------------------------------------------------------

    def execute_audit(self, worker_id: str, step: int,
                      worker_gradient: np.ndarray, reference_gradient: np.ndarray,
                      reported_loss: float, expected_loss: float) -> AuditResult:
        """Execute an audit, using the angular verifier.

        Runs a full geometric verification of the worker's gradient against
        the reference.  Also checks for scaled gradients and stale replays.

        If the audit fails, a penalty is computed and the worker's stake
        is slashed accordingly.

        Args:
            worker_id: Worker identifier.
            step: Training step being audited.
            worker_gradient: The gradient submitted by the worker.
            reference_gradient: Ground-truth reference gradient.
            reported_loss: Loss reported by the worker.
            expected_loss: Expected loss from training curve.

        Returns:
            AuditResult with pass/fail, fraud type, and penalty details.
        """
        profile = self._profiles.get(worker_id)
        if not profile:
            result = AuditResult(
                worker_id=worker_id,
                step=step,
                passed=False,
                fraud_type="unregistered_worker",
                details="Worker not registered in audit system",
            )
            self._audit_log.append(result)
            return result

        if profile.slashed:
            result = AuditResult(
                worker_id=worker_id,
                step=step,
                passed=False,
                fraud_type="slashed_worker",
                details="Worker has been slashed and cannot participate",
            )
            self._audit_log.append(result)
            return result

        fraud_type = None
        passed = True
        details_parts = []

        # --- Check 1: Angular verification ---
        if self._verifier is not None:
            from verification.angular_verifier import FraudLevel

            vr = self._verifier.verify_gradient(
                worker_gradient, reference_gradient,
                worker_id, step, layer_name="audit_full_model",
            )
            details_parts.append(f"cos={vr.cosine_similarity:.4f}")
            details_parts.append(f"nrmse={vr.rmse_normalized:.4f}")
            details_parts.append(f"fraud_level={vr.fraud_level.value}")

            if vr.fraud_level in (FraudLevel.LIKELY_FRAUD, FraudLevel.DEFINITE_FRAUD):
                passed = False
                fraud_type = f"angular_{vr.fraud_level.value.lower()}"
            elif vr.fraud_level == FraudLevel.SUSPICIOUS:
                # Suspicious isn't an automatic fail, but we note it
                details_parts.append("SUSPICIOUS_flagged_for_review")

            # --- Check 2: Scaled gradient ---
            is_scaled = self._verifier.detect_scaled_gradient(
                worker_gradient, reference_gradient, max_norm_ratio=5.0,
            )
            if is_scaled:
                passed = False
                fraud_type = fraud_type or "gradient_scaling"
                details_parts.append("SCALED_GRADIENT_DETECTED")

            # --- Check 3: Stale gradient ---
            is_stale = self._verifier.detect_stale_gradient(
                worker_id, worker_gradient, expected_loss, reported_loss,
            )
            if is_stale:
                passed = False
                fraud_type = fraud_type or "stale_gradient"
                details_parts.append("STALE_GRADIENT_DETECTED")
        else:
            # No verifier available -- fall back to loss-only check
            if expected_loss > 1e-8:
                loss_dev = abs(reported_loss - expected_loss) / expected_loss
            else:
                loss_dev = abs(reported_loss - expected_loss)

            details_parts.append(f"loss_deviation={loss_dev:.4f}")

            if loss_dev > 0.5:
                passed = False
                fraud_type = "loss_deviation"
                details_parts.append("LOSS_DEVIATION_EXCEEDED")

        # --- Compute penalty ---
        penalty = 0.0
        if not passed:
            # Penalty = SLASH_MULTIPLIER * (reward_per_step / audit_rate)
            # This makes the expected loss from cheating > reward
            audit_rate = self.AUDIT_RATES.get(profile.tier, 0.05)
            if audit_rate > 0:
                # Estimate per-step reward from total earned / verified steps
                if profile.verified_steps > 0:
                    reward_per_step = profile.total_earned / profile.verified_steps
                else:
                    reward_per_step = profile.total_earned if profile.total_earned > 0 else 1.0
                penalty = min(
                    reward_per_step * self.SLASH_MULTIPLIER / audit_rate,
                    profile.staked_amount,  # Can't slash more than staked
                )
            else:
                penalty = profile.staked_amount

            slashed = self.slash_worker(worker_id, penalty, fraud_type or "audit_failure")
            details_parts.append(f"penalty={slashed:.4f}")

        # --- Record result ---
        result = AuditResult(
            worker_id=worker_id,
            step=step,
            passed=passed,
            fraud_type=fraud_type,
            penalty_amount=penalty,
            details="; ".join(details_parts),
        )
        self._audit_log.append(result)

        # Update profile
        profile.last_audit_step = step
        profile.last_activity_at = time.time()
        self.record_step(worker_id, step, passed)

        logger.info(
            "Audit %s for worker %s step %d: %s (fraud=%s, penalty=%.4f)",
            "PASS" if passed else "FAIL", worker_id[:12], step,
            "; ".join(details_parts), fraud_type, penalty,
        )

        return result

    # ------------------------------------------------------------------
    # Step recording & reputation
    # ------------------------------------------------------------------

    def record_step(self, worker_id: str, step: int, passed: bool) -> None:
        """Record a verified step (update reputation).

        On pass: increment verified_steps, reset consecutive failure counter,
        and potentially promote tier.

        On fail: increment failure counters.  After MAX_CONSECUTIVE_FAILURES,
        slash the entire remaining stake.

        Args:
            worker_id: Worker identifier.
            step: Training step number.
            passed: Whether the verification passed.
        """
        profile = self._profiles.get(worker_id)
        if not profile:
            return

        profile.last_activity_at = time.time()

        if passed:
            profile.verified_steps += 1
            profile.passed_audits += 1
            self._consecutive_failures[worker_id] = 0
            self._update_tier(profile)
        else:
            profile.failed_audits += 1
            consec = self._consecutive_failures.get(worker_id, 0) + 1
            self._consecutive_failures[worker_id] = consec

            if consec >= self.MAX_CONSECUTIVE_FAILURES:
                remaining = profile.staked_amount
                if remaining > 0:
                    self.slash_worker(
                        worker_id, remaining,
                        f"max_consecutive_failures({consec})",
                    )
                    logger.warning(
                        "Worker %s hit %d consecutive failures -- "
                        "entire stake (%.4f) slashed",
                        worker_id[:12], consec, remaining,
                    )

            # Demote tier if too many failures relative to passes
            if profile.failed_audits > 0:
                fail_ratio = profile.failed_audits / max(
                    1, profile.passed_audits + profile.failed_audits
                )
                if fail_ratio > 0.3 and profile.tier != ReputationTier.NEW:
                    profile.tier = ReputationTier.NEW
                    logger.info(
                        "Worker %s demoted to NEW due to %.1f%% audit failure rate",
                        worker_id[:12], fail_ratio * 100,
                    )

    # ------------------------------------------------------------------
    # Slashing
    # ------------------------------------------------------------------

    def slash_worker(self, worker_id: str, amount: float, reason: str) -> float:
        """Slash worker's stake. Returns amount actually slashed.

        If the slash amount exceeds the remaining stake, the worker is
        fully slashed and marked as ``slashed=True``, preventing further
        participation until re-registration.

        Args:
            worker_id: Worker identifier.
            amount: Amount to slash.
            reason: Reason for slashing (for audit trail).

        Returns:
            The amount actually deducted from the stake.
        """
        profile = self._profiles.get(worker_id)
        if not profile:
            logger.warning("Cannot slash unregistered worker %s", worker_id[:12])
            return 0.0

        actual_slash = min(amount, profile.staked_amount)

        if actual_slash <= 0:
            return 0.0

        profile.staked_amount -= actual_slash

        logger.warning(
            "SLASH worker %s: amount=%.4f reason=%s remaining_stake=%.4f",
            worker_id[:12], actual_slash, reason, profile.staked_amount,
        )

        # If stake is fully depleted, mark worker as slashed
        if profile.staked_amount <= 1e-8:
            profile.staked_amount = 0.0
            profile.slashed = True
            logger.warning(
                "Worker %s fully slashed and barred from participation (reason: %s)",
                worker_id[:12], reason,
            )

        return actual_slash

    # ------------------------------------------------------------------
    # Stake calculation
    # ------------------------------------------------------------------

    def get_required_stake(self, job_reward_per_step: float,
                           tier: Optional[ReputationTier] = None) -> float:
        """Calculate minimum required stake for a worker.

        The stake must satisfy: S >= (R / p) * SLASH_MULTIPLIER
        where R = reward per step, p = audit probability.

        This ensures that:
            Expected penalty = p * S >= R * SLASH_MULTIPLIER > R
        so cheating is always a losing proposition.

        Args:
            job_reward_per_step: Credits earned per honest training step.
            tier: Worker's reputation tier (defaults to NEW for max safety).

        Returns:
            Minimum stake amount.
        """
        if tier is None:
            tier = ReputationTier.NEW

        audit_rate = self.AUDIT_RATES.get(tier, 0.05)

        if audit_rate <= 0:
            # Shouldn't happen, but be safe
            return job_reward_per_step * 1000.0

        required = (job_reward_per_step / audit_rate) * self.SLASH_MULTIPLIER
        return required

    # ------------------------------------------------------------------
    # Profile queries
    # ------------------------------------------------------------------

    def get_profile(self, worker_id: str) -> Optional[WorkerAuditProfile]:
        """Get worker's audit profile.

        Args:
            worker_id: Worker identifier.

        Returns:
            WorkerAuditProfile or None if not registered.
        """
        return self._profiles.get(worker_id)

    def get_stats(self) -> dict:
        """Return audit system statistics.

        Returns a summary dict including:
        - Total registered workers (and per-tier counts)
        - Total audits executed (pass/fail)
        - Total stake held / slashed
        - Fraud detection rate
        """
        total_workers = len(self._profiles)
        tier_counts = {tier.value: 0 for tier in ReputationTier}
        total_stake = 0.0
        total_earned = 0.0
        slashed_count = 0

        for profile in self._profiles.values():
            tier_counts[profile.tier.value] += 1
            total_stake += profile.staked_amount
            total_earned += profile.total_earned
            if profile.slashed:
                slashed_count += 1

        total_audits = len(self._audit_log)
        passed_audits = sum(1 for a in self._audit_log if a.passed)
        failed_audits = total_audits - passed_audits
        total_penalties = sum(a.penalty_amount for a in self._audit_log if not a.passed)

        # Fraud type breakdown
        fraud_types: Dict[str, int] = {}
        for a in self._audit_log:
            if not a.passed and a.fraud_type:
                fraud_types[a.fraud_type] = fraud_types.get(a.fraud_type, 0) + 1

        return {
            "total_workers": total_workers,
            "workers_by_tier": tier_counts,
            "slashed_workers": slashed_count,
            "active_workers": total_workers - slashed_count,
            "total_stake_held": total_stake,
            "total_earned": total_earned,
            "total_audits": total_audits,
            "audits_passed": passed_audits,
            "audits_failed": failed_audits,
            "fraud_detection_rate": (failed_audits / total_audits) if total_audits > 0 else 0.0,
            "total_penalties_applied": total_penalties,
            "fraud_type_breakdown": fraud_types,
        }


__all__ = [
    "ReputationTier",
    "WorkerAuditProfile",
    "AuditResult",
    "StochasticAuditor",
]
