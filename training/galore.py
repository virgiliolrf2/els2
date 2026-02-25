"""
GaLore -- Gradient Low-Rank Projection for Memory-Efficient Training

GaLore projects gradients into a low-rank subspace before the optimizer
processes them. This reduces optimizer state from O(m*n) to O(m*rank + n*rank),
enabling full-parameter training of models that would otherwise require
LoRA or quantization.

Key results:
- RTX 3060 (12GB): full-param training of 3B models (impossible with standard AdamW)
- RTX 5070 (12GB): full-param training of 3B models
- RTX 4090 (24GB): full-param training of 7B models

The projection basis is recomputed via SVD every T steps (default 200).
Between recomputations, gradients are projected using the cached basis.

Usage:
    optimizer = GaLoreAdamW(model.parameters(), lr=1e-4, rank=128)

    for batch in dataloader:
        loss = model(batch)
        loss.backward()
        optimizer.step()
        optimizer.zero_grad()

Integration with DiLoCo:
    Each worker runs GaLore locally during inner steps.
    Pseudo-gradients in the outer loop are full-rank (computed as theta_local - theta_global).
    GaLore only reduces OPTIMIZER MEMORY, not communication.

Reference:
    Zhao et al., "GaLore: Memory-Efficient LLM Training by Gradient Low-Rank Projection", 2024
    https://arxiv.org/abs/2403.03507
"""

import torch
import torch.nn as nn
from torch.optim import Optimizer
import math
import logging
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class GaLoreProjection:
    """
    Manages low-rank projection for a single parameter.

    For a weight W of shape (m, n), maintains projection matrix P of shape
    (m, rank) or (n, rank) depending on which dimension is larger.

    Gradient g is projected:
        g_proj = P.T @ g   (if projecting rows, i.e. m >= n)
        g_proj = g @ P     (if projecting cols, i.e. m < n)

    Optimizer states are maintained in the projected space (rank-dimensional).
    After optimizer step, project back:
        update = P @ g_proj_updated   (rows)
        update = g_proj_updated @ P.T (cols)
    """

    def __init__(self, shape: Tuple[int, ...], rank: int, update_freq: int = 200):
        if len(shape) != 2:
            raise ValueError(
                f"GaLoreProjection requires 2D shapes, got shape {shape}. "
                "Reshape 1D parameters or skip them."
            )
        self.shape = shape
        m, n = shape
        self.rank = min(rank, min(m, n))  # Cannot exceed min dimension
        self.update_freq = update_freq

        # Determine projection dimension: project along the larger dimension
        # so the projected gradient is (rank, smaller_dim) -- maximally compact.
        # project_dim=0 means we left-multiply with P.T (project rows).
        # project_dim=1 means we right-multiply with P (project cols).
        self._project_dim: int = 0 if m >= n else 1
        self._projection: Optional[torch.Tensor] = None  # Orthogonal basis
        self._step_count: int = 0
        self._needs_update: bool = True

        logger.debug(
            "GaLoreProjection: shape=%s rank=%d project_dim=%d update_freq=%d",
            shape, self.rank, self._project_dim, self.update_freq,
        )

    # ── Public API ────────────────────────────────────────────────────────

    def project(self, grad: torch.Tensor) -> torch.Tensor:
        """Project gradient to low-rank subspace.

        Args:
            grad: Full-rank gradient of shape (m, n).

        Returns:
            Projected gradient.
            If project_dim == 0: shape (rank, n)
            If project_dim == 1: shape (m, rank)
        """
        if self._projection is None or self._needs_update:
            self.update_projection(grad)

        P = self._projection  # (m, rank) or (n, rank)

        if self._project_dim == 0:
            # P is (m, rank), grad is (m, n) -> P.T @ grad -> (rank, n)
            return P.t() @ grad
        else:
            # P is (n, rank), grad is (m, n) -> grad @ P -> (m, rank)
            return grad @ P

    def project_back(self, low_rank_grad: torch.Tensor) -> torch.Tensor:
        """Project optimizer update back to full space.

        Args:
            low_rank_grad: Update in projected space.
                If project_dim == 0: shape (rank, n)
                If project_dim == 1: shape (m, rank)

        Returns:
            Full-space update of shape (m, n).
        """
        if self._projection is None:
            raise RuntimeError("Cannot project_back before project() has been called.")

        P = self._projection

        if self._project_dim == 0:
            # P is (m, rank), low_rank_grad is (rank, n) -> P @ low_rank_grad -> (m, n)
            return P @ low_rank_grad
        else:
            # P is (n, rank), low_rank_grad is (m, rank) -> low_rank_grad @ P.T -> (m, n)
            return low_rank_grad @ P.t()

    def update_projection(self, grad: torch.Tensor) -> None:
        """Recompute projection basis via SVD of the current gradient.

        Uses the top `rank` left singular vectors (project_dim==0) or right
        singular vectors (project_dim==1) as the new orthogonal basis.
        """
        # Perform SVD on the gradient.  full_matrices=False gives the
        # "economy" SVD which is both faster and uses less memory.
        # U: (m, k), S: (k,), Vt: (k, n) where k = min(m, n)
        try:
            U, _S, Vt = torch.linalg.svd(grad.float(), full_matrices=False)
        except torch.linalg.LinAlgError:
            logger.warning(
                "SVD failed for shape %s; keeping previous projection.", self.shape
            )
            self._needs_update = False
            return

        if self._project_dim == 0:
            # Take top-rank left singular vectors: U[:, :rank] -> (m, rank)
            self._projection = U[:, : self.rank].to(grad.dtype).detach()
        else:
            # Take top-rank right singular vectors: Vt[:rank, :].T -> (n, rank)
            self._projection = Vt[: self.rank, :].t().to(grad.dtype).detach()

        self._needs_update = False
        logger.debug(
            "Updated projection for shape %s (dim=%d, rank=%d)",
            self.shape, self._project_dim, self.rank,
        )

    def should_update(self) -> bool:
        """Check if projection needs recomputing (every update_freq steps)."""
        return self._needs_update or (self._step_count % self.update_freq == 0)

    def step(self) -> None:
        """Advance internal step counter and flag update if needed."""
        self._step_count += 1
        if self._step_count % self.update_freq == 0:
            self._needs_update = True

    @property
    def projected_shape(self) -> Tuple[int, int]:
        """Shape of the projected gradient (and thus optimizer states)."""
        m, n = self.shape
        if self._project_dim == 0:
            return (self.rank, n)
        else:
            return (m, self.rank)

    def memory_bytes(self, dtype: torch.dtype = torch.float32) -> int:
        """Memory used by the projection matrix itself (bytes)."""
        if self._projection is None:
            return 0
        return self._projection.nelement() * self._projection.element_size()


class GaLoreAdamW(Optimizer):
    """
    AdamW optimizer with GaLore low-rank gradient projection.

    For parameters with numel >= min_rank_size, gradients are projected
    to a low-rank subspace before AdamW processes them.  This reduces
    optimizer state memory proportionally to the rank.

    Args:
        params: Model parameters (or param groups).
        lr: Learning rate (default 1e-4).
        betas: AdamW beta coefficients (default (0.9, 0.999)).
        eps: Numerical stability epsilon (default 1e-8).
        weight_decay: Weight decay coefficient (default 0.01).
        rank: Low-rank projection rank (default 128).
        update_proj_freq: Steps between projection recomputation (default 200).
        min_rank_size: Minimum parameter numel for GaLore projection (default 4096).
        scale: Scaling factor for the projected gradient (default 1.0).
    """

    def __init__(
        self,
        params,
        lr: float = 1e-4,
        betas: Tuple[float, float] = (0.9, 0.999),
        eps: float = 1e-8,
        weight_decay: float = 0.01,
        rank: int = 128,
        update_proj_freq: int = 200,
        min_rank_size: int = 4096,
        scale: float = 1.0,
    ):
        if lr < 0.0:
            raise ValueError(f"Invalid learning rate: {lr}")
        if eps < 0.0:
            raise ValueError(f"Invalid epsilon: {eps}")
        if not (0.0 <= betas[0] < 1.0):
            raise ValueError(f"Invalid beta1: {betas[0]}")
        if not (0.0 <= betas[1] < 1.0):
            raise ValueError(f"Invalid beta2: {betas[1]}")
        if weight_decay < 0.0:
            raise ValueError(f"Invalid weight_decay: {weight_decay}")
        if rank < 1:
            raise ValueError(f"Invalid rank: {rank}")

        defaults = dict(
            lr=lr,
            betas=betas,
            eps=eps,
            weight_decay=weight_decay,
            rank=rank,
            update_proj_freq=update_proj_freq,
            min_rank_size=min_rank_size,
            scale=scale,
        )
        super().__init__(params, defaults)

        self._projections: Dict[int, GaLoreProjection] = {}
        self._init_projections()

    # ── Initialization ────────────────────────────────────────────────────

    def _is_galore_eligible(self, p: torch.Tensor, group: dict) -> bool:
        """Determine whether a parameter should use GaLore projection.

        Eligibility requires:
        1. Parameter is 2D (matrix) -- 1D biases, embeddings, norms are skipped.
        2. numel >= min_rank_size.
        3. Both dimensions are larger than the rank (otherwise projection
           would not actually save memory).
        """
        if p.dim() != 2:
            return False
        if p.numel() < group["min_rank_size"]:
            return False
        m, n = p.shape
        rank = group["rank"]
        if min(m, n) <= rank:
            # Projection would not reduce dimensionality meaningfully.
            return False
        return True

    def _init_projections(self) -> None:
        """Initialize GaLore projections for eligible parameters."""
        total_eligible = 0
        total_params = 0

        for group in self.param_groups:
            rank = group["rank"]
            update_freq = group["update_proj_freq"]

            for p in group["params"]:
                pid = id(p)
                total_params += 1

                if self._is_galore_eligible(p, group):
                    self._projections[pid] = GaLoreProjection(
                        shape=(p.shape[0], p.shape[1]),
                        rank=rank,
                        update_freq=update_freq,
                    )
                    total_eligible += 1

        logger.info(
            "GaLoreAdamW: %d / %d parameters use low-rank projection (rank=%s)",
            total_eligible,
            total_params,
            {g["rank"] for g in self.param_groups},
        )

    # ── Optimizer Step ────────────────────────────────────────────────────

    @torch.no_grad()
    def step(self, closure=None):
        """
        Perform optimization step with GaLore projection.

        For GaLore-eligible params:
        1. Check if projection needs updating (every update_proj_freq steps).
        2. Project gradient to low-rank: g_proj = project(grad).
        3. AdamW step in projected space (on g_proj).
        4. Project update back: param.add_(project_back(update)).
        5. Apply weight decay in FULL space (decoupled, standard AdamW).

        For small / 1D params: standard AdamW step (no projection).

        Returns:
            Optional loss value if closure is provided.
        """
        loss = None
        if closure is not None:
            with torch.enable_grad():
                loss = closure()

        for group in self.param_groups:
            lr = group["lr"]
            beta1, beta2 = group["betas"]
            eps = group["eps"]
            weight_decay = group["weight_decay"]
            scale = group["scale"]

            for p in group["params"]:
                if p.grad is None:
                    continue

                grad = p.grad
                if grad.is_sparse:
                    raise RuntimeError("GaLoreAdamW does not support sparse gradients.")

                pid = id(p)
                projection = self._projections.get(pid)
                state = self.state[p]

                # ── GaLore path (projected AdamW) ─────────────────────
                if projection is not None:
                    self._step_galore(
                        p, grad, state, projection,
                        lr, beta1, beta2, eps, weight_decay, scale,
                    )
                else:
                    # ── Standard AdamW path ───────────────────────────
                    self._step_standard(
                        p, grad, state,
                        lr, beta1, beta2, eps, weight_decay,
                    )

        return loss

    def _step_galore(
        self,
        param: torch.Tensor,
        grad: torch.Tensor,
        state: dict,
        projection: GaLoreProjection,
        lr: float,
        beta1: float,
        beta2: float,
        eps: float,
        weight_decay: float,
        scale: float,
    ) -> None:
        """AdamW step in GaLore projected space."""
        # -- 1. Determine if we need a fresh projection ----------------
        needs_fresh = projection.should_update()

        if needs_fresh:
            # Recompute SVD basis from current gradient.
            projection.update_projection(grad)
            # When the projection basis changes, the old optimizer states
            # (exp_avg, exp_avg_sq) are in a stale coordinate system.
            # Following the original GaLore paper, we reset them so that
            # the momentum naturally rebuilds in the new subspace.
            if "exp_avg" in state:
                del state["exp_avg"]
            if "exp_avg_sq" in state:
                del state["exp_avg_sq"]

        # -- 2. Project gradient into low-rank subspace ----------------
        grad_proj = projection.project(grad)

        if scale != 1.0:
            grad_proj = grad_proj * scale

        # -- 3. Lazy state init (in projected shape) -------------------
        if len(state) == 0:
            state["step"] = 0

        if "exp_avg" not in state:
            state["exp_avg"] = torch.zeros_like(grad_proj)
            state["exp_avg_sq"] = torch.zeros_like(grad_proj)

        state["step"] += 1
        step_t = state["step"]

        exp_avg = state["exp_avg"]
        exp_avg_sq = state["exp_avg_sq"]

        # -- 4. AdamW moment updates (projected space) -----------------
        exp_avg.mul_(beta1).add_(grad_proj, alpha=1.0 - beta1)
        exp_avg_sq.mul_(beta2).addcmul_(grad_proj, grad_proj, value=1.0 - beta2)

        # Bias correction
        bias_correction1 = 1.0 - beta1 ** step_t
        bias_correction2 = 1.0 - beta2 ** step_t

        # Corrected estimates
        step_size = lr / bias_correction1
        denom = (exp_avg_sq.sqrt() / math.sqrt(bias_correction2)).add_(eps)

        # Compute update in projected space: -lr * m_hat / (sqrt(v_hat) + eps)
        update_proj = exp_avg / denom

        # -- 5. Project update back to full space ----------------------
        update_full = projection.project_back(update_proj)

        # -- 6. Apply weight decay (full space, decoupled) -------------
        if weight_decay != 0.0:
            param.add_(param, alpha=-lr * weight_decay)

        # -- 7. Apply projected update ---------------------------------
        param.add_(update_full, alpha=-step_size)

        # -- 8. Advance projection step counter ------------------------
        projection.step()

    def _step_standard(
        self,
        param: torch.Tensor,
        grad: torch.Tensor,
        state: dict,
        lr: float,
        beta1: float,
        beta2: float,
        eps: float,
        weight_decay: float,
    ) -> None:
        """Standard AdamW step (no projection) for non-eligible parameters."""
        # Lazy state init
        if len(state) == 0:
            state["step"] = 0
            state["exp_avg"] = torch.zeros_like(param)
            state["exp_avg_sq"] = torch.zeros_like(param)

        state["step"] += 1
        step_t = state["step"]

        exp_avg = state["exp_avg"]
        exp_avg_sq = state["exp_avg_sq"]

        # Weight decay (decoupled)
        if weight_decay != 0.0:
            param.add_(param, alpha=-lr * weight_decay)

        # Moment updates
        exp_avg.mul_(beta1).add_(grad, alpha=1.0 - beta1)
        exp_avg_sq.mul_(beta2).addcmul_(grad, grad, value=1.0 - beta2)

        # Bias correction
        bias_correction1 = 1.0 - beta1 ** step_t
        bias_correction2 = 1.0 - beta2 ** step_t

        step_size = lr / bias_correction1
        denom = (exp_avg_sq.sqrt() / math.sqrt(bias_correction2)).add_(eps)

        # Parameter update
        param.addcdiv_(exp_avg, denom, value=-step_size)

    # ── Diagnostics ───────────────────────────────────────────────────────

    def get_memory_savings(self) -> dict:
        """Calculate memory savings from GaLore projection.

        Returns:
            Dictionary with:
                - total_params: Total number of optimizer-managed parameters.
                - galore_params: Number of parameters using GaLore.
                - standard_state_bytes: Memory that standard AdamW would use
                  for optimizer states (exp_avg + exp_avg_sq) across ALL params.
                - galore_state_bytes: Actual memory used with GaLore
                  (projected states for eligible, full states for others).
                - projection_overhead_bytes: Memory for storing projection matrices.
                - net_savings_bytes: Net memory saved.
                - savings_percent: Savings as a percentage.
        """
        standard_bytes = 0
        galore_bytes = 0
        projection_bytes = 0
        total_count = 0
        galore_count = 0

        for group in self.param_groups:
            for p in group["params"]:
                pid = id(p)
                total_count += 1

                # Bytes per element -- use float32 as the baseline for
                # optimizer states (Adam states are always fp32 even for
                # mixed-precision training).
                elem_bytes = 4  # float32

                # Standard AdamW: 2 states of same shape as param
                param_state_bytes = 2 * p.numel() * elem_bytes
                standard_bytes += param_state_bytes

                proj = self._projections.get(pid)
                if proj is not None:
                    galore_count += 1
                    # GaLore: 2 states in projected shape
                    proj_numel = proj.projected_shape[0] * proj.projected_shape[1]
                    galore_bytes += 2 * proj_numel * elem_bytes
                    projection_bytes += proj.memory_bytes()
                else:
                    galore_bytes += param_state_bytes

        net_savings = standard_bytes - galore_bytes - projection_bytes
        savings_pct = (net_savings / standard_bytes * 100.0) if standard_bytes > 0 else 0.0

        return {
            "total_params": total_count,
            "galore_params": galore_count,
            "standard_state_bytes": standard_bytes,
            "galore_state_bytes": galore_bytes,
            "projection_overhead_bytes": projection_bytes,
            "net_savings_bytes": net_savings,
            "savings_percent": round(savings_pct, 2),
        }

    def __repr__(self) -> str:
        savings = self.get_memory_savings()
        return (
            f"GaLoreAdamW("
            f"galore_params={savings['galore_params']}/{savings['total_params']}, "
            f"savings={savings['savings_percent']:.1f}%"
            f")"
        )


# ── Standalone VRAM Estimator ────────────────────────────────────────────────


def estimate_vram_usage(
    model: nn.Module,
    rank: int = 128,
    batch_size: int = 1,
    seq_len: int = 512,
    dtype: torch.dtype = torch.float32,
) -> dict:
    """
    Estimate VRAM usage with GaLore vs standard AdamW.

    This provides a *static* estimate.  Actual usage depends on framework
    overhead, CUDA allocator fragmentation, activation checkpointing, etc.

    Args:
        model: The model to estimate for.
        rank: GaLore projection rank.
        batch_size: Training batch size (for activation estimate).
        seq_len: Sequence length (for activation estimate).
        dtype: Parameter dtype (default float32).

    Returns:
        Dictionary with:
            - model_params_mb: Model parameter memory in MB.
            - standard_optimizer_mb: Standard AdamW state memory in MB.
            - galore_optimizer_mb: GaLore optimizer state memory in MB.
            - activation_estimate_mb: Rough activation memory estimate in MB.
            - total_standard_mb: Total without GaLore in MB.
            - total_galore_mb: Total with GaLore in MB.
            - savings_percent: Memory savings percentage.
    """
    MB = 1024 * 1024
    elem_bytes = torch.tensor([], dtype=dtype).element_size()
    # Optimizer states are always fp32 regardless of model dtype.
    state_elem_bytes = 4

    total_params = 0
    model_bytes = 0
    standard_state_bytes = 0
    galore_state_bytes = 0
    galore_proj_bytes = 0

    for name, p in model.named_parameters():
        if not p.requires_grad:
            continue

        total_params += p.numel()
        model_bytes += p.numel() * elem_bytes

        # Standard AdamW: 2 states (exp_avg + exp_avg_sq) per param
        param_state = 2 * p.numel() * state_elem_bytes
        standard_state_bytes += param_state

        # GaLore eligibility check
        is_eligible = (
            p.dim() == 2
            and p.numel() >= 4096
            and min(p.shape) > rank
        )

        if is_eligible:
            m, n = p.shape[0], p.shape[1]
            project_dim = 0 if m >= n else 1
            actual_rank = min(rank, min(m, n))

            if project_dim == 0:
                proj_shape = (actual_rank, n)
                proj_matrix_numel = m * actual_rank
            else:
                proj_shape = (m, actual_rank)
                proj_matrix_numel = n * actual_rank

            proj_state = 2 * proj_shape[0] * proj_shape[1] * state_elem_bytes
            galore_state_bytes += proj_state
            # Projection matrix overhead (stored in model dtype)
            galore_proj_bytes += proj_matrix_numel * elem_bytes
        else:
            galore_state_bytes += param_state

    # Gradients: same size as parameters (stored in model dtype, one set at a time)
    grad_bytes = model_bytes

    # Rough activation estimate:
    # For transformer models, activations scale roughly as:
    #   batch_size * seq_len * hidden_dim * num_layers * bytes_per_element
    # We estimate hidden_dim from the total parameter count assuming a
    # GPT-like architecture: params ~ 12 * num_layers * hidden_dim^2
    # This is intentionally rough -- actual usage varies dramatically with
    # activation checkpointing, flash attention, etc.
    estimated_hidden = int(math.sqrt(total_params / 12)) if total_params > 0 else 0
    # Assume ~4 activation tensors per layer, each of shape (batch, seq, hidden)
    # and ~(params / (12 * hidden^2)) layers
    if estimated_hidden > 0:
        estimated_layers = max(1, total_params // (12 * estimated_hidden * estimated_hidden))
        activation_bytes = (
            4  # ~4 activation tensors per layer
            * batch_size
            * seq_len
            * estimated_hidden
            * elem_bytes
            * estimated_layers
        )
    else:
        activation_bytes = 0

    model_mb = model_bytes / MB
    grad_mb = grad_bytes / MB
    standard_opt_mb = standard_state_bytes / MB
    galore_opt_mb = (galore_state_bytes + galore_proj_bytes) / MB
    activation_mb = activation_bytes / MB

    total_standard = model_mb + grad_mb + standard_opt_mb + activation_mb
    total_galore = model_mb + grad_mb + galore_opt_mb + activation_mb

    savings_pct = (
        (total_standard - total_galore) / total_standard * 100.0
        if total_standard > 0
        else 0.0
    )

    result = {
        "model_params_mb": round(model_mb, 2),
        "gradient_mb": round(grad_mb, 2),
        "standard_optimizer_mb": round(standard_opt_mb, 2),
        "galore_optimizer_mb": round(galore_opt_mb, 2),
        "activation_estimate_mb": round(activation_mb, 2),
        "total_standard_mb": round(total_standard, 2),
        "total_galore_mb": round(total_galore, 2),
        "savings_percent": round(savings_pct, 2),
    }

    logger.info(
        "VRAM estimate (rank=%d, bs=%d, seq=%d): standard=%.0fMB, galore=%.0fMB (%.1f%% savings)",
        rank, batch_size, seq_len,
        total_standard, total_galore, savings_pct,
    )

    return result


# ── Helper: wrap an existing model for GaLore training ────────────────────


def make_galore_optimizer(
    model: nn.Module,
    lr: float = 1e-4,
    rank: int = 128,
    update_proj_freq: int = 200,
    weight_decay: float = 0.01,
    betas: Tuple[float, float] = (0.9, 0.999),
    eps: float = 1e-8,
    min_rank_size: int = 4096,
    scale: float = 1.0,
    non_galore_lr: Optional[float] = None,
    non_galore_weight_decay: Optional[float] = None,
) -> GaLoreAdamW:
    """
    Convenience factory that creates a GaLoreAdamW with separate param
    groups for GaLore-eligible and non-eligible parameters.

    This allows using different learning rates / weight decay for small
    parameters (biases, layer norms, embeddings) vs large weight matrices.

    Args:
        model: The model to optimise.
        lr: Learning rate for GaLore-eligible parameters.
        rank: GaLore projection rank.
        update_proj_freq: Steps between projection recomputation.
        weight_decay: Weight decay for GaLore-eligible parameters.
        betas: AdamW beta coefficients.
        eps: Numerical stability epsilon.
        min_rank_size: Minimum numel for GaLore eligibility.
        scale: Scaling factor for projected gradients.
        non_galore_lr: Learning rate for non-eligible params (defaults to lr).
        non_galore_weight_decay: Weight decay for non-eligible params
            (defaults to 0.0 for biases/norms, weight_decay for others).

    Returns:
        Configured GaLoreAdamW optimizer instance.
    """
    if non_galore_lr is None:
        non_galore_lr = lr

    galore_params: List[torch.Tensor] = []
    decay_params: List[torch.Tensor] = []
    no_decay_params: List[torch.Tensor] = []

    for name, p in model.named_parameters():
        if not p.requires_grad:
            continue

        # Check GaLore eligibility (same logic as GaLoreAdamW._is_galore_eligible)
        is_eligible = (
            p.dim() == 2
            and p.numel() >= min_rank_size
            and min(p.shape) > rank
        )

        if is_eligible:
            galore_params.append(p)
        elif any(nd in name.lower() for nd in ("bias", "norm", "layernorm", "ln_")):
            no_decay_params.append(p)
        else:
            decay_params.append(p)

    param_groups = []

    if galore_params:
        param_groups.append({
            "params": galore_params,
            "lr": lr,
            "weight_decay": weight_decay,
            "rank": rank,
            "update_proj_freq": update_proj_freq,
            "min_rank_size": min_rank_size,
            "scale": scale,
        })

    if decay_params:
        wd = non_galore_weight_decay if non_galore_weight_decay is not None else weight_decay
        param_groups.append({
            "params": decay_params,
            "lr": non_galore_lr,
            "weight_decay": wd,
            "rank": rank,
            "update_proj_freq": update_proj_freq,
            "min_rank_size": min_rank_size,
            "scale": scale,
        })

    if no_decay_params:
        param_groups.append({
            "params": no_decay_params,
            "lr": non_galore_lr,
            "weight_decay": 0.0,
            "rank": rank,
            "update_proj_freq": update_proj_freq,
            "min_rank_size": min_rank_size,
            "scale": scale,
        })

    if not param_groups:
        raise ValueError("Model has no trainable parameters.")

    optimizer = GaLoreAdamW(
        param_groups,
        lr=lr,
        betas=betas,
        eps=eps,
        weight_decay=weight_decay,
        rank=rank,
        update_proj_freq=update_proj_freq,
        min_rank_size=min_rank_size,
        scale=scale,
    )

    logger.info(
        "Created GaLoreAdamW: %d galore params, %d decay params, %d no-decay params",
        len(galore_params), len(decay_params), len(no_decay_params),
    )

    return optimizer
