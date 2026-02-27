"""
DiLoCo Engine -- Distributed Low-Communication Training

Google DeepMind proved that workers can train locally for H steps (inner loop)
and synchronize only the pseudo-gradient (theta_local - theta_global) in the
outer loop.  With H=500, communication reduces 500x.

Elysium innovation: H is ADAPTIVE -- faster GPUs do more inner steps,
high-latency workers do more inner steps, if loss diverges sync early.

Reference:
    Douillard et al., "DiLoCo: Distributed Low-Communication Training of
    Language Models" (2023).  arXiv:2311.08105

Usage:
    engine = DiLoCoEngine(model, inner_optimizer, outer_lr=0.7, inner_steps=500)

    for batch in dataloader:
        outputs = model(batch)
        loss = criterion(outputs, targets)
        loss = engine.inner_step(loss)

        if engine.should_sync():
            pseudo_grad = engine.compute_pseudo_gradient()
            # Send pseudo_grad to coordinator, receive aggregated
            engine.apply_outer_update(aggregated_pseudo_grad)
"""

import io
import math
import time
import logging
from collections import deque
from typing import Optional, Dict, Tuple

import torch
import torch.nn as nn

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Defaults matching elysium.core.config DiLoCo section
# ---------------------------------------------------------------------------
_DEFAULT_OUTER_LR = 0.7
_DEFAULT_OUTER_MOMENTUM = 0.9
_DEFAULT_INNER_STEPS = 500
_DEFAULT_MIN_INNER_STEPS = 50
_DEFAULT_MAX_INNER_STEPS = 1000

# Adaptive-H hyper-parameters
_LOSS_WINDOW_SIZE = 50          # rolling window for divergence detection
_DIVERGENCE_THRESHOLD = 0.10    # 10 % increase triggers early sync
_CONVERGENCE_THRESHOLD = -0.02  # 2 % decrease allows stretching H
_H_SHRINK_FACTOR = 0.7          # multiplicative decrease on divergence
_H_GROW_FACTOR = 1.1            # multiplicative increase on convergence
_H_GROW_ADDITIVE = 10           # additive increase (avoids getting stuck)


class DiLoCoEngine:
    """
    DiLoCo distributed training engine.

    Inner loop: Worker trains locally with any optimizer (SGD / AdamW).
    Outer loop: Sync pseudo-gradients via Nesterov momentum SGD.

    Parameters
    ----------
    model : nn.Module
        PyTorch model to train.
    inner_optimizer : torch.optim.Optimizer
        Optimizer for inner loop (AdamW recommended).
    outer_lr : float
        Learning rate for outer Nesterov SGD (default 0.7).
    outer_momentum : float
        Momentum for outer SGD (default 0.9).
    inner_steps : int
        Number of inner steps H between syncs (default 500).
    adaptive : bool
        Enable adaptive H based on loss trajectory (default True).
    min_inner_steps : int
        Minimum H when adaptive (default 50).
    max_inner_steps : int
        Maximum H when adaptive (default 1000).
    max_grad_norm : float | None
        If set, clip the pseudo-gradient L2 norm before outer update.
    device : torch.device | str | None
        Device for the global parameter snapshot.  Inferred from model if
        *None*.
    """

    def __init__(
        self,
        model: nn.Module,
        inner_optimizer: torch.optim.Optimizer,
        outer_lr: float = _DEFAULT_OUTER_LR,
        outer_momentum: float = _DEFAULT_OUTER_MOMENTUM,
        inner_steps: int = _DEFAULT_INNER_STEPS,
        adaptive: bool = True,
        min_inner_steps: int = _DEFAULT_MIN_INNER_STEPS,
        max_inner_steps: int = _DEFAULT_MAX_INNER_STEPS,
        max_grad_norm: Optional[float] = None,
        device: Optional[torch.device] = None,
    ):
        if inner_steps < 1:
            raise ValueError(f"inner_steps must be >= 1, got {inner_steps}")
        if min_inner_steps < 1:
            raise ValueError(f"min_inner_steps must be >= 1, got {min_inner_steps}")
        if max_inner_steps < min_inner_steps:
            raise ValueError(
                f"max_inner_steps ({max_inner_steps}) must be >= "
                f"min_inner_steps ({min_inner_steps})"
            )

        self.model = model
        self.inner_optimizer = inner_optimizer
        self.outer_lr = outer_lr
        self.outer_momentum = outer_momentum
        self.target_inner_steps = inner_steps
        self.current_inner_steps = inner_steps
        self.adaptive = adaptive
        self.min_inner_steps = min_inner_steps
        self.max_inner_steps = max_inner_steps
        self.max_grad_norm = max_grad_norm

        # Resolve device from model parameters when not explicitly given.
        if device is None:
            try:
                device = next(model.parameters()).device
            except StopIteration:
                device = torch.device("cpu")
        self.device = torch.device(device) if isinstance(device, str) else device

        # Snapshot of the global model parameters (taken at last outer sync).
        self._global_params: Dict[str, torch.Tensor] = self._snapshot_params()

        # Nesterov momentum buffer for the outer optimiser -- keyed by
        # parameter name, each value is the running velocity tensor.
        self._outer_momentum_buffer: Dict[str, torch.Tensor] = {}

        # --- Counters / tracking ---
        self._inner_step_count: int = 0       # steps since last outer sync
        self._outer_step_count: int = 0       # total outer syncs
        self._total_inner_steps: int = 0      # lifetime inner steps
        self._loss_history: deque = deque(maxlen=max(2 * _LOSS_WINDOW_SIZE, 200))
        self._sync_times: list = []           # wall-clock seconds per outer step
        self._last_sync_wall: float = time.monotonic()

        logger.info(
            "DiLoCoEngine initialised: outer_lr=%.4f  outer_momentum=%.2f  "
            "H=%d  adaptive=%s  device=%s",
            outer_lr, outer_momentum, inner_steps, adaptive, self.device,
        )

    # ------------------------------------------------------------------
    # Parameter snapshot helpers
    # ------------------------------------------------------------------

    def _snapshot_params(self) -> Dict[str, torch.Tensor]:
        """Return a deep copy of every trainable model parameter."""
        return {
            name: param.detach().clone()
            for name, param in self.model.named_parameters()
            if param.requires_grad
        }

    # ------------------------------------------------------------------
    # Inner loop
    # ------------------------------------------------------------------

    def inner_step(self, loss: torch.Tensor) -> torch.Tensor:
        """
        Execute one inner training step.

        The caller is responsible for computing ``loss`` from the model
        forward pass.  This method calls ``backward()``, steps the inner
        optimiser, and zeros gradients.

        Parameters
        ----------
        loss : torch.Tensor
            Scalar loss from the forward pass.  Must have ``requires_grad``.

        Returns
        -------
        torch.Tensor
            The same loss tensor (for convenience in chaining).
        """
        loss.backward()
        self.inner_optimizer.step()
        self.inner_optimizer.zero_grad()

        self._inner_step_count += 1
        self._total_inner_steps += 1

        loss_val = loss.item()
        if not (math.isnan(loss_val) or math.isinf(loss_val)):
            self._loss_history.append(loss_val)

        return loss

    # ------------------------------------------------------------------
    # Sync decision
    # ------------------------------------------------------------------

    def should_sync(self) -> bool:
        """
        Decide whether it is time to perform an outer sync.

        Returns *True* when

        1. ``inner_step_count >= current_inner_steps`` (normal cadence), **or**
        2. Adaptive mode detects divergence AND at least
           ``min_inner_steps`` have elapsed.
        """
        if self._inner_step_count >= self.current_inner_steps:
            return True

        # Adaptive early-exit: only check after enough samples.
        if (
            self.adaptive
            and self._inner_step_count >= self.min_inner_steps
            and len(self._loss_history) >= _LOSS_WINDOW_SIZE
        ):
            if self._detect_divergence():
                logger.info(
                    "Adaptive early sync triggered at inner step %d / %d "
                    "(divergence detected)",
                    self._inner_step_count,
                    self.current_inner_steps,
                )
                return True

        return False

    def _detect_divergence(self) -> bool:
        """
        Detect divergence by comparing the mean loss of the most recent
        half-window to the preceding half-window.

        Returns *True* if the recent mean exceeds the earlier mean by more
        than ``_DIVERGENCE_THRESHOLD`` (relative).
        """
        history = list(self._loss_history)
        n = len(history)
        if n < _LOSS_WINDOW_SIZE:
            return False

        half = _LOSS_WINDOW_SIZE // 2
        recent = history[-half:]
        earlier = history[-(half * 2):-half]

        mean_recent = sum(recent) / len(recent)
        mean_earlier = sum(earlier) / len(earlier)

        if mean_earlier == 0.0:
            return False

        relative_change = (mean_recent - mean_earlier) / abs(mean_earlier)
        return relative_change > _DIVERGENCE_THRESHOLD

    # ------------------------------------------------------------------
    # Pseudo-gradient computation
    # ------------------------------------------------------------------

    def compute_pseudo_gradient(self) -> Dict[str, torch.Tensor]:
        """
        Compute the pseudo-gradient ``delta = theta_local - theta_global``.

        This is the quantity transmitted to the coordinator instead of raw
        per-step gradients, yielding a communication reduction of ~H x.

        Returns
        -------
        Dict[str, torch.Tensor]
            A dict mapping parameter names to their pseudo-gradient tensors.
            Tensors live on *self.device*.
        """
        pseudo_grad: Dict[str, torch.Tensor] = {}
        for name, param in self.model.named_parameters():
            if not param.requires_grad:
                continue
            if name not in self._global_params:
                # Parameter added dynamically -- treat global as zeros.
                logger.warning(
                    "Parameter '%s' absent from global snapshot; "
                    "using zeros as the global reference.",
                    name,
                )
                pseudo_grad[name] = param.detach().clone().to(self.device)
            else:
                pseudo_grad[name] = (
                    param.detach().to(self.device)
                    - self._global_params[name].to(self.device)
                )
        return pseudo_grad

    # ------------------------------------------------------------------
    # Outer loop
    # ------------------------------------------------------------------

    def apply_outer_update(
        self,
        aggregated_pseudo_grad: Dict[str, torch.Tensor],
    ) -> None:
        """
        Apply the aggregated pseudo-gradient using Nesterov momentum SGD.

        This is the outer loop step.  After it completes the global
        parameters are updated and become the starting point for the next
        inner loop.

        Nesterov update (per parameter *p*):
            v_t = momentum * v_{t-1} + g_t
            theta_global = theta_global - lr * (momentum * v_t + g_t)

        Parameters
        ----------
        aggregated_pseudo_grad : Dict[str, torch.Tensor]
            Aggregated pseudo-gradient received from the coordinator.
        """
        sync_wall = time.monotonic()

        # Optional: clip the aggregated pseudo-gradient.
        if self.max_grad_norm is not None:
            self._clip_pseudo_gradient(aggregated_pseudo_grad)

        with torch.no_grad():
            for name, param in self.model.named_parameters():
                if not param.requires_grad:
                    continue
                if name not in aggregated_pseudo_grad:
                    continue

                grad = aggregated_pseudo_grad[name].to(self.device)

                # --- Nesterov momentum SGD ---
                if name not in self._outer_momentum_buffer:
                    self._outer_momentum_buffer[name] = torch.zeros_like(
                        grad, device=self.device
                    )

                v = self._outer_momentum_buffer[name]
                v.mul_(self.outer_momentum).add_(grad)
                # Nesterov look-ahead: use (momentum * v + grad)
                update = self.outer_lr * (self.outer_momentum * v + grad)

                # Update the global snapshot.
                if name in self._global_params:
                    self._global_params[name].sub_(update)
                else:
                    # New parameter -- initialise from current value minus update.
                    self._global_params[name] = param.detach().clone().to(
                        self.device
                    ).sub_(update)

            # Reset the local model to the updated global parameters so the
            # next inner loop starts from the correct point.
            for name, param in self.model.named_parameters():
                if name in self._global_params:
                    param.data.copy_(self._global_params[name].to(param.device))

        # Adapt H for next round.
        if self.adaptive:
            self._adapt_inner_steps()

        # Book-keeping.
        elapsed = time.monotonic() - self._last_sync_wall
        self._sync_times.append(elapsed)
        self._last_sync_wall = time.monotonic()
        self._outer_step_count += 1
        self._inner_step_count = 0
        self._loss_history.clear()

        logger.info(
            "Outer step %d complete: sync_elapsed=%.2fs  next_H=%d  "
            "total_inner=%d",
            self._outer_step_count,
            elapsed,
            self.current_inner_steps,
            self._total_inner_steps,
        )

    def _clip_pseudo_gradient(
        self, pseudo_grad: Dict[str, torch.Tensor]
    ) -> float:
        """
        Clip the pseudo-gradient in-place by its global L2 norm.

        Returns the original (unclipped) norm.
        """
        total_norm_sq = 0.0
        for t in pseudo_grad.values():
            total_norm_sq += t.to(self.device).float().norm().item() ** 2
        total_norm = math.sqrt(total_norm_sq)

        clip_coef = self.max_grad_norm / (total_norm + 1e-6)
        if clip_coef < 1.0:
            for name in pseudo_grad:
                pseudo_grad[name].mul_(clip_coef)
            logger.debug(
                "Pseudo-gradient clipped: norm %.4f -> %.4f",
                total_norm,
                self.max_grad_norm,
            )
        return total_norm

    # ------------------------------------------------------------------
    # Adaptive H
    # ------------------------------------------------------------------

    def _adapt_inner_steps(self) -> None:
        """
        Adapt H (``current_inner_steps``) based on training dynamics.

        Strategy
        --------
        * Compare mean loss in the second half of the window to the first
          half.
        * If the loss is *increasing* (relative change > ``_DIVERGENCE_THRESHOLD``),
          *shrink* H so syncs happen more often to pull the worker back.
        * If the loss is *decreasing* (relative change < ``_CONVERGENCE_THRESHOLD``),
          *grow* H to save communication.
        * Otherwise keep H unchanged.

        The result is clamped to ``[min_inner_steps, max_inner_steps]``.
        """
        history = list(self._loss_history)
        n = len(history)
        if n < _LOSS_WINDOW_SIZE:
            # Not enough data to decide; keep current H.
            return

        half = _LOSS_WINDOW_SIZE // 2
        recent = history[-half:]
        earlier = history[-(half * 2):-half]

        mean_recent = sum(recent) / len(recent)
        mean_earlier = sum(earlier) / len(earlier)

        if mean_earlier == 0.0:
            return

        relative_change = (mean_recent - mean_earlier) / abs(mean_earlier)

        old_h = self.current_inner_steps

        if relative_change > _DIVERGENCE_THRESHOLD:
            # Loss is rising -- reduce H.
            self.current_inner_steps = max(
                self.min_inner_steps,
                int(self.current_inner_steps * _H_SHRINK_FACTOR),
            )
            logger.info(
                "Adaptive H shrink: %d -> %d  (loss +%.1f%%)",
                old_h,
                self.current_inner_steps,
                relative_change * 100,
            )

        elif relative_change < _CONVERGENCE_THRESHOLD:
            # Loss is falling nicely -- allow more local steps.
            new_h = int(self.current_inner_steps * _H_GROW_FACTOR) + _H_GROW_ADDITIVE
            self.current_inner_steps = min(self.max_inner_steps, new_h)
            logger.info(
                "Adaptive H grow: %d -> %d  (loss %.1f%%)",
                old_h,
                self.current_inner_steps,
                relative_change * 100,
            )
        # else: loss is flat -- keep current H.

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        """
        Return a snapshot of engine statistics.

        Useful for Prometheus metrics export and dashboard display.
        """
        avg_sync_time = (
            sum(self._sync_times) / len(self._sync_times)
            if self._sync_times
            else 0.0
        )
        recent_losses = list(self._loss_history)
        avg_recent_loss = (
            sum(recent_losses) / len(recent_losses) if recent_losses else 0.0
        )

        # Estimate communication savings vs step-level sync.
        comm_savings = (
            self._total_inner_steps / max(self._outer_step_count, 1)
        )

        return {
            "outer_step_count": self._outer_step_count,
            "inner_step_count": self._inner_step_count,
            "total_inner_steps": self._total_inner_steps,
            "current_inner_steps_H": self.current_inner_steps,
            "target_inner_steps_H": self.target_inner_steps,
            "outer_lr": self.outer_lr,
            "outer_momentum": self.outer_momentum,
            "adaptive": self.adaptive,
            "avg_sync_time_s": round(avg_sync_time, 4),
            "avg_recent_loss": round(avg_recent_loss, 6),
            "comm_reduction_factor": round(comm_savings, 1),
            "device": str(self.device),
        }

    # ------------------------------------------------------------------
    # Serialization (for network transmission)
    # ------------------------------------------------------------------

    def serialize_pseudo_gradient(
        self,
        pseudo_grad: Dict[str, torch.Tensor],
    ) -> bytes:
        """
        Serialize a pseudo-gradient dict to bytes for network transmission.

        Uses ``torch.save`` into an in-memory buffer.  All tensors are moved
        to CPU before serialization so the receiver does not need a matching
        GPU.

        Parameters
        ----------
        pseudo_grad : Dict[str, torch.Tensor]
            Pseudo-gradient as returned by :meth:`compute_pseudo_gradient`.

        Returns
        -------
        bytes
            Serialised representation.
        """
        # Move everything to CPU to ensure portability.
        cpu_grad = {k: v.detach().cpu() for k, v in pseudo_grad.items()}

        buf = io.BytesIO()
        torch.save(
            {
                "pseudo_grad": cpu_grad,
                "outer_step": self._outer_step_count,
                "inner_steps_done": self._inner_step_count,
                "timestamp": time.time(),
            },
            buf,
        )
        return buf.getvalue()

    @staticmethod
    def deserialize_pseudo_gradient(
        data: bytes,
        device: str = "cpu",
    ) -> Dict[str, torch.Tensor]:
        """
        Deserialize a pseudo-gradient from bytes.

        Parameters
        ----------
        data : bytes
            Bytes produced by :meth:`serialize_pseudo_gradient`.
        device : str
            Target device for the tensors (e.g. ``"cpu"`` or ``"cuda:0"``).

        Returns
        -------
        Dict[str, torch.Tensor]
            Pseudo-gradient dict with tensors on *device*.
        """
        buf = io.BytesIO(data)
        payload = torch.load(buf, map_location=device, weights_only=True)
        return payload["pseudo_grad"]

    # ------------------------------------------------------------------
    # State dict (checkpoint / restore)
    # ------------------------------------------------------------------

    def state_dict(self) -> dict:
        """
        Return a serialisable state dict for checkpointing the engine.

        This captures everything needed to resume training from the same
        outer-loop state: global parameters, momentum buffer, adaptive H,
        and counters.
        """
        return {
            "global_params": {
                k: v.cpu() for k, v in self._global_params.items()
            },
            "outer_momentum_buffer": {
                k: v.cpu() for k, v in self._outer_momentum_buffer.items()
            },
            "outer_step_count": self._outer_step_count,
            "total_inner_steps": self._total_inner_steps,
            "current_inner_steps": self.current_inner_steps,
            "target_inner_steps": self.target_inner_steps,
            "outer_lr": self.outer_lr,
            "outer_momentum": self.outer_momentum,
            "sync_times": self._sync_times,
        }

    def load_state_dict(self, state: dict) -> None:
        """
        Restore engine state from a checkpoint dict produced by
        :meth:`state_dict`.
        """
        self._global_params = {
            k: v.to(self.device) for k, v in state["global_params"].items()
        }
        self._outer_momentum_buffer = {
            k: v.to(self.device)
            for k, v in state["outer_momentum_buffer"].items()
        }
        self._outer_step_count = state["outer_step_count"]
        self._total_inner_steps = state["total_inner_steps"]
        self.current_inner_steps = state["current_inner_steps"]
        self.target_inner_steps = state["target_inner_steps"]
        self.outer_lr = state["outer_lr"]
        self.outer_momentum = state["outer_momentum"]
        self._sync_times = state.get("sync_times", [])
        self._inner_step_count = 0
        self._loss_history.clear()

        # Restore model weights to the global snapshot so the next inner
        # loop starts from the correct state.
        with torch.no_grad():
            for name, param in self.model.named_parameters():
                if name in self._global_params:
                    param.data.copy_(
                        self._global_params[name].to(param.device)
                    )

        logger.info(
            "DiLoCoEngine state restored: outer_step=%d  H=%d  "
            "total_inner=%d",
            self._outer_step_count,
            self.current_inner_steps,
            self._total_inner_steps,
        )

    # ------------------------------------------------------------------
    # Convenience: reset to global
    # ------------------------------------------------------------------

    def reset_to_global(self) -> None:
        """
        Reset the local model to the global snapshot, discarding any
        un-synced inner-loop progress.

        Useful when a worker is reassigned to a different job or when
        recovering from a crash.
        """
        with torch.no_grad():
            for name, param in self.model.named_parameters():
                if name in self._global_params:
                    param.data.copy_(
                        self._global_params[name].to(param.device)
                    )
        self._inner_step_count = 0
        self._loss_history.clear()
        logger.info("Local model reset to global snapshot.")

    # ------------------------------------------------------------------
    # repr
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return (
            f"DiLoCoEngine("
            f"outer_lr={self.outer_lr}, "
            f"momentum={self.outer_momentum}, "
            f"H={self.current_inner_steps}/{self.target_inner_steps}, "
            f"adaptive={self.adaptive}, "
            f"outer_steps={self._outer_step_count}, "
            f"device={self.device})"
        )
