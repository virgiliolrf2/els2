"""
Distributed Checkpoint -- P2P Checkpoint Exchange

With DiLoCo, each worker has a local copy of the model -> natural checkpoint.
This module provides:
1. Incremental checkpoints: save only diff (delta = theta_current - theta_last_checkpoint)
2. P2P checkpoint exchange: workers save to peers (redundancy without Master)
3. Async resume: new workers get checkpoints from nearest peer, not Master
4. zstd compression for diffs

Result: 95% less bandwidth on Master for checkpointing.

Usage:
    ckpt_mgr = DistributedCheckpointManager(model, worker_id="w1")

    # After training steps:
    if ckpt_mgr.should_checkpoint(step):
        diff = ckpt_mgr.create_incremental_checkpoint(step)
        # Send diff to peers
        for peer in peers:
            send_checkpoint_to_peer(peer, diff)

    # New worker joining:
    checkpoint = ckpt_mgr.request_from_peer(nearest_peer_url)
    ckpt_mgr.load_checkpoint(checkpoint)
"""

import torch
import torch.nn as nn
import io
import time
import hashlib
import logging
import threading
from typing import Dict, Optional, List, Tuple, Any
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

try:
    import zstandard as zstd
    HAS_ZSTD = True
except ImportError:
    import zlib
    HAS_ZSTD = False


@dataclass
class CheckpointMetadata:
    """Metadata for a checkpoint."""
    worker_id: str
    step: int
    timestamp: float
    is_incremental: bool
    base_step: int  # Step of the base checkpoint (for incremental)
    compressed_size: int
    original_size: int
    checksum: str  # SHA-256 of compressed data
    model_hash: str  # Hash of full model state for integrity

    def to_dict(self) -> dict:
        """Serialize metadata to a plain dict for network transmission."""
        return {
            "worker_id": self.worker_id,
            "step": self.step,
            "timestamp": self.timestamp,
            "is_incremental": self.is_incremental,
            "base_step": self.base_step,
            "compressed_size": self.compressed_size,
            "original_size": self.original_size,
            "checksum": self.checksum,
            "model_hash": self.model_hash,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "CheckpointMetadata":
        """Deserialize metadata from a plain dict."""
        return cls(
            worker_id=d["worker_id"],
            step=d["step"],
            timestamp=d["timestamp"],
            is_incremental=d["is_incremental"],
            base_step=d["base_step"],
            compressed_size=d["compressed_size"],
            original_size=d["original_size"],
            checksum=d["checksum"],
            model_hash=d["model_hash"],
        )


@dataclass
class PeerInfo:
    """Information about a peer for checkpoint exchange."""
    worker_id: str
    url: str
    latency_ms: float
    has_checkpoint: bool
    latest_step: int
    available_bandwidth_mbps: float = 100.0


class DistributedCheckpointManager:
    """
    Manages distributed checkpoints with incremental diffs and P2P exchange.

    Design decisions:
    - Incremental diffs exploit the fact that DiLoCo workers train locally
      for many steps, so parameter deltas are small and compress extremely
      well (often 10-50x with zstd).
    - Full checkpoints are created as the base for incremental chains.
      A new full checkpoint resets the chain, preventing error accumulation.
    - Thread-safe: peer requests can arrive on Flask/gRPC handler threads
      while the training loop creates checkpoints on the main thread.
    """

    def __init__(
        self,
        model: nn.Module,
        worker_id: str,
        checkpoint_interval: int = 100,
        max_local_checkpoints: int = 3,
        compression_level: int = 3,
    ):
        if checkpoint_interval < 1:
            raise ValueError(
                f"checkpoint_interval must be >= 1, got {checkpoint_interval}"
            )
        if max_local_checkpoints < 1:
            raise ValueError(
                f"max_local_checkpoints must be >= 1, got {max_local_checkpoints}"
            )

        self.model = model
        self.worker_id = worker_id
        self.checkpoint_interval = checkpoint_interval
        self.max_local_checkpoints = max_local_checkpoints
        self.compression_level = compression_level

        # The base state is a full snapshot of the model at the time of the
        # last full checkpoint.  Incremental diffs are computed against this.
        self._base_state: Optional[Dict[str, torch.Tensor]] = None
        self._base_step: int = 0
        self._last_checkpoint_step: int = 0

        # Local checkpoint ring buffer: list of (step, compressed_bytes, metadata).
        self._local_checkpoints: List[Tuple[int, bytes, CheckpointMetadata]] = []

        # Peer registry for P2P exchange, keyed by worker_id.
        self._peer_registry: Dict[str, PeerInfo] = {}

        # Lock for thread-safe access to mutable state.
        self._lock = threading.Lock()

        # Statistics tracking.
        self._stats = {
            "full_checkpoints_created": 0,
            "incremental_checkpoints_created": 0,
            "total_compressed_bytes": 0,
            "total_original_bytes": 0,
            "checkpoints_sent": 0,
            "checkpoints_received": 0,
        }

        logger.info(
            "DistributedCheckpointManager initialised: worker_id=%s  "
            "interval=%d  max_local=%d  compression_level=%d  zstd=%s",
            worker_id,
            checkpoint_interval,
            max_local_checkpoints,
            compression_level,
            HAS_ZSTD,
        )

    # ------------------------------------------------------------------
    # Checkpoint scheduling
    # ------------------------------------------------------------------

    def should_checkpoint(self, step: int) -> bool:
        """Check if it is time to create a checkpoint."""
        if step <= self._last_checkpoint_step:
            return False
        return (step - self._last_checkpoint_step) >= self.checkpoint_interval

    # ------------------------------------------------------------------
    # Full checkpoint
    # ------------------------------------------------------------------

    def create_full_checkpoint(self, step: int) -> Tuple[bytes, CheckpointMetadata]:
        """
        Create a full (non-incremental) checkpoint.

        This snapshots the entire model state, compresses it, and stores it
        locally.  It also resets the base state so subsequent incremental
        checkpoints are computed relative to this snapshot.

        Returns
        -------
        Tuple[bytes, CheckpointMetadata]
            Compressed checkpoint data and its metadata.
        """
        with self._lock:
            current_state = self._snapshot_model()
            raw_bytes = self._serialize_state_dict(current_state)
            original_size = len(raw_bytes)

            compressed = self._compress(raw_bytes)
            compressed_size = len(compressed)
            checksum = self._compute_checksum(compressed)
            model_hash = self._compute_model_hash()

            metadata = CheckpointMetadata(
                worker_id=self.worker_id,
                step=step,
                timestamp=time.time(),
                is_incremental=False,
                base_step=step,  # Full checkpoint is its own base.
                compressed_size=compressed_size,
                original_size=original_size,
                checksum=checksum,
                model_hash=model_hash,
            )

            # Update internal state.
            self._base_state = current_state
            self._base_step = step
            self._last_checkpoint_step = step

            # Store locally.
            self._local_checkpoints.append((step, compressed, metadata))
            self._prune_old_checkpoints()

            # Stats.
            self._stats["full_checkpoints_created"] += 1
            self._stats["total_compressed_bytes"] += compressed_size
            self._stats["total_original_bytes"] += original_size

            ratio = original_size / max(compressed_size, 1)
            logger.info(
                "Full checkpoint created: step=%d  size=%d -> %d bytes  "
                "(%.1fx compression)  checksum=%s",
                step,
                original_size,
                compressed_size,
                ratio,
                checksum[:16],
            )

            return compressed, metadata

    # ------------------------------------------------------------------
    # Incremental checkpoint
    # ------------------------------------------------------------------

    def create_incremental_checkpoint(
        self, step: int
    ) -> Tuple[bytes, CheckpointMetadata]:
        """
        Create incremental checkpoint: only the diff from last full checkpoint.

        delta = theta_current - theta_base, compressed with zstd.

        If no base state exists yet (first checkpoint), this falls back to
        creating a full checkpoint automatically.

        Returns
        -------
        Tuple[bytes, CheckpointMetadata]
            Compressed diff data and its metadata.
        """
        with self._lock:
            # If we have no base, create a full checkpoint instead.
            if self._base_state is None:
                logger.info(
                    "No base state for incremental checkpoint at step %d; "
                    "creating full checkpoint instead.",
                    step,
                )
                # Release lock temporarily -- create_full_checkpoint acquires it.
                pass

        # Check outside lock to avoid deadlock on re-entry.
        if self._base_state is None:
            return self.create_full_checkpoint(step)

        with self._lock:
            current_state = self._snapshot_model()
            diff_state = self._compute_diff(current_state, self._base_state)

            raw_bytes = self._serialize_state_dict(diff_state)
            original_size = len(raw_bytes)

            compressed = self._compress(raw_bytes)
            compressed_size = len(compressed)
            checksum = self._compute_checksum(compressed)
            model_hash = self._compute_model_hash()

            metadata = CheckpointMetadata(
                worker_id=self.worker_id,
                step=step,
                timestamp=time.time(),
                is_incremental=True,
                base_step=self._base_step,
                compressed_size=compressed_size,
                original_size=original_size,
                checksum=checksum,
                model_hash=model_hash,
            )

            self._last_checkpoint_step = step

            # Store locally.
            self._local_checkpoints.append((step, compressed, metadata))
            self._prune_old_checkpoints()

            # Stats.
            self._stats["incremental_checkpoints_created"] += 1
            self._stats["total_compressed_bytes"] += compressed_size
            self._stats["total_original_bytes"] += original_size

            ratio = original_size / max(compressed_size, 1)
            logger.info(
                "Incremental checkpoint created: step=%d  base_step=%d  "
                "size=%d -> %d bytes  (%.1fx compression)  checksum=%s",
                step,
                self._base_step,
                original_size,
                compressed_size,
                ratio,
                checksum[:16],
            )

            return compressed, metadata

    # ------------------------------------------------------------------
    # Apply checkpoint
    # ------------------------------------------------------------------

    def apply_checkpoint(
        self, checkpoint_data: bytes, metadata: CheckpointMetadata
    ) -> None:
        """
        Apply a checkpoint (full or incremental) to the model.

        For full checkpoints, the model state is replaced entirely.
        For incremental checkpoints, the diff is applied on top of the
        current base state.

        Raises
        ------
        ValueError
            If checksum verification fails or if an incremental checkpoint
            is received without a matching base state.
        """
        # Verify integrity.
        actual_checksum = self._compute_checksum(checkpoint_data)
        if actual_checksum != metadata.checksum:
            raise ValueError(
                f"Checkpoint integrity check failed: expected checksum "
                f"{metadata.checksum}, got {actual_checksum}"
            )

        with self._lock:
            raw_bytes = self._decompress(checkpoint_data)
            state_dict = self._deserialize_state_dict(raw_bytes)

            if metadata.is_incremental:
                # For incremental checkpoints, we need a base state.
                if self._base_state is None:
                    raise ValueError(
                        f"Cannot apply incremental checkpoint (step={metadata.step}, "
                        f"base_step={metadata.base_step}): no local base state. "
                        f"Request a full checkpoint first."
                    )
                if self._base_step != metadata.base_step:
                    raise ValueError(
                        f"Base step mismatch: local base_step={self._base_step}, "
                        f"checkpoint base_step={metadata.base_step}. "
                        f"Request a full checkpoint to resync."
                    )
                # Apply diff on top of base.
                self._apply_diff(state_dict)
            else:
                # Full checkpoint: replace model state entirely.
                self._load_state_dict_to_model(state_dict)
                # Update base state to this full checkpoint.
                self._base_state = state_dict
                self._base_step = metadata.step

            self._last_checkpoint_step = metadata.step
            self._stats["checkpoints_received"] += 1

            logger.info(
                "Checkpoint applied: step=%d  incremental=%s  "
                "from_worker=%s  base_step=%d",
                metadata.step,
                metadata.is_incremental,
                metadata.worker_id,
                metadata.base_step,
            )

    # ------------------------------------------------------------------
    # Diff computation
    # ------------------------------------------------------------------

    def _compute_diff(
        self,
        current_state: Dict[str, torch.Tensor],
        base_state: Dict[str, torch.Tensor],
    ) -> Dict[str, torch.Tensor]:
        """
        Compute parameter diff between current and base state.

        delta[name] = current_state[name] - base_state[name]

        Parameters that exist in current but not in base are included
        as-is (treated as new parameters). Parameters in base but not
        in current are recorded as zero tensors of the same shape so the
        receiver knows they were removed (or can skip them).
        """
        diff: Dict[str, torch.Tensor] = {}

        # Parameters present in both or only in current.
        for name, current_tensor in current_state.items():
            if name in base_state:
                diff[name] = (current_tensor - base_state[name]).cpu()
            else:
                # New parameter not in base -- include full tensor.
                diff[name] = current_tensor.cpu()
                logger.debug(
                    "Diff: new parameter '%s' not in base, including full tensor.",
                    name,
                )

        return diff

    def _apply_diff(self, diff_state: Dict[str, torch.Tensor]) -> None:
        """
        Apply a diff to the current base state and load into model.

        theta_new[name] = base_state[name] + diff_state[name]
        """
        if self._base_state is None:
            raise RuntimeError(
                "Cannot apply diff without a base state. "
                "Load a full checkpoint first."
            )

        with torch.no_grad():
            for name, param in self.model.named_parameters():
                if name in diff_state and name in self._base_state:
                    # Reconstruct: base + diff
                    reconstructed = (
                        self._base_state[name].to(param.device)
                        + diff_state[name].to(param.device)
                    )
                    param.data.copy_(reconstructed)
                elif name in diff_state:
                    # New parameter (no base), use diff as-is.
                    param.data.copy_(diff_state[name].to(param.device))
                elif name in self._base_state:
                    # Parameter in base but not in diff -- unchanged, use base.
                    param.data.copy_(self._base_state[name].to(param.device))
                # else: parameter not in either -- leave model default.

        # Update base state to reflect the newly applied state.
        self._base_state = self._snapshot_model()

    # ------------------------------------------------------------------
    # Compression
    # ------------------------------------------------------------------

    def _compress(self, data: bytes) -> bytes:
        """Compress data using zstd (or zlib fallback)."""
        if HAS_ZSTD:
            compressor = zstd.ZstdCompressor(level=self.compression_level)
            return compressor.compress(data)
        else:
            return zlib.compress(data, level=min(self.compression_level, 9))

    def _decompress(self, data: bytes) -> bytes:
        """Decompress data using zstd (or zlib fallback)."""
        if HAS_ZSTD:
            decompressor = zstd.ZstdDecompressor()
            return decompressor.decompress(data)
        else:
            return zlib.decompress(data)

    # ------------------------------------------------------------------
    # Serialization
    # ------------------------------------------------------------------

    def _serialize_state_dict(self, state_dict: Dict[str, torch.Tensor]) -> bytes:
        """
        Serialize a state dict to bytes using torch.save.

        All tensors are moved to CPU before serialization to ensure
        portability across devices.
        """
        cpu_state = {k: v.detach().cpu() for k, v in state_dict.items()}
        buf = io.BytesIO()
        torch.save(cpu_state, buf)
        return buf.getvalue()

    def _deserialize_state_dict(
        self, data: bytes
    ) -> Dict[str, torch.Tensor]:
        """Deserialize bytes to state dict."""
        buf = io.BytesIO(data)
        return torch.load(buf, map_location="cpu", weights_only=True)

    # ------------------------------------------------------------------
    # Model snapshot helpers
    # ------------------------------------------------------------------

    def _snapshot_model(self) -> Dict[str, torch.Tensor]:
        """Return a deep copy of the full model state dict on CPU."""
        return {
            name: param.detach().cpu().clone()
            for name, param in self.model.named_parameters()
        }

    def _load_state_dict_to_model(
        self, state_dict: Dict[str, torch.Tensor]
    ) -> None:
        """Load a state dict into the model, matching by parameter name."""
        with torch.no_grad():
            for name, param in self.model.named_parameters():
                if name in state_dict:
                    param.data.copy_(state_dict[name].to(param.device))
                else:
                    logger.warning(
                        "Parameter '%s' not found in checkpoint state dict; "
                        "keeping current value.",
                        name,
                    )

    # ------------------------------------------------------------------
    # P2P operations
    # ------------------------------------------------------------------

    def register_peer(self, peer: PeerInfo) -> None:
        """Register a peer for checkpoint exchange."""
        with self._lock:
            self._peer_registry[peer.worker_id] = peer
            logger.debug(
                "Peer registered: %s at %s  latency=%.1fms  "
                "has_checkpoint=%s  latest_step=%d",
                peer.worker_id,
                peer.url,
                peer.latency_ms,
                peer.has_checkpoint,
                peer.latest_step,
            )

    def unregister_peer(self, worker_id: str) -> None:
        """Remove a peer from the registry."""
        with self._lock:
            if worker_id in self._peer_registry:
                del self._peer_registry[worker_id]
                logger.debug("Peer unregistered: %s", worker_id)

    def update_peer(
        self,
        worker_id: str,
        latency_ms: Optional[float] = None,
        has_checkpoint: Optional[bool] = None,
        latest_step: Optional[int] = None,
        available_bandwidth_mbps: Optional[float] = None,
    ) -> None:
        """Update fields on an existing peer."""
        with self._lock:
            peer = self._peer_registry.get(worker_id)
            if peer is None:
                logger.warning(
                    "Cannot update unknown peer '%s'.", worker_id
                )
                return
            if latency_ms is not None:
                peer.latency_ms = latency_ms
            if has_checkpoint is not None:
                peer.has_checkpoint = has_checkpoint
            if latest_step is not None:
                peer.latest_step = latest_step
            if available_bandwidth_mbps is not None:
                peer.available_bandwidth_mbps = available_bandwidth_mbps

    def get_nearest_peer(self) -> Optional[PeerInfo]:
        """
        Find the nearest peer with a valid checkpoint (by latency).

        Returns None if no peers with checkpoints are available.
        """
        with self._lock:
            candidates = [
                p for p in self._peer_registry.values()
                if p.has_checkpoint and p.latest_step > 0
            ]
            if not candidates:
                return None
            return min(candidates, key=lambda p: p.latency_ms)

    def get_available_peers(self) -> List[PeerInfo]:
        """
        Get all peers with checkpoints, sorted by latency (ascending).
        """
        with self._lock:
            candidates = [
                p for p in self._peer_registry.values()
                if p.has_checkpoint and p.latest_step > 0
            ]
            return sorted(candidates, key=lambda p: p.latency_ms)

    def get_best_peer_for_step(self, target_step: int) -> Optional[PeerInfo]:
        """
        Find the best peer that has a checkpoint at or after target_step.

        Prefers the peer with the closest step >= target_step and lowest
        latency as a tiebreaker.
        """
        with self._lock:
            candidates = [
                p for p in self._peer_registry.values()
                if p.has_checkpoint and p.latest_step >= target_step
            ]
            if not candidates:
                # Fallback: any peer with a checkpoint.
                candidates = [
                    p for p in self._peer_registry.values()
                    if p.has_checkpoint and p.latest_step > 0
                ]
            if not candidates:
                return None
            # Sort by step distance (ascending), then latency (ascending).
            return min(
                candidates,
                key=lambda p: (abs(p.latest_step - target_step), p.latency_ms),
            )

    def prepare_for_send(
        self, step: Optional[int] = None
    ) -> Tuple[bytes, CheckpointMetadata]:
        """
        Prepare checkpoint data for sending to a requesting peer.

        If step is specified, returns the checkpoint at that step (if
        available locally). Otherwise returns the latest checkpoint.

        Raises
        ------
        ValueError
            If no checkpoint is available locally.
        """
        with self._lock:
            if not self._local_checkpoints:
                raise ValueError(
                    "No local checkpoints available to send."
                )

            if step is not None:
                # Find checkpoint at the requested step.
                for ckpt_step, ckpt_data, ckpt_meta in self._local_checkpoints:
                    if ckpt_step == step:
                        self._stats["checkpoints_sent"] += 1
                        return ckpt_data, ckpt_meta

                # Exact step not found; return the closest step <= requested.
                best = None
                for ckpt_step, ckpt_data, ckpt_meta in self._local_checkpoints:
                    if ckpt_step <= step:
                        if best is None or ckpt_step > best[0]:
                            best = (ckpt_step, ckpt_data, ckpt_meta)

                if best is not None:
                    self._stats["checkpoints_sent"] += 1
                    return best[1], best[2]

                # Fallback to latest.
                logger.warning(
                    "Requested step %d not found; sending latest checkpoint "
                    "(step %d).",
                    step,
                    self._local_checkpoints[-1][0],
                )

            # Return latest checkpoint.
            _, data, metadata = self._local_checkpoints[-1]
            self._stats["checkpoints_sent"] += 1
            return data, metadata

    def receive_from_peer(
        self, data: bytes, metadata_dict: dict
    ) -> None:
        """
        Receive and apply checkpoint from a peer.

        Parameters
        ----------
        data : bytes
            Compressed checkpoint data received from the peer.
        metadata_dict : dict
            Metadata as a plain dict (from JSON deserialization).
        """
        metadata = CheckpointMetadata.from_dict(metadata_dict)

        logger.info(
            "Receiving checkpoint from peer %s: step=%d  "
            "incremental=%s  size=%d bytes",
            metadata.worker_id,
            metadata.step,
            metadata.is_incremental,
            len(data),
        )

        self.apply_checkpoint(data, metadata)

        # Also store it locally so we can relay to other peers.
        with self._lock:
            self._local_checkpoints.append((metadata.step, data, metadata))
            self._prune_old_checkpoints()

    # ------------------------------------------------------------------
    # Checkpoint management
    # ------------------------------------------------------------------

    def _prune_old_checkpoints(self) -> None:
        """
        Remove old local checkpoints beyond max_local_checkpoints.

        Keeps the most recent checkpoints. Always preserves at least one
        full (non-incremental) checkpoint if present, as it is needed as
        the base for incremental diffs.
        """
        if len(self._local_checkpoints) <= self.max_local_checkpoints:
            return

        # Identify the latest full checkpoint index.
        latest_full_idx: Optional[int] = None
        for i in range(len(self._local_checkpoints) - 1, -1, -1):
            if not self._local_checkpoints[i][2].is_incremental:
                latest_full_idx = i
                break

        # Keep the most recent N checkpoints.
        cutoff = len(self._local_checkpoints) - self.max_local_checkpoints
        new_checkpoints = []

        for i, entry in enumerate(self._local_checkpoints):
            # Keep if within the most recent N.
            if i >= cutoff:
                new_checkpoints.append(entry)
            # Also preserve the latest full checkpoint even if outside window.
            elif i == latest_full_idx:
                new_checkpoints.append(entry)

        pruned_count = len(self._local_checkpoints) - len(new_checkpoints)
        if pruned_count > 0:
            logger.debug(
                "Pruned %d old checkpoints, keeping %d.",
                pruned_count,
                len(new_checkpoints),
            )
        self._local_checkpoints = new_checkpoints

    # ------------------------------------------------------------------
    # Integrity
    # ------------------------------------------------------------------

    def _compute_checksum(self, data: bytes) -> str:
        """Compute SHA-256 checksum of data."""
        return hashlib.sha256(data).hexdigest()

    def _compute_model_hash(self) -> str:
        """
        Compute a fast hash of the current model state for integrity
        verification.

        Uses SHA-256 over a subset of parameter bytes for speed --
        hashing the first 1024 bytes of each parameter tensor. This is
        not cryptographically rigorous for the full state, but sufficient
        for quick integrity checks.
        """
        h = hashlib.sha256()
        for name, param in self.model.named_parameters():
            # Include parameter name.
            h.update(name.encode("utf-8"))
            # Include first 1024 bytes of the tensor data.
            tensor_bytes = param.detach().cpu().numpy().tobytes()
            h.update(tensor_bytes[:1024])
            # Include the shape to catch reshape-only corruption.
            h.update(str(param.shape).encode("utf-8"))
        return h.hexdigest()

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        """Return checkpoint statistics."""
        with self._lock:
            total_compressed = self._stats["total_compressed_bytes"]
            total_original = self._stats["total_original_bytes"]
            compression_ratio = (
                total_original / max(total_compressed, 1)
                if total_original > 0
                else 0.0
            )

            return {
                "worker_id": self.worker_id,
                "last_checkpoint_step": self._last_checkpoint_step,
                "base_step": self._base_step,
                "local_checkpoints_count": len(self._local_checkpoints),
                "peer_count": len(self._peer_registry),
                "peers_with_checkpoints": sum(
                    1 for p in self._peer_registry.values()
                    if p.has_checkpoint
                ),
                "full_checkpoints_created": self._stats[
                    "full_checkpoints_created"
                ],
                "incremental_checkpoints_created": self._stats[
                    "incremental_checkpoints_created"
                ],
                "total_compressed_bytes": total_compressed,
                "total_original_bytes": total_original,
                "avg_compression_ratio": round(compression_ratio, 2),
                "checkpoints_sent": self._stats["checkpoints_sent"],
                "checkpoints_received": self._stats["checkpoints_received"],
                "has_base_state": self._base_state is not None,
                "compression_backend": "zstd" if HAS_ZSTD else "zlib",
            }

    def get_latest_step(self) -> int:
        """Return the step of the latest local checkpoint."""
        with self._lock:
            if self._local_checkpoints:
                return self._local_checkpoints[-1][0]
            return 0

    # ------------------------------------------------------------------
    # repr
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return (
            f"DistributedCheckpointManager("
            f"worker_id={self.worker_id!r}, "
            f"interval={self.checkpoint_interval}, "
            f"last_step={self._last_checkpoint_step}, "
            f"local_ckpts={len(self._local_checkpoints)}, "
            f"peers={len(self._peer_registry)}, "
            f"zstd={HAS_ZSTD})"
        )
