"""
Elysium Crypto V2 - Modern Cryptographic Primitives
Enterprise-grade security with state-of-the-art algorithms.

Algorithms:
    - Signatures: Ed25519 (faster than ECDSA, no timing attacks)
    - Key Exchange: X25519 (modern ECDH)
    - Encryption: ChaCha20-Poly1305 (AEAD, fast on consumer CPUs)
    - Hashing: BLAKE3 (4x faster than SHA-256)
    - Key Derivation: Argon2id (GPU/ASIC resistant)

All operations are constant-time to prevent timing attacks.
"""

import os
import base64
import hashlib
import secrets
import time
from typing import Optional, Tuple, Dict
from dataclasses import dataclass

# Cryptography imports
from cryptography.hazmat.primitives.asymmetric import x25519, ed25519
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.exceptions import InvalidTag, InvalidSignature

# Optional: Argon2 for key derivation
try:
    from argon2 import PasswordHasher
    from argon2.low_level import hash_secret_raw, Type
    HAS_ARGON2 = True
except ImportError:
    HAS_ARGON2 = False

# Optional: BLAKE3 for fast hashing
try:
    import blake3
    HAS_BLAKE3 = True
except ImportError:
    HAS_BLAKE3 = False


# ======================= ED25519 SIGNATURES =======================

class Ed25519Keypair:
    """Ed25519 signing keypair - faster and more secure than ECDSA."""
    
    def __init__(self, private_key: Optional[ed25519.Ed25519PrivateKey] = None):
        if private_key:
            self.private_key = private_key
        else:
            self.private_key = ed25519.Ed25519PrivateKey.generate()
        
        self.public_key = self.private_key.public_key()
    
    @classmethod
    def generate(cls) -> 'Ed25519Keypair':
        """Generate new keypair."""
        return cls()
    
    @classmethod
    def from_private_bytes(cls, private_bytes: bytes) -> 'Ed25519Keypair':
        """Load from raw private key bytes (32 bytes)."""
        private_key = ed25519.Ed25519PrivateKey.from_private_bytes(private_bytes)
        return cls(private_key)
    
    @classmethod
    def from_pem(cls, pem_data: bytes, password: Optional[bytes] = None) -> 'Ed25519Keypair':
        """Load from PEM file."""
        private_key = serialization.load_pem_private_key(pem_data, password=password)
        return cls(private_key)
    
    def sign(self, message: bytes) -> bytes:
        """Sign a message. Returns 64-byte signature."""
        return self.private_key.sign(message)
    
    def verify(self, message: bytes, signature: bytes) -> bool:
        """Verify a signature."""
        try:
            self.public_key.verify(signature, message)
            return True
        except InvalidSignature:
            return False
    
    def get_private_bytes(self) -> bytes:
        """Get raw private key bytes (32 bytes)."""
        return self.private_key.private_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PrivateFormat.Raw,
            encryption_algorithm=serialization.NoEncryption()
        )
    
    def get_public_bytes(self) -> bytes:
        """Get raw public key bytes (32 bytes)."""
        return self.public_key.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw
        )
    
    def get_public_pem(self) -> bytes:
        """Get public key as PEM."""
        return self.public_key.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo
        )
    
    def save_private(self, path: str, password: Optional[bytes] = None):
        """Save private key to PEM file."""
        encryption = (
            serialization.BestAvailableEncryption(password)
            if password else serialization.NoEncryption()
        )
        pem = self.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=encryption
        )
        with open(path, 'wb') as f:
            f.write(pem)


def verify_signature_with_public(public_bytes: bytes, message: bytes, signature: bytes) -> bool:
    """Verify signature using raw public key bytes."""
    try:
        public_key = ed25519.Ed25519PublicKey.from_public_bytes(public_bytes)
        public_key.verify(signature, message)
        return True
    except (InvalidSignature, ValueError):
        return False


# ======================= X25519 KEY EXCHANGE =======================

class X25519Keypair:
    """X25519 key exchange - for establishing shared secrets."""
    
    def __init__(self, private_key: Optional[x25519.X25519PrivateKey] = None):
        if private_key:
            self.private_key = private_key
        else:
            self.private_key = x25519.X25519PrivateKey.generate()
        
        self.public_key = self.private_key.public_key()
    
    @classmethod
    def generate(cls) -> 'X25519Keypair':
        return cls()
    
    @classmethod
    def from_private_bytes(cls, private_bytes: bytes) -> 'X25519Keypair':
        private_key = x25519.X25519PrivateKey.from_private_bytes(private_bytes)
        return cls(private_key)
    
    def exchange(self, peer_public_bytes: bytes) -> bytes:
        """Perform key exchange with peer's public key. Returns 32-byte shared secret."""
        peer_public = x25519.X25519PublicKey.from_public_bytes(peer_public_bytes)
        return self.private_key.exchange(peer_public)
    
    def get_public_bytes(self) -> bytes:
        """Get raw public key bytes (32 bytes)."""
        return self.public_key.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw
        )
    
    def get_private_bytes(self) -> bytes:
        """Get raw private key bytes (32 bytes)."""
        return self.private_key.private_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PrivateFormat.Raw,
            encryption_algorithm=serialization.NoEncryption()
        )


# ======================= CHACHA20-POLY1305 ENCRYPTION =======================

class ChaCha20Cipher:
    """
    ChaCha20-Poly1305 AEAD encryption.
    Faster than AES on CPUs without AES-NI (common in consumer hardware).
    """
    
    def __init__(self, key: bytes):
        """Initialize with 32-byte key."""
        if len(key) != 32:
            raise ValueError("Key must be 32 bytes")
        self.cipher = ChaCha20Poly1305(key)
        self.key = key
    
    @classmethod
    def generate(cls) -> 'ChaCha20Cipher':
        """Generate cipher with random key."""
        return cls(os.urandom(32))
    
    @classmethod
    def from_b64(cls, b64_key: str) -> 'ChaCha20Cipher':
        """Create from base64-encoded key."""
        return cls(base64.b64decode(b64_key))
    
    def encrypt(self, plaintext: bytes, associated_data: bytes = None) -> bytes:
        """
        Encrypt data with optional associated data (authenticated but not encrypted).
        Returns: nonce (12 bytes) + ciphertext + tag (16 bytes)
        """
        nonce = os.urandom(12)
        ciphertext = self.cipher.encrypt(nonce, plaintext, associated_data)
        return nonce + ciphertext
    
    def decrypt(self, encrypted: bytes, associated_data: bytes = None) -> bytes:
        """
        Decrypt data. Input format: nonce (12 bytes) + ciphertext + tag.
        Raises InvalidTag if authentication fails.
        """
        if len(encrypted) < 28:  # 12 nonce + 16 tag minimum
            raise ValueError("Invalid ciphertext length")
        
        nonce = encrypted[:12]
        ciphertext = encrypted[12:]
        return self.cipher.decrypt(nonce, ciphertext, associated_data)
    
    def get_key_b64(self) -> str:
        """Get key as base64 string."""
        return base64.b64encode(self.key).decode('utf-8')


# ======================= KEY DERIVATION =======================

def derive_key_hkdf(master_secret: bytes, salt: bytes, info: bytes, length: int = 32) -> bytes:
    """
    Derive key using HKDF (HMAC-based Key Derivation Function).
    Fast, suitable for deriving multiple keys from one master.
    """
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=length,
        salt=salt,
        info=info,
    )
    return hkdf.derive(master_secret)


def derive_key_argon2(password: str, salt: bytes = None, 
                      time_cost: int = 3, memory_cost: int = 65536) -> Tuple[bytes, bytes]:
    """
    Derive key using Argon2id (password hashing).
    Slow, GPU-resistant, suitable for deriving from passwords.
    
    Returns: (derived_key, salt)
    """
    if salt is None:
        salt = os.urandom(16)
    
    if HAS_ARGON2:
        key = hash_secret_raw(
            secret=password.encode('utf-8'),
            salt=salt,
            time_cost=time_cost,
            memory_cost=memory_cost,
            parallelism=4,
            hash_len=32,
            type=Type.ID
        )
    else:
        # Fallback to PBKDF2 if Argon2 not available
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=600000,  # OWASP recommended
        )
        key = kdf.derive(password.encode('utf-8'))
    
    return key, salt


# ======================= HASHING =======================

def hash_blake3(data: bytes) -> bytes:
    """
    BLAKE3 hash - 4x faster than SHA-256.
    Returns 32-byte hash.
    """
    if HAS_BLAKE3:
        return blake3.blake3(data).digest()
    else:
        # Fallback to BLAKE2b
        return hashlib.blake2b(data, digest_size=32).digest()


def hash_blake3_hex(data: bytes) -> str:
    """BLAKE3 hash as hex string."""
    return hash_blake3(data).hex()


# ======================= MESSAGE AUTHENTICATION =======================

@dataclass
class AuthenticatedMessage:
    """Message with authentication and replay protection."""
    payload: bytes
    timestamp: int
    nonce: bytes
    signature: bytes
    sender_id: str
    
    def to_bytes(self) -> bytes:
        """Serialize for transmission."""
        import struct
        sender_bytes = self.sender_id.encode('utf-8')
        
        header = struct.pack(
            f'>Q16s{len(sender_bytes)}s',
            self.timestamp,
            self.nonce,
            sender_bytes
        )
        return header + self.signature + self.payload
    
    @classmethod
    def create(cls, payload: bytes, sender_id: str, signing_key: Ed25519Keypair) -> 'AuthenticatedMessage':
        """Create authenticated message."""
        timestamp = int(time.time() * 1000)
        nonce = os.urandom(16)
        
        # Sign: timestamp + nonce + sender_id + payload
        message_to_sign = (
            timestamp.to_bytes(8, 'big') +
            nonce +
            sender_id.encode('utf-8') +
            payload
        )
        signature = signing_key.sign(message_to_sign)
        
        return cls(
            payload=payload,
            timestamp=timestamp,
            nonce=nonce,
            signature=signature,
            sender_id=sender_id
        )
    
    def verify(self, public_key: bytes, max_age_ms: int = 60000) -> bool:
        """Verify message authenticity and freshness."""
        # Check timestamp (replay protection)
        now = int(time.time() * 1000)
        if abs(now - self.timestamp) > max_age_ms:
            return False
        
        # Verify signature
        message_to_sign = (
            self.timestamp.to_bytes(8, 'big') +
            self.nonce +
            self.sender_id.encode('utf-8') +
            self.payload
        )
        return verify_signature_with_public(public_key, message_to_sign, self.signature)


# ======================= E2E ENCRYPTION CHANNEL =======================

class E2EChannel:
    """
    End-to-end encrypted channel between two parties.
    Uses X25519 for key exchange, ChaCha20-Poly1305 for encryption.
    """
    
    def __init__(self, shared_secret: bytes, channel_id: str):
        # Derive separate keys for each direction
        self.send_key = derive_key_hkdf(shared_secret, channel_id.encode(), b"send")
        self.recv_key = derive_key_hkdf(shared_secret, channel_id.encode(), b"recv")
        
        self.send_cipher = ChaCha20Cipher(self.send_key)
        self.recv_cipher = ChaCha20Cipher(self.recv_key)
        
        self.send_counter = 0
        self.recv_counter = 0
    
    @classmethod
    def establish(cls, our_keypair: X25519Keypair, 
                  their_public: bytes, channel_id: str,
                  is_initiator: bool) -> 'E2EChannel':
        """Establish E2E channel using X25519 key exchange."""
        shared_secret = our_keypair.exchange(their_public)
        
        channel = cls(shared_secret, channel_id)
        
        # Swap keys based on role (both sides derive same keys)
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
            raise ValueError("Invalid message")
        
        aad = encrypted[:8]
        seq = int.from_bytes(aad, 'big')
        
        # Verify sequence (prevent replay)
        if seq <= self.recv_counter:
            raise ValueError("Replay detected")
        
        self.recv_counter = seq
        return self.recv_cipher.decrypt(encrypted[8:], aad)


# ======================= HARDWARE FINGERPRINT =======================

def generate_hardware_fingerprint() -> str:
    """Generate unique hardware fingerprint for node identity."""
    import platform
    import uuid
    
    components = [
        platform.node(),
        platform.machine(),
        platform.processor(),
        str(uuid.getnode()),  # MAC address
    ]
    
    # Add GPU IDs if available
    try:
        import subprocess
        result = subprocess.run(
            ['nvidia-smi', '--query-gpu=uuid', '--format=csv,noheader'],
            capture_output=True, text=True, timeout=5
        )
        if result.returncode == 0:
            components.extend(result.stdout.strip().split('\n'))
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        pass
    
    combined = "|".join(components)
    return hash_blake3_hex(combined.encode())[:32]


# ======================= EXPORTS =======================

__all__ = [
    # Signing
    'Ed25519Keypair',
    'verify_signature_with_public',
    
    # Key exchange
    'X25519Keypair',
    
    # Encryption
    'ChaCha20Cipher',
    
    # Key derivation
    'derive_key_hkdf',
    'derive_key_argon2',
    
    # Hashing
    'hash_blake3',
    'hash_blake3_hex',
    
    # High-level
    'AuthenticatedMessage',
    'E2EChannel',
    
    # Utilities
    'generate_hardware_fingerprint',
]
