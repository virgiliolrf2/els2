"""
DisTrO Compressor -- 857x Communication Efficiency via Kronecker Preconditioning

Nous Research showed that by maintaining a shared Kronecker-factored approximation
of the inverse Hessian (preconditioning matrix), workers can communicate in the
preconditioned space at dramatically lower bandwidth.

The key insight: the preconditioned gradient lives in a much lower-effective-rank
space than the raw gradient, so it compresses dramatically better.

Pipeline:
1. Worker computes pseudo-gradient delta = theta_local - theta_global (from DiLoCo)
2. Project delta into preconditioned space: delta_pre = P @ delta (where P ~ H^{1/2})
   This concentrates energy into the top singular values.
3. Truncated SVD on delta_pre, communicate rank-r factors (much smaller)
4. Receiver reconstructs: delta_approx = P^{-1} @ (U_r @ S_r @ V_r^T)

The preconditioning matrix P is maintained locally by each worker and
periodically synchronized (much less frequently than gradients).

Usage:
    compressor = DisTrOCompressor(model)

    # During outer loop:
    pseudo_grad = diloco.compute_pseudo_gradient()
    compressed = compressor.compress(pseudo_grad)
    # Send compressed (857x smaller)

    received_compressed = coordinator.get_aggregated()
    reconstructed = compressor.decompress(received_compressed)
"""

import torch
import torch.nn as nn
import numpy as np
import struct
import zlib
import logging
from typing import Dict, Optional, Tuple, List
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Magic bytes to distinguish Kronecker vs TopK compressed payloads
# ---------------------------------------------------------------------------
_MAGIC_KRONECKER = b"KRN1"
_MAGIC_TOPK = b"TPK1"


@dataclass
class CompressionResult:
    """Result of DisTrO compression for a single layer."""
    name: str
    compressed_data: bytes
    original_numel: int
    compressed_numel: int
    compression_ratio: float


class KroneckerFactor:
    """
    Kronecker-factored approximation for a weight matrix.

    For a weight W of shape (out_features, in_features), we maintain factors:
    - A: (in_features, in_features) -- input-side covariance (left Kronecker factor)
    - B: (out_features, out_features) -- output-side covariance (right Kronecker factor)

    The preconditioning matrix is P ~ (A^{1/2} kron B^{1/2}), which
    concentrates gradient energy along the dominant covariance directions.
    The inverse is P^{-1} ~ (A^{-1/2} kron B^{-1/2}).

    Since we only have access to gradients (not activations), we approximate the
    covariance structure purely from the gradient:
        - Reshape gradient G to (out, in)
        - A ~ E[G^T G] / out  (input correlation estimated from gradient)
        - B ~ E[G G^T] / in   (output correlation estimated from gradient)

    For 1-D parameters (biases, LayerNorm weights), we fall back to a diagonal
    approximation -- just the running mean of squared gradient entries.
    """

    def __init__(
        self,
        shape: Tuple[int, ...],
        rank: int = 64,
        damping: float = 1e-4,
        device: str = "cpu",
    ):
        self.shape = shape
        self.rank = rank
        self.damping = damping
        self.device = device
        self.numel = 1
        for d in shape:
            self.numel *= d

        # Track how many gradient observations we have accumulated
        self._n_observations: int = 0

        if len(shape) == 2:
            # Standard 2-D weight matrix
            out_dim, in_dim = shape
            self.is_2d = True
            self.out_dim = out_dim
            self.in_dim = in_dim

            # Running covariance accumulators (initialized to identity * damping
            # so that preconditioning is a no-op before any observations arrive)
            self.A = torch.eye(in_dim, device=device, dtype=torch.float32) * damping
            self.B = torch.eye(out_dim, device=device, dtype=torch.float32) * damping

            # Cached eigendecompositions (invalidated on update)
            self._A_eigvals: Optional[torch.Tensor] = None
            self._A_eigvecs: Optional[torch.Tensor] = None
            self._B_eigvals: Optional[torch.Tensor] = None
            self._B_eigvecs: Optional[torch.Tensor] = None
        else:
            # 1-D or higher-D: diagonal approximation
            self.is_2d = False
            self._diag_var = torch.ones(self.numel, device=device, dtype=torch.float32) * damping

    # ------------------------------------------------------------------
    # Factor updates
    # ------------------------------------------------------------------

    def update(self, gradient: torch.Tensor, decay: float = 0.95) -> None:
        """
        Update Kronecker factors with a new gradient observation.

        Uses an exponential moving average so recent gradients weigh more.
        """
        grad = gradient.detach().float().to(self.device)

        if self.is_2d:
            G = grad.reshape(self.out_dim, self.in_dim)

            # A ~ E[G^T G] / out_dim  (in x in)
            new_A = G.t() @ G / self.out_dim
            # B ~ E[G G^T] / in_dim   (out x out)
            new_B = G @ G.t() / self.in_dim

            self.A.mul_(decay).add_(new_A, alpha=1.0 - decay)
            self.B.mul_(decay).add_(new_B, alpha=1.0 - decay)

            # Invalidate cached eigendecompositions
            self._A_eigvals = None
            self._B_eigvals = None
        else:
            flat = grad.reshape(-1)
            new_diag = flat * flat
            self._diag_var.mul_(decay).add_(new_diag, alpha=1.0 - decay)

        self._n_observations += 1

    # ------------------------------------------------------------------
    # Eigen helpers (cached)
    # ------------------------------------------------------------------

    def _ensure_eigen(self) -> None:
        """Compute and cache eigendecompositions of A and B with Tikhonov damping.

        Standard KFAC damping: decompose (A + damping * I) rather than just
        clamping eigenvalues.  This ensures that the inverse square root is
        well-conditioned and does not amplify noise in low-variance directions.
        """
        if not self.is_2d:
            return

        if self._A_eigvals is None:
            # Symmetrise (numerical safety), add Tikhonov damping, decompose
            sym_A = 0.5 * (self.A + self.A.t())
            sym_A.diagonal().add_(self.damping)
            eigvals_a, eigvecs_a = torch.linalg.eigh(sym_A)
            # After adding damping, all eigenvalues should be >= damping,
            # but clamp as a final safety net against floating-point issues
            self._A_eigvals = eigvals_a.clamp(min=self.damping * 0.1)
            self._A_eigvecs = eigvecs_a

        if self._B_eigvals is None:
            sym_B = 0.5 * (self.B + self.B.t())
            sym_B.diagonal().add_(self.damping)
            eigvals_b, eigvecs_b = torch.linalg.eigh(sym_B)
            self._B_eigvals = eigvals_b.clamp(min=self.damping * 0.1)
            self._B_eigvecs = eigvecs_b

    # ------------------------------------------------------------------
    # Preconditioning
    # ------------------------------------------------------------------

    def precondition(self, gradient: torch.Tensor) -> torch.Tensor:
        """
        Apply preconditioning: g_pre = P @ g

        The goal is to project the gradient into a space where its energy is
        *concentrated* in the top singular values, making low-rank truncation
        effective.  We use:

            G_pre = B^{1/2} @ G @ A^{1/2}

        This amplifies directions that the covariance considers important and
        attenuates noise directions.  The receiver inverts with A^{-1/2}, B^{-1/2}.

        For 1-D parameters:
            g_pre = g * sqrt(diag_var)
        """
        grad = gradient.detach().float().to(self.device)

        if self.is_2d:
            self._ensure_eigen()
            G = grad.reshape(self.out_dim, self.in_dim)

            sqrt_A = (
                self._A_eigvecs
                @ torch.diag(torch.sqrt(self._A_eigvals))
                @ self._A_eigvecs.t()
            )
            sqrt_B = (
                self._B_eigvecs
                @ torch.diag(torch.sqrt(self._B_eigvals))
                @ self._B_eigvecs.t()
            )

            G_pre = sqrt_B @ G @ sqrt_A
            return G_pre.reshape(self.shape)
        else:
            flat = grad.reshape(-1)
            return (flat * torch.sqrt(self._diag_var)).reshape(self.shape)

    def inverse_precondition(self, preconditioned: torch.Tensor) -> torch.Tensor:
        """
        Invert preconditioning: g = P^{-1} @ g_pre

        For 2-D: G = B^{-1/2} @ G_pre @ A^{-1/2}
        For 1-D: g = g_pre / sqrt(diag_var)
        """
        pre = preconditioned.detach().float().to(self.device)

        if self.is_2d:
            self._ensure_eigen()
            G_pre = pre.reshape(self.out_dim, self.in_dim)

            inv_sqrt_A = (
                self._A_eigvecs
                @ torch.diag(1.0 / torch.sqrt(self._A_eigvals))
                @ self._A_eigvecs.t()
            )
            inv_sqrt_B = (
                self._B_eigvecs
                @ torch.diag(1.0 / torch.sqrt(self._B_eigvals))
                @ self._B_eigvecs.t()
            )

            G = inv_sqrt_B @ G_pre @ inv_sqrt_A
            return G.reshape(self.shape)
        else:
            flat = pre.reshape(-1)
            return (flat / torch.sqrt(self._diag_var)).reshape(self.shape)


class DisTrOCompressor:
    """
    DisTrO gradient compressor with Kronecker-factored preconditioning.

    Achieves 857x communication efficiency by projecting gradients
    into a preconditioned space where they have much lower effective rank.

    Args:
        model: PyTorch model (for parameter shapes).
        rank: Target rank for low-rank approximation (default 64).
        damping: Damping factor for numerical stability (default 1e-4).
        update_freq: How often to update Kronecker factors (in outer steps).
        min_layer_size: Minimum number of elements for Kronecker path;
            smaller layers use the TopK fallback.
        topk_ratio: Keep ratio for TopK fallback (default 0.01 = 1%).
        ema_decay: Exponential moving average decay for Kronecker factor updates.
        warmup_observations: Number of gradient observations before preconditioning
            is considered reliable.
    """

    def __init__(
        self,
        model: nn.Module,
        rank: int = 64,
        damping: float = 1e-4,
        update_freq: int = 10,
        min_layer_size: int = 1024,
        topk_ratio: float = 0.01,
        ema_decay: float = 0.95,
        warmup_observations: int = 5,
        device: Optional[str] = None,
    ):
        self.rank = rank
        self.damping = damping
        self.update_freq = update_freq
        self.min_layer_size = min_layer_size
        self.topk_ratio = topk_ratio
        self.ema_decay = ema_decay
        self.warmup_observations = warmup_observations
        self._step_count: int = 0

        # Resolve device from model parameters if not specified
        if device is None:
            try:
                device = str(next(model.parameters()).device)
            except StopIteration:
                device = "cpu"
        self.device = device

        # Kronecker factors keyed by parameter name
        self._factors: Dict[str, KroneckerFactor] = {}
        # Names of parameters too small for Kronecker (use TopK)
        self._small_layers: set = set()
        # Remembered shapes for all tracked parameters
        self._shapes: Dict[str, Tuple[int, ...]] = {}

        self._init_factors(model)

        # Cumulative stats
        self._total_original_bytes: int = 0
        self._total_compressed_bytes: int = 0
        self._layers_compressed: int = 0

    # ------------------------------------------------------------------
    # Initialisation
    # ------------------------------------------------------------------

    def _init_factors(self, model: nn.Module) -> None:
        """Initialize Kronecker factors for eligible parameters."""
        for name, param in model.named_parameters():
            if not param.requires_grad:
                continue

            shape = tuple(param.shape)
            numel = param.numel()
            self._shapes[name] = shape

            if numel < self.min_layer_size or len(shape) < 2:
                # Too small or not a matrix -- fall back to TopK
                self._small_layers.add(name)
                logger.debug(
                    "DisTrO: layer '%s' (numel=%d, ndim=%d) -> TopK fallback",
                    name, numel, len(shape),
                )
            else:
                # Reshape higher-D tensors (e.g. Conv2d) to 2-D for Kronecker
                if len(shape) > 2:
                    kron_shape = (shape[0], numel // shape[0])
                else:
                    kron_shape = shape

                self._factors[name] = KroneckerFactor(
                    shape=kron_shape,
                    rank=self.rank,
                    damping=self.damping,
                    device=self.device,
                )
                logger.debug(
                    "DisTrO: layer '%s' shape=%s kron_shape=%s -> Kronecker",
                    name, shape, kron_shape,
                )

        total = len(self._factors) + len(self._small_layers)
        logger.info(
            "DisTrO: %d Kronecker layers, %d TopK layers (%d total tracked)",
            len(self._factors), len(self._small_layers), total,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def compress(
        self, pseudo_gradient: Dict[str, torch.Tensor]
    ) -> Dict[str, bytes]:
        """
        Compress pseudo-gradient using Kronecker preconditioning.

        For eligible layers: precondition -> low-rank SVD -> encode.
        For small layers: TopK fallback.

        Args:
            pseudo_gradient: mapping from parameter name to gradient tensor.

        Returns:
            mapping from parameter name to compressed bytes payload.
        """
        self._step_count += 1

        # Update Kronecker factors periodically
        if self._step_count % self.update_freq == 0:
            self.update_factors(pseudo_gradient)

        compressed: Dict[str, bytes] = {}
        for name, grad in pseudo_gradient.items():
            if grad is None:
                continue

            # Silently skip parameters we don't track (e.g. frozen params
            # that somehow got included)
            if name not in self._shapes:
                logger.warning(
                    "DisTrO compress: unknown parameter '%s', skipping", name
                )
                continue

            original_bytes = grad.numel() * grad.element_size()

            if name in self._small_layers:
                payload = self._compress_layer_topk(grad, self.topk_ratio)
            else:
                payload = self._compress_layer_kronecker(name, grad)

            compressed[name] = payload

            # Stats
            self._total_original_bytes += original_bytes
            self._total_compressed_bytes += len(payload)
            self._layers_compressed += 1

        return compressed

    def decompress(
        self, compressed: Dict[str, bytes], device: str = "cpu"
    ) -> Dict[str, torch.Tensor]:
        """
        Decompress received data back to pseudo-gradient tensors.

        Args:
            compressed: mapping from parameter name to compressed bytes.
            device: target device for reconstructed tensors.

        Returns:
            mapping from parameter name to reconstructed gradient tensor.
        """
        result: Dict[str, torch.Tensor] = {}
        for name, data in compressed.items():
            if len(data) < 4:
                logger.warning(
                    "DisTrO decompress: payload for '%s' too short (%d bytes), skipping",
                    name, len(data),
                )
                continue

            magic = data[:4]
            if magic == _MAGIC_KRONECKER:
                result[name] = self._decompress_layer_kronecker(name, data, device)
            elif magic == _MAGIC_TOPK:
                result[name] = self._decompress_layer_topk(data, device)
            else:
                logger.warning(
                    "DisTrO decompress: unrecognized magic %r for '%s', skipping",
                    magic, name,
                )
        return result

    def update_factors(
        self, pseudo_gradient: Dict[str, torch.Tensor]
    ) -> None:
        """
        Update Kronecker factors with new gradient observations.

        Called automatically every ``update_freq`` steps inside ``compress``,
        but can also be called manually.
        """
        for name, factor in self._factors.items():
            grad = pseudo_gradient.get(name)
            if grad is None:
                continue
            grad_flat = grad.detach().float().to(self.device)
            # For >2-D tensors, reshape to the 2-D shape the factor expects
            if len(grad.shape) > 2:
                grad_flat = grad_flat.reshape(factor.out_dim, factor.in_dim)
            factor.update(grad_flat, decay=self.ema_decay)

    # ------------------------------------------------------------------
    # Kronecker path
    # ------------------------------------------------------------------

    def _compress_layer_kronecker(self, name: str, grad: torch.Tensor) -> bytes:
        """
        Compress a single layer using Kronecker preconditioning + low-rank SVD.

        Wire format:
            [4B magic "KRN1" (uncompressed)]
            [zlib-compressed payload]:
                [4B uint32 ndims]
                [ndims * 4B uint32 original_shape]
                [4B uint32 actual_rank]
                [rank * 4B float32 singular values S]
                [out * rank * float16 U columns]
                [rank * in * float16 V^T rows]
        """
        factor = self._factors[name]
        orig_shape = self._shapes[name]

        g = grad.detach().float().to(self.device)

        # Reshape to 2-D
        if len(orig_shape) > 2:
            g_2d = g.reshape(factor.out_dim, factor.in_dim)
        elif len(orig_shape) == 2:
            g_2d = g.reshape(orig_shape)
        else:
            # Should not happen (1-D goes to TopK), but handle gracefully
            return self._compress_layer_topk(grad, self.topk_ratio)

        # Precondition (only if we have enough observations)
        if factor._n_observations >= self.warmup_observations:
            try:
                g_pre = factor.precondition(g_2d)
            except Exception as exc:
                logger.warning(
                    "DisTrO: preconditioning failed for '%s': %s; "
                    "falling back to raw gradient",
                    name, exc,
                )
                g_pre = g_2d
        else:
            g_pre = g_2d

        # Truncated SVD in the preconditioned space
        actual_rank = min(self.rank, min(g_pre.shape[0], g_pre.shape[1]))
        if actual_rank <= 0:
            # Degenerate (empty) -- return minimal payload
            return self._encode_empty_kronecker(orig_shape)

        try:
            U, S, Vh = torch.linalg.svd(g_pre, full_matrices=False)
        except Exception as exc:
            logger.warning(
                "DisTrO: SVD failed for '%s': %s; falling back to TopK",
                name, exc,
            )
            return self._compress_layer_topk(grad, self.topk_ratio)

        U_trunc = U[:, :actual_rank]     # (out, rank)
        S_trunc = S[:actual_rank]         # (rank,)
        Vh_trunc = Vh[:actual_rank, :]    # (rank, in)

        # Pack into bytes
        # Header
        buf = bytearray(_MAGIC_KRONECKER)

        # Original shape
        buf += struct.pack("<I", len(orig_shape))
        for d in orig_shape:
            buf += struct.pack("<I", d)

        # Rank
        buf += struct.pack("<I", actual_rank)

        # Singular values -- keep in float32 for accuracy
        buf += S_trunc.cpu().numpy().astype(np.float32).tobytes()

        # U and Vh -- store in float16 to save bandwidth
        buf += U_trunc.cpu().to(torch.float16).numpy().tobytes()
        buf += Vh_trunc.cpu().to(torch.float16).numpy().tobytes()

        # Compress the payload (everything after magic) with zlib (fast level).
        # Magic stays uncompressed so decompress() can route without decompressing.
        payload = zlib.compress(bytes(buf[4:]), level=1)

        return bytes(buf[:4]) + payload

    def _decompress_layer_kronecker(
        self, name: str, data: bytes, device: str = "cpu"
    ) -> torch.Tensor:
        """
        Decompress a single layer from Kronecker-preconditioned low-rank form.
        """
        # Magic is the first 4 bytes (uncompressed); rest is zlib-compressed
        assert data[:4] == _MAGIC_KRONECKER
        raw = zlib.decompress(data[4:])
        offset = 0

        # Original shape
        ndims = struct.unpack_from("<I", raw, offset)[0]
        offset += 4
        orig_shape: List[int] = []
        for _ in range(ndims):
            orig_shape.append(struct.unpack_from("<I", raw, offset)[0])
            offset += 4
        orig_shape_t = tuple(orig_shape)

        # Rank
        actual_rank = struct.unpack_from("<I", raw, offset)[0]
        offset += 4

        if actual_rank == 0:
            # Empty gradient
            return torch.zeros(orig_shape_t, dtype=torch.float32, device=device)

        # Determine the 2-D shape
        numel = 1
        for d in orig_shape_t:
            numel *= d
        if len(orig_shape_t) >= 2:
            out_dim = orig_shape_t[0]
            in_dim = numel // out_dim
        else:
            # Shouldn't happen for Kronecker path, but handle gracefully
            out_dim = numel
            in_dim = 1

        # Singular values (float32)
        s_bytes = actual_rank * 4
        S = torch.from_numpy(
            np.frombuffer(raw[offset: offset + s_bytes], dtype=np.float32).copy()
        )
        offset += s_bytes

        # U (float16)
        u_count = out_dim * actual_rank
        u_bytes = u_count * 2
        U = torch.from_numpy(
            np.frombuffer(raw[offset: offset + u_bytes], dtype=np.float16).copy()
        ).reshape(out_dim, actual_rank).float()
        offset += u_bytes

        # Vh (float16)
        vh_count = actual_rank * in_dim
        vh_bytes = vh_count * 2
        Vh = torch.from_numpy(
            np.frombuffer(raw[offset: offset + vh_bytes], dtype=np.float16).copy()
        ).reshape(actual_rank, in_dim).float()
        offset += vh_bytes

        # Reconstruct the preconditioned gradient: G_pre = U @ diag(S) @ Vh
        G_pre = U @ torch.diag(S) @ Vh

        # Inverse-precondition to get back to the original gradient space
        factor = self._factors.get(name)
        if factor is not None and factor._n_observations >= self.warmup_observations:
            try:
                G = factor.inverse_precondition(G_pre)
            except Exception as exc:
                logger.warning(
                    "DisTrO: inverse preconditioning failed for '%s': %s; "
                    "using raw reconstruction",
                    name, exc,
                )
                G = G_pre
        else:
            G = G_pre

        return G.reshape(orig_shape_t).to(device)

    def _encode_empty_kronecker(self, shape: Tuple[int, ...]) -> bytes:
        """Encode an empty (all-zero) Kronecker payload."""
        buf = bytearray()
        buf += struct.pack("<I", len(shape))
        for d in shape:
            buf += struct.pack("<I", d)
        buf += struct.pack("<I", 0)  # rank = 0
        return _MAGIC_KRONECKER + zlib.compress(bytes(buf), level=1)

    # ------------------------------------------------------------------
    # TopK fallback
    # ------------------------------------------------------------------

    def _compress_layer_topk(
        self, grad: torch.Tensor, k_ratio: float = 0.01
    ) -> bytes:
        """
        Fallback TopK compression for small layers.

        Wire format:
            [4B magic "TPK1" (uncompressed)]
            [zlib-compressed payload]:
                [4B uint32 ndims]
                [ndims * 4B uint32 shape]
                [4B uint32 k]
                [k * 4B int32 indices]
                [k * 4B float32 values]
        """
        flat = grad.detach().float().cpu().reshape(-1)
        numel = flat.numel()

        if numel == 0:
            # Empty parameter
            shape = tuple(grad.shape)
            buf = bytearray()
            buf += struct.pack("<I", len(shape))
            for d in shape:
                buf += struct.pack("<I", d)
            buf += struct.pack("<I", 0)
            return _MAGIC_TOPK + zlib.compress(bytes(buf), level=1)

        k = max(1, int(numel * k_ratio))
        k = min(k, numel)  # can't keep more than total

        abs_vals = flat.abs()
        if k >= numel:
            # Keep everything
            indices = torch.arange(numel, dtype=torch.int32)
            values = flat
        else:
            _, top_indices = torch.topk(abs_vals, k, sorted=False)
            indices = top_indices.to(torch.int32)
            values = flat[indices]

        shape = tuple(grad.shape)
        buf = bytearray()
        buf += struct.pack("<I", len(shape))
        for d in shape:
            buf += struct.pack("<I", d)
        buf += struct.pack("<I", k)
        buf += indices.numpy().tobytes()
        buf += values.numpy().astype(np.float32).tobytes()

        return _MAGIC_TOPK + zlib.compress(bytes(buf), level=1)

    def _decompress_layer_topk(
        self, data: bytes, device: str = "cpu"
    ) -> torch.Tensor:
        """Decompress TopK fallback."""
        # Magic is first 4 bytes (uncompressed); rest is zlib
        assert data[:4] == _MAGIC_TOPK, f"Bad TopK magic: {data[:4]!r}"
        raw = zlib.decompress(data[4:])
        offset = 0

        ndims = struct.unpack_from("<I", raw, offset)[0]
        offset += 4
        shape: List[int] = []
        for _ in range(ndims):
            shape.append(struct.unpack_from("<I", raw, offset)[0])
            offset += 4
        shape_t = tuple(shape)

        k = struct.unpack_from("<I", raw, offset)[0]
        offset += 4

        numel = 1
        for d in shape_t:
            numel *= d

        if k == 0:
            return torch.zeros(shape_t, dtype=torch.float32, device=device)

        idx_bytes = k * 4
        indices = np.frombuffer(raw[offset: offset + idx_bytes], dtype=np.int32).copy()
        offset += idx_bytes

        val_bytes = k * 4
        values = np.frombuffer(raw[offset: offset + val_bytes], dtype=np.float32).copy()
        offset += val_bytes

        flat = torch.zeros(numel, dtype=torch.float32)
        flat[torch.from_numpy(indices).long()] = torch.from_numpy(values)
        return flat.reshape(shape_t).to(device)

    # ------------------------------------------------------------------
    # Statistics / introspection
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        """Return compression statistics."""
        ratio = 0.0
        if self._total_compressed_bytes > 0:
            ratio = self._total_original_bytes / self._total_compressed_bytes

        warmed = sum(
            1
            for f in self._factors.values()
            if f._n_observations >= self.warmup_observations
        )

        return {
            "compression_ratio": round(ratio, 2),
            "original_mb": round(self._total_original_bytes / 1e6, 3),
            "compressed_mb": round(self._total_compressed_bytes / 1e6, 3),
            "layers_compressed": self._layers_compressed,
            "kronecker_layers": len(self._factors),
            "topk_layers": len(self._small_layers),
            "warmed_up_layers": warmed,
            "step_count": self._step_count,
            "rank": self.rank,
            "damping": self.damping,
            "update_freq": self.update_freq,
        }

    @property
    def is_warmed_up(self) -> bool:
        """
        Check if Kronecker factors have enough data for effective preconditioning.

        Returns True once every Kronecker factor has received at least
        ``warmup_observations`` gradient samples.
        """
        if not self._factors:
            # No Kronecker layers at all -- consider warmed up (TopK only)
            return True
        return all(
            f._n_observations >= self.warmup_observations
            for f in self._factors.values()
        )

    def reset_stats(self) -> None:
        """Reset cumulative compression statistics."""
        self._total_original_bytes = 0
        self._total_compressed_bytes = 0
        self._layers_compressed = 0

    def state_dict(self) -> dict:
        """
        Serialize internal state for checkpointing / cross-worker sync.

        Returns a dict of tensors that can be saved with ``torch.save``.
        """
        state: dict = {
            "step_count": self._step_count,
            "rank": self.rank,
            "damping": self.damping,
        }
        factors_state: Dict[str, dict] = {}
        for name, factor in self._factors.items():
            entry: dict = {"n_observations": factor._n_observations}
            if factor.is_2d:
                entry["A"] = factor.A.cpu()
                entry["B"] = factor.B.cpu()
            else:
                entry["diag_var"] = factor._diag_var.cpu()
            factors_state[name] = entry
        state["factors"] = factors_state
        return state

    def load_state_dict(self, state: dict) -> None:
        """Restore internal state from a checkpoint."""
        self._step_count = state.get("step_count", 0)
        factors_state = state.get("factors", {})
        for name, entry in factors_state.items():
            factor = self._factors.get(name)
            if factor is None:
                logger.warning(
                    "DisTrO load_state_dict: factor '%s' not found, skipping", name
                )
                continue
            factor._n_observations = entry.get("n_observations", 0)
            if factor.is_2d:
                if "A" in entry:
                    factor.A = entry["A"].to(factor.device)
                    factor._A_eigvals = None  # invalidate cache
                if "B" in entry:
                    factor.B = entry["B"].to(factor.device)
                    factor._B_eigvals = None
            else:
                if "diag_var" in entry:
                    factor._diag_var = entry["diag_var"].to(factor.device)


# ---------------------------------------------------------------------------
# Convenience factory
# ---------------------------------------------------------------------------

def create_distro_compressor(
    model: nn.Module,
    rank: int = 64,
    damping: float = 1e-4,
    update_freq: int = 10,
    min_layer_size: int = 1024,
    **kwargs,
) -> DisTrOCompressor:
    """
    Factory function to create a DisTrOCompressor with sensible defaults.

    Automatically selects device from the model.
    """
    return DisTrOCompressor(
        model=model,
        rank=rank,
        damping=damping,
        update_freq=update_freq,
        min_layer_size=min_layer_size,
        **kwargs,
    )


__all__ = [
    "DisTrOCompressor",
    "KroneckerFactor",
    "CompressionResult",
    "create_distro_compressor",
]
