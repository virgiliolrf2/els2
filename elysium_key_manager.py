"""
Elysium Key Manager - Centralized Key Management
Handles key derivation, rotation, distribution, and lifecycle.

Features:
    - Hierarchical key derivation (Master → Job → Component)
    - Automatic key rotation
    - Secure key distribution
    - Key escrow and recovery
"""

import os
import time
import json
import threading
import hashlib
import secrets
from pathlib import Path
from typing import Optional, Dict, List, Tuple, Callable
from dataclasses import dataclass, asdict, field
from collections import OrderedDict
from datetime import datetime, timedelta

try:
    from elysium_crypto_v2 import (
        Ed25519Keypair, X25519Keypair, ChaCha20Cipher,
        derive_key_hkdf, derive_key_argon2, hash_blake3
    )
    HAS_CRYPTO_V2 = True
except ImportError:
    HAS_CRYPTO_V2 = False
    print("[KEY-MANAGER] ⚠️ elysium_crypto_v2 not available")


@dataclass
class KeyMetadata:
    """Metadata for a managed key."""
    key_id: str
    key_type: str  # "master", "job", "gradient", "checkpoint", "identity"
    created_at: float
    expires_at: float
    rotation_count: int = 0
    parent_key_id: Optional[str] = None
    job_id: Optional[str] = None
    is_active: bool = True
    
    def is_expired(self) -> bool:
        return time.time() > self.expires_at
    
    def to_dict(self) -> Dict:
        return asdict(self)
    
    @classmethod
    def from_dict(cls, d: Dict) -> 'KeyMetadata':
        return cls(**d)


@dataclass
class KeyRotationPolicy:
    """Policy for key rotation."""
    interval_seconds: float
    max_uses: int = 0  # 0 = unlimited
    on_job_complete: bool = True
    
    @classmethod
    def for_job(cls) -> 'KeyRotationPolicy':
        """Per-job keys: rotate on completion."""
        return cls(interval_seconds=0, on_job_complete=True)
    
    @classmethod
    def for_gradient(cls) -> 'KeyRotationPolicy':
        """Gradient keys: rotate every 1000 steps or 1 hour."""
        return cls(interval_seconds=3600, max_uses=1000)
    
    @classmethod
    def for_identity(cls) -> 'KeyRotationPolicy':
        """Identity keys: rotate every 24 hours."""
        return cls(interval_seconds=86400)
    
    @classmethod
    def for_master(cls) -> 'KeyRotationPolicy':
        """Master keys: rotate every 30 days."""
        return cls(interval_seconds=30 * 86400)


class KeyDerivationTree:
    """
    Hierarchical key derivation tree.
    
    Structure:
        Master Key
        ├── Identity Key (Ed25519 signing)
        ├── Exchange Key (X25519)
        └── Job Key (per job)
            ├── Gradient Key
            ├── Checkpoint Key
            └── Model Key
    """
    
    def __init__(self, master_secret: bytes):
        self.master_secret = master_secret
        
        # Cache derived keys
        self._key_cache: Dict[str, bytes] = {}
        self._lock = threading.Lock()
    
    def derive(self, path: List[str], length: int = 32) -> bytes:
        """
        Derive key at given path.
        
        Example: derive(["job:abc123", "gradient", "epoch:5"])
        """
        cache_key = "/".join(path)
        
        with self._lock:
            if cache_key in self._key_cache:
                return self._key_cache[cache_key]
        
        # Derive through path
        current = self.master_secret
        for component in path:
            current = derive_key_hkdf(
                master_secret=current,
                salt=component.encode('utf-8'),
                info=b"elysium-key-tree",
                length=length
            )
        
        with self._lock:
            self._key_cache[cache_key] = current
        
        return current
    
    def derive_job_key(self, job_id: str) -> bytes:
        """Derive key for a specific job."""
        return self.derive(["job", job_id])
    
    def derive_gradient_key(self, job_id: str, epoch: int = 0) -> bytes:
        """Derive key for gradient encryption."""
        return self.derive(["job", job_id, "gradient", f"epoch:{epoch // 1000}"])
    
    def derive_checkpoint_key(self, job_id: str) -> bytes:
        """Derive key for checkpoint encryption."""
        return self.derive(["job", job_id, "checkpoint"])
    
    def derive_identity_keypair(self) -> 'Ed25519Keypair':
        """Derive Ed25519 identity keypair."""
        seed = self.derive(["identity", "signing"])
        return Ed25519Keypair.from_private_bytes(seed)
    
    def derive_exchange_keypair(self) -> 'X25519Keypair':
        """Derive X25519 key exchange keypair."""
        seed = self.derive(["identity", "exchange"])
        return X25519Keypair.from_private_bytes(seed)
    
    def clear_cache(self, prefix: str = None):
        """Clear cached keys, optionally by prefix."""
        with self._lock:
            if prefix:
                to_remove = [k for k in self._key_cache if k.startswith(prefix)]
                for k in to_remove:
                    del self._key_cache[k]
            else:
                self._key_cache.clear()


class KeyManager:
    """
    Central key management service.
    Handles key lifecycle, rotation, and distribution.
    """
    
    DEFAULT_POLICIES = {
        "master": KeyRotationPolicy.for_master(),
        "identity": KeyRotationPolicy.for_identity(),
        "job": KeyRotationPolicy.for_job(),
        "gradient": KeyRotationPolicy.for_gradient(),
        "checkpoint": KeyRotationPolicy.for_job(),
    }
    
    def __init__(self, master_secret: bytes = None, 
                 storage_path: str = None,
                 policies: Dict[str, KeyRotationPolicy] = None):
        
        # Generate or load master secret
        if master_secret:
            self.master_secret = master_secret
        else:
            self.master_secret = self._load_or_generate_master()
        
        self.storage_path = Path(storage_path) if storage_path else Path.home() / ".elysium" / "keys"
        self.storage_path.mkdir(parents=True, exist_ok=True)
        
        self.policies = {**self.DEFAULT_POLICIES, **(policies or {})}
        
        # Key derivation tree
        self.tree = KeyDerivationTree(self.master_secret)
        
        # Active keys registry
        self._keys: Dict[str, Tuple[bytes, KeyMetadata]] = {}
        self._lock = threading.Lock()
        
        # Usage counters for rotation triggers
        self._usage_counts: Dict[str, int] = {}
        
        # Rotation callbacks
        self._rotation_callbacks: List[Callable[[str, bytes, bytes], None]] = []
        
        # Stats
        self.stats = {
            "keys_generated": 0,
            "keys_rotated": 0,
            "derivations": 0
        }
        
        # Start rotation monitor
        self._running = True
        threading.Thread(target=self._rotation_monitor, daemon=True).start()
    
    def _load_or_generate_master(self) -> bytes:
        """Load master secret from secure storage or generate new.

        Supports encrypted-at-rest storage:
        - Windows: DPAPI (CryptProtectData)
        - Linux/other: hardware fingerprint + Argon2id derived key
        - Automatic migration from plaintext on first run
        """
        key_path = Path.home() / ".elysium" / "master.key"
        enc_path = Path.home() / ".elysium" / "master.key.enc"

        # 1. Try encrypted file first
        if enc_path.exists():
            try:
                master = self._decrypt_master_key(enc_path)
                print("[KEY-MANAGER] Master key loaded (encrypted at rest)")
                return master
            except Exception as e:
                print(f"[KEY-MANAGER] ⚠️ Failed to decrypt master key: {e}")

        # 2. Try plaintext file (and migrate)
        if key_path.exists():
            master = key_path.read_bytes()
            # Migrate: encrypt at rest and remove plaintext
            try:
                self._encrypt_master_key(master, enc_path)
                key_path.unlink()
                print("[KEY-MANAGER] Master key migrated to encrypted storage")
            except Exception as e:
                print(f"[KEY-MANAGER] ⚠️ Migration to encrypted storage failed: {e}")
                # Keep plaintext as fallback
            return master

        # 3. Generate new master secret
        master = secrets.token_bytes(32)
        key_path.parent.mkdir(parents=True, exist_ok=True)

        # Try to save encrypted
        try:
            self._encrypt_master_key(master, enc_path)
            print("[KEY-MANAGER] New master key generated (encrypted at rest)")
        except Exception:
            # Fallback: save plaintext
            key_path.write_bytes(master)
            try:
                os.chmod(key_path, 0o600)
            except OSError:
                pass
            print("[KEY-MANAGER] New master key generated (plaintext)")

        return master

    @staticmethod
    def _encrypt_master_key(master: bytes, enc_path: Path):
        """Encrypt master key at rest using platform-specific method."""
        import platform as _plat

        if _plat.system() == "Windows":
            try:
                import ctypes
                import ctypes.wintypes

                class DATA_BLOB(ctypes.Structure):
                    _fields_ = [
                        ("cbData", ctypes.wintypes.DWORD),
                        ("pbData", ctypes.POINTER(ctypes.c_char)),
                    ]

                _crypt32 = ctypes.windll.crypt32
                input_blob = DATA_BLOB()
                input_blob.cbData = len(master)
                input_blob.pbData = ctypes.cast(
                    ctypes.create_string_buffer(master, len(master)),
                    ctypes.POINTER(ctypes.c_char)
                )
                output_blob = DATA_BLOB()

                if _crypt32.CryptProtectData(
                    ctypes.byref(input_blob), "ElysiumMasterKey",
                    None, None, None, 0, ctypes.byref(output_blob)
                ):
                    encrypted = ctypes.string_at(
                        output_blob.pbData, output_blob.cbData
                    )
                    enc_path.parent.mkdir(parents=True, exist_ok=True)
                    enc_path.write_bytes(b'DPAPI:' + encrypted)
                    ctypes.windll.kernel32.LocalFree(output_blob.pbData)
                    return
            except Exception:
                pass

        # Fallback: hardware fingerprint + Argon2id
        from elysium_crypto_v2 import generate_hardware_fingerprint, derive_key_argon2
        from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

        hw_fp = generate_hardware_fingerprint()
        key, salt = derive_key_argon2(hw_fp, time_cost=2, memory_cost=32768)
        cipher = ChaCha20Poly1305(key)
        nonce = os.urandom(12)
        encrypted = cipher.encrypt(nonce, master, None)

        enc_path.parent.mkdir(parents=True, exist_ok=True)
        enc_path.write_bytes(b'HW:' + salt + nonce + encrypted)

    @staticmethod
    def _decrypt_master_key(enc_path: Path) -> bytes:
        """Decrypt master key from encrypted file."""
        data = enc_path.read_bytes()

        if data.startswith(b'DPAPI:'):
            import ctypes
            import ctypes.wintypes

            class DATA_BLOB(ctypes.Structure):
                _fields_ = [
                    ("cbData", ctypes.wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char)),
                ]

            _crypt32 = ctypes.windll.crypt32
            encrypted = data[6:]

            input_blob = DATA_BLOB()
            input_blob.cbData = len(encrypted)
            input_blob.pbData = ctypes.cast(
                ctypes.create_string_buffer(encrypted, len(encrypted)),
                ctypes.POINTER(ctypes.c_char)
            )
            output_blob = DATA_BLOB()

            if _crypt32.CryptUnprotectData(
                ctypes.byref(input_blob), None, None, None, None, 0,
                ctypes.byref(output_blob)
            ):
                result = ctypes.string_at(
                    output_blob.pbData, output_blob.cbData
                )
                ctypes.windll.kernel32.LocalFree(output_blob.pbData)
                return result

            raise RuntimeError("DPAPI decryption failed")

        elif data.startswith(b'HW:'):
            from elysium_crypto_v2 import generate_hardware_fingerprint, derive_key_argon2
            from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

            payload = data[3:]
            salt = payload[:16]
            nonce = payload[16:28]
            encrypted = payload[28:]

            hw_fp = generate_hardware_fingerprint()
            key, _ = derive_key_argon2(hw_fp, salt=salt, time_cost=2, memory_cost=32768)
            cipher = ChaCha20Poly1305(key)
            return cipher.decrypt(nonce, encrypted, None)

        raise ValueError(f"Unknown encryption format in {enc_path}")
    
    def get_key(self, key_type: str, job_id: str = None, 
                epoch: int = 0) -> Tuple[str, bytes]:
        """
        Get key for specified purpose.
        Creates if doesn't exist, rotates if needed.
        
        Returns: (key_id, key_bytes)
        """
        key_id = self._make_key_id(key_type, job_id, epoch)
        
        with self._lock:
            if key_id in self._keys:
                key, metadata = self._keys[key_id]
                
                # Check if rotation needed
                if self._needs_rotation(key_id, metadata):
                    return self._rotate_key(key_id)
                
                # Increment usage
                self._usage_counts[key_id] = self._usage_counts.get(key_id, 0) + 1
                
                return key_id, key
        
        # Create new key
        return self._create_key(key_type, job_id, epoch)
    
    def _make_key_id(self, key_type: str, job_id: str = None, epoch: int = 0) -> str:
        """Generate unique key ID."""
        parts = [key_type]
        if job_id:
            parts.append(job_id[:16])
        if key_type == "gradient":
            parts.append(f"e{epoch // 1000}")
        return ":".join(parts)
    
    def _create_key(self, key_type: str, job_id: str = None,
                   epoch: int = 0) -> Tuple[str, bytes]:
        """Create a new key."""
        key_id = self._make_key_id(key_type, job_id, epoch)
        policy = self.policies.get(key_type, KeyRotationPolicy.for_job())
        
        # Derive key - use STABLE paths, not time.time()
        if key_type == "gradient" and job_id:
            key = self.tree.derive_gradient_key(job_id, epoch)
        elif key_type == "checkpoint" and job_id:
            key = self.tree.derive_checkpoint_key(job_id)
        elif key_type == "job" and job_id:
            key = self.tree.derive_job_key(job_id)
        else:
            # For generic types, use key_id as stable path
            key = self.tree.derive([key_type, key_id])
        
        # Create metadata
        metadata = KeyMetadata(
            key_id=key_id,
            key_type=key_type,
            created_at=time.time(),
            expires_at=time.time() + policy.interval_seconds if policy.interval_seconds else float('inf'),
            job_id=job_id
        )
        
        with self._lock:
            self._keys[key_id] = (key, metadata)
            self._usage_counts[key_id] = 0
            self.stats["keys_generated"] += 1
        
        return key_id, key
    
    def _needs_rotation(self, key_id: str, metadata: KeyMetadata) -> bool:
        """Check if key needs rotation."""
        if metadata.is_expired():
            return True
        
        policy = self.policies.get(metadata.key_type)
        if policy and policy.max_uses > 0:
            usage = self._usage_counts.get(key_id, 0)
            if usage >= policy.max_uses:
                return True
        
        return False
    
    def _rotate_key(self, key_id: str) -> Tuple[str, bytes]:
        """Rotate an existing key."""
        with self._lock:
            if key_id not in self._keys:
                raise KeyError(f"Key {key_id} not found")
            
            old_key, old_metadata = self._keys[key_id]
            
            # Derive new key with rotation counter
            new_key = derive_key_hkdf(
                master_secret=old_key,
                salt=str(old_metadata.rotation_count + 1).encode(),
                info=b"key-rotation"
            )
            
            # Update metadata
            policy = self.policies.get(old_metadata.key_type, KeyRotationPolicy.for_job())
            new_metadata = KeyMetadata(
                key_id=key_id,
                key_type=old_metadata.key_type,
                created_at=time.time(),
                expires_at=time.time() + policy.interval_seconds if policy.interval_seconds else float('inf'),
                rotation_count=old_metadata.rotation_count + 1,
                parent_key_id=key_id,
                job_id=old_metadata.job_id
            )
            
            self._keys[key_id] = (new_key, new_metadata)
            self._usage_counts[key_id] = 0
            self.stats["keys_rotated"] += 1
        
        # Notify callbacks
        for callback in self._rotation_callbacks:
            try:
                callback(key_id, old_key, new_key)
            except Exception as e:
                print(f"[KEY-MANAGER] ⚠️ Rotation callback failed: {e}")
        
        print(f"[KEY-MANAGER] 🔄 Rotated key: {key_id}")
        return key_id, new_key
    
    def _rotation_monitor(self):
        """Background thread to check for key rotation."""
        while self._running:
            time.sleep(60)  # Check every minute
            
            with self._lock:
                keys_to_check = list(self._keys.items())
            
            for key_id, (key, metadata) in keys_to_check:
                if self._needs_rotation(key_id, metadata):
                    try:
                        self._rotate_key(key_id)
                    except Exception as e:
                        print(f"[KEY-MANAGER] ⚠️ Auto-rotation failed: {e}")
    
    def invalidate_job_keys(self, job_id: str):
        """Invalidate all keys for a completed job."""
        with self._lock:
            to_remove = [
                key_id for key_id, (_, meta) in self._keys.items()
                if meta.job_id == job_id
            ]
            
            for key_id in to_remove:
                del self._keys[key_id]
                self._usage_counts.pop(key_id, None)
        
        # Clear cache
        self.tree.clear_cache(f"job/{job_id}")
        
        print(f"[KEY-MANAGER] 🗑️ Invalidated {len(to_remove)} keys for job {job_id[:8]}...")
    
    def get_identity_keypair(self) -> 'Ed25519Keypair':
        """Get node identity keypair."""
        return self.tree.derive_identity_keypair()
    
    def get_exchange_keypair(self) -> 'X25519Keypair':
        """Get key exchange keypair."""
        return self.tree.derive_exchange_keypair()
    
    def on_rotation(self, callback: Callable[[str, bytes, bytes], None]):
        """Register callback for key rotation events."""
        self._rotation_callbacks.append(callback)
    
    def export_public_keys(self) -> Dict:
        """Export public keys for registration with master."""
        identity = self.get_identity_keypair()
        exchange = self.get_exchange_keypair()
        
        return {
            "identity_public": identity.get_public_bytes().hex(),
            "exchange_public": exchange.get_public_bytes().hex(),
            "created_at": time.time()
        }
    
    def get_stats(self) -> Dict:
        with self._lock:
            return {
                **self.stats,
                "active_keys": len(self._keys),
                "cached_derivations": len(self.tree._key_cache)
            }
    
    def stop(self):
        """Stop the key manager."""
        self._running = False


# Convenience functions for node-side usage
_key_manager: Optional[KeyManager] = None


def get_key_manager() -> KeyManager:
    """Get global key manager instance."""
    global _key_manager
    if _key_manager is None:
        _key_manager = KeyManager()
    return _key_manager


def init_key_manager(master_secret: bytes = None) -> KeyManager:
    """Initialize global key manager."""
    global _key_manager
    _key_manager = KeyManager(master_secret)
    return _key_manager


def get_job_key(job_id: str) -> Tuple[str, bytes]:
    """Get encryption key for a job."""
    return get_key_manager().get_key("job", job_id)


def get_gradient_key(job_id: str, step: int = 0) -> Tuple[str, bytes]:
    """Get encryption key for gradients."""
    return get_key_manager().get_key("gradient", job_id, step)


def get_checkpoint_key(job_id: str) -> Tuple[str, bytes]:
    """Get encryption key for checkpoints."""
    return get_key_manager().get_key("checkpoint", job_id)


__all__ = [
    'KeyManager',
    'KeyDerivationTree',
    'KeyMetadata',
    'KeyRotationPolicy',
    'get_key_manager',
    'init_key_manager',
    'get_job_key',
    'get_gradient_key',
    'get_checkpoint_key',
]
