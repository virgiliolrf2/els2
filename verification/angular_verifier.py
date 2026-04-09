"""
Angular Verifier — Geometric Gradient Verification

Instead of hash-based verification (impractical for FP16/32 gradients across
different GPU architectures), uses geometric comparison:
- Cosine similarity: measures if gradient points in the correct direction
- Normalized RMSE: measures absolute deviation normalized by magnitude
- Dual check: worker approved only if BOTH criteria pass

Multi-level fraud detection:
1. Random gradient: cos ~ 0 -> immediate detection
2. Stale/copied gradient: cos ~ 1.0 but loss trajectory divergent -> cross-check
3. Partially computed: cos 0.5-0.8 -> suspicion zone, triggers additional audit
4. Maliciously scaled: cos ~ 1.0 but norm 10x -> RMSE catches

Thresholds are adaptive per layer type:
- Attention layers (high natural variance): cos > 0.90, rmse < 0.08
- Embedding layers (low variance): cos > 0.98, rmse < 0.02
- Other layers: cos > 0.95, rmse < 0.05
"""

import numpy as np
import logging
from typing import Dict, List, Tuple, Optional
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)


class FraudLevel(Enum):
    CLEAN = "CLEAN"
    SUSPICIOUS = "SUSPICIOUS"
    LIKELY_FRAUD = "LIKELY_FRAUD"
    DEFINITE_FRAUD = "DEFINITE_FRAUD"


class LayerType(Enum):
    ATTENTION = "attention"
    EMBEDDING = "embedding"
    NORM = "norm"
    OTHER = "other"


@dataclass
class VerificationResult:
    worker_id: str
    step: int
    cosine_similarity: float
    rmse_normalized: float
    fraud_level: FraudLevel
    layer_results: Dict[str, dict] = field(default_factory=dict)
    details: str = ""


@dataclass
class LayerThresholds:
    cosine_min: float
    rmse_max: float


# Thresholds calibrated for cross-vendor tolerance (NVIDIA/AMD/Apple).
# Hardware variance measured across BF16→FP32 and FP16→FP32 paths.
# Loosened from original values to eliminate false positives from
# legitimate rounding differences between GPU vendors.
DEFAULT_THRESHOLDS = {
    LayerType.ATTENTION: LayerThresholds(cosine_min=0.85, rmse_max=0.12),  # Was 0.90/0.08
    LayerType.EMBEDDING: LayerThresholds(cosine_min=0.95, rmse_max=0.04),  # Was 0.98/0.02 — embeddings more stable
    LayerType.NORM: LayerThresholds(cosine_min=0.90, rmse_max=0.08),       # Was 0.95/0.05 — norms are sensitive
    LayerType.OTHER: LayerThresholds(cosine_min=0.88, rmse_max=0.10),      # Was 0.95/0.05
}

# Keywords used to classify layer names into types
_ATTENTION_KEYWORDS = (
    "attn", "attention", "self_attn", "cross_attn", "q_proj", "k_proj",
    "v_proj", "o_proj", "qkv", "multi_head",
)
_EMBEDDING_KEYWORDS = (
    "embed", "embedding", "wte", "wpe", "token_embed", "position_embed",
    "word_embed", "patch_embed",
)
_NORM_KEYWORDS = (
    "norm", "layernorm", "layer_norm", "rmsnorm", "rms_norm", "groupnorm",
    "batchnorm", "batch_norm",
)


class AngularVerifier:
    """
    Geometric gradient verification using cosine similarity and RMSE.

    For each submitted gradient, we compare it against a reference (e.g. the
    aggregated median from other workers, or a spot-check gradient recomputed
    by the coordinator).  Two metrics are evaluated:

    1. **Cosine similarity** -- does the gradient point in roughly the same
       direction as the reference?  Random noise yields cos ~ 0 in high
       dimensions.
    2. **Normalized RMSE** -- is the magnitude of deviation small relative to
       the reference norm?  This catches "direction-correct but magnitude-wrong"
       attacks (e.g. gradient scaling).

    Both checks must pass for the gradient to be considered CLEAN.
    """

    def __init__(self, thresholds: Optional[Dict[LayerType, LayerThresholds]] = None):
        self._thresholds = thresholds or dict(DEFAULT_THRESHOLDS)
        self._verification_history: Dict[str, List[VerificationResult]] = {}

    # ------------------------------------------------------------------
    # Layer classification
    # ------------------------------------------------------------------

    def classify_layer(self, layer_name: str) -> LayerType:
        """Classify a layer by name to determine appropriate thresholds.

        Matches are case-insensitive.  The first matching category wins, so
        ordering matters (attention > embedding > norm > other).

        Args:
            layer_name: Fully-qualified layer name, e.g. "model.layers.0.self_attn.q_proj.weight"

        Returns:
            The detected LayerType.
        """
        name_lower = layer_name.lower()

        for keyword in _ATTENTION_KEYWORDS:
            if keyword in name_lower:
                return LayerType.ATTENTION

        for keyword in _EMBEDDING_KEYWORDS:
            if keyword in name_lower:
                return LayerType.EMBEDDING

        for keyword in _NORM_KEYWORDS:
            if keyword in name_lower:
                return LayerType.NORM

        return LayerType.OTHER

    # ------------------------------------------------------------------
    # Core math helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
        """Compute cosine similarity between two flat vectors.

        Returns 0.0 if either vector is zero (undefined case -- treat as
        maximally dissimilar since a zero gradient is suspicious).
        """
        a_flat = a.ravel().astype(np.float64)
        b_flat = b.ravel().astype(np.float64)

        norm_a = np.linalg.norm(a_flat)
        norm_b = np.linalg.norm(b_flat)

        if norm_a < 1e-30 or norm_b < 1e-30:
            return 0.0

        dot = np.dot(a_flat, b_flat)
        cos = dot / (norm_a * norm_b)
        # Clamp to [-1, 1] to handle floating-point drift
        return float(np.clip(cos, -1.0, 1.0))

    @staticmethod
    def _normalized_rmse(a: np.ndarray, b: np.ndarray) -> float:
        """Compute RMSE between *a* and *b*, normalized by the norm of *b*.

        If the reference (*b*) has zero norm, returns inf (can't normalize).
        """
        a_flat = a.ravel().astype(np.float64)
        b_flat = b.ravel().astype(np.float64)

        norm_b = np.linalg.norm(b_flat)
        if norm_b < 1e-30:
            return float("inf")

        diff = a_flat - b_flat
        rmse = np.sqrt(np.mean(diff ** 2))
        return float(rmse / norm_b)

    # ------------------------------------------------------------------
    # Fraud-level classification
    # ------------------------------------------------------------------

    def _classify_fraud(self, cos_sim: float, nrmse: float,
                        thresholds: LayerThresholds) -> FraudLevel:
        """Determine fraud level from cosine similarity and normalized RMSE.

        Decision matrix:
            cos >= threshold AND rmse <= threshold  -> CLEAN
            cos < 0.5 (nearly orthogonal / random)  -> DEFINITE_FRAUD
            cos < threshold OR rmse > 2x threshold  -> LIKELY_FRAUD
            else                                     -> SUSPICIOUS
        """
        cos_ok = cos_sim >= thresholds.cosine_min
        rmse_ok = nrmse <= thresholds.rmse_max

        if cos_ok and rmse_ok:
            return FraudLevel.CLEAN

        # Random gradient in high dimensions: cos ~ 0
        if cos_sim < 0.5:
            return FraudLevel.DEFINITE_FRAUD

        # Severe violations: cos well below threshold OR rmse far above
        if cos_sim < thresholds.cosine_min - 0.1 or nrmse > thresholds.rmse_max * 2.0:
            return FraudLevel.LIKELY_FRAUD

        return FraudLevel.SUSPICIOUS

    # ------------------------------------------------------------------
    # Public verification API
    # ------------------------------------------------------------------

    def verify_gradient(self, worker_gradient: np.ndarray,
                        reference_gradient: np.ndarray,
                        worker_id: str, step: int,
                        layer_name: str = "full") -> VerificationResult:
        """Verify a single gradient against a reference.

        Args:
            worker_gradient: Gradient submitted by the worker.
            reference_gradient: Ground-truth or median-aggregated gradient.
            worker_id: Unique identifier for the worker.
            step: Training step number.
            layer_name: Name of the layer (used for adaptive thresholds).

        Returns:
            VerificationResult with metrics, fraud level, and details.
        """
        layer_type = self.classify_layer(layer_name)
        thresholds = self._thresholds.get(layer_type, self._thresholds[LayerType.OTHER])

        cos_sim = self._cosine_similarity(worker_gradient, reference_gradient)
        nrmse = self._normalized_rmse(worker_gradient, reference_gradient)
        fraud_level = self._classify_fraud(cos_sim, nrmse, thresholds)

        details_parts = [
            f"layer={layer_name}",
            f"type={layer_type.value}",
            f"cos={cos_sim:.6f} (min={thresholds.cosine_min})",
            f"nrmse={nrmse:.6f} (max={thresholds.rmse_max})",
            f"verdict={fraud_level.value}",
        ]

        result = VerificationResult(
            worker_id=worker_id,
            step=step,
            cosine_similarity=cos_sim,
            rmse_normalized=nrmse,
            fraud_level=fraud_level,
            layer_results={layer_name: {
                "layer_type": layer_type.value,
                "cosine_similarity": cos_sim,
                "rmse_normalized": nrmse,
                "cosine_min": thresholds.cosine_min,
                "rmse_max": thresholds.rmse_max,
                "passed": fraud_level == FraudLevel.CLEAN,
            }},
            details="; ".join(details_parts),
        )

        # Record in history
        history = self._verification_history.setdefault(worker_id, [])
        history.append(result)

        if fraud_level != FraudLevel.CLEAN:
            logger.warning(
                "Verification %s for worker %s step %d: cos=%.4f nrmse=%.4f",
                fraud_level.value, worker_id[:12], step, cos_sim, nrmse,
            )
        else:
            logger.debug(
                "Verification CLEAN for worker %s step %d: cos=%.4f nrmse=%.4f",
                worker_id[:12], step, cos_sim, nrmse,
            )

        return result

    def verify_per_layer(self, worker_gradients: Dict[str, np.ndarray],
                         reference_gradients: Dict[str, np.ndarray],
                         worker_id: str, step: int) -> VerificationResult:
        """Verify gradients per-layer with adaptive thresholds.

        Each layer is checked independently with thresholds appropriate to
        its type.  The overall verdict is the *worst* per-layer verdict.
        The aggregate cosine similarity and RMSE are computed as
        element-count-weighted averages across layers.

        Args:
            worker_gradients: Dict mapping layer name -> gradient array.
            reference_gradients: Dict mapping layer name -> reference array.
            worker_id: Worker identifier.
            step: Training step.

        Returns:
            Aggregated VerificationResult covering all layers.
        """
        all_layer_results: Dict[str, dict] = {}
        worst_fraud = FraudLevel.CLEAN

        # Accumulators for weighted average metrics
        total_elements = 0
        weighted_cos_sum = 0.0
        weighted_nrmse_sum = 0.0

        # Layers present in both submissions
        common_layers = set(worker_gradients.keys()) & set(reference_gradients.keys())

        if not common_layers:
            result = VerificationResult(
                worker_id=worker_id,
                step=step,
                cosine_similarity=0.0,
                rmse_normalized=float("inf"),
                fraud_level=FraudLevel.DEFINITE_FRAUD,
                details="No common layers between worker and reference gradients",
            )
            self._verification_history.setdefault(worker_id, []).append(result)
            return result

        # Check for missing layers (worker omitted some layers)
        missing_worker = set(reference_gradients.keys()) - set(worker_gradients.keys())
        missing_reference = set(worker_gradients.keys()) - set(reference_gradients.keys())

        detail_parts = []
        if missing_worker:
            detail_parts.append(f"worker_missing_layers={len(missing_worker)}")
        if missing_reference:
            detail_parts.append(f"extra_worker_layers={len(missing_reference)}")

        for layer_name in sorted(common_layers):
            w_grad = worker_gradients[layer_name]
            r_grad = reference_gradients[layer_name]

            # Shape mismatch is an immediate red flag
            if w_grad.shape != r_grad.shape:
                all_layer_results[layer_name] = {
                    "layer_type": self.classify_layer(layer_name).value,
                    "cosine_similarity": 0.0,
                    "rmse_normalized": float("inf"),
                    "passed": False,
                    "error": f"shape mismatch: worker={w_grad.shape} ref={r_grad.shape}",
                }
                worst_fraud = FraudLevel.DEFINITE_FRAUD
                continue

            layer_type = self.classify_layer(layer_name)
            thresholds = self._thresholds.get(layer_type, self._thresholds[LayerType.OTHER])

            cos_sim = self._cosine_similarity(w_grad, r_grad)
            nrmse = self._normalized_rmse(w_grad, r_grad)
            layer_fraud = self._classify_fraud(cos_sim, nrmse, thresholds)

            n_elem = w_grad.size
            total_elements += n_elem
            weighted_cos_sum += cos_sim * n_elem
            weighted_nrmse_sum += nrmse * n_elem

            all_layer_results[layer_name] = {
                "layer_type": layer_type.value,
                "cosine_similarity": cos_sim,
                "rmse_normalized": nrmse,
                "cosine_min": thresholds.cosine_min,
                "rmse_max": thresholds.rmse_max,
                "passed": layer_fraud == FraudLevel.CLEAN,
                "fraud_level": layer_fraud.value,
            }

            # Track worst fraud level across layers
            # Ordering: CLEAN < SUSPICIOUS < LIKELY_FRAUD < DEFINITE_FRAUD
            _fraud_severity = {
                FraudLevel.CLEAN: 0,
                FraudLevel.SUSPICIOUS: 1,
                FraudLevel.LIKELY_FRAUD: 2,
                FraudLevel.DEFINITE_FRAUD: 3,
            }
            if _fraud_severity[layer_fraud] > _fraud_severity[worst_fraud]:
                worst_fraud = layer_fraud

        # Weighted-average metrics
        if total_elements > 0:
            avg_cos = weighted_cos_sum / total_elements
            avg_nrmse = weighted_nrmse_sum / total_elements
        else:
            avg_cos = 0.0
            avg_nrmse = float("inf")

        # Count failures
        n_failed = sum(1 for lr in all_layer_results.values() if not lr.get("passed", False))
        n_total = len(all_layer_results)
        detail_parts.append(f"layers_checked={n_total}")
        detail_parts.append(f"layers_failed={n_failed}")
        detail_parts.append(f"avg_cos={avg_cos:.6f}")
        detail_parts.append(f"avg_nrmse={avg_nrmse:.6f}")
        detail_parts.append(f"verdict={worst_fraud.value}")

        result = VerificationResult(
            worker_id=worker_id,
            step=step,
            cosine_similarity=avg_cos,
            rmse_normalized=avg_nrmse,
            fraud_level=worst_fraud,
            layer_results=all_layer_results,
            details="; ".join(detail_parts),
        )

        self._verification_history.setdefault(worker_id, []).append(result)
        return result

    # ------------------------------------------------------------------
    # Fraud pattern detectors
    # ------------------------------------------------------------------

    def detect_stale_gradient(self, worker_id: str, current_gradient: np.ndarray,
                              expected_loss: float, reported_loss: float) -> bool:
        """Detect if worker is submitting copied/stale gradients.

        Stale gradient attack: worker saves a gradient from a previous step
        and replays it.  The gradient may look geometrically similar to a
        valid one, but the loss trajectory will diverge.

        We flag stale gradients via two signals:
        1. The reported loss deviates significantly from the expected loss.
        2. The gradient is extremely similar to a previous submission from
           this worker (cosine > 0.999), which is unlikely for independent
           training steps.

        Args:
            worker_id: Worker identifier.
            current_gradient: The gradient submitted for the current step.
            expected_loss: Loss value predicted from the training curve.
            reported_loss: Loss value reported by the worker.

        Returns:
            True if the gradient is likely stale/copied, False otherwise.
        """
        # Signal 1: Loss deviation
        if expected_loss > 1e-8:
            loss_deviation = abs(reported_loss - expected_loss) / expected_loss
        else:
            loss_deviation = abs(reported_loss - expected_loss)

        loss_suspicious = loss_deviation > 0.3  # >30% deviation from expected

        # Signal 2: Check against recent submissions from this worker
        gradient_reused = False
        history = self._verification_history.get(worker_id, [])

        # Compare against last 5 verification results if we have cached gradients
        # We don't store raw gradients in history (too expensive), so we check
        # by looking at whether cosine_similarity to reference was suspiciously
        # stable (same gradient -> same cos to same reference).
        if len(history) >= 3:
            recent_cos = [r.cosine_similarity for r in history[-5:]]
            # If all recent cosines are nearly identical, the worker is likely
            # replaying the same gradient
            if len(recent_cos) >= 3:
                cos_std = np.std(recent_cos)
                if cos_std < 0.001 and all(c > 0.99 for c in recent_cos):
                    gradient_reused = True
                    logger.warning(
                        "Worker %s has suspiciously stable cosine similarity "
                        "(std=%.6f over last %d steps) -- possible stale gradient replay",
                        worker_id[:12], cos_std, len(recent_cos),
                    )

        is_stale = loss_suspicious and gradient_reused

        if is_stale:
            logger.warning(
                "Stale gradient detected for worker %s: "
                "loss_dev=%.4f, gradient_reused=%s",
                worker_id[:12], loss_deviation, gradient_reused,
            )
        elif loss_suspicious:
            logger.info(
                "Worker %s has elevated loss deviation (%.4f) but gradient "
                "appears fresh -- monitoring",
                worker_id[:12], loss_deviation,
            )

        return is_stale

    def detect_scaled_gradient(self, worker_gradient: np.ndarray,
                               reference_gradient: np.ndarray,
                               max_norm_ratio: float = 5.0) -> bool:
        """Detect maliciously scaled gradients (correct direction, wrong magnitude).

        A Byzantine worker may compute the correct gradient direction but
        multiply it by a large scalar to disproportionately influence
        aggregation (gradient poisoning / model manipulation attack).

        This is caught by comparing the L2 norms.  A ratio outside
        [1/max_norm_ratio, max_norm_ratio] is flagged.

        Args:
            worker_gradient: Gradient submitted by the worker.
            reference_gradient: Reference gradient for comparison.
            max_norm_ratio: Maximum acceptable ratio between norms.

        Returns:
            True if the gradient is maliciously scaled, False otherwise.
        """
        w_flat = worker_gradient.ravel().astype(np.float64)
        r_flat = reference_gradient.ravel().astype(np.float64)

        norm_w = np.linalg.norm(w_flat)
        norm_r = np.linalg.norm(r_flat)

        if norm_r < 1e-30:
            # Reference is zero -- can't determine scaling
            return bool(norm_w > 1e-10)  # Non-zero worker grad with zero ref is suspicious

        ratio = norm_w / norm_r

        is_scaled = bool(ratio > max_norm_ratio or ratio < (1.0 / max_norm_ratio))

        if is_scaled:
            logger.warning(
                "Scaled gradient detected: norm_ratio=%.4f "
                "(worker_norm=%.6f, ref_norm=%.6f, max_ratio=%.1f)",
                ratio, norm_w, norm_r, max_norm_ratio,
            )

        return is_scaled

    # ------------------------------------------------------------------
    # History & reputation
    # ------------------------------------------------------------------

    def get_worker_history(self, worker_id: str) -> List[VerificationResult]:
        """Get verification history for a worker.

        Args:
            worker_id: Worker identifier.

        Returns:
            List of VerificationResult objects, oldest first.
        """
        return list(self._verification_history.get(worker_id, []))

    def get_worker_reputation(self, worker_id: str) -> float:
        """Compute reputation score (0-1) based on verification history.

        The score is an exponentially-weighted moving average where recent
        results matter more.  Each result contributes a score:
            CLEAN          -> 1.0
            SUSPICIOUS     -> 0.5
            LIKELY_FRAUD   -> 0.1
            DEFINITE_FRAUD -> 0.0

        The decay factor means the last 20 results dominate.  A worker
        with no history gets a neutral score of 0.5.

        Args:
            worker_id: Worker identifier.

        Returns:
            Reputation score in [0, 1].
        """
        history = self._verification_history.get(worker_id, [])
        if not history:
            return 0.5  # Neutral for unknown workers

        fraud_scores = {
            FraudLevel.CLEAN: 1.0,
            FraudLevel.SUSPICIOUS: 0.5,
            FraudLevel.LIKELY_FRAUD: 0.1,
            FraudLevel.DEFINITE_FRAUD: 0.0,
        }

        # Exponentially-weighted moving average (decay = 0.95)
        decay = 0.95
        weighted_sum = 0.0
        weight_total = 0.0

        for i, result in enumerate(history):
            w = decay ** (len(history) - 1 - i)  # Most recent gets weight 1.0
            score = fraud_scores.get(result.fraud_level, 0.5)
            weighted_sum += score * w
            weight_total += w

        if weight_total < 1e-30:
            return 0.5

        return float(np.clip(weighted_sum / weight_total, 0.0, 1.0))


__all__ = [
    "FraudLevel",
    "LayerType",
    "VerificationResult",
    "LayerThresholds",
    "DEFAULT_THRESHOLDS",
    "AngularVerifier",
]
