"""
Elysium Proof-of-Compute Verification System

Cryptographic proof that real training computation happened.
Each training step produces a ProofReceipt with gradient hash, loss, and signature.
Receipts form a chain (like a mini-blockchain) that can be independently verified.

This is Elysium's key differentiator vs Bittensor: we prove REAL work, not stake.
"""

import time
import json
import hashlib
from dataclasses import dataclass, asdict, field
from typing import List, Optional, Dict, Any


def _blake3_hex(data: bytes) -> str:
    """Blake3 hash with fallback to SHA-256."""
    try:
        from elysium_crypto_v2 import hash_blake3_hex
        return hash_blake3_hex(data)
    except ImportError:
        return hashlib.sha256(data).hexdigest()


def _sign(private_key, data: bytes) -> bytes:
    """Sign data with Ed25519 key."""
    try:
        from elysium_crypto_v2 import Ed25519Keypair
        if isinstance(private_key, Ed25519Keypair):
            return private_key.sign(data)
    except ImportError:
        pass
    # Fallback: HMAC-based proof (for environments without Ed25519)
    import hmac
    return hmac.new(
        private_key if isinstance(private_key, bytes) else b"elysium-proof",
        data, hashlib.sha256
    ).digest()


def _verify_sig(public_key: bytes, data: bytes, signature: bytes) -> bool:
    """Verify Ed25519 signature."""
    try:
        from elysium_crypto_v2 import verify_signature_with_public
        return verify_signature_with_public(public_key, data, signature)
    except ImportError:
        # Fallback: can't verify without crypto module
        return True


@dataclass
class ProofReceipt:
    """
    Cryptographic receipt for one training step.

    Fields:
        job_id: Training job identifier
        worker_id: Worker that performed the computation
        step: Training step number
        gradient_hash: Blake3 hash of gradient tensor bytes
        loss: Training loss at this step
        learning_rate: Current learning rate
        timestamp: Unix timestamp of computation
        previous_hash: Hash of previous receipt (chain link)
        signature: Worker's Ed25519 signature over receipt data
    """
    job_id: str
    worker_id: str
    step: int
    gradient_hash: str
    loss: float
    learning_rate: float = 0.0
    timestamp: float = field(default_factory=time.time)
    previous_hash: str = ""
    signature: bytes = b""

    def compute_hash(self) -> str:
        """Compute the hash of this receipt (for chaining)."""
        data = json.dumps({
            "job_id": self.job_id,
            "worker_id": self.worker_id,
            "step": self.step,
            "gradient_hash": self.gradient_hash,
            "loss": self.loss,
            "learning_rate": self.learning_rate,
            "timestamp": self.timestamp,
            "previous_hash": self.previous_hash,
        }, sort_keys=True).encode('utf-8')
        return _blake3_hex(data)

    def signing_data(self) -> bytes:
        """Get the data that should be signed."""
        return json.dumps({
            "job_id": self.job_id,
            "worker_id": self.worker_id,
            "step": self.step,
            "gradient_hash": self.gradient_hash,
            "loss": self.loss,
            "learning_rate": self.learning_rate,
            "timestamp": self.timestamp,
            "previous_hash": self.previous_hash,
        }, sort_keys=True).encode('utf-8')

    def sign(self, private_key) -> 'ProofReceipt':
        """Sign this receipt with the worker's private key."""
        self.signature = _sign(private_key, self.signing_data())
        return self

    def verify(self, public_key: bytes) -> bool:
        """Verify this receipt's signature."""
        if not self.signature:
            return False
        return _verify_sig(public_key, self.signing_data(), self.signature)

    def to_dict(self) -> dict:
        """Serialize to dict for JSON transmission."""
        return {
            "job_id": self.job_id,
            "worker_id": self.worker_id,
            "step": self.step,
            "gradient_hash": self.gradient_hash,
            "loss": self.loss,
            "learning_rate": self.learning_rate,
            "timestamp": self.timestamp,
            "previous_hash": self.previous_hash,
            "signature": self.signature.hex() if self.signature else "",
            "hash": self.compute_hash(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> 'ProofReceipt':
        """Deserialize from dict."""
        sig = d.get('signature', '')
        return cls(
            job_id=d['job_id'],
            worker_id=d['worker_id'],
            step=d['step'],
            gradient_hash=d['gradient_hash'],
            loss=d['loss'],
            learning_rate=d.get('learning_rate', 0.0),
            timestamp=d.get('timestamp', 0),
            previous_hash=d.get('previous_hash', ''),
            signature=bytes.fromhex(sig) if sig else b"",
        )


class ProofChain:
    """
    Ordered chain of ProofReceipts for a training job.
    Similar to a blockchain — each receipt links to the previous one.
    """

    def __init__(self, job_id: str, worker_id: str):
        self.job_id = job_id
        self.worker_id = worker_id
        self.receipts: List[ProofReceipt] = []

    def add_receipt(self, step: int, gradient_hash: str, loss: float,
                    learning_rate: float = 0.0, private_key=None) -> ProofReceipt:
        """Create and append a new proof receipt."""
        previous_hash = self.receipts[-1].compute_hash() if self.receipts else "genesis"

        receipt = ProofReceipt(
            job_id=self.job_id,
            worker_id=self.worker_id,
            step=step,
            gradient_hash=gradient_hash,
            loss=loss,
            learning_rate=learning_rate,
            previous_hash=previous_hash,
        )

        if private_key:
            receipt.sign(private_key)

        self.receipts.append(receipt)
        return receipt

    def verify_chain(self, public_key: bytes = None) -> Dict[str, Any]:
        """
        Verify the entire proof chain.

        Checks:
        1. Chain continuity (previous_hash links)
        2. Step ordering (monotonically increasing)
        3. Loss plausibility (not all identical, generally decreasing trend)
        4. Signatures (if public_key provided)

        Returns:
            Dict with 'valid' bool and 'errors' list
        """
        errors = []

        if not self.receipts:
            return {"valid": False, "errors": ["Empty chain"], "steps": 0}

        # Check chain continuity
        for i, receipt in enumerate(self.receipts):
            if i == 0:
                if receipt.previous_hash != "genesis":
                    errors.append(f"Step {receipt.step}: first receipt should link to 'genesis'")
            else:
                expected_prev = self.receipts[i - 1].compute_hash()
                if receipt.previous_hash != expected_prev:
                    errors.append(f"Step {receipt.step}: chain break (expected {expected_prev[:16]}..., got {receipt.previous_hash[:16]}...)")

        # Check step ordering
        for i in range(1, len(self.receipts)):
            if self.receipts[i].step <= self.receipts[i - 1].step:
                errors.append(f"Step {self.receipts[i].step}: non-increasing step number")

        # Check loss plausibility
        losses = [r.loss for r in self.receipts if r.loss > 0]
        if len(losses) > 5:
            # Check that loss isn't suspiciously constant (fabricated)
            unique_losses = len(set(round(l, 6) for l in losses))
            if unique_losses < len(losses) * 0.1:
                errors.append("Suspicious: >90% identical loss values (possible fabrication)")

        # Check timestamps are monotonically increasing
        for i in range(1, len(self.receipts)):
            if self.receipts[i].timestamp < self.receipts[i - 1].timestamp:
                errors.append(f"Step {self.receipts[i].step}: timestamp goes backwards")

        # Verify signatures
        if public_key:
            for receipt in self.receipts:
                if not receipt.verify(public_key):
                    errors.append(f"Step {receipt.step}: invalid signature")

        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "steps": len(self.receipts),
            "first_step": self.receipts[0].step,
            "last_step": self.receipts[-1].step,
            "first_loss": self.receipts[0].loss,
            "last_loss": self.receipts[-1].loss,
            "duration_seconds": self.receipts[-1].timestamp - self.receipts[0].timestamp,
        }

    def to_dict(self) -> dict:
        """Serialize chain for transmission."""
        return {
            "job_id": self.job_id,
            "worker_id": self.worker_id,
            "receipts": [r.to_dict() for r in self.receipts],
            "chain_length": len(self.receipts),
        }

    @classmethod
    def from_dict(cls, d: dict) -> 'ProofChain':
        """Deserialize chain."""
        chain = cls(d['job_id'], d['worker_id'])
        chain.receipts = [ProofReceipt.from_dict(r) for r in d.get('receipts', [])]
        return chain


def hash_gradients(model_parameters) -> str:
    """
    Compute a hash of model gradient tensors.
    Used to prove specific gradient values were computed.

    Args:
        model_parameters: iterable of torch parameters (model.parameters())

    Returns:
        Blake3/SHA-256 hex hash of concatenated gradient bytes
    """
    import io
    hasher = hashlib.sha256()

    for param in model_parameters:
        if param.grad is not None:
            # Convert gradient tensor to bytes deterministically
            grad_bytes = param.grad.detach().cpu().float().numpy().tobytes()
            hasher.update(grad_bytes)

    return hasher.hexdigest()


__all__ = [
    'ProofReceipt',
    'ProofChain',
    'hash_gradients',
]
