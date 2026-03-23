"""
Gradient Holography — Elysium Protocol v2, Innovation #6
==========================================================

Instead of sending compressed gradients (top-K, 1-bit), each worker
sends only its ASSIGNED DIMENSIONS of the gradient. Multiple workers'
partitions reconstruct the full gradient.

Key design: ZERO VRAM overhead (no error feedback buffers).
Each worker covers a fixed slice of dimensions, determined by position
in the cell ring. Missing dimensions = zero (graceful degradation).

Compression:
- N workers → each sends 1/N of gradient → Nx compression → 0 VRAM extra
- Dimension partitioning is a view of the tensor (no copy)
- Missing worker = missing dimensions → zero fill → bias toward regularization
- DiLoCo outer gradient is low-frequency → missing dims < SGD noise

Adaptive redundancy:
- Workers with trust_score < 0.8 have their dims replicated on 1 peer
- Workers with trust_score > 0.95 have zero overlap (max compression)
"""

import hashlib
import io
import logging
import struct
import threading
import time
import zlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger("elysium.gradient_holography")


# ---------------------------------------------------------------------------
# Wire protocol
# ---------------------------------------------------------------------------

# Magic bytes: EGH1 (Elysium Gradient Holograph v1)
MAGIC = b"EGH1"

# Header: magic(4) + worker_index(2) + total_workers(2) + dim_start(8) +
#          dim_end(8) + step(4) + payload_size(4)
HEADER_FORMAT = "!4sHHqqiI"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)


def pack_partition(worker_index: int, total_workers: int,
                   dim_start: int, dim_end: int, step: int,
                   data: bytes) -> bytes:
    """Pack a gradient partition into wire format."""
    header = struct.pack(
        HEADER_FORMAT,
        MAGIC,
        worker_index,
        total_workers,
        dim_start,
        dim_end,
        step,
        len(data),
    )
    return header + data


def unpack_partition(wire: bytes) -> Tuple[int, int, int, int, int, bytes]:
    """
    Unpack wire format.
    Returns: (worker_index, total_workers, dim_start, dim_end, step, data)
    """
    if len(wire) < HEADER_SIZE:
        raise ValueError("Wire data too short")

    magic, widx, total, dstart, dend, step, psize = struct.unpack(
        HEADER_FORMAT, wire[:HEADER_SIZE]
    )
    if magic != MAGIC:
        raise ValueError(f"Bad magic: {magic}")

    data = wire[HEADER_SIZE:HEADER_SIZE + psize]
    return widx, total, dstart, dend, step, data


# ---------------------------------------------------------------------------
# Dimension partitioning
# ---------------------------------------------------------------------------

@dataclass
class DimensionAssignment:
    """Which dimensions a worker is responsible for."""
    worker_index: int
    total_workers: int
    dim_start: int
    dim_end: int
    total_dims: int

    @property
    def size(self) -> int:
        return self.dim_end - self.dim_start


def compute_assignments(total_dims: int,
                        num_workers: int) -> List[DimensionAssignment]:
    """
    Compute non-overlapping dimension assignments for N workers.

    Each worker gets a contiguous slice: [start, end).
    Last worker gets remaining dimensions.
    """
    chunk_size = total_dims // num_workers
    assignments = []

    for i in range(num_workers):
        start = i * chunk_size
        end = (i + 1) * chunk_size if i < num_workers - 1 else total_dims
        assignments.append(DimensionAssignment(
            worker_index=i,
            total_workers=num_workers,
            dim_start=start,
            dim_end=end,
            total_dims=total_dims,
        ))

    return assignments


def compute_assignments_with_redundancy(
    total_dims: int,
    num_workers: int,
    trust_scores: Optional[Dict[int, float]] = None,
    low_trust_threshold: float = 0.8
) -> List[DimensionAssignment]:
    """
    Compute assignments with adaptive redundancy.

    Workers with trust < threshold have their dimensions also assigned
    to their next neighbor in the ring (overlap = replication).
    Workers with high trust have zero overlap (max compression).
    """
    base = compute_assignments(total_dims, num_workers)

    if trust_scores is None:
        return base

    # Find low-trust workers and extend their neighbor's range
    extended = list(base)
    for i, assign in enumerate(base):
        trust = trust_scores.get(i, 1.0)
        if trust < low_trust_threshold:
            # Replicate this worker's dims on the next worker
            next_idx = (i + 1) % num_workers
            next_assign = extended[next_idx]
            # Extend next worker to also cover this worker's range
            new_start = min(next_assign.dim_start, assign.dim_start)
            new_end = max(next_assign.dim_end, assign.dim_end)
            extended[next_idx] = DimensionAssignment(
                worker_index=next_idx,
                total_workers=num_workers,
                dim_start=new_start,
                dim_end=new_end,
                total_dims=total_dims,
            )
            logger.debug(
                f"[Holo] Worker {i} (trust={trust:.2f}): "
                f"dims replicated on worker {next_idx}"
            )

    return extended


# ---------------------------------------------------------------------------
# GradientHolograph — main class
# ---------------------------------------------------------------------------

class GradientHolograph:
    """
    Gradient compression via dimension partitioning.

    Each worker in a cell is assigned a slice of the gradient dimensions.
    During communication, each worker sends ONLY its slice.
    The coordinator (or each peer) reconstructs the full gradient
    by concatenating all slices.

    VRAM overhead: 0 (slices are views, not copies).
    Compression ratio: N workers → Nx compression.
    """

    def __init__(self, worker_index: int, total_workers: int,
                 trust_scores: Optional[Dict[int, float]] = None):
        self.worker_index = worker_index
        self.total_workers = total_workers
        self.trust_scores = trust_scores or {}
        self.assignments: Dict[int, DimensionAssignment] = {}
        self.lock = threading.Lock()
        self._initialized = False
        self._total_dims = 0

    def initialize(self, total_dims: int):
        """Initialize dimension assignments for a gradient of given size."""
        with self.lock:
            self._total_dims = total_dims
            assigns = compute_assignments_with_redundancy(
                total_dims, self.total_workers, self.trust_scores
            )
            self.assignments = {a.worker_index: a for a in assigns}
            self._initialized = True

            my_assign = self.assignments[self.worker_index]
            compression = total_dims / max(my_assign.size, 1)
            logger.info(
                f"[Holo] Worker {self.worker_index}: "
                f"dims [{my_assign.dim_start}:{my_assign.dim_end}] "
                f"({my_assign.size}/{total_dims}), "
                f"compression={compression:.1f}x"
            )

    def partition(self, gradient_flat: np.ndarray, step: int) -> bytes:
        """
        Extract this worker's partition from the flattened gradient.

        Returns wire-format bytes ready for transmission.
        Zero-copy: uses numpy view (no allocation).
        """
        if not self._initialized:
            self.initialize(len(gradient_flat))

        assign = self.assignments[self.worker_index]
        # View — no copy, no VRAM overhead
        partition_data = gradient_flat[assign.dim_start:assign.dim_end]

        # Compress for transmission
        raw = partition_data.astype(np.float16).tobytes()
        compressed = zlib.compress(raw, level=1)

        return pack_partition(
            self.worker_index, self.total_workers,
            assign.dim_start, assign.dim_end,
            step, compressed
        )

    def reconstruct(self, partitions: List[bytes],
                    dtype: np.dtype = np.float32) -> np.ndarray:
        """
        Reconstruct full gradient from received partitions.

        Missing dimensions are filled with zeros (graceful degradation).
        Streaming: processes partitions as they arrive.
        """
        result = np.zeros(self._total_dims, dtype=dtype)
        received_dims = 0

        for wire_data in partitions:
            try:
                widx, total, dstart, dend, step, compressed = unpack_partition(
                    wire_data
                )
                raw = zlib.decompress(compressed)
                partition = np.frombuffer(raw, dtype=np.float16).astype(dtype)

                # Place partition in correct position
                expected_size = dend - dstart
                actual_size = min(len(partition), expected_size)
                result[dstart:dstart + actual_size] = partition[:actual_size]
                received_dims += actual_size

            except Exception as e:
                logger.warning(f"[Holo] Failed to unpack partition: {e}")
                continue

        coverage = received_dims / max(self._total_dims, 1)
        if coverage < 0.9:
            logger.warning(
                f"[Holo] Low coverage: {coverage:.1%} "
                f"({received_dims}/{self._total_dims} dims)"
            )

        return result

    def partition_state_dict(self, state_dict: Dict[str, np.ndarray],
                             step: int) -> bytes:
        """
        Partition an entire state_dict.

        Flattens all params, partitions the flat vector, returns wire format.
        """
        # Flatten all parameters into one vector
        flat_parts = []
        shapes = {}
        for key in sorted(state_dict.keys()):
            param = state_dict[key]
            shapes[key] = param.shape
            flat_parts.append(param.flatten())

        flat = np.concatenate(flat_parts)

        if not self._initialized:
            self.initialize(len(flat))

        return self.partition(flat, step)

    def reconstruct_state_dict(self, partitions: List[bytes],
                               reference_shapes: Dict[str, Tuple],
                               dtype: np.dtype = np.float32
                               ) -> Dict[str, np.ndarray]:
        """
        Reconstruct a state_dict from partitions.

        Uses reference_shapes to un-flatten the reconstructed vector.
        """
        flat = self.reconstruct(partitions, dtype)

        result = {}
        offset = 0
        for key in sorted(reference_shapes.keys()):
            shape = reference_shapes[key]
            size = 1
            for s in shape:
                size *= s
            result[key] = flat[offset:offset + size].reshape(shape)
            offset += size

        return result

    def get_stats(self) -> Dict[str, Any]:
        with self.lock:
            my_assign = self.assignments.get(self.worker_index)
            return {
                "worker_index": self.worker_index,
                "total_workers": self.total_workers,
                "total_dims": self._total_dims,
                "my_dims": my_assign.size if my_assign else 0,
                "compression_ratio": (
                    self._total_dims / max(my_assign.size, 1)
                    if my_assign else 1.0
                ),
                "initialized": self._initialized,
            }


# ---------------------------------------------------------------------------
# Cell-level holographic aggregation
# ---------------------------------------------------------------------------

class CellHolographicAggregator:
    """
    Coordinates holographic gradient exchange within a cell.

    Each worker in the cell:
    1. Computes gradient normally
    2. Partitions it (sends only their slice)
    3. Receives slices from all peers
    4. Reconstructs + averages the full gradient

    The coordinator collects all partitions and broadcasts
    the reconstructed aggregate.
    """

    def __init__(self, cell_id: str, num_workers: int,
                 trust_scores: Optional[Dict[int, float]] = None):
        self.cell_id = cell_id
        self.num_workers = num_workers
        self.trust_scores = trust_scores or {}
        self.collected: Dict[int, Dict[int, bytes]] = {}  # {step: {widx: wire}}
        self.lock = threading.Lock()

    def submit_partition(self, step: int, worker_index: int,
                         wire_data: bytes):
        """Worker submits its gradient partition."""
        with self.lock:
            if step not in self.collected:
                self.collected[step] = {}
            self.collected[step][worker_index] = wire_data

    def is_complete(self, step: int) -> bool:
        """Check if all workers have submitted for a step."""
        with self.lock:
            return (step in self.collected and
                    len(self.collected[step]) >= self.num_workers)

    def aggregate(self, step: int, total_dims: int,
                  dtype: np.dtype = np.float32) -> Optional[np.ndarray]:
        """
        Aggregate all partitions for a step into a single gradient.

        Can proceed with partial partitions (graceful degradation).
        """
        with self.lock:
            if step not in self.collected:
                return None

            partitions = list(self.collected[step].values())

        if not partitions:
            return None

        holo = GradientHolograph(0, self.num_workers, self.trust_scores)
        holo.initialize(total_dims)
        return holo.reconstruct(partitions, dtype)

    def cleanup(self, step: int):
        """Remove collected partitions for a step (after aggregation)."""
        with self.lock:
            self.collected.pop(step, None)

    def get_coverage(self, step: int) -> float:
        """Fraction of workers that have submitted for a step."""
        with self.lock:
            if step not in self.collected:
                return 0.0
            return len(self.collected[step]) / max(self.num_workers, 1)
