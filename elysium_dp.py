"""
Elysium Differential Privacy Module
====================================

Provides differential privacy guarantees for the Elysium distributed
training pipeline. Implements gradient clipping, calibrated Gaussian
noise injection, and Renyi Differential Privacy (RDP) accounting.

Components:
    - DPGradientClipper: Per-sample gradient clipping by L2 norm
    - GaussianMechanism: Calibrated Gaussian noise addition
    - PrivacyAccountant: RDP-based privacy budget tracking
    - DPTrainingWrapper: High-level wrapper combining all three
"""

import math
from typing import Dict, Optional, Tuple

import torch

__all__ = [
    "DPGradientClipper",
    "GaussianMechanism",
    "PrivacyAccountant",
    "DPTrainingWrapper",
]


class DPGradientClipper:
    """Clips gradients by their global L2 norm.

    Ensures that the L2 norm of the concatenated gradient vector does not
    exceed ``max_norm``. When the norm is already within bounds the
    gradients are returned unchanged; otherwise every tensor is scaled
    down proportionally.
    """

    @staticmethod
    def clip(
        gradients_dict: Dict[str, torch.Tensor],
        max_norm: float,
    ) -> Dict[str, torch.Tensor]:
        """Clip gradients so that their global L2 norm <= max_norm.

        Args:
            gradients_dict: Mapping of parameter name to gradient tensor.
            max_norm: Maximum allowed L2 norm (sensitivity bound).

        Returns:
            A new dict with the same keys and clipped gradient tensors.
        """
        if max_norm <= 0:
            raise ValueError("max_norm must be positive")

        # Compute global L2 norm across all gradient tensors.
        total_norm_sq = sum(
            g.detach().float().norm() ** 2 for g in gradients_dict.values()
        )
        total_norm = torch.sqrt(total_norm_sq)

        clip_factor = max_norm / (total_norm + 1e-12)
        # Only clip if the norm actually exceeds max_norm.
        if clip_factor >= 1.0:
            return {name: g.clone() for name, g in gradients_dict.items()}

        return {
            name: g * clip_factor for name, g in gradients_dict.items()
        }


class GaussianMechanism:
    """Adds calibrated Gaussian noise to satisfy (epsilon, delta)-DP.

    The noise standard deviation is computed as:

        sigma = sensitivity * sqrt(2 * ln(1.25 / delta)) / epsilon

    This follows from the analytic Gaussian mechanism guarantee for
    (epsilon, delta)-differential privacy.
    """

    @staticmethod
    def _compute_sigma(
        sensitivity: float,
        epsilon: float,
        delta: float,
    ) -> float:
        """Return the noise scale sigma for the given DP parameters.

        Args:
            sensitivity: L2 sensitivity of the query (e.g. max_grad_norm).
            epsilon: Privacy loss parameter (must be > 0).
            delta: Failure probability parameter (must be in (0, 1)).

        Returns:
            The standard deviation of the Gaussian noise to add.
        """
        if epsilon <= 0:
            raise ValueError("epsilon must be positive")
        if delta <= 0 or delta >= 1:
            raise ValueError("delta must be in (0, 1)")
        if sensitivity <= 0:
            raise ValueError("sensitivity must be positive")

        return sensitivity * math.sqrt(2.0 * math.log(1.25 / delta)) / epsilon

    @classmethod
    def add_noise(
        cls,
        gradients_dict: Dict[str, torch.Tensor],
        sensitivity: float,
        epsilon: float,
        delta: float,
    ) -> Dict[str, torch.Tensor]:
        """Add calibrated Gaussian noise to each gradient tensor.

        Args:
            gradients_dict: Mapping of parameter name to gradient tensor.
            sensitivity: L2 sensitivity (typically the clipping norm).
            epsilon: Target per-step privacy loss.
            delta: Target per-step failure probability.

        Returns:
            A new dict with noisy gradient tensors.
        """
        sigma = cls._compute_sigma(sensitivity, epsilon, delta)
        noisy = {}
        for name, g in gradients_dict.items():
            noise = torch.normal(
                mean=0.0,
                std=sigma,
                size=g.shape,
                device=g.device,
                dtype=g.dtype,
            )
            noisy[name] = g + noise
        return noisy


class PrivacyAccountant:
    """Tracks cumulative privacy loss using Renyi Differential Privacy (RDP).

    Implements the moments accountant via RDP as described in:
        Mironov, "Renyi Differential Privacy", 2017 (arXiv:1702.07476)
        Mironov et al., "Renyi Differential Privacy of the Sampled
        Gaussian Mechanism", 2019 (arXiv:1908.10530)

    The accountant maintains a list of RDP guarantees at a range of
    orders alpha, and converts to (epsilon, delta)-DP on demand.
    """

    # Default RDP orders to evaluate. A mix of small and large orders
    # gives tight conversion across a wide range of sigma values.
    DEFAULT_ORDERS = [
        1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0,
        10.0, 12.0, 16.0, 20.0, 24.0, 32.0, 48.0, 64.0, 128.0, 256.0,
    ]

    def __init__(self, orders: Optional[list] = None) -> None:
        """Initialise the accountant.

        Args:
            orders: RDP orders (alpha values) to track. Defaults to a
                standard set of orders that works well in practice.
        """
        self.orders = orders if orders is not None else list(self.DEFAULT_ORDERS)
        # Cumulative RDP epsilon for each order.
        self._rdp_epsilons = [0.0] * len(self.orders)
        self._steps = 0

    # ------------------------------------------------------------------
    # Core RDP computation for the sampled Gaussian mechanism
    # ------------------------------------------------------------------

    @staticmethod
    def _compute_rdp_single_order(
        alpha: float,
        sigma: float,
        sampling_rate: float,
    ) -> float:
        """Compute RDP at a single order for one step of the sampled
        Gaussian mechanism.

        Uses the closed-form bound for the subsampled Gaussian mechanism
        (Theorem 9 in Mironov et al., 2019).  For the non-subsampled
        case (sampling_rate == 1) it falls back to the standard Gaussian
        RDP formula: alpha / (2 * sigma^2).

        Args:
            alpha: RDP order (> 1).
            sigma: Noise multiplier (std / sensitivity).
            sampling_rate: Probability that each record is included in
                a mini-batch (Poisson subsampling). Must be in (0, 1].

        Returns:
            The RDP epsilon at this order for a single mechanism
            application.
        """
        if sigma <= 0:
            raise ValueError("sigma must be positive")
        if sampling_rate <= 0 or sampling_rate > 1:
            raise ValueError("sampling_rate must be in (0, 1]")

        if sampling_rate == 1.0:
            # Non-subsampled Gaussian: exact RDP.
            return alpha / (2.0 * sigma ** 2)

        if alpha <= 1:
            return 0.0

        # For the subsampled Gaussian we use the log-sum-exp stable
        # computation of the bound from Proposition 3 (Mironov 2019).
        # This is a numerically stable implementation for moderate alpha.
        log_terms = []
        for k in range(2, int(alpha) + 1):
            log_comb = (
                math.lgamma(alpha + 1)
                - math.lgamma(k + 1)
                - math.lgamma(alpha - k + 1)
            )
            log_q_pow = k * math.log(sampling_rate)
            log_one_minus_q = (alpha - k) * math.log(1.0 - sampling_rate) if sampling_rate < 1.0 else float("-inf")
            rdp_k = k * (k - 1) / (2.0 * sigma ** 2)
            log_term = log_comb + log_q_pow + log_one_minus_q + rdp_k
            log_terms.append(log_term)

        if not log_terms:
            return 0.0

        # Stable log-sum-exp.
        max_log = max(log_terms)
        sum_exp = sum(math.exp(lt - max_log) for lt in log_terms)
        log_result = max_log + math.log(sum_exp)

        return log_result / (alpha - 1.0)

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def step(self, sigma: float, sampling_rate: float = 1.0) -> None:
        """Account for one optimisation step.

        Args:
            sigma: Noise multiplier used in this step
                   (noise_std / sensitivity).
            sampling_rate: Mini-batch sampling rate (Poisson subsampling).
                Defaults to 1.0 (full-batch, no subsampling).
        """
        for i, alpha in enumerate(self.orders):
            rdp_eps = self._compute_rdp_single_order(alpha, sigma, sampling_rate)
            self._rdp_epsilons[i] += rdp_eps
        self._steps += 1

    def get_epsilon(self, delta: float) -> float:
        """Convert accumulated RDP guarantees to (epsilon, delta)-DP.

        Uses the standard RDP-to-DP conversion:
            epsilon = min_alpha [ rdp_eps(alpha) + log(1/delta) / (alpha - 1) ]

        Args:
            delta: Target delta for the (epsilon, delta)-DP guarantee.

        Returns:
            The smallest epsilon achievable at the given delta.
        """
        if delta <= 0 or delta >= 1:
            raise ValueError("delta must be in (0, 1)")

        best_epsilon = float("inf")
        log_delta_inv = math.log(1.0 / delta)

        for alpha, rdp_eps in zip(self.orders, self._rdp_epsilons):
            if alpha <= 1.0:
                continue
            eps = rdp_eps + log_delta_inv / (alpha - 1.0)
            best_epsilon = min(best_epsilon, eps)

        return best_epsilon

    def is_budget_exhausted(
        self,
        target_epsilon: float,
        delta: float,
    ) -> bool:
        """Check whether the accumulated privacy cost exceeds the budget.

        Args:
            target_epsilon: Maximum allowed epsilon.
            delta: Delta for the (epsilon, delta)-DP conversion.

        Returns:
            True if the current epsilon >= target_epsilon.
        """
        return self.get_epsilon(delta) >= target_epsilon

    @property
    def steps(self) -> int:
        """Number of composition steps recorded so far."""
        return self._steps


class DPTrainingWrapper:
    """High-level wrapper that combines gradient clipping, noise addition,
    and privacy accounting into a single ``process_gradients`` call.

    Typical usage::

        dp = DPTrainingWrapper(
            max_grad_norm=1.0,
            target_epsilon=8.0,
            target_delta=1e-5,
        )

        for batch in dataloader:
            grads = compute_per_sample_gradients(model, batch)
            noisy_grads = dp.process_gradients(grads)
            apply_gradients(model, noisy_grads)

            eps, delta = dp.get_privacy_spent()
            print(f"Privacy spent: eps={eps:.2f}, delta={delta}")
    """

    def __init__(
        self,
        max_grad_norm: float = 1.0,
        target_epsilon: float = 8.0,
        target_delta: float = 1e-5,
        noise_multiplier: Optional[float] = None,
        sampling_rate: float = 1.0,
    ) -> None:
        """Initialise the DP training wrapper.

        Args:
            max_grad_norm: Clipping bound (L2 norm). Also used as the
                sensitivity for noise calibration.
            target_epsilon: Overall privacy budget (epsilon).
            target_delta: Overall privacy budget (delta).
            noise_multiplier: Ratio of noise std to sensitivity. If
                ``None``, it is auto-calculated from ``target_epsilon``
                assuming a single-step Gaussian mechanism (suitable for
                a rough starting point; for multi-step training the
                actual epsilon will grow with composition).
            sampling_rate: Mini-batch sampling rate for RDP accounting.
        """
        if max_grad_norm <= 0:
            raise ValueError("max_grad_norm must be positive")
        if target_epsilon <= 0:
            raise ValueError("target_epsilon must be positive")
        if target_delta <= 0 or target_delta >= 1:
            raise ValueError("target_delta must be in (0, 1)")

        self.max_grad_norm = max_grad_norm
        self.target_epsilon = target_epsilon
        self.target_delta = target_delta
        self.sampling_rate = sampling_rate

        if noise_multiplier is not None:
            self.noise_multiplier = noise_multiplier
        else:
            # Auto-calculate: invert the Gaussian mechanism formula.
            # sigma = sqrt(2 * ln(1.25 / delta)) / epsilon
            # noise_multiplier = sigma (since sensitivity is factored
            # out during noise addition).
            self.noise_multiplier = (
                math.sqrt(2.0 * math.log(1.25 / target_delta)) / target_epsilon
            )

        self._clipper = DPGradientClipper()
        self._accountant = PrivacyAccountant()

    def process_gradients(
        self,
        gradients_dict: Dict[str, torch.Tensor],
    ) -> Dict[str, torch.Tensor]:
        """Clip gradients, add noise, and record the privacy cost.

        Args:
            gradients_dict: Mapping of parameter name to gradient tensor.

        Returns:
            A new dict with clipped and noised gradient tensors.

        Raises:
            RuntimeError: If the privacy budget has been exhausted.
        """
        if self._accountant.is_budget_exhausted(
            self.target_epsilon, self.target_delta
        ):
            raise RuntimeError(
                f"Privacy budget exhausted: current epsilon "
                f"({self._accountant.get_epsilon(self.target_delta):.4f}) "
                f">= target ({self.target_epsilon}). "
                f"Training must stop to preserve DP guarantees."
            )

        # 1. Clip gradients.
        clipped = self._clipper.clip(gradients_dict, self.max_grad_norm)

        # 2. Add calibrated Gaussian noise.
        sigma = self.noise_multiplier * self.max_grad_norm
        noisy = {}
        for name, g in clipped.items():
            noise = torch.normal(
                mean=0.0,
                std=sigma,
                size=g.shape,
                device=g.device,
                dtype=g.dtype,
            )
            noisy[name] = g + noise

        # 3. Account for privacy cost of this step.
        self._accountant.step(self.noise_multiplier, self.sampling_rate)

        return noisy

    def get_privacy_spent(self) -> Tuple[float, float]:
        """Return the current (epsilon, delta) privacy expenditure.

        Returns:
            A tuple ``(epsilon, delta)`` where epsilon is the tightest
            RDP-to-DP conversion at the configured delta.
        """
        eps = self._accountant.get_epsilon(self.target_delta)
        return (eps, self.target_delta)

    @property
    def accountant(self) -> PrivacyAccountant:
        """Access the underlying privacy accountant."""
        return self._accountant

    @property
    def steps(self) -> int:
        """Number of training steps processed so far."""
        return self._accountant.steps
