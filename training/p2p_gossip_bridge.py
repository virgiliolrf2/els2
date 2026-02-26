"""
P2P Gossip Bridge -- Hivemind-style Decentralized Gradient Exchange (Phase 2.2)

The existing elysium_bridge.py initializes a Hivemind DHT but all gradients
still flow through the Master HTTP API.  This module transforms the bridge into
a real P2P gradient exchange system where workers publish, pull, and average
gradients directly with nearby peers.

Architecture:
    Workers --> Super-Peers --> Master
                (gossip)         (aggregated)

    1. Workers compute pseudo-gradients (from DiLoCo).
    2. Workers publish compressed/encrypted gradients to a DHT-like key-value
       store and directly exchange with K nearest neighbors (by latency).
    3. Super-peers (elected by bandwidth/latency score) aggregate from their
       neighborhood and forward the result to Master.
    4. Master bandwidth drops from O(N) to O(sqrt(N)).

Fallback: If P2P exchange fails at any step, the caller can fall back to the
traditional HTTP API -- this module never blocks training.

Usage:
    bridge = P2PGossipBridge(
        worker_id="w-abc123",
        initial_peers=["10.0.0.2:7654", "10.0.0.3:7654"],
    )
    bridge.start()

    # After DiLoCo outer step:
    bridge.publish_gradient(step=42, gradient_dict=pseudo_grad)
    averaged = bridge.pull_aggregated(step=42)

    # Coordinator queries:
    super_peers = bridge.elect_super_peers(worker_info_list)
    stats = bridge.get_stats()

    bridge.stop()

Reference:
    Ryabinin & Gusev, "Towards Crowdsourced Training of Large Neural Networks
    using Decentralized Mixtures of Experts" (2020).
"""

import io
import os
import time
import hashlib
import logging
import struct
import zlib
import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Any, Set

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Optional imports -- degrade gracefully when unavailable
# ---------------------------------------------------------------------------

try:
    import torch
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False

try:
    import hivemind
    HIVEMIND_AVAILABLE = True
except ImportError:
    HIVEMIND_AVAILABLE = False

try:
    import elysium_crypto
    HAS_CRYPTO = True
except ImportError:
    elysium_crypto = None
    HAS_CRYPTO = False

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_DEFAULT_K_PEERS = 8                  # Neighborhood size for gossip averaging
_DEFAULT_GOSSIP_PORT = 7654           # Default P2P listen port
_DEFAULT_PING_INTERVAL_S = 10.0       # How often to ping known peers
_DEFAULT_GRADIENT_TTL_S = 120.0       # Gradients expire from store after this
_DEFAULT_SUPER_PEER_FRACTION = 0.1    # Top 10% of workers become super-peers
_MAX_GRADIENT_STORE_ENTRIES = 256     # Cap on locally cached gradient entries
_GRADIENT_MAGIC = b"EGR1"            # Wire-format magic for gradient blobs


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class PeerRecord:
    """Lightweight record for a known peer in the gossip network."""
    peer_id: str
    address: str                           # host:port
    latency_ms: float = float("inf")       # Last measured RTT
    bandwidth_mbps: float = 0.0            # Estimated upload bandwidth
    last_seen: float = 0.0                 # time.monotonic() of last response
    is_super_peer: bool = False
    failures: int = 0                      # Consecutive ping failures

    @property
    def is_alive(self) -> bool:
        """Consider a peer alive if seen within the last 60 seconds."""
        return (time.monotonic() - self.last_seen) < 60.0


@dataclass
class GradientEntry:
    """A gradient published to the local store (or pulled from a peer)."""
    step: int
    worker_id: str
    data: bytes               # Serialized (compressed + optionally encrypted)
    timestamp: float = 0.0
    checksum: str = ""


# =========================================================================
# PeerLatencyTracker
# =========================================================================

class PeerLatencyTracker:
    """
    Tracks latency to known peers and maintains a sorted neighbourhood list.

    Design:
    - A background thread periodically pings all known peers.
    - Latency is measured via a lightweight UDP-style probe (or TCP connect
      when UDP is unavailable).  In the current implementation the actual
      network probe is abstracted behind ``_measure_latency()`` so the
      bridge can inject a real transport later.
    - Peers that fail to respond are marked with increasing failure counts
      and eventually evicted after ``max_failures`` consecutive misses.
    """

    def __init__(
        self,
        ping_interval: float = _DEFAULT_PING_INTERVAL_S,
        max_failures: int = 5,
    ):
        self._peers: Dict[str, PeerRecord] = {}
        self._lock = threading.Lock()
        self._ping_interval = ping_interval
        self._max_failures = max_failures
        self._running = False
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------
    # Peer management
    # ------------------------------------------------------------------

    def add_peer(self, peer_id: str, address: str) -> None:
        """Register a new peer (idempotent)."""
        with self._lock:
            if peer_id not in self._peers:
                self._peers[peer_id] = PeerRecord(
                    peer_id=peer_id,
                    address=address,
                    last_seen=time.monotonic(),
                )
                logger.debug("PeerLatencyTracker: added peer %s at %s", peer_id, address)

    def remove_peer(self, peer_id: str) -> None:
        """Unregister a peer."""
        with self._lock:
            if peer_id in self._peers:
                del self._peers[peer_id]
                logger.debug("PeerLatencyTracker: removed peer %s", peer_id)

    def update_latency(self, peer_id: str, latency_ms: float) -> None:
        """Manually update the latency for a peer (e.g. from an external probe)."""
        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is not None:
                peer.latency_ms = latency_ms
                peer.last_seen = time.monotonic()
                peer.failures = 0

    def update_bandwidth(self, peer_id: str, bandwidth_mbps: float) -> None:
        """Update the estimated bandwidth for a peer."""
        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is not None:
                peer.bandwidth_mbps = bandwidth_mbps

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def get_nearest_peers(self, k: int = _DEFAULT_K_PEERS) -> List[PeerRecord]:
        """
        Return the K nearest alive peers, sorted by ascending latency.

        Parameters
        ----------
        k : int
            Maximum number of peers to return.

        Returns
        -------
        List[PeerRecord]
            Up to *k* peers with the lowest latency that are still alive.
        """
        with self._lock:
            alive = [p for p in self._peers.values() if p.is_alive]
            alive.sort(key=lambda p: p.latency_ms)
            return alive[:k]

    def get_all_peers(self) -> List[PeerRecord]:
        """Return a copy of all tracked peers."""
        with self._lock:
            return list(self._peers.values())

    def get_peer(self, peer_id: str) -> Optional[PeerRecord]:
        """Return a single peer record or None."""
        with self._lock:
            return self._peers.get(peer_id)

    @property
    def alive_count(self) -> int:
        with self._lock:
            return sum(1 for p in self._peers.values() if p.is_alive)

    # ------------------------------------------------------------------
    # Background probing
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Start the background ping thread."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._ping_loop, name="peer-ping", daemon=True,
        )
        self._thread.start()
        logger.info("PeerLatencyTracker: background ping started (interval=%.1fs)", self._ping_interval)

    def stop(self) -> None:
        """Stop the background ping thread."""
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=self._ping_interval + 2)
            self._thread = None
        logger.info("PeerLatencyTracker: background ping stopped")

    def _ping_loop(self) -> None:
        """Periodically ping all peers and update latency."""
        while self._running:
            try:
                self._ping_all_peers()
            except Exception:
                logger.exception("PeerLatencyTracker: unexpected error in ping loop")
            # Sleep in small increments so stop() is responsive.
            deadline = time.monotonic() + self._ping_interval
            while self._running and time.monotonic() < deadline:
                time.sleep(0.5)

    def _ping_all_peers(self) -> None:
        """Ping every tracked peer and update records."""
        with self._lock:
            peer_list = list(self._peers.values())

        evict_ids: List[str] = []

        for peer in peer_list:
            latency = self._measure_latency(peer.address)
            with self._lock:
                rec = self._peers.get(peer.peer_id)
                if rec is None:
                    continue
                if latency is not None:
                    rec.latency_ms = latency
                    rec.last_seen = time.monotonic()
                    rec.failures = 0
                else:
                    rec.failures += 1
                    if rec.failures >= self._max_failures:
                        evict_ids.append(rec.peer_id)

        # Evict unresponsive peers.
        if evict_ids:
            with self._lock:
                for pid in evict_ids:
                    if pid in self._peers:
                        logger.warning(
                            "PeerLatencyTracker: evicting unresponsive peer %s "
                            "after %d failures",
                            pid, self._max_failures,
                        )
                        del self._peers[pid]

    @staticmethod
    def _measure_latency(address: str) -> Optional[float]:
        """
        Measure round-trip latency to a peer via a TCP connect probe.

        Returns latency in milliseconds, or None on failure.
        """
        import socket

        parts = address.rsplit(":", 1)
        if len(parts) != 2:
            return None
        host, port_str = parts
        try:
            port = int(port_str)
        except ValueError:
            return None

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(5.0)
        try:
            t0 = time.monotonic()
            sock.connect((host, port))
            t1 = time.monotonic()
            return (t1 - t0) * 1000.0
        except (OSError, socket.timeout):
            return None
        finally:
            sock.close()


# =========================================================================
# GossipGradientExchanger
# =========================================================================

class GossipGradientExchanger:
    """
    Primary gradient exchange engine via P2P gossip.

    Protocol per outer step:
        1. Worker serializes its pseudo-gradient dict.
        2. The serialized blob is compressed (zlib level 1).
        3. Optionally encrypted with ElysiumCrypto AEAD if available.
        4. Published to the local gradient store keyed by (step, worker_id).
        5. The worker pulls entries from K nearest peers for the same step.
        6. All collected gradients (including its own) are averaged parameter-
           by-parameter to produce a gossip-averaged gradient.
        7. The averaged gradient is returned to the caller (DiLoCo outer loop
           or super-peer aggregator).

    Thread safety: all mutable state is guarded by ``_lock``.
    """

    def __init__(
        self,
        worker_id: str,
        latency_tracker: PeerLatencyTracker,
        k_peers: int = _DEFAULT_K_PEERS,
        gradient_ttl: float = _DEFAULT_GRADIENT_TTL_S,
        encryption_key: Optional[bytes] = None,
        compress_level: int = 1,
    ):
        self.worker_id = worker_id
        self._tracker = latency_tracker
        self._k_peers = k_peers
        self._gradient_ttl = gradient_ttl
        self._encryption_key = encryption_key
        self._compress_level = compress_level

        # Local gradient store: (step, worker_id) -> GradientEntry
        self._store: OrderedDict[Tuple[int, str], GradientEntry] = OrderedDict()
        self._lock = threading.Lock()

        # Cumulative statistics
        self._stats_lock = threading.Lock()
        self._gradients_published: int = 0
        self._gradients_pulled: int = 0
        self._gossip_rounds: int = 0
        self._avg_peers_per_round: float = 0.0
        self._total_bytes_sent: int = 0
        self._total_bytes_received: int = 0

    # ------------------------------------------------------------------
    # Publish
    # ------------------------------------------------------------------

    def publish_gradient(
        self,
        step: int,
        gradient_dict: Dict[str, Any],
    ) -> bytes:
        """
        Serialize, compress, optionally encrypt, and store a gradient locally.

        Parameters
        ----------
        step : int
            Outer-loop step number (DiLoCo outer step).
        gradient_dict : Dict[str, torch.Tensor]
            Pseudo-gradient keyed by parameter name.

        Returns
        -------
        bytes
            The wire-format blob (for forwarding to peers or DHT).
        """
        blob = self._serialize_gradient(step, gradient_dict)
        compressed = self._compress(blob)
        encrypted = self._encrypt(compressed)
        wire_blob = self._wrap_wire_format(step, encrypted)

        checksum = hashlib.sha256(wire_blob).hexdigest()
        entry = GradientEntry(
            step=step,
            worker_id=self.worker_id,
            data=wire_blob,
            timestamp=time.monotonic(),
            checksum=checksum,
        )

        with self._lock:
            self._store[(step, self.worker_id)] = entry
            self._evict_expired()

        with self._stats_lock:
            self._gradients_published += 1
            self._total_bytes_sent += len(wire_blob)

        logger.debug(
            "GossipExchanger: published gradient step=%d  size=%d bytes  "
            "checksum=%s",
            step, len(wire_blob), checksum[:16],
        )
        return wire_blob

    def ingest_gradient(
        self,
        step: int,
        worker_id: str,
        wire_blob: bytes,
    ) -> bool:
        """
        Ingest a gradient blob received from a peer.

        Returns True if the gradient was accepted, False if it was rejected
        (e.g. duplicate, corrupt, or expired).
        """
        # Verify wire format.
        if len(wire_blob) < 12 or wire_blob[:4] != _GRADIENT_MAGIC:
            logger.warning(
                "GossipExchanger: rejected blob from %s (bad magic or too short)",
                worker_id,
            )
            return False

        checksum = hashlib.sha256(wire_blob).hexdigest()
        entry = GradientEntry(
            step=step,
            worker_id=worker_id,
            data=wire_blob,
            timestamp=time.monotonic(),
            checksum=checksum,
        )

        with self._lock:
            key = (step, worker_id)
            if key in self._store:
                # Already have this gradient -- skip.
                return False
            self._store[key] = entry
            self._evict_expired()

        with self._stats_lock:
            self._gradients_pulled += 1
            self._total_bytes_received += len(wire_blob)

        logger.debug(
            "GossipExchanger: ingested gradient step=%d from %s  size=%d",
            step, worker_id, len(wire_blob),
        )
        return True

    # ------------------------------------------------------------------
    # Pull and average
    # ------------------------------------------------------------------

    def pull_aggregated(
        self,
        step: int,
        device: str = "cpu",
    ) -> Optional[Dict[str, Any]]:
        """
        Return the gossip-averaged gradient for a given step.

        Collects all gradient entries for *step* that are stored locally
        (own + ingested from peers), deserializes and averages them
        parameter-by-parameter.

        Parameters
        ----------
        step : int
            The outer-loop step to aggregate.
        device : str
            Target device for the averaged tensors.

        Returns
        -------
        Optional[Dict[str, torch.Tensor]]
            Averaged gradient dict, or None if no entries exist for *step*.
        """
        if not HAS_TORCH:
            logger.error("GossipExchanger: torch is required for pull_aggregated")
            return None

        entries = self._get_entries_for_step(step)
        if not entries:
            logger.debug("GossipExchanger: no entries for step %d", step)
            return None

        # Deserialize all entries.
        deserialized: List[Dict[str, Any]] = []
        for entry in entries:
            try:
                grad_dict = self._unwrap_and_deserialize(entry.data)
                if grad_dict is not None:
                    deserialized.append(grad_dict)
            except Exception as exc:
                logger.warning(
                    "GossipExchanger: failed to deserialize gradient from %s "
                    "step=%d: %s",
                    entry.worker_id, step, exc,
                )

        if not deserialized:
            return None

        n = len(deserialized)

        # Average parameter-by-parameter (with shape validation).
        averaged: Dict[str, Any] = {}
        first = deserialized[0]
        for param_name in first:
            tensors = []
            ref_shape = None
            for gd in deserialized:
                if param_name in gd:
                    t = gd[param_name]
                    if isinstance(t, torch.Tensor):
                        if ref_shape is None:
                            ref_shape = t.shape
                        if t.shape == ref_shape:
                            tensors.append(t.to(device).float())
                        else:
                            logger.warning(
                                "GossipExchanger: shape mismatch for %s: "
                                "expected %s, got %s — discarding",
                                param_name, ref_shape, t.shape,
                            )
            if tensors:
                stacked = torch.stack(tensors, dim=0)
                averaged[param_name] = stacked.mean(dim=0)

        with self._stats_lock:
            self._gossip_rounds += 1
            # Exponential moving average of peers per round.
            alpha = 0.1
            self._avg_peers_per_round = (
                (1 - alpha) * self._avg_peers_per_round + alpha * n
            )

        logger.info(
            "GossipExchanger: averaged step=%d from %d contributors on '%s'",
            step, n, device,
        )
        return averaged

    def get_available_steps(self) -> List[int]:
        """Return sorted list of steps that have at least one gradient entry."""
        with self._lock:
            steps: Set[int] = set()
            for (step, _wid) in self._store:
                steps.add(step)
            return sorted(steps)

    def get_contributors_for_step(self, step: int) -> List[str]:
        """Return worker IDs that contributed a gradient for *step*."""
        with self._lock:
            return [
                wid for (s, wid) in self._store if s == step
            ]

    # ------------------------------------------------------------------
    # Internal: serialization
    # ------------------------------------------------------------------

    def _serialize_gradient(
        self, step: int, gradient_dict: Dict[str, Any],
    ) -> bytes:
        """Serialize gradient dict to bytes via torch.save."""
        if not HAS_TORCH:
            raise RuntimeError("torch is required for gradient serialization")

        cpu_dict = {}
        for k, v in gradient_dict.items():
            if isinstance(v, torch.Tensor):
                cpu_dict[k] = v.detach().cpu()
            else:
                cpu_dict[k] = v

        payload = {
            "pseudo_grad": cpu_dict,
            "step": step,
            "worker_id": self.worker_id,
            "timestamp": time.time(),
        }
        buf = io.BytesIO()
        torch.save(payload, buf)
        return buf.getvalue()

    def _unwrap_and_deserialize(self, wire_blob: bytes) -> Optional[Dict[str, Any]]:
        """Unwrap wire format, decrypt, decompress, deserialize."""
        if len(wire_blob) < 12 or wire_blob[:4] != _GRADIENT_MAGIC:
            return None

        # Parse header.
        _magic = wire_blob[:4]
        step_bytes = wire_blob[4:8]
        size_bytes = wire_blob[8:12]
        _step = struct.unpack("<I", step_bytes)[0]
        payload_size = struct.unpack("<I", size_bytes)[0]

        encrypted = wire_blob[12:12 + payload_size]

        decrypted = self._decrypt(encrypted)
        decompressed = self._decompress(decrypted)

        buf = io.BytesIO(decompressed)
        payload = torch.load(buf, map_location="cpu", weights_only=False)
        return payload.get("pseudo_grad", {})

    # ------------------------------------------------------------------
    # Internal: wire format
    # ------------------------------------------------------------------

    def _wrap_wire_format(self, step: int, encrypted_payload: bytes) -> bytes:
        """
        Wire format:
            [4B magic "EGR1"]
            [4B uint32 step]
            [4B uint32 payload_size]
            [payload_size bytes encrypted_payload]
        """
        header = _GRADIENT_MAGIC
        header += struct.pack("<I", step)
        header += struct.pack("<I", len(encrypted_payload))
        return header + encrypted_payload

    # ------------------------------------------------------------------
    # Internal: compression
    # ------------------------------------------------------------------

    def _compress(self, data: bytes) -> bytes:
        """Compress data using zlib at the configured level."""
        return zlib.compress(data, level=self._compress_level)

    def _decompress(self, data: bytes) -> bytes:
        """Decompress zlib data."""
        return zlib.decompress(data)

    # ------------------------------------------------------------------
    # Internal: encryption (optional)
    # ------------------------------------------------------------------

    def _encrypt(self, plaintext: bytes) -> bytes:
        """
        Encrypt with ElysiumCrypto AEAD if available and a key is set.
        Otherwise return plaintext.
        """
        if HAS_CRYPTO and self._encryption_key is not None:
            try:
                return elysium_crypto.encrypt(self._encryption_key, plaintext)
            except Exception as exc:
                logger.warning(
                    "GossipExchanger: encryption failed, sending plaintext: %s",
                    exc,
                )
        return plaintext

    def _decrypt(self, ciphertext: bytes) -> bytes:
        """
        Decrypt with ElysiumCrypto AEAD if available and a key is set.
        Otherwise return ciphertext as-is.
        """
        if HAS_CRYPTO and self._encryption_key is not None:
            try:
                return elysium_crypto.decrypt(self._encryption_key, ciphertext)
            except Exception as exc:
                logger.warning(
                    "GossipExchanger: decryption failed, assuming plaintext: %s",
                    exc,
                )
        return ciphertext

    # ------------------------------------------------------------------
    # Internal: store management
    # ------------------------------------------------------------------

    def _get_entries_for_step(self, step: int) -> List[GradientEntry]:
        """Return all gradient entries for a given step."""
        with self._lock:
            return [
                entry for (s, _wid), entry in self._store.items()
                if s == step
            ]

    def _evict_expired(self) -> None:
        """Remove expired and excess entries from the store (caller holds lock)."""
        now = time.monotonic()
        # Evict by TTL.
        expired_keys = [
            k for k, entry in self._store.items()
            if (now - entry.timestamp) > self._gradient_ttl
        ]
        for k in expired_keys:
            del self._store[k]

        # Evict oldest if over capacity.
        while len(self._store) > _MAX_GRADIENT_STORE_ENTRIES:
            self._store.popitem(last=False)

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        """Return exchanger statistics."""
        with self._stats_lock:
            return {
                "gradients_published": self._gradients_published,
                "gradients_pulled": self._gradients_pulled,
                "gossip_rounds": self._gossip_rounds,
                "avg_peers_per_round": round(self._avg_peers_per_round, 2),
                "total_bytes_sent": self._total_bytes_sent,
                "total_bytes_received": self._total_bytes_received,
                "store_entries": len(self._store),
                "k_peers": self._k_peers,
                "encrypted": HAS_CRYPTO and self._encryption_key is not None,
            }


# =========================================================================
# SuperPeerElector
# =========================================================================

class SuperPeerElector:
    """
    Elects super-peers from the pool of workers based on network quality.

    Super-peers serve as regional gradient aggregation points:
        Workers --> Super-Peers --> Master

    This creates a hierarchical tree that reduces Master bandwidth from
    O(N) to O(sqrt(N)).

    Election criteria:
        score = bandwidth_mbps / (latency_ms + 1)

    Workers with the highest score become super-peers.  The number of
    super-peers is ceil(sqrt(N)) by default, or a configurable fraction
    of the total pool.

    Thread safety: all mutable state guarded by ``_lock``.
    """

    def __init__(
        self,
        super_peer_fraction: float = _DEFAULT_SUPER_PEER_FRACTION,
        min_super_peers: int = 1,
        max_super_peers: int = 50,
        re_election_interval_s: float = 60.0,
    ):
        if not (0.0 < super_peer_fraction <= 1.0):
            raise ValueError(
                f"super_peer_fraction must be in (0, 1], got {super_peer_fraction}"
            )

        self._fraction = super_peer_fraction
        self._min_super_peers = min_super_peers
        self._max_super_peers = max_super_peers
        self._re_election_interval = re_election_interval_s

        self._current_super_peers: List[str] = []
        self._last_election: float = 0.0
        self._election_count: int = 0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Score calculation
    # ------------------------------------------------------------------

    @staticmethod
    def calculate_super_peer_score(
        bandwidth_mbps: float,
        latency_ms: float,
        uptime_hours: float = 0.0,
        gpu_tflops: float = 0.0,
    ) -> float:
        """
        Calculate a super-peer fitness score.

        Higher score = better super-peer candidate.

        The primary signal is bandwidth / (latency + 1) which favours
        high-bandwidth, low-latency nodes.  Uptime and GPU power serve as
        secondary tiebreakers.

        Parameters
        ----------
        bandwidth_mbps : float
            Estimated upload bandwidth in Mbps.
        latency_ms : float
            Round-trip latency to the majority of peers (or to Master).
        uptime_hours : float
            How long the worker has been online (stability signal).
        gpu_tflops : float
            GPU compute capacity (tiebreaker, not critical for routing).

        Returns
        -------
        float
            Non-negative score.
        """
        # Primary: bandwidth efficiency relative to latency.
        primary = bandwidth_mbps / (latency_ms + 1.0)

        # Secondary: uptime bonus (max 10 points for 24+ hours).
        uptime_bonus = min(uptime_hours / 24.0, 1.0) * 10.0

        # Tertiary: small GPU bonus so ties go to stronger hardware.
        gpu_bonus = min(gpu_tflops / 100.0, 1.0) * 2.0

        return primary + uptime_bonus + gpu_bonus

    # ------------------------------------------------------------------
    # Election
    # ------------------------------------------------------------------

    def elect_super_peers(
        self,
        workers: List[Dict[str, Any]],
        force: bool = False,
        max_staleness_s: float = 60.0,
    ) -> List[str]:
        """
        Elect super-peers from a list of worker info dicts.

        Each dict must contain at least:
            - "worker_id": str
            - "bandwidth_mbps": float
            - "latency_ms": float

        Optional fields used as tiebreakers:
            - "uptime_hours": float
            - "gpu_tflops": float
            - "last_seen": float (epoch timestamp for liveness filtering)

        Parameters
        ----------
        workers : List[Dict]
            Pool of candidate workers.
        force : bool
            If True, re-elect even if the interval has not elapsed.
        max_staleness_s : float
            Filter out workers whose ``last_seen`` is older than this many
            seconds. Workers without ``last_seen`` are kept.

        Returns
        -------
        List[str]
            Worker IDs elected as super-peers, ordered by score (best first).
        """
        with self._lock:
            now = time.monotonic()
            if (
                not force
                and self._current_super_peers
                and (now - self._last_election) < self._re_election_interval
            ):
                return list(self._current_super_peers)

            if not workers:
                self._current_super_peers = []
                return []

            # Filter out stale/dead workers
            now_epoch = time.time()
            alive_workers = []
            for w in workers:
                last_seen = w.get("last_seen")
                if last_seen is not None and (now_epoch - last_seen) > max_staleness_s:
                    logger.debug(
                        "SuperPeerElector: excluding stale worker %s "
                        "(last_seen %.0fs ago)",
                        w.get("worker_id", "?"), now_epoch - last_seen,
                    )
                    continue
                alive_workers.append(w)

            if not alive_workers:
                logger.warning(
                    "SuperPeerElector: all %d workers are stale, "
                    "falling back to full pool", len(workers),
                )
                alive_workers = workers

            # Determine target count: max(fraction * N, sqrt(N)), clamped.
            import math
            n = len(alive_workers)
            target = max(
                int(math.ceil(n * self._fraction)),
                int(math.ceil(math.sqrt(n))),
            )
            target = max(target, self._min_super_peers)
            target = min(target, self._max_super_peers, n)

            # Score all candidates.
            scored: List[Tuple[float, str]] = []
            for w in alive_workers:
                wid = w.get("worker_id", "")
                bw = w.get("bandwidth_mbps", 10.0)
                lat = w.get("latency_ms", 100.0)
                up = w.get("uptime_hours", 0.0)
                gpu = w.get("gpu_tflops", 0.0)

                score = self.calculate_super_peer_score(bw, lat, up, gpu)
                scored.append((score, wid))

            scored.sort(reverse=True)
            elected = [wid for (_score, wid) in scored[:target]]

            self._current_super_peers = elected
            self._last_election = now
            self._election_count += 1

            logger.info(
                "SuperPeerElector: elected %d super-peers from %d candidates "
                "(election #%d)  top_score=%.2f",
                len(elected), n, self._election_count,
                scored[0][0] if scored else 0.0,
            )
            return list(elected)

    def get_current_super_peers(self) -> List[str]:
        """Return the currently elected super-peer IDs."""
        with self._lock:
            return list(self._current_super_peers)

    def is_super_peer(self, worker_id: str) -> bool:
        """Check if a given worker is currently a super-peer."""
        with self._lock:
            return worker_id in self._current_super_peers

    def get_stats(self) -> dict:
        """Return election statistics."""
        with self._lock:
            return {
                "super_peer_count": len(self._current_super_peers),
                "super_peer_ids": list(self._current_super_peers),
                "election_count": self._election_count,
                "re_election_interval_s": self._re_election_interval,
                "fraction": self._fraction,
            }


# =========================================================================
# P2PGossipBridge  (main entry point)
# =========================================================================

class P2PGossipBridge:
    """
    Main entry point for the Hivemind-style P2P gossip bridge.

    Combines:
    - DHT initialization (wraps existing elysium_bridge.py patterns)
    - GossipGradientExchanger for P2P gradient exchange
    - SuperPeerElector for hierarchical aggregation
    - PeerLatencyTracker for neighborhood selection

    Lifecycle:
        bridge = P2PGossipBridge(worker_id="w-123", ...)
        bridge.start()
        ...
        bridge.stop()

    Fallback: every public method is designed so that failures return
    None / empty rather than raising.  The caller (elysium_runner.py)
    can detect None and fall back to the HTTP API.
    """

    def __init__(
        self,
        worker_id: str,
        initial_peers: Optional[List[str]] = None,
        p2p_port: Optional[int] = None,
        k_peers: int = _DEFAULT_K_PEERS,
        gradient_ttl: float = _DEFAULT_GRADIENT_TTL_S,
        super_peer_fraction: float = _DEFAULT_SUPER_PEER_FRACTION,
        ping_interval: float = _DEFAULT_PING_INTERVAL_S,
        encryption_key: Optional[bytes] = None,
        dht_client_mode: bool = True,
    ):
        self.worker_id = worker_id
        self._initial_peers = [p for p in (initial_peers or []) if p]
        self._p2p_port = p2p_port or int(
            os.environ.get("ELYSIUM_P2P_PORT", str(_DEFAULT_GOSSIP_PORT))
        )
        self._k_peers = k_peers
        self._dht_client_mode = dht_client_mode
        self._encryption_key = encryption_key

        # Sub-components (initialized here, activated in start()).
        self._latency_tracker = PeerLatencyTracker(
            ping_interval=ping_interval,
        )
        self._exchanger = GossipGradientExchanger(
            worker_id=worker_id,
            latency_tracker=self._latency_tracker,
            k_peers=k_peers,
            gradient_ttl=gradient_ttl,
            encryption_key=encryption_key,
        )
        self._elector = SuperPeerElector(
            super_peer_fraction=super_peer_fraction,
        )

        # DHT handle (Hivemind, if available).
        self._dht: Any = None
        self._dht_available = False

        # Lifecycle.
        self._running = False
        self._lock = threading.Lock()

        # Cumulative stats.
        self._start_time: float = 0.0

        logger.info(
            "P2PGossipBridge created: worker_id=%s  port=%d  k=%d  "
            "initial_peers=%d  hivemind=%s  crypto=%s",
            worker_id, self._p2p_port, k_peers,
            len(self._initial_peers), HIVEMIND_AVAILABLE, HAS_CRYPTO,
        )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        """
        Start the P2P gossip bridge.

        1. Attempt to initialize Hivemind DHT (graceful skip if unavailable).
        2. Register initial peers with the latency tracker.
        3. Start the background ping thread.
        """
        with self._lock:
            if self._running:
                logger.warning("P2PGossipBridge: already running")
                return
            self._running = True
            self._start_time = time.monotonic()

        # -- DHT initialization (optional) --
        self._init_dht()

        # -- Register initial peers --
        for addr in self._initial_peers:
            # Derive a stable peer ID from the address.
            peer_id = "peer-" + hashlib.sha256(addr.encode()).hexdigest()[:12]
            self._latency_tracker.add_peer(peer_id, addr)

        # -- Start background ping --
        self._latency_tracker.start()

        logger.info(
            "P2PGossipBridge started: dht_available=%s  initial_peers=%d",
            self._dht_available, len(self._initial_peers),
        )

    def stop(self) -> None:
        """
        Stop the P2P gossip bridge and release resources.
        """
        with self._lock:
            if not self._running:
                return
            self._running = False

        # Stop background threads.
        self._latency_tracker.stop()

        # Shutdown DHT if active.
        if self._dht is not None:
            try:
                self._dht.shutdown()
                logger.info("P2PGossipBridge: DHT shut down")
            except Exception as exc:
                logger.warning("P2PGossipBridge: DHT shutdown error: %s", exc)
            self._dht = None
            self._dht_available = False

        logger.info(
            "P2PGossipBridge stopped after %.1f seconds",
            time.monotonic() - self._start_time,
        )

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    # ------------------------------------------------------------------
    # DHT initialization
    # ------------------------------------------------------------------

    def _init_dht(self) -> None:
        """
        Initialize Hivemind DHT if available.

        Mirrors the pattern in elysium_bridge.py: ElysiumDistributed.ignite().
        If hivemind is not installed, the bridge operates in local gossip mode
        where gradients are exchanged directly between peers without a DHT.
        """
        if not HIVEMIND_AVAILABLE:
            logger.info(
                "P2PGossipBridge: hivemind not installed, operating in "
                "direct gossip mode (no DHT)"
            )
            return

        try:
            self._dht = hivemind.DHT(
                initial_peers=self._initial_peers or None,
                start=True,
                client_mode=self._dht_client_mode,
            )
            self._dht_available = True

            # Log connected peers.
            try:
                visible = self._dht.get_visible_maddrs()
                peer_count = len(visible) if visible else 0
                logger.info(
                    "P2PGossipBridge: DHT connected, %d visible peers",
                    peer_count,
                )
            except Exception:
                logger.info("P2PGossipBridge: DHT started (peer count unknown)")

        except Exception as exc:
            logger.warning(
                "P2PGossipBridge: DHT initialization failed: %s  "
                "(falling back to direct gossip)",
                exc,
            )
            self._dht = None
            self._dht_available = False

    # ------------------------------------------------------------------
    # Gradient publish / pull (main API)
    # ------------------------------------------------------------------

    def publish_gradient(
        self,
        step: int,
        gradient_dict: Dict[str, Any],
    ) -> bool:
        """
        Publish a pseudo-gradient to the gossip network.

        The gradient is stored locally and, if the DHT is available,
        the key ``elysium/grad/{step}/{worker_id}`` is announced so
        peers can discover and pull it.

        Parameters
        ----------
        step : int
            DiLoCo outer-loop step number.
        gradient_dict : Dict[str, torch.Tensor]
            Pseudo-gradient (parameter name -> tensor).

        Returns
        -------
        bool
            True if the gradient was published successfully, False on error.
        """
        if not self._running:
            logger.warning("P2PGossipBridge: not running, cannot publish")
            return False

        try:
            wire_blob = self._exchanger.publish_gradient(step, gradient_dict)
        except Exception as exc:
            logger.error(
                "P2PGossipBridge: failed to publish gradient step=%d: %s",
                step, exc,
            )
            return False

        # Announce in DHT (best-effort).
        if self._dht_available and self._dht is not None:
            self._dht_announce(step, wire_blob)

        # Push to nearest peers (best-effort, fire-and-forget).
        self._push_to_neighbors(step, wire_blob)

        return True

    def pull_aggregated(
        self,
        step: int,
        device: str = "cpu",
    ) -> Optional[Dict[str, Any]]:
        """
        Pull and average gradients for a given step from the gossip network.

        If no peers contributed gradients for *step*, returns None so the
        caller can fall back to the HTTP API.

        Parameters
        ----------
        step : int
            Outer-loop step to aggregate.
        device : str
            Target device for the averaged tensors.

        Returns
        -------
        Optional[Dict[str, torch.Tensor]]
            Averaged gradient, or None if unavailable.
        """
        if not self._running:
            return None

        # Attempt to pull from DHT first (discovers new contributors).
        if self._dht_available and self._dht is not None:
            self._dht_pull(step)

        return self._exchanger.pull_aggregated(step, device=device)

    # ------------------------------------------------------------------
    # Super-peer election
    # ------------------------------------------------------------------

    def elect_super_peers(
        self,
        workers: List[Dict[str, Any]],
        force: bool = False,
    ) -> List[str]:
        """
        Elect super-peers from a pool of workers.

        Delegates to SuperPeerElector. See its docstring for details on
        the scoring formula and election parameters.

        Parameters
        ----------
        workers : List[Dict]
            Worker info dicts (must contain worker_id, bandwidth_mbps,
            latency_ms).
        force : bool
            Force re-election even if the interval has not elapsed.

        Returns
        -------
        List[str]
            Elected super-peer worker IDs.
        """
        return self._elector.elect_super_peers(workers, force=force)

    def is_super_peer(self, worker_id: Optional[str] = None) -> bool:
        """Check if a worker (default: self) is currently a super-peer."""
        wid = worker_id or self.worker_id
        return self._elector.is_super_peer(wid)

    # ------------------------------------------------------------------
    # Peer management
    # ------------------------------------------------------------------

    def add_peer(self, peer_id: str, address: str) -> None:
        """Register a new peer with the latency tracker."""
        self._latency_tracker.add_peer(peer_id, address)

    def remove_peer(self, peer_id: str) -> None:
        """Remove a peer from the tracker."""
        self._latency_tracker.remove_peer(peer_id)

    def get_nearest_peers(self, k: Optional[int] = None) -> List[PeerRecord]:
        """Return the K nearest alive peers by latency."""
        return self._latency_tracker.get_nearest_peers(k or self._k_peers)

    # ------------------------------------------------------------------
    # DHT helpers
    # ------------------------------------------------------------------

    def _dht_announce(self, step: int, wire_blob: bytes) -> None:
        """
        Announce a gradient in the DHT so other peers can discover it.

        Key scheme: ``elysium/grad/<step>/<worker_id>``
        Value: serialized metadata (not the full blob -- peers pull directly).
        """
        if not self._dht_available or self._dht is None:
            return

        try:
            key = f"elysium/grad/{step}/{self.worker_id}"
            metadata = {
                "worker_id": self.worker_id,
                "step": step,
                "size": len(wire_blob),
                "checksum": hashlib.sha256(wire_blob).hexdigest()[:16],
                "timestamp": time.time(),
            }
            # hivemind DHT store expects (key, value, expiration_time)
            import json
            self._dht.store(
                key=key,
                value=json.dumps(metadata).encode(),
                expiration_time=hivemind.get_dht_time() + _DEFAULT_GRADIENT_TTL_S,
            )
            logger.debug("P2PGossipBridge: announced step=%d in DHT key=%s", step, key)
        except Exception as exc:
            logger.debug("P2PGossipBridge: DHT announce failed: %s", exc)

    def _dht_pull(self, step: int) -> None:
        """
        Scan the DHT for gradient announcements at *step* from other workers
        and ingest any we don't already have.

        In production this would trigger a direct pull from the announcing
        peer.  For now we log the discovery -- the actual pull happens via
        ``_push_to_neighbors`` (push-based gossip).
        """
        if not self._dht_available or self._dht is None:
            return

        try:
            # Enumerate known peers and check for their announcements.
            peers = self._latency_tracker.get_all_peers()
            for peer in peers:
                key = f"elysium/grad/{step}/{peer.peer_id}"
                try:
                    result = self._dht.get(key)
                    if result is not None and result.value is not None:
                        logger.debug(
                            "P2PGossipBridge: discovered gradient at DHT key=%s",
                            key,
                        )
                except Exception:
                    pass
        except Exception as exc:
            logger.debug("P2PGossipBridge: DHT pull scan failed: %s", exc)

    # ------------------------------------------------------------------
    # Push-based gossip
    # ------------------------------------------------------------------

    def _push_to_neighbors(self, step: int, wire_blob: bytes) -> None:
        """
        Push a gradient blob to K nearest peers with retry.

        Retries up to 2 times with exponential backoff (1s, 2s).
        Tracks push failures per peer for super-peer re-election.
        """
        peers = self._latency_tracker.get_nearest_peers(self._k_peers)
        if not peers:
            return

        try:
            import requests as _req
        except ImportError:
            logger.debug(
                "P2PGossipBridge: requests not available, skipping push"
            )
            return

        _MAX_RETRIES = 2
        _BACKOFF_S = [1.0, 2.0]

        for peer in peers:
            # Skip pushing to ourselves.
            if peer.peer_id == self.worker_id:
                continue

            url = f"http://{peer.address}/p2p/gradient"
            success = False
            for attempt in range(_MAX_RETRIES + 1):
                try:
                    _req.post(
                        url,
                        data=wire_blob,
                        headers={
                            "X-Elysium-Step": str(step),
                            "X-Elysium-Worker": self.worker_id,
                            "Content-Type": "application/octet-stream",
                        },
                        timeout=3.0,
                    )
                    logger.debug(
                        "P2PGossipBridge: pushed gradient step=%d to %s",
                        step, peer.peer_id,
                    )
                    success = True
                    break
                except Exception:
                    if attempt < _MAX_RETRIES:
                        time.sleep(_BACKOFF_S[attempt])

            if not success:
                if not hasattr(self, '_push_failures'):
                    self._push_failures: Dict[str, int] = {}
                self._push_failures[peer.peer_id] = (
                    self._push_failures.get(peer.peer_id, 0) + 1
                )
                logger.warning(
                    "P2PGossipBridge: failed to push gradient step=%d to %s "
                    "after %d retries (total failures: %d)",
                    step, peer.peer_id, _MAX_RETRIES,
                    self._push_failures[peer.peer_id],
                )

    # ------------------------------------------------------------------
    # Ingest endpoint (for receiving pushed gradients)
    # ------------------------------------------------------------------

    def handle_incoming_gradient(
        self,
        step: int,
        worker_id: str,
        wire_blob: bytes,
    ) -> bool:
        """
        Handle an incoming gradient pushed by a peer.

        This is called by the Flask/gRPC handler that receives the
        ``POST /p2p/gradient`` request.

        Parameters
        ----------
        step : int
            The outer-loop step.
        worker_id : str
            The originating worker's ID.
        wire_blob : bytes
            The raw wire-format gradient blob.

        Returns
        -------
        bool
            True if the gradient was accepted.
        """
        return self._exchanger.ingest_gradient(step, worker_id, wire_blob)

    # ------------------------------------------------------------------
    # Pipeline Activation Relay (for SWARM pipeline parallelism)
    # ------------------------------------------------------------------

    def publish_activation(
        self,
        stage_id: int,
        microbatch_id: int,
        activation_data: bytes,
        target_peer_ids: Optional[List[str]] = None,
    ) -> bool:
        """
        Publish compressed activation data for a pipeline stage.

        Used by SWARM pipeline stages to send activations to the next stage
        via P2P instead of through the master server.

        Args:
            stage_id: Source pipeline stage ID.
            microbatch_id: Microbatch index.
            activation_data: Serialized (compressed) activation bytes.
            target_peer_ids: Specific peers to send to (next stage workers).

        Returns:
            True if at least one peer accepted the data.
        """
        if not self._running:
            return False

        key = f"act_{stage_id}_{microbatch_id}"
        targets = target_peer_ids or [
            p.peer_id for p in self._latency_tracker.get_nearest_peers(k=3)
        ]

        success = False
        for peer_id in targets:
            peer = self._latency_tracker.get_peer(peer_id)
            if peer is None or not peer.is_alive:
                continue
            try:
                import requests as _req
                resp = _req.post(
                    f"http://{peer.address}/p2p/activation",
                    data=activation_data,
                    headers={
                        "X-Key": key,
                        "X-Worker-ID": self.worker_id,
                        "X-Stage-ID": str(stage_id),
                        "X-Microbatch-ID": str(microbatch_id),
                    },
                    timeout=2,
                )
                if resp.status_code == 200:
                    success = True
            except Exception:
                pass

        return success

    def pull_activation(
        self,
        stage_id: int,
        microbatch_id: int,
        source_peer_ids: Optional[List[str]] = None,
        timeout_ms: float = 200.0,
    ) -> Optional[bytes]:
        """
        Pull activation data from previous pipeline stage peers.

        Args:
            stage_id: Our stage ID (we want activations FROM stage_id - 1).
            microbatch_id: Microbatch index.
            source_peer_ids: Specific peers to pull from.
            timeout_ms: Max wait time.

        Returns:
            Activation bytes if found, None otherwise.
        """
        if not self._running:
            return None

        key = f"act_{stage_id - 1}_{microbatch_id}"
        sources = source_peer_ids or [
            p.peer_id for p in self._latency_tracker.get_nearest_peers(k=3)
        ]

        for peer_id in sources:
            peer = self._latency_tracker.get_peer(peer_id)
            if peer is None or not peer.is_alive:
                continue
            try:
                import requests as _req
                resp = _req.get(
                    f"http://{peer.address}/p2p/activation",
                    params={"key": key},
                    timeout=timeout_ms / 1000.0 + 0.5,
                )
                if resp.status_code == 200 and resp.content:
                    return resp.content
            except Exception:
                pass

        return None

    def handle_incoming_activation(
        self,
        key: str,
        data: bytes,
    ) -> bool:
        """
        Handle an incoming activation blob from a peer.

        This should be called by the Flask handler when receiving
        POST /p2p/activation from a peer.

        Stores the data in a local buffer for the pipeline stage to consume.
        """
        if not hasattr(self, '_activation_store'):
            self._activation_store: Dict[str, bytes] = {}
            self._activation_store_lock = threading.Lock()

        with self._activation_store_lock:
            self._activation_store[key] = data
            # Limit store size
            if len(self._activation_store) > 200:
                oldest = sorted(self._activation_store.keys())[:100]
                for k in oldest:
                    self._activation_store.pop(k, None)

        return True

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        """
        Return comprehensive P2P bridge statistics.

        Combines metrics from the exchanger, elector, and latency tracker
        into a single dict suitable for Prometheus export or dashboard display.
        """
        exchanger_stats = self._exchanger.get_stats()
        elector_stats = self._elector.get_stats()

        alive_peers = self._latency_tracker.alive_count
        all_peers = self._latency_tracker.get_all_peers()

        # Compute average latency across alive peers.
        alive_latencies = [
            p.latency_ms for p in all_peers
            if p.is_alive and p.latency_ms < float("inf")
        ]
        avg_latency = (
            sum(alive_latencies) / len(alive_latencies)
            if alive_latencies else 0.0
        )

        uptime = time.monotonic() - self._start_time if self._running else 0.0

        return {
            # Bridge-level.
            "worker_id": self.worker_id,
            "running": self._running,
            "uptime_s": round(uptime, 1),
            "dht_available": self._dht_available,
            "hivemind_installed": HIVEMIND_AVAILABLE,
            "crypto_available": HAS_CRYPTO,
            # Peers.
            "peers_connected": alive_peers,
            "peers_total": len(all_peers),
            "avg_latency_ms": round(avg_latency, 2),
            # Gradient exchange.
            "gradients_published": exchanger_stats["gradients_published"],
            "gradients_pulled": exchanger_stats["gradients_pulled"],
            "gossip_rounds": exchanger_stats["gossip_rounds"],
            "avg_peers_per_round": exchanger_stats["avg_peers_per_round"],
            "total_bytes_sent": exchanger_stats["total_bytes_sent"],
            "total_bytes_received": exchanger_stats["total_bytes_received"],
            "gradient_store_entries": exchanger_stats["store_entries"],
            "encrypted": exchanger_stats["encrypted"],
            # Super-peers.
            "super_peer_count": elector_stats["super_peer_count"],
            "super_peer_ids": elector_stats["super_peer_ids"],
            "election_count": elector_stats["election_count"],
        }

    # ------------------------------------------------------------------
    # repr
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return (
            f"P2PGossipBridge("
            f"worker_id={self.worker_id!r}, "
            f"running={self._running}, "
            f"dht={self._dht_available}, "
            f"peers={self._latency_tracker.alive_count}, "
            f"k={self._k_peers})"
        )


# =========================================================================
# Factory function
# =========================================================================

def create_gossip_bridge(
    worker_id: Optional[str] = None,
    initial_peers: Optional[List[str]] = None,
    p2p_port: Optional[int] = None,
    k_peers: int = _DEFAULT_K_PEERS,
    encryption_key: Optional[bytes] = None,
    **kwargs: Any,
) -> P2PGossipBridge:
    """
    Factory function to create a P2PGossipBridge with sensible defaults.

    Reads environment variables when explicit arguments are not provided:
        ELYSIUM_WORKER_ID      -> worker_id
        ELYSIUM_INITIAL_PEERS  -> comma-separated peer addresses
        ELYSIUM_P2P_PORT       -> listen port
        ELYSIUM_ENCRYPTION_KEY -> hex-encoded encryption key

    Parameters
    ----------
    worker_id : str, optional
        Unique worker identifier. Generated if not provided.
    initial_peers : List[str], optional
        List of ``host:port`` strings for bootstrap peers.
    p2p_port : int, optional
        Port for P2P listen (default from env or 7654).
    k_peers : int
        Number of nearest peers for gossip averaging.
    encryption_key : bytes, optional
        Symmetric key for AEAD encryption of gradient blobs.

    Returns
    -------
    P2PGossipBridge
        Ready-to-start bridge instance.
    """
    if worker_id is None:
        worker_id = os.environ.get(
            "ELYSIUM_WORKER_ID",
            "w-" + uuid.uuid4().hex[:12],
        )

    if initial_peers is None:
        raw = os.environ.get("ELYSIUM_INITIAL_PEERS", "")
        initial_peers = [p.strip() for p in raw.split(",") if p.strip()]

    if p2p_port is None:
        p2p_port = int(os.environ.get("ELYSIUM_P2P_PORT", str(_DEFAULT_GOSSIP_PORT)))

    if encryption_key is None:
        key_hex = os.environ.get("ELYSIUM_ENCRYPTION_KEY")
        if key_hex:
            try:
                encryption_key = bytes.fromhex(key_hex)
            except ValueError:
                logger.warning(
                    "create_gossip_bridge: ELYSIUM_ENCRYPTION_KEY is not valid hex, "
                    "proceeding without encryption"
                )

    return P2PGossipBridge(
        worker_id=worker_id,
        initial_peers=initial_peers,
        p2p_port=p2p_port,
        k_peers=k_peers,
        encryption_key=encryption_key,
        **kwargs,
    )


# =========================================================================
# Module exports
# =========================================================================

__all__ = [
    "P2PGossipBridge",
    "GossipGradientExchanger",
    "SuperPeerElector",
    "PeerLatencyTracker",
    "PeerRecord",
    "GradientEntry",
    "create_gossip_bridge",
    "HIVEMIND_AVAILABLE",
]
