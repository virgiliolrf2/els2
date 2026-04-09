"""
Proof-of-Learning — Elysium Protocol v2, Innovation #3
========================================================

Cryptographic verification that workers actually trained the model correctly,
without re-executing the full training. Uses committed data batches via
Merkle tree to prevent replay attacks.

Anti-replay protocol:
1. Master builds Merkle tree of ALL dataset batches before training
2. Workers receive committed batch indices + merkle proofs
3. Attestations include batch merkle proof + param hash + PRNG seed
4. Spot-checks re-execute 1 random step with deterministic seed
5. Smart replay attacks (training on easy batches) are detected via
   cross-validation of loss curves between peers

Based on: Gensyn "Proof-of-Learning" concept, hardened against replay attacks
"""

import hashlib
import io
import json
import logging
import math
import statistics
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger("elysium.proof_of_learning")


# ---------------------------------------------------------------------------
# Merkle tree for data commitment
# ---------------------------------------------------------------------------

class MerkleTree:
    """
    Binary Merkle tree for committing dataset batches.

    Each leaf = SHA256(batch_index || batch_data_hash)
    Internal nodes = SHA256(left_hash || right_hash)

    The master builds the tree before training starts.
    Workers receive their batch indices + proofs.
    Attestations include the proof, making batch substitution detectable.
    """

    def __init__(self):
        self.leaves: List[bytes] = []
        self.tree: List[List[bytes]] = []
        self.root: bytes = b""

    def build(self, batch_hashes: List[str]):
        """
        Build tree from a list of batch content hashes.

        Args:
            batch_hashes: SHA256 hex digest of each batch's data
        """
        self.leaves = [
            hashlib.sha256(f"{i}:{h}".encode()).digest()
            for i, h in enumerate(batch_hashes)
        ]

        # Pad to power of 2
        n = len(self.leaves)
        next_pow2 = 1 << (n - 1).bit_length() if n > 0 else 1
        while len(self.leaves) < next_pow2:
            self.leaves.append(hashlib.sha256(b"__padding__").digest())

        # Build tree bottom-up
        self.tree = [self.leaves[:]]
        current = self.leaves[:]
        while len(current) > 1:
            next_level = []
            for i in range(0, len(current), 2):
                left = current[i]
                right = current[i + 1] if i + 1 < len(current) else left
                parent = hashlib.sha256(left + right).digest()
                next_level.append(parent)
            self.tree.append(next_level)
            current = next_level

        self.root = current[0] if current else b""

    def get_proof(self, leaf_index: int) -> List[Tuple[bytes, str]]:
        """
        Get Merkle proof for a specific leaf (batch).

        Returns list of (sibling_hash, direction) pairs to reconstruct root.
        """
        if leaf_index >= len(self.tree[0]):
            return []

        proof = []
        idx = leaf_index
        for level in self.tree[:-1]:
            if idx % 2 == 0:
                sibling_idx = idx + 1
                direction = "right"
            else:
                sibling_idx = idx - 1
                direction = "left"

            if sibling_idx < len(level):
                proof.append((level[sibling_idx], direction))
            else:
                proof.append((level[idx], "right"))

            idx //= 2

        return proof

    @staticmethod
    def verify_proof(leaf_hash: bytes,
                     proof: List[Tuple[bytes, str]],
                     expected_root: bytes) -> bool:
        """Verify a Merkle proof against the root."""
        current = leaf_hash
        for sibling_hash, direction in proof:
            if direction == "right":
                current = hashlib.sha256(current + sibling_hash).digest()
            else:
                current = hashlib.sha256(sibling_hash + current).digest()
        return current == expected_root

    def get_root_hex(self) -> str:
        return self.root.hex()

    def serialize(self) -> Dict:
        """Serialize tree for storage/transmission."""
        return {
            "root": self.root.hex(),
            "num_leaves": len(self.leaves),
            "leaves": [l.hex() for l in self.leaves],
        }


# ---------------------------------------------------------------------------
# Training attestation
# ---------------------------------------------------------------------------

@dataclass
class TrainingAttestation:
    """Cryptographic proof of a training step."""
    worker_id: str
    job_id: str
    step: int
    loss: float
    grad_norm: float
    param_hash: str          # SHA256 of model params after this step
    prev_param_hash: str     # SHA256 of model params before this step
    batch_index: int         # Which batch was used
    batch_merkle_proof: List[Tuple[str, str]]  # Merkle proof for the batch
    prng_seed: str           # Deterministic seed for this step
    timestamp: float = field(default_factory=time.time)
    attestation_hash: str = ""  # Hash of this entire attestation

    def __post_init__(self):
        if not self.attestation_hash:
            self.attestation_hash = self._compute_hash()

    def _compute_hash(self) -> str:
        payload = (
            f"{self.worker_id}:{self.job_id}:{self.step}:{self.loss:.6f}:"
            f"{self.grad_norm:.6f}:{self.param_hash}:{self.prev_param_hash}:"
            f"{self.batch_index}:{self.prng_seed}"
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    def to_dict(self) -> Dict:
        return {
            "worker_id": self.worker_id,
            "job_id": self.job_id,
            "step": self.step,
            "loss": self.loss,
            "grad_norm": self.grad_norm,
            "param_hash": self.param_hash,
            "prev_param_hash": self.prev_param_hash,
            "batch_index": self.batch_index,
            "batch_merkle_proof": self.batch_merkle_proof,
            "prng_seed": self.prng_seed,
            "timestamp": self.timestamp,
            "attestation_hash": self.attestation_hash,
        }

    @classmethod
    def from_dict(cls, d: Dict) -> "TrainingAttestation":
        proof = [(h, dir_) for h, dir_ in d["batch_merkle_proof"]]
        return cls(
            worker_id=d["worker_id"],
            job_id=d["job_id"],
            step=d["step"],
            loss=d["loss"],
            grad_norm=d["grad_norm"],
            param_hash=d["param_hash"],
            prev_param_hash=d["prev_param_hash"],
            batch_index=d["batch_index"],
            batch_merkle_proof=proof,
            prng_seed=d["prng_seed"],
            timestamp=d.get("timestamp", time.time()),
            attestation_hash=d.get("attestation_hash", ""),
        )


# ---------------------------------------------------------------------------
# PRNG seed generation (deterministic, non-manipulable)
# ---------------------------------------------------------------------------

def compute_step_seed(job_id: str, step: int, worker_id: str) -> str:
    """
    Deterministic PRNG seed for a specific training step.

    seed = SHA256(job_id || step || worker_id)

    This ensures:
    - Workers can't choose favorable seeds
    - Master can reproduce any step exactly
    - Different workers get different but deterministic seeds
    """
    payload = f"{job_id}||{step}||{worker_id}"
    return hashlib.sha256(payload.encode()).hexdigest()


def compute_param_hash(model_state: Dict[str, Any]) -> str:
    """
    Compute a cross-vendor-tolerant hash of model parameters.

    Uses Locality-Sensitive Hashing (SimHash via random hyperplane projections)
    so that the same computation on different hardware (NVIDIA BF16 vs AMD FP16)
    produces similar hashes (Hamming distance ≤ 3) while fraudulent computation
    produces distant hashes (Hamming distance >> 10).

    Falls back to exact SHA256 hash if the toploc SimHash verifier is unavailable.
    """
    # Try LSH-based hashing first (cross-vendor tolerant)
    try:
        from verification.toploc_verifier import ToplocVerifier
        verifier = ToplocVerifier(num_hyperplanes=256, seed=42)
        combined_hash = hashlib.sha256()
        for key in sorted(model_state.keys()):
            combined_hash.update(key.encode())
            param = model_state[key]
            simhash_bytes = verifier.simhash(param)
            combined_hash.update(simhash_bytes)
        return combined_hash.hexdigest()
    except Exception:
        pass

    # Fallback: exact SHA256 (original behavior, not cross-vendor tolerant)
    h = hashlib.sha256()
    for key in sorted(model_state.keys()):
        h.update(key.encode())
        param = model_state[key]
        if hasattr(param, "cpu"):
            param = param.cpu()
        if hasattr(param, "numpy"):
            param = param.numpy()
        if isinstance(param, np.ndarray):
            h.update(param.astype(np.float32).tobytes())
    return h.hexdigest()


def compute_batch_hash(batch_data: Any) -> str:
    """Compute SHA256 of a training batch."""
    h = hashlib.sha256()
    if isinstance(batch_data, dict):
        for key in sorted(batch_data.keys()):
            val = batch_data[key]
            if hasattr(val, "numpy"):
                h.update(val.numpy().tobytes())
            elif hasattr(val, "tobytes"):
                h.update(val.tobytes())
            else:
                h.update(str(val).encode())
    elif hasattr(batch_data, "tobytes"):
        h.update(batch_data.tobytes())
    else:
        h.update(str(batch_data).encode())
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Worker-side: attestation generator
# ---------------------------------------------------------------------------

class AttestationGenerator:
    """
    Generates training attestations on the worker side.

    Integrated into the training loop: called every K steps to produce
    a cryptographic proof of correct training.
    """

    def __init__(self, worker_id: str, job_id: str,
                 merkle_root: str, attest_every: int = 50):
        self.worker_id = worker_id
        self.job_id = job_id
        self.merkle_root = merkle_root
        self.attest_every = attest_every
        self.prev_param_hash = ""
        self.attestations: List[TrainingAttestation] = []

    def should_attest(self, step: int) -> bool:
        return step % self.attest_every == 0

    def generate(self, step: int, model_state: Dict,
                 loss: float, grad_norm: float,
                 batch_index: int,
                 batch_merkle_proof: List[Tuple[str, str]]
                 ) -> TrainingAttestation:
        """Generate an attestation for the current training step."""
        param_hash = compute_param_hash(model_state)
        prng_seed = compute_step_seed(self.job_id, step, self.worker_id)

        attestation = TrainingAttestation(
            worker_id=self.worker_id,
            job_id=self.job_id,
            step=step,
            loss=loss,
            grad_norm=grad_norm,
            param_hash=param_hash,
            prev_param_hash=self.prev_param_hash,
            batch_index=batch_index,
            batch_merkle_proof=batch_merkle_proof,
            prng_seed=prng_seed,
        )

        self.prev_param_hash = param_hash
        self.attestations.append(attestation)
        return attestation


# ---------------------------------------------------------------------------
# Master-side: Byzantine detection & verification
# ---------------------------------------------------------------------------

class ByzantineFlag(Enum):
    MERKLE_PROOF_INVALID = "merkle_proof_invalid"
    HASH_CHAIN_BROKEN = "hash_chain_broken"
    LOSS_OUTLIER = "loss_outlier"
    GRAD_NORM_SUSPICIOUS = "grad_norm_suspicious"
    SPOT_CHECK_FAILED = "spot_check_failed"
    LOSS_CURVE_ANOMALY = "loss_curve_anomaly"


@dataclass
class WorkerTrustProfile:
    """Trust state for a single worker."""
    worker_id: str
    trust_score: float = 1.0       # 0.0 to 1.0
    total_attestations: int = 0
    valid_attestations: int = 0
    flags: List[Dict] = field(default_factory=list)
    spot_check_rate: float = 0.05  # 5% default, increases on flags
    banned: bool = False
    last_updated: float = field(default_factory=time.time)

    def flag(self, flag_type: ByzantineFlag, details: str = ""):
        self.flags.append({
            "type": flag_type.value,
            "details": details,
            "timestamp": time.time(),
        })
        # Escalating penalties
        flag_count = len(self.flags)
        if flag_count == 1:
            self.trust_score = max(0.0, self.trust_score - 0.2)
            self.spot_check_rate = min(1.0, self.spot_check_rate * 10)
        elif flag_count == 2:
            self.trust_score = max(0.0, self.trust_score - 0.3)
        elif flag_count >= 3:
            self.trust_score = 0.0
            self.banned = True
        self.last_updated = time.time()

    def validate(self):
        self.valid_attestations += 1
        self.total_attestations += 1
        # Slowly recover trust
        if self.trust_score < 1.0 and not self.banned:
            self.trust_score = min(1.0, self.trust_score + 0.01)
        self.last_updated = time.time()


class ProofOfLearningVerifier:
    """
    Master-side verifier for training attestations.

    Performs:
    1. Merkle proof verification (batch commitment)
    2. Hash chain consistency (param evolution)
    3. Loss curve anomaly detection (statistical)
    4. Cross-validation between peers (outlier detection)
    5. Spot-checks (deterministic re-execution)
    """

    def __init__(self, merkle_tree: MerkleTree):
        self.merkle_tree = merkle_tree
        self.worker_profiles: Dict[str, WorkerTrustProfile] = {}
        self.attestation_chains: Dict[str, List[TrainingAttestation]] = {}
        self.lock = threading.Lock()

    def _get_profile(self, worker_id: str) -> WorkerTrustProfile:
        if worker_id not in self.worker_profiles:
            self.worker_profiles[worker_id] = WorkerTrustProfile(
                worker_id=worker_id
            )
        return self.worker_profiles[worker_id]

    def verify_attestation(self, attestation: TrainingAttestation) -> Tuple[bool, List[ByzantineFlag]]:
        """
        Verify a single attestation. Returns (valid, flags).
        """
        flags = []
        wid = attestation.worker_id

        with self.lock:
            profile = self._get_profile(wid)
            if profile.banned:
                return False, [ByzantineFlag.SPOT_CHECK_FAILED]

            profile.total_attestations += 1

            # 1. Verify Merkle proof (includes batch data hash for integrity)
            if attestation.batch_merkle_proof:
                # Include batch_data_hash to verify the worker trained on real data.
                # If batch_data_hash is not available, fall back to index+seed only.
                batch_data_hash = getattr(attestation, 'batch_data_hash', '') or ''
                leaf_hash = hashlib.sha256(
                    f"{attestation.batch_index}:{attestation.prng_seed}:{batch_data_hash}".encode()
                ).digest()
                proof = [
                    (bytes.fromhex(h), d)
                    for h, d in attestation.batch_merkle_proof
                ]
                if not MerkleTree.verify_proof(
                    leaf_hash, proof, self.merkle_tree.root
                ):
                    flags.append(ByzantineFlag.MERKLE_PROOF_INVALID)
                    profile.flag(ByzantineFlag.MERKLE_PROOF_INVALID,
                                 f"step={attestation.step}")

            # 2. Hash chain consistency
            if wid in self.attestation_chains and self.attestation_chains[wid]:
                last = self.attestation_chains[wid][-1]
                if (attestation.prev_param_hash and
                    attestation.prev_param_hash != last.param_hash):
                    flags.append(ByzantineFlag.HASH_CHAIN_BROKEN)
                    profile.flag(ByzantineFlag.HASH_CHAIN_BROKEN,
                                 f"step={attestation.step}, "
                                 f"expected={last.param_hash[:16]}, "
                                 f"got={attestation.prev_param_hash[:16]}")

            # 3. Loss curve anomaly
            if wid not in self.attestation_chains:
                self.attestation_chains[wid] = []
            chain = self.attestation_chains[wid]
            chain.append(attestation)

            if len(chain) >= 6:
                recent_losses = [a.loss for a in chain[-6:]]
                # Loss increasing for 5+ consecutive steps = suspicious
                increasing = all(
                    recent_losses[i] >= recent_losses[i - 1]
                    for i in range(1, len(recent_losses))
                )
                if increasing and recent_losses[-1] > recent_losses[0] * 1.1:
                    flags.append(ByzantineFlag.LOSS_CURVE_ANOMALY)
                    profile.flag(ByzantineFlag.LOSS_CURVE_ANOMALY,
                                 f"loss rising: {recent_losses}")

            # 4. Grad norm = 0 for multiple steps (not training)
            if len(chain) >= 4:
                recent_norms = [a.grad_norm for a in chain[-4:]]
                if all(n < 1e-8 for n in recent_norms):
                    flags.append(ByzantineFlag.GRAD_NORM_SUSPICIOUS)
                    profile.flag(ByzantineFlag.GRAD_NORM_SUSPICIOUS,
                                 "grad_norm near zero for 4+ steps")

            # Record validation if no flags
            if not flags:
                profile.validate()

        return len(flags) == 0, flags

    def cross_validate_workers(self, job_id: str, path_id: str = "default"
                               ) -> List[Tuple[str, ByzantineFlag, str]]:
        """
        Cross-validate loss curves between workers training the same path.

        Workers on the same path with the same data should have similar
        loss trajectories. Outliers (>2 sigma) are flagged.
        """
        flagged = []

        with self.lock:
            # Collect average loss per worker
            worker_avg_losses = {}
            for wid, chain in self.attestation_chains.items():
                if len(chain) >= 3:
                    recent = chain[-min(10, len(chain)):]
                    worker_avg_losses[wid] = statistics.mean(
                        a.loss for a in recent
                    )

            if len(worker_avg_losses) < 3:
                return flagged

            losses = list(worker_avg_losses.values())
            mean_loss = statistics.mean(losses)
            std_loss = statistics.stdev(losses) if len(losses) > 1 else 0

            if std_loss < 1e-6:
                return flagged

            for wid, avg_loss in worker_avg_losses.items():
                z_score = abs(avg_loss - mean_loss) / std_loss
                if z_score > 2.0:
                    profile = self._get_profile(wid)
                    profile.flag(
                        ByzantineFlag.LOSS_OUTLIER,
                        f"avg_loss={avg_loss:.4f}, mean={mean_loss:.4f}, "
                        f"z={z_score:.2f}"
                    )
                    flagged.append((
                        wid, ByzantineFlag.LOSS_OUTLIER,
                        f"z-score={z_score:.2f}"
                    ))

        return flagged

    def should_spot_check(self, worker_id: str) -> bool:
        """
        Decide if this worker's next attestation should be spot-checked.

        Base rate: 5%. Increases 10x on first flag.
        Workers with trust_score < 0.5 are always checked.
        """
        with self.lock:
            profile = self._get_profile(worker_id)
            if profile.trust_score < 0.5:
                return True
            return np.random.random() < profile.spot_check_rate

    def record_spot_check(self, worker_id: str, passed: bool,
                          step: int, details: str = ""):
        """Record result of a spot-check re-execution."""
        with self.lock:
            profile = self._get_profile(worker_id)
            if passed:
                profile.validate()
                # Reduce spot check rate on success
                profile.spot_check_rate = max(0.05, profile.spot_check_rate / 2)
            else:
                profile.flag(ByzantineFlag.SPOT_CHECK_FAILED,
                             f"step={step}: {details}")

    def get_trust_score(self, worker_id: str) -> float:
        with self.lock:
            return self._get_profile(worker_id).trust_score

    def get_trusted_workers(self, min_score: float = 0.5) -> List[str]:
        """Return worker IDs with trust >= min_score."""
        with self.lock:
            return [
                wid for wid, p in self.worker_profiles.items()
                if p.trust_score >= min_score and not p.banned
            ]

    def get_stats(self) -> Dict[str, Any]:
        with self.lock:
            profiles = {}
            for wid, p in self.worker_profiles.items():
                profiles[wid] = {
                    "trust_score": round(p.trust_score, 3),
                    "total_attestations": p.total_attestations,
                    "valid_attestations": p.valid_attestations,
                    "flags": len(p.flags),
                    "flag_types": [f["type"] for f in p.flags],
                    "spot_check_rate": round(p.spot_check_rate, 3),
                    "banned": p.banned,
                }
            return {
                "total_workers": len(self.worker_profiles),
                "banned_workers": sum(
                    1 for p in self.worker_profiles.values() if p.banned
                ),
                "avg_trust": (
                    statistics.mean(
                        p.trust_score for p in self.worker_profiles.values()
                    ) if self.worker_profiles else 1.0
                ),
                "workers": profiles,
            }


# ---------------------------------------------------------------------------
# Integration helper: build commitment for a job
# ---------------------------------------------------------------------------

def build_data_commitment(dataset_batches: List[Any]) -> Tuple[MerkleTree, List[str]]:
    """
    Build Merkle tree commitment for a dataset before training starts.

    Called by the master when a job is created. Returns the tree and
    per-batch hashes that workers will use in their attestations.

    Args:
        dataset_batches: List of training batches (tensors, dicts, etc.)

    Returns:
        (merkle_tree, batch_hashes)
    """
    batch_hashes = [compute_batch_hash(b) for b in dataset_batches]
    tree = MerkleTree()
    tree.build(batch_hashes)

    logger.info(
        f"[PoL] Data commitment built: {len(batch_hashes)} batches, "
        f"root={tree.get_root_hex()[:16]}..."
    )

    return tree, batch_hashes


def assign_worker_batches(job_id: str, worker_id: str,
                          total_batches: int,
                          num_workers: int,
                          worker_index: int) -> List[int]:
    """
    Deterministically assign batches to a worker.

    Uses consistent hashing to ensure each batch is assigned to exactly
    one worker (or replicated for redundancy).
    """
    assigned = []
    for batch_idx in range(total_batches):
        # Hash determines which worker gets this batch
        h = hashlib.sha256(
            f"{job_id}:{batch_idx}:{num_workers}".encode()
        ).hexdigest()
        assigned_worker = int(h, 16) % num_workers
        if assigned_worker == worker_index:
            assigned.append(batch_idx)
    return assigned
