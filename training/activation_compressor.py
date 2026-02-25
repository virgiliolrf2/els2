"""
Activation compression and adaptive microbatch sizing for SWARM pipeline.

ActivationCompressor: Column-space preserving SVD compression (~90% reduction)
    Based on Pluralis 2025 technique for pipeline parallelism.

AdaptiveMicrobatchSizer: Dynamic microbatch sizing based on network conditions
    Ensures compute time dominates comm time for double-buffer overlap.
"""

import io
import time
import zlib
import struct
import logging
import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Any, NamedTuple

import torch
import torch.nn as nn

logger = logging.getLogger(__name__)

# Wire format magic bytes
MAGIC_ACT = b"ACT1"  # compressed activation
MAGIC_GRD = b"GRD1"  # compressed gradient (backward)


# ---------------------------------------------------------------------------
# Compressed activation container
# ---------------------------------------------------------------------------

@dataclass
class CompressedActivation:
    """Container for SVD-compressed activation data."""
    U_r: torch.Tensor       # (batch*seq, rank) in FP16
    S_r: torch.Tensor       # (rank,) in FP32 for precision
    Vh_r: torch.Tensor      # (rank, hidden_dim) in FP16
    original_shape: Tuple[int, ...]
    rank: int
    compression_ratio: float = 0.0
    original_dtype: int = 1  # torch.dtype ordinal: 1=float32, 5=float16, 15=bfloat16

    def byte_size(self) -> int:
        return (self.U_r.nelement() * self.U_r.element_size() +
                self.S_r.nelement() * self.S_r.element_size() +
                self.Vh_r.nelement() * self.Vh_r.element_size())

    @staticmethod
    def _dtype_to_int(dtype: torch.dtype) -> int:
        """Encode torch.dtype as int for serialization."""
        _MAP = {torch.float32: 1, torch.float16: 5, torch.bfloat16: 15, torch.float64: 2}
        return _MAP.get(dtype, 1)

    @staticmethod
    def _int_to_dtype(val: int) -> torch.dtype:
        """Decode int back to torch.dtype."""
        _MAP = {1: torch.float32, 5: torch.float16, 15: torch.bfloat16, 2: torch.float64}
        return _MAP.get(val, torch.float32)


# ---------------------------------------------------------------------------
# ActivationCompressor
# ---------------------------------------------------------------------------

class ActivationCompressor:
    """
    Column-space preserving activation compression via truncated SVD.

    Projects activations into a low-rank subspace, achieving ~90% compression
    while preserving the column space needed for accurate backward passes.

    Based on: "Beyond Top-K: Pipeline Parallelism with Column-Space Compression"
    (Pluralis, 2025)

    Usage:
        compressor = ActivationCompressor(target_rank_ratio=0.1)
        compressed = compressor.compress(activation)  # 90% smaller
        reconstructed = compressor.decompress(compressed)  # ~1% error
    """

    def __init__(
        self,
        target_rank_ratio: float = 0.1,
        min_rank: int = 8,
        max_rank: int = 2048,
        adaptive: bool = True,
        error_threshold: float = 0.02,
        zlib_level: int = 1,
    ):
        """
        Args:
            target_rank_ratio: Fraction of singular values to keep (0.1 = 10%).
            min_rank: Minimum rank regardless of ratio.
            max_rank: Maximum rank cap.
            adaptive: If True, adjust rank to meet error_threshold.
            error_threshold: Max relative reconstruction error for adaptive mode.
            zlib_level: zlib compression level for wire format (1=fast, 9=best).
        """
        self.target_rank_ratio = target_rank_ratio
        self.min_rank = min_rank
        self.max_rank = max_rank
        self.adaptive = adaptive
        self.error_threshold = error_threshold
        self.zlib_level = zlib_level

        # Stats tracking
        self._lock = threading.Lock()
        self._total_original_bytes = 0
        self._total_compressed_bytes = 0
        self._compress_count = 0
        self._total_compress_time_ms = 0.0
        self._error_history = deque(maxlen=100)
        self._rank_history = deque(maxlen=100)

    def compress(self, activation: torch.Tensor) -> CompressedActivation:
        """
        Compress activation tensor via truncated SVD.

        Args:
            activation: Tensor of shape (batch*seq, hidden_dim) or (batch, seq, hidden_dim).

        Returns:
            CompressedActivation with U_r, S_r, Vh_r components.
        """
        t0 = time.monotonic()
        original_shape = activation.shape

        # Reshape to 2D: (tokens, hidden_dim)
        if activation.ndim == 3:
            b, s, h = activation.shape
            act_2d = activation.reshape(b * s, h)
        elif activation.ndim == 2:
            act_2d = activation
        else:
            raise ValueError(f"Expected 2D or 3D activation, got {activation.ndim}D")

        # Compute target rank
        m, n = act_2d.shape
        rank = max(self.min_rank, int(min(m, n) * self.target_rank_ratio))
        rank = min(rank, self.max_rank, min(m, n))

        # Move to float32 for SVD numerical stability
        act_f32 = act_2d.float()

        # Truncated SVD
        try:
            U, S, Vh = torch.linalg.svd(act_f32, full_matrices=False)
        except RuntimeError:
            # Fallback for very large matrices: use randomized SVD
            U, S, Vh = self._randomized_svd(act_f32, rank)

        # Adaptive rank: increase until error < threshold
        if self.adaptive:
            rank = self._find_optimal_rank(S, rank, m, n)

        # Truncate
        U_r = U[:, :rank].half()       # (tokens, rank) FP16
        S_r = S[:rank]                  # (rank,) FP32 — keep precision
        Vh_r = Vh[:rank, :].half()     # (rank, hidden_dim) FP16

        # Compute compression ratio using actual element sizes (not hardcoded)
        original_bytes = act_2d.nelement() * act_2d.element_size()
        compressed_bytes = (
            U_r.nelement() * U_r.element_size() +
            S_r.nelement() * S_r.element_size() +
            Vh_r.nelement() * Vh_r.element_size()
        )
        ratio = 1.0 - compressed_bytes / original_bytes if original_bytes > 0 else 0.0

        result = CompressedActivation(
            U_r=U_r.contiguous(),
            S_r=S_r.contiguous(),
            Vh_r=Vh_r.contiguous(),
            original_shape=original_shape,
            rank=rank,
            original_dtype=CompressedActivation._dtype_to_int(activation.dtype),
            compression_ratio=ratio,
        )

        # Update stats
        elapsed_ms = (time.monotonic() - t0) * 1000
        with self._lock:
            self._total_original_bytes += original_bytes
            self._total_compressed_bytes += compressed_bytes
            self._compress_count += 1
            self._total_compress_time_ms += elapsed_ms
            self._rank_history.append(rank)

        if self._compress_count % 50 == 0:
            logger.debug(
                "ActivationCompressor: rank=%d, ratio=%.1f%%, time=%.1fms, "
                "shape=%s -> compressed=%dKB",
                rank, ratio * 100, elapsed_ms, original_shape,
                compressed_bytes // 1024,
            )

        return result

    def decompress(self, compressed: CompressedActivation) -> torch.Tensor:
        """
        Reconstruct activation from compressed SVD components.

        Args:
            compressed: CompressedActivation from compress().

        Returns:
            Reconstructed tensor with same shape as original.
        """
        # Reconstruct: (U_r * S_r) @ Vh_r
        # U_r: (tokens, rank) FP16, S_r: (rank,) FP32, Vh_r: (rank, hidden) FP16
        U_f = compressed.U_r.float()
        S_f = compressed.S_r.float()
        Vh_f = compressed.Vh_r.float()

        reconstructed = (U_f * S_f.unsqueeze(0)) @ Vh_f

        # Restore original dtype (stored during compression, not hardcoded FP16)
        target_dtype = CompressedActivation._int_to_dtype(compressed.original_dtype)
        reconstructed = reconstructed.to(dtype=target_dtype)

        # Reshape to original shape
        if len(compressed.original_shape) == 3:
            b, s, h = compressed.original_shape
            reconstructed = reconstructed.reshape(b, s, h)

        return reconstructed

    def serialize(self, compressed: CompressedActivation) -> bytes:
        """
        Serialize compressed activation to wire format.

        Wire format:
            [4B magic "ACT1"][4B rank][4B*ndims shape][payload zlib-compressed]
        """
        buf = io.BytesIO()
        buf.write(MAGIC_ACT)
        buf.write(struct.pack("<I", compressed.rank))
        buf.write(struct.pack("<I", compressed.original_dtype))
        buf.write(struct.pack("<I", len(compressed.original_shape)))
        for dim in compressed.original_shape:
            buf.write(struct.pack("<I", dim))

        # Save tensors
        tensor_buf = io.BytesIO()
        torch.save({
            "U_r": compressed.U_r.cpu(),
            "S_r": compressed.S_r.cpu(),
            "Vh_r": compressed.Vh_r.cpu(),
        }, tensor_buf)
        tensor_bytes = tensor_buf.getvalue()

        # zlib compress
        compressed_bytes = zlib.compress(tensor_bytes, self.zlib_level)
        buf.write(struct.pack("<I", len(compressed_bytes)))
        buf.write(compressed_bytes)

        return buf.getvalue()

    def deserialize(self, data: bytes, device: str = "cpu") -> CompressedActivation:
        """Deserialize wire format back to CompressedActivation."""
        buf = io.BytesIO(data)

        magic = buf.read(4)
        if magic != MAGIC_ACT:
            raise ValueError(f"Invalid magic: {magic!r}, expected {MAGIC_ACT!r}")

        rank = struct.unpack("<I", buf.read(4))[0]
        original_dtype = struct.unpack("<I", buf.read(4))[0]
        ndims = struct.unpack("<I", buf.read(4))[0]
        shape = tuple(struct.unpack("<I", buf.read(4))[0] for _ in range(ndims))

        payload_len = struct.unpack("<I", buf.read(4))[0]
        payload = zlib.decompress(buf.read(payload_len))

        tensors = torch.load(io.BytesIO(payload), map_location=device, weights_only=True)

        # Compute compression ratio from actual tensor sizes
        original_bytes = 1
        for d in shape:
            original_bytes *= d
        dt_size = {1: 4, 5: 2, 15: 2, 2: 8}.get(original_dtype, 4)
        original_bytes *= dt_size
        compressed_bytes = (
            tensors["U_r"].nelement() * tensors["U_r"].element_size() +
            tensors["S_r"].nelement() * tensors["S_r"].element_size() +
            tensors["Vh_r"].nelement() * tensors["Vh_r"].element_size()
        )
        ratio = 1.0 - compressed_bytes / max(original_bytes, 1)

        return CompressedActivation(
            U_r=tensors["U_r"].to(device),
            S_r=tensors["S_r"].to(device),
            Vh_r=tensors["Vh_r"].to(device),
            original_dtype=original_dtype,
            compression_ratio=ratio,
            original_shape=shape,
            rank=rank,
        )

    def _find_optimal_rank(self, S: torch.Tensor, initial_rank: int,
                           m: int, n: int) -> int:
        """Adaptively find rank that meets error threshold."""
        total_energy = (S ** 2).sum().item()
        if total_energy < 1e-10:
            return initial_rank

        rank = initial_rank
        max_possible = min(m, n, self.max_rank)

        while rank < max_possible:
            kept_energy = (S[:rank] ** 2).sum().item()
            relative_error = 1.0 - kept_energy / total_energy

            if relative_error <= self.error_threshold:
                break
            rank = min(rank + max(rank // 4, 1), max_possible)

        self._error_history.append(1.0 - (S[:rank] ** 2).sum().item() / total_energy)
        return rank

    @staticmethod
    def _randomized_svd(matrix: torch.Tensor, rank: int,
                        oversampling: int = 10, n_iter: int = 2) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        """
        Randomized SVD for very large matrices where full SVD is too expensive.

        Uses the Halko-Martinsson-Tropp algorithm.
        """
        m, n = matrix.shape
        k = min(rank + oversampling, min(m, n))

        # Random projection
        omega = torch.randn(n, k, device=matrix.device, dtype=matrix.dtype)
        Y = matrix @ omega  # (m, k)

        # Power iteration with QR re-orthogonalization for numerical stability
        # (Halko-Martinsson-Tropp algorithm — QR is essential to prevent
        # overflow/underflow in ill-conditioned matrices common in deep learning)
        for _ in range(n_iter):
            Z = matrix.T @ Y
            Z, _ = torch.linalg.qr(Z)
            Y = matrix @ Z
            Y, _ = torch.linalg.qr(Y)

        Q, _ = torch.linalg.qr(Y)  # (m, k)

        # Project and compute small SVD
        B = Q.T @ matrix  # (k, n)
        U_hat, S, Vh = torch.linalg.svd(B, full_matrices=False)
        U = Q @ U_hat  # (m, k)

        return U, S, Vh

    def get_stats(self) -> dict:
        """Return compression statistics."""
        with self._lock:
            avg_ratio = (1.0 - self._total_compressed_bytes / max(self._total_original_bytes, 1))
            avg_time = self._total_compress_time_ms / max(self._compress_count, 1)
            avg_rank = sum(self._rank_history) / max(len(self._rank_history), 1)
            avg_error = sum(self._error_history) / max(len(self._error_history), 1)

            return {
                "compress_count": self._compress_count,
                "avg_compression_ratio": round(avg_ratio, 4),
                "avg_compress_time_ms": round(avg_time, 2),
                "avg_rank": round(avg_rank, 1),
                "avg_reconstruction_error": round(avg_error, 6),
                "total_original_mb": round(self._total_original_bytes / 1e6, 1),
                "total_compressed_mb": round(self._total_compressed_bytes / 1e6, 1),
                "total_saved_mb": round(
                    (self._total_original_bytes - self._total_compressed_bytes) / 1e6, 1
                ),
            }


# ---------------------------------------------------------------------------
# AdaptiveMicrobatchSizer
# ---------------------------------------------------------------------------

class AdaptiveMicrobatchSizer:
    """
    Dynamically sizes microbatches based on network conditions.

    Goal: ensure compute_time >= target_ratio * comm_time so that
    double-buffered communication is completely hidden behind computation.

    When network is slow (low ratio), increases grouping factor
    (accumulate N microbatches before sending) to amortize transfer cost.
    """

    def __init__(
        self,
        target_compute_comm_ratio: float = 3.0,
        min_microbatches: int = 2,
        max_microbatches: int = 32,
        max_grouping: int = 16,
        memory_fraction: float = 0.6,
        ema_decay: float = 0.9,
    ):
        """
        Args:
            target_compute_comm_ratio: Desired compute/comm ratio for full overlap.
            min_microbatches: Minimum microbatch count.
            max_microbatches: Maximum microbatch count.
            max_grouping: Maximum grouping factor.
            memory_fraction: Fraction of free GPU memory usable for microbatches.
            ema_decay: EMA decay for smoothing measurements.
        """
        self.target_ratio = target_compute_comm_ratio
        self.min_microbatches = min_microbatches
        self.max_microbatches = max_microbatches
        self.max_grouping = max_grouping
        self.memory_fraction = memory_fraction
        self.ema_decay = ema_decay

        # Smoothed measurements
        self._ema_compute_ms = 0.0
        self._ema_comm_ms = 0.0
        self._initialized = False
        self._history = deque(maxlen=50)
        self._lock = threading.Lock()

    def update_measurements(self, compute_time_ms: float, comm_time_ms: float):
        """Update EMA of compute and communication times."""
        with self._lock:
            if not self._initialized:
                self._ema_compute_ms = compute_time_ms
                self._ema_comm_ms = comm_time_ms
                self._initialized = True
            else:
                d = self.ema_decay
                self._ema_compute_ms = d * self._ema_compute_ms + (1 - d) * compute_time_ms
                self._ema_comm_ms = d * self._ema_comm_ms + (1 - d) * comm_time_ms

            self._history.append({
                "compute_ms": compute_time_ms,
                "comm_ms": comm_time_ms,
                "ratio": compute_time_ms / max(comm_time_ms, 0.1),
            })

    def recommend(
        self,
        compute_time_ms: float,
        comm_time_ms: float,
        available_memory_mb: float,
        activation_size_mb: float,
    ) -> dict:
        """
        Recommend microbatch config to hide communication behind compute.

        Args:
            compute_time_ms: Time to process one microbatch (forward + backward).
            comm_time_ms: Time to send/receive activations for one microbatch.
            available_memory_mb: Free GPU memory in MB.
            activation_size_mb: Memory per microbatch activation in MB.

        Returns:
            dict with:
                num_microbatches: how many microbatches per pipeline fill
                grouping_factor: how many microbatches to accumulate before sending
                estimated_bubble_ratio: estimated fraction of time wasted in bubbles
                effective_compute_comm_ratio: achieved ratio after grouping
        """
        self.update_measurements(compute_time_ms, comm_time_ms)

        comm_time_ms = max(comm_time_ms, 0.1)
        current_ratio = compute_time_ms / comm_time_ms

        if current_ratio >= self.target_ratio:
            # Compute dominates comm — standard config
            grouping_factor = 1
            num_microbatches = 8
        else:
            # Need to group microbatches to amortize comm
            # After grouping G microbatches: effective_compute = G * compute_time
            # We want: G * compute_time >= target_ratio * comm_time
            grouping_factor = int(
                (self.target_ratio * comm_time_ms) / max(compute_time_ms, 0.1)
            ) + 1
            grouping_factor = min(grouping_factor, self.max_grouping)

            # Fewer but larger "effective" microbatches
            num_microbatches = max(self.min_microbatches, 16 // grouping_factor)

        # Memory constraint: each active microbatch needs activation_size_mb
        if activation_size_mb > 0:
            max_concurrent = int(available_memory_mb * self.memory_fraction / activation_size_mb)
            max_concurrent = max(max_concurrent, self.min_microbatches)
            num_microbatches = min(num_microbatches, max_concurrent)

        num_microbatches = max(self.min_microbatches, min(num_microbatches, self.max_microbatches))

        # Effective ratio after grouping
        effective_ratio = (compute_time_ms * grouping_factor) / comm_time_ms
        bubble_ratio = max(0.0, 1.0 - effective_ratio / self.target_ratio)

        return {
            "num_microbatches": num_microbatches,
            "grouping_factor": grouping_factor,
            "estimated_bubble_ratio": round(bubble_ratio, 4),
            "effective_compute_comm_ratio": round(effective_ratio, 2),
            "compute_time_ms": round(compute_time_ms, 2),
            "comm_time_ms": round(comm_time_ms, 2),
        }

    def get_stats(self) -> dict:
        """Return sizing statistics."""
        with self._lock:
            return {
                "ema_compute_ms": round(self._ema_compute_ms, 2),
                "ema_comm_ms": round(self._ema_comm_ms, 2),
                "current_ratio": round(
                    self._ema_compute_ms / max(self._ema_comm_ms, 0.1), 2
                ),
                "target_ratio": self.target_ratio,
                "history_len": len(self._history),
                "initialized": self._initialized,
            }
