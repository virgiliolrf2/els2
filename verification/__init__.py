"""
Verification: angular verifier, stochastic audit, TEE attestation, TOPLOC,
gradient fingerprinting, Sybil detection, checkpoint canaries.
"""

from verification.angular_verifier import (
    FraudLevel,
    LayerType,
    VerificationResult,
    LayerThresholds,
    DEFAULT_THRESHOLDS,
    AngularVerifier,
)
from verification.stochastic_audit import (
    ReputationTier,
    WorkerAuditProfile,
    AuditResult,
    StochasticAuditor,
)
from verification.tee_attestation import (
    TEEPlatform,
    AttestationReport,
    TEEAttestationVerifier,
)
from verification.toploc_verifier import (
    TOPLOCProof,
    VerificationVerdict,
    TOPLOCVerifier,
)
from verification.gradient_fingerprint import (
    GradientFingerprint,
    GradientFingerprintVerifier,
    extract_fingerprint,
)
from verification.sybil_detector import (
    SybilAlert,
    SybilDetector,
)
from verification.checkpoint_canary import (
    CheckpointCanarySystem,
    CanaryBatch,
    CanaryVerification,
)

__all__ = [
    # angular_verifier
    "FraudLevel",
    "LayerType",
    "VerificationResult",
    "LayerThresholds",
    "DEFAULT_THRESHOLDS",
    "AngularVerifier",
    # stochastic_audit
    "ReputationTier",
    "WorkerAuditProfile",
    "AuditResult",
    "StochasticAuditor",
    # tee_attestation
    "TEEPlatform",
    "AttestationReport",
    "TEEAttestationVerifier",
    # toploc
    "TOPLOCProof",
    "VerificationVerdict",
    "TOPLOCVerifier",
    # gradient fingerprinting
    "GradientFingerprint",
    "GradientFingerprintVerifier",
    "extract_fingerprint",
    # sybil detection
    "SybilAlert",
    "SybilDetector",
    # checkpoint canaries
    "CheckpointCanarySystem",
    "CanaryBatch",
    "CanaryVerification",
]
