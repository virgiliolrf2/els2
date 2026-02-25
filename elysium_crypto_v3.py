"""
Elysium Crypto V3 - Zero-Overhead Adaptive Encryption

Extends V2 with:
    - AdaptiveAEADCipher: Auto-selects AES-256-GCM or ChaCha20-Poly1305 based on hardware
    - HardwareCapabilityDetector: AES-NI detection via benchmarking
    - PipelinedGradientEncryptor: Overlaps encryption with GPU→CPU transfers
    - RatchetingKeyChain: Forward secrecy via HKDF ratcheting
    - E2EChannelV3: Upgraded E2E channel using adaptive cipher
    - EncryptionPolicy: Mandatory encryption enforcement

Backward-compatible: re-exports all V2 classes.
"""

import os
import time
import struct
import secrets
import logging
import threading
from typing import Optional, Dict, List, Tuple, Any
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor, Future

# Re-export everything from V2
from elysium_crypto_v2 import (
    Ed25519Keypair,
    verify_signature_with_public,
    X25519Keypair,
    ChaCha20Cipher,
    derive_key_hkdf,
    derive_key_argon2,
    hash_blake3,
    hash_blake3_hex,
    AuthenticatedMessage,
    E2EChannel,
    generate_hardware_fingerprint,
)

# Cryptography imports
from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.exceptions import InvalidTag

logger = logging.getLogger(__name__)

# ======================= ALGORITHM IDS =======================

ALGO_AES_256_GCM = 0x01
ALGO_CHACHA20_POLY1305 = 0x02


# ======================= HARDWARE CAPABILITY DETECTION =======================

class HardwareCapabilityDetector:
    """
    Detects hardware cryptographic acceleration via benchmarking.
    AES-NI detection: encrypt 1MB with AES-256-GCM, if <2ms → AES-NI present.
    Result is cached at module level.
    """

    _instance = None
    _lock = threading.Lock()

    def __init__(self):
        self._has_aes_ni: Optional[bool] = None
        self._benchmark_time_ms: float = 0.0
        self._detect()

    @classmethod
    def get(cls) -> 'HardwareCapabilityDetector':
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def _detect(self):
        """Benchmark AES-256-GCM to detect AES-NI."""
        key = os.urandom(32)
        nonce = os.urandom(12)
        data = os.urandom(1024 * 1024)  # 1MB
        cipher = AESGCM(key)

        # Warm up
        cipher.encrypt(nonce, data[:1024], None)

        # Benchmark
        start = time.perf_counter()
        iterations = 3
        for i in range(iterations):
            n = os.urandom(12)
            cipher.encrypt(n, data, None)
        elapsed_ms = ((time.perf_counter() - start) / iterations) * 1000

        self._benchmark_time_ms = elapsed_ms
        # AES-NI can encrypt 1MB in <2ms easily (~10 GB/s)
        # Software AES is ~5-15ms for 1MB
        self._has_aes_ni = elapsed_ms < 2.0

        logger.info(
            f"[CRYPTO-V3] AES-256-GCM benchmark: {elapsed_ms:.2f}ms/MB → "
            f"AES-NI {'detected' if self._has_aes_ni else 'not detected'}"
        )

    @property
    def has_aes_ni(self) -> bool:
        return self._has_aes_ni

    @property
    def benchmark_ms(self) -> float:
        return self._benchmark_time_ms

    @property
    def recommended_algorithm(self) -> int:
        return ALGO_AES_256_GCM if self._has_aes_ni else ALGO_CHACHA20_POLY1305


# Probe once at import time
_hw_detector: Optional[HardwareCapabilityDetector] = None


def _get_hw_detector() -> HardwareCapabilityDetector:
    global _hw_detector
    if _hw_detector is None:
        _hw_detector = HardwareCapabilityDetector.get()
    return _hw_detector


# ======================= ADAPTIVE AEAD CIPHER =======================

class AdaptiveAEADCipher:
    """
    Auto-selects the fastest AEAD cipher based on hardware capabilities.

    - AES-256-GCM if AES-NI detected (~10 GB/s hardware-accelerated)
    - ChaCha20-Poly1305 otherwise (~3 GB/s, constant-time)

    Wire format: [1B algo_id][12B nonce][ciphertext + 16B tag]

    This enables heterogeneous swarm communication:
    - Node A (Intel w/ AES-NI) encrypts with AES-GCM → 0x01 header
    - Node B (ARM, no AES-NI) encrypts with ChaCha20 → 0x02 header
    - Both can decrypt each other's messages by reading the header byte
    """

    def __init__(self, key: bytes, force_algorithm: Optional[int] = None):
        if len(key) != 32:
            raise ValueError("Key must be 32 bytes")
        self.key = key
        self._aes_cipher = AESGCM(key)
        self._chacha_cipher = ChaCha20Poly1305(key)

        hw = _get_hw_detector()
        if force_algorithm is not None:
            self._preferred_algo = force_algorithm
        else:
            self._preferred_algo = hw.recommended_algorithm

    @classmethod
    def generate(cls) -> 'AdaptiveAEADCipher':
        return cls(os.urandom(32))

    @classmethod
    def from_key(cls, key: bytes) -> 'AdaptiveAEADCipher':
        return cls(key)

    def encrypt(self, plaintext: bytes, associated_data: bytes = None) -> bytes:
        """
        Encrypt with the locally-preferred algorithm.
        Returns: [1B algo_id][12B nonce][ciphertext + 16B tag]
        """
        nonce = os.urandom(12)
        algo = self._preferred_algo

        if algo == ALGO_AES_256_GCM:
            ct = self._aes_cipher.encrypt(nonce, plaintext, associated_data)
        else:
            ct = self._chacha_cipher.encrypt(nonce, plaintext, associated_data)

        return bytes([algo]) + nonce + ct

    def decrypt(self, encrypted: bytes, associated_data: bytes = None) -> bytes:
        """
        Decrypt data from any supported algorithm (reads header byte).
        Input: [1B algo_id][12B nonce][ciphertext + 16B tag]
        """
        if len(encrypted) < 29:  # 1 algo + 12 nonce + 16 tag minimum
            raise ValueError("Invalid ciphertext: too short")

        algo = encrypted[0]
        nonce = encrypted[1:13]
        ct = encrypted[13:]

        if algo == ALGO_AES_256_GCM:
            return self._aes_cipher.decrypt(nonce, ct, associated_data)
        elif algo == ALGO_CHACHA20_POLY1305:
            return self._chacha_cipher.decrypt(nonce, ct, associated_data)
        else:
            raise ValueError(f"Unknown algorithm ID: 0x{algo:02x}")

    @property
    def algorithm_name(self) -> str:
        if self._preferred_algo == ALGO_AES_256_GCM:
            return "AES-256-GCM"
        return "ChaCha20-Poly1305"


# ======================= RATCHETING KEY CHAIN =======================

class RatchetingKeyChain:
    """
    Forward-secrecy key chain using HKDF ratcheting.

    Each step key is derived from the previous key + fresh randomness.
    Compromise of step N key doesn't reveal step N-1 key.
    Only keeps the last `window_size` keys for retransmission.
    """

    def __init__(self, initial_key: bytes, window_size: int = 10):
        if len(initial_key) != 32:
            raise ValueError("Initial key must be 32 bytes")
        self._current_key = initial_key
        self._step = 0
        self._window_size = window_size
        self._key_history: Dict[int, bytes] = {0: initial_key}
        self._lock = threading.Lock()

    def advance(self) -> Tuple[int, bytes]:
        """
        Advance to next step key.
        Returns (step_number, new_key).
        """
        with self._lock:
            fresh = os.urandom(32)
            new_key = derive_key_hkdf(
                master_secret=self._current_key + fresh,
                salt=struct.pack('>Q', self._step + 1),
                info=b"elysium-ratchet-v3"
            )

            self._step += 1
            self._current_key = new_key
            self._key_history[self._step] = new_key

            # Prune old keys outside window
            min_step = self._step - self._window_size
            stale = [s for s in self._key_history if s < min_step]
            for s in stale:
                # Zero out old key before removing
                self._key_history[s] = b'\x00' * 32
                del self._key_history[s]

            return self._step, new_key

    def get_key(self, step: Optional[int] = None) -> bytes:
        """Get key for a specific step (or current)."""
        with self._lock:
            if step is None:
                return self._current_key
            if step not in self._key_history:
                raise KeyError(f"Key for step {step} not in window "
                               f"(current={self._step}, window={self._window_size})")
            return self._key_history[step]

    def get_cipher(self, step: Optional[int] = None) -> AdaptiveAEADCipher:
        """Get an AdaptiveAEADCipher for the given step."""
        return AdaptiveAEADCipher(self.get_key(step))

    @property
    def current_step(self) -> int:
        return self._step


# ======================= PIPELINED GRADIENT ENCRYPTOR =======================

@dataclass
class EncryptedLayer:
    """Result of encrypting a single layer's gradients."""
    name: str
    encrypted_data: bytes
    step: int
    original_size: int
    compressed_size: int


class PipelinedGradientEncryptor:
    """
    Zero-latency gradient encryption via pipelining.

    As each layer's gradients arrive on CPU from GPU, they are immediately
    compressed and encrypted in a thread pool while the next layer is still
    transferring. Net additional latency: ~0ms (hidden behind PCIe transfers).

    Typical: 8MB compressed gradient × AES-NI = 0.8ms encryption,
    overlapped with 50-100ms PCIe transfer.
    """

    def __init__(self, cipher: AdaptiveAEADCipher, max_workers: int = 4,
                 compressor=None):
        self._cipher = cipher
        self._pool = ThreadPoolExecutor(max_workers=max_workers,
                                        thread_name_prefix="grad-encrypt")
        self._pending: Dict[str, Future] = {}
        self._compressor = compressor  # optional zlib/lz4
        self._lock = threading.Lock()

    def submit_layer(self, name: str, gradient_bytes: bytes, step: int) -> None:
        """
        Submit a layer's gradient for async compression + encryption.
        Call this as soon as the gradient arrives on CPU.
        """
        future = self._pool.submit(self._process_layer, name, gradient_bytes, step)
        with self._lock:
            self._pending[name] = future

    def _process_layer(self, name: str, gradient_bytes: bytes,
                       step: int) -> EncryptedLayer:
        """Compress then encrypt a single layer."""
        import zlib
        original_size = len(gradient_bytes)

        # Compress first (compress-then-encrypt)
        compressed = zlib.compress(gradient_bytes, level=1)
        compressed_size = len(compressed)

        # Encrypt with step as associated data (authenticated but not encrypted)
        aad = struct.pack('>Q', step) + name.encode('utf-8')[:64]
        encrypted = self._cipher.encrypt(compressed, aad)

        return EncryptedLayer(
            name=name,
            encrypted_data=encrypted,
            step=step,
            original_size=original_size,
            compressed_size=compressed_size,
        )

    def collect_all(self, timeout: float = 30.0) -> List[EncryptedLayer]:
        """
        Gather all encrypted layers. Blocks until all futures complete.
        Returns list of EncryptedLayer results.
        """
        with self._lock:
            pending = dict(self._pending)
            self._pending.clear()

        results = []
        for name, future in pending.items():
            try:
                result = future.result(timeout=timeout)
                results.append(result)
            except Exception as e:
                logger.error(f"[CRYPTO-V3] Layer {name} encryption failed: {e}")
                raise

        return results

    def decrypt_layer(self, encrypted_layer: EncryptedLayer) -> bytes:
        """Decrypt and decompress a layer."""
        import zlib
        aad = (struct.pack('>Q', encrypted_layer.step) +
               encrypted_layer.name.encode('utf-8')[:64])
        compressed = self._cipher.decrypt(encrypted_layer.encrypted_data, aad)
        return zlib.decompress(compressed)

    def shutdown(self):
        """Shutdown the thread pool."""
        self._pool.shutdown(wait=False)


# ======================= E2E CHANNEL V3 =======================

class E2EChannelV3:
    """
    Extended E2E channel using AdaptiveAEADCipher for better performance
    on AES-NI hardware. Same interface as E2EChannel.
    """

    def __init__(self, shared_secret: bytes, channel_id: str):
        send_key = derive_key_hkdf(shared_secret, channel_id.encode(), b"send-v3")
        recv_key = derive_key_hkdf(shared_secret, channel_id.encode(), b"recv-v3")

        self.send_cipher = AdaptiveAEADCipher(send_key)
        self.recv_cipher = AdaptiveAEADCipher(recv_key)

        self.send_key = send_key
        self.recv_key = recv_key
        self.send_counter = 0
        self.recv_counter = 0

    @classmethod
    def establish(cls, our_keypair: X25519Keypair,
                  their_public: bytes, channel_id: str,
                  is_initiator: bool) -> 'E2EChannelV3':
        """Establish E2E channel using X25519 key exchange."""
        shared_secret = our_keypair.exchange(their_public)
        channel = cls(shared_secret, channel_id)

        if not is_initiator:
            channel.send_key, channel.recv_key = channel.recv_key, channel.send_key
            channel.send_cipher, channel.recv_cipher = channel.recv_cipher, channel.send_cipher

        return channel

    def encrypt(self, plaintext: bytes) -> bytes:
        """Encrypt message with sequence number for replay protection."""
        self.send_counter += 1
        aad = self.send_counter.to_bytes(8, 'big')
        return aad + self.send_cipher.encrypt(plaintext, aad)

    def decrypt(self, encrypted: bytes) -> bytes:
        """Decrypt message and verify sequence number."""
        if len(encrypted) < 8:
            raise ValueError("Invalid message: too short")

        aad = encrypted[:8]
        seq = int.from_bytes(aad, 'big')

        if seq <= self.recv_counter:
            raise ValueError(f"Replay detected: seq={seq}, expected>{self.recv_counter}")

        self.recv_counter = seq
        return self.recv_cipher.decrypt(encrypted[8:], aad)


# ======================= ENCRYPTION POLICY =======================

class EncryptionPolicy:
    """
    Mandatory encryption enforcement.
    ALL data must be encrypted. No privacy_level gating for encryption.
    privacy_level only controls differential privacy + secure memory.
    """

    # Valid algorithm headers
    _VALID_HEADERS = {ALGO_AES_256_GCM, ALGO_CHACHA20_POLY1305}

    @classmethod
    def validate_outbound(cls, data: bytes) -> bool:
        """
        Validate that outbound data is properly encrypted.
        Checks for valid encryption header byte.
        Returns True if valid, raises ValueError if not.
        """
        if not data or len(data) < 29:
            raise ValueError(
                "EncryptionPolicy violation: data too short to be encrypted "
                f"(got {len(data) if data else 0} bytes, need >=29)"
            )

        algo_id = data[0]
        if algo_id not in cls._VALID_HEADERS:
            raise ValueError(
                f"EncryptionPolicy violation: invalid encryption header 0x{algo_id:02x}. "
                f"Data appears unencrypted."
            )

        return True

    @classmethod
    def is_encrypted(cls, data: bytes) -> bool:
        """Check if data appears to be encrypted (non-raising version)."""
        if not data or len(data) < 29:
            return False
        return data[0] in cls._VALID_HEADERS


# ======================= EXPORTS =======================

__all__ = [
    # V2 re-exports
    'Ed25519Keypair',
    'verify_signature_with_public',
    'X25519Keypair',
    'ChaCha20Cipher',
    'derive_key_hkdf',
    'derive_key_argon2',
    'hash_blake3',
    'hash_blake3_hex',
    'AuthenticatedMessage',
    'E2EChannel',
    'generate_hardware_fingerprint',

    # V3 new classes
    'HardwareCapabilityDetector',
    'AdaptiveAEADCipher',
    'RatchetingKeyChain',
    'PipelinedGradientEncryptor',
    'EncryptedLayer',
    'E2EChannelV3',
    'EncryptionPolicy',

    # Constants
    'ALGO_AES_256_GCM',
    'ALGO_CHACHA20_POLY1305',
]
