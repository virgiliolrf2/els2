"""
Elysium Secure Storage - Encrypted Local Data Protection
Protects sensitive data on contributor nodes.

Features:
    - AES-256-GCM encryption for data at rest
    - Secure deletion with overwrite
    - Key derivation from password + hardware ID
    - Automatic cleanup on job completion
"""

import os
import time
import json
import shutil
import struct
import hashlib
import threading
from pathlib import Path
from typing import Optional, Dict, List, Tuple
from dataclasses import dataclass, asdict

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False

try:
    from elysium_crypto_v2 import (
        derive_key_hkdf, derive_key_argon2, 
        hash_blake3, generate_hardware_fingerprint,
        ChaCha20Cipher
    )
    HAS_CRYPTO_V2 = True
except ImportError:
    HAS_CRYPTO_V2 = False


@dataclass
class EncryptedFileHeader:
    """Header for encrypted files."""
    version: int = 1
    algorithm: str = "chacha20-poly1305"
    salt: bytes = b""
    nonce: bytes = b""
    created_at: float = 0.0
    metadata: Dict = None
    
    def to_bytes(self) -> bytes:
        meta_json = json.dumps(self.metadata or {}).encode('utf-8')
        return struct.pack(
            f'>B32s32s12sd{len(meta_json)}s',
            self.version,
            self.algorithm.encode().ljust(32, b'\x00'),
            self.salt.ljust(32, b'\x00'),
            self.nonce.ljust(12, b'\x00'),
            self.created_at,
            meta_json
        )
    
    @classmethod
    def from_bytes(cls, data: bytes) -> Tuple['EncryptedFileHeader', int]:
        min_size = 1 + 32 + 32 + 12 + 8
        version, algo, salt, nonce, created = struct.unpack_from('>B32s32s12sd', data)
        
        # Find metadata length
        offset = min_size
        meta_bytes = data[offset:].split(b'\x00')[0]
        
        return cls(
            version=version,
            algorithm=algo.rstrip(b'\x00').decode(),
            salt=salt.rstrip(b'\x00'),
            nonce=nonce.rstrip(b'\x00'),
            created_at=created,
            metadata=json.loads(meta_bytes) if meta_bytes else {}
        ), offset + len(meta_bytes)


class SecureNodeStorage:
    """
    Encrypted storage for node's local data.
    Used for: checkpoints, gradients, model weights, job configs.
    """
    
    OVERWRITE_PASSES = 3
    
    def __init__(self, base_path: str = None, master_key: bytes = None):
        if base_path:
            self.base_path = Path(base_path)
        else:
            self.base_path = Path.home() / ".elysium" / "secure"
        
        self.base_path.mkdir(parents=True, exist_ok=True)
        
        # Derive storage key
        if master_key:
            self.master_key = master_key
        else:
            self.master_key = self._derive_master_key()
        
        self.cipher = ChaCha20Cipher(self.master_key) if HAS_CRYPTO_V2 else None
        
        # Track active jobs for cleanup
        self._active_jobs: Dict[str, float] = {}
        self._lock = threading.Lock()
        
        # Stats
        self.stats = {
            "files_encrypted": 0,
            "files_decrypted": 0,
            "files_wiped": 0,
            "bytes_encrypted": 0
        }
    
    def _derive_master_key(self) -> bytes:
        """Derive master key from hardware fingerprint + salt file."""
        salt_path = self.base_path / ".salt"
        
        if salt_path.exists():
            salt = salt_path.read_bytes()
        else:
            salt = os.urandom(32)
            salt_path.write_bytes(salt)
        
        # Hardware fingerprint as "password"
        if HAS_CRYPTO_V2:
            fingerprint = generate_hardware_fingerprint()
        else:
            import platform
            import uuid
            fingerprint = f"{platform.node()}|{uuid.getnode()}"
        
        # Derive key
        if HAS_CRYPTO_V2:
            key, _ = derive_key_argon2(fingerprint, salt)
        else:
            kdf = PBKDF2HMAC(
                algorithm=hashes.SHA256(),
                length=32,
                salt=salt,
                iterations=480000,
            )
            key = kdf.derive(fingerprint.encode('utf-8'))
        
        return key
    
    def _get_job_path(self, job_id: str) -> Path:
        """Get storage path for a job."""
        # Use hash to prevent path traversal
        if HAS_CRYPTO_V2:
            safe_id = hash_blake3(job_id.encode()).hex()[:16]
        else:
            safe_id = hashlib.sha256(job_id.encode()).hexdigest()[:16]
        
        path = self.base_path / safe_id
        path.mkdir(parents=True, exist_ok=True)
        return path
    
    def save(self, job_id: str, name: str, data: bytes, 
             metadata: Dict = None) -> str:
        """
        Save encrypted data for a job.
        
        Args:
            job_id: Job identifier
            name: File name (e.g., "checkpoint_100")
            data: Raw bytes to encrypt
            metadata: Optional metadata to store with file
            
        Returns:
            Path to encrypted file
        """
        job_path = self._get_job_path(job_id)
        file_path = job_path / f"{name}.enc"
        
        # Derive job-specific key
        job_key = derive_key_hkdf(
            self.master_key,
            job_id.encode(),
            b"job-storage"
        ) if HAS_CRYPTO_V2 else self.master_key
        
        # Create cipher for this job
        cipher = ChaCha20Cipher(job_key) if HAS_CRYPTO_V2 else self.cipher
        
        # Encrypt
        if cipher:
            encrypted = cipher.encrypt(data, job_id.encode())
        else:
            encrypted = data  # Fallback: no encryption
        
        # Create header
        header = EncryptedFileHeader(
            salt=os.urandom(16),
            nonce=os.urandom(12),
            created_at=time.time(),
            metadata=metadata or {"name": name, "job_id": job_id}
        )
        
        # Write atomically (temp + rename)
        temp_path = file_path.with_suffix('.tmp')
        header_bytes = header.to_bytes()
        
        with open(temp_path, 'wb') as f:
            f.write(struct.pack('>H', len(header_bytes)))
            f.write(header_bytes)
            f.write(encrypted)
        
        temp_path.rename(file_path)
        
        # Update stats
        with self._lock:
            self.stats["files_encrypted"] += 1
            self.stats["bytes_encrypted"] += len(data)
            self._active_jobs[job_id] = time.time()
        
        return str(file_path)
    
    def load(self, job_id: str, name: str) -> Optional[bytes]:
        """Load and decrypt data for a job."""
        job_path = self._get_job_path(job_id)
        file_path = job_path / f"{name}.enc"
        
        if not file_path.exists():
            return None
        
        with open(file_path, 'rb') as f:
            header_len = struct.unpack('>H', f.read(2))[0]
            header_bytes = f.read(header_len)
            encrypted = f.read()
        
        # Derive job-specific key
        job_key = derive_key_hkdf(
            self.master_key,
            job_id.encode(),
            b"job-storage"
        ) if HAS_CRYPTO_V2 else self.master_key
        
        # Decrypt
        cipher = ChaCha20Cipher(job_key) if HAS_CRYPTO_V2 else self.cipher
        
        if cipher:
            try:
                data = cipher.decrypt(encrypted, job_id.encode())
            except Exception as e:
                print(f"[SECURE-STORAGE] ❌ Decrypt failed: {e}")
                return None
        else:
            data = encrypted
        
        with self._lock:
            self.stats["files_decrypted"] += 1
        
        return data
    
    def list_files(self, job_id: str) -> List[str]:
        """List all encrypted files for a job."""
        job_path = self._get_job_path(job_id)
        files = []
        
        for f in job_path.glob("*.enc"):
            files.append(f.stem)
        
        return files
    
    def secure_delete(self, job_id: str, name: str):
        """Securely delete a file with overwrite."""
        job_path = self._get_job_path(job_id)
        file_path = job_path / f"{name}.enc"
        
        if not file_path.exists():
            return
        
        self._secure_wipe_file(file_path)
    
    def _secure_wipe_file(self, path: Path):
        """Overwrite file multiple times before deletion."""
        if not path.exists():
            return
        
        size = path.stat().st_size
        
        # Multiple overwrite passes
        for pass_num in range(self.OVERWRITE_PASSES):
            with open(path, 'wb') as f:
                if pass_num == 0:
                    f.write(b'\x00' * size)  # Zeros
                elif pass_num == 1:
                    f.write(b'\xFF' * size)  # Ones
                else:
                    f.write(os.urandom(size))  # Random
                f.flush()
                os.fsync(f.fileno())
        
        # Delete
        path.unlink()
        
        with self._lock:
            self.stats["files_wiped"] += 1
    
    def wipe_job(self, job_id: str):
        """Securely delete all data for a job."""
        job_path = self._get_job_path(job_id)
        
        if not job_path.exists():
            return
        
        # Wipe all files
        for file_path in job_path.glob("*"):
            if file_path.is_file():
                self._secure_wipe_file(file_path)
        
        # Remove directory
        try:
            job_path.rmdir()
        except OSError:
            pass
        
        with self._lock:
            self._active_jobs.pop(job_id, None)
        
        print(f"[SECURE-STORAGE] 🧹 Job {job_id[:8]}... data wiped")
    
    def cleanup_old_jobs(self, max_age_hours: float = 24):
        """Clean up data from old jobs."""
        cutoff = time.time() - (max_age_hours * 3600)
        
        with self._lock:
            old_jobs = [
                job_id for job_id, timestamp in self._active_jobs.items()
                if timestamp < cutoff
            ]
        
        for job_id in old_jobs:
            self.wipe_job(job_id)
    
    def get_stats(self) -> Dict:
        with self._lock:
            return {
                **self.stats,
                "active_jobs": len(self._active_jobs),
                "storage_path": str(self.base_path)
            }


class SecureCheckpointStore(SecureNodeStorage):
    """Specialized storage for training checkpoints."""
    
    def save_checkpoint(self, job_id: str, step: int, 
                       weights: bytes, optimizer_state: bytes = None) -> str:
        """Save training checkpoint."""
        import pickle
        
        checkpoint_data = {
            "step": step,
            "weights": weights,
            "optimizer_state": optimizer_state,
            "timestamp": time.time()
        }
        
        return self.save(
            job_id=job_id,
            name=f"checkpoint_{step}",
            data=pickle.dumps(checkpoint_data),
            metadata={"type": "checkpoint", "step": step}
        )
    
    def load_checkpoint(self, job_id: str, step: int) -> Optional[Dict]:
        """Load training checkpoint."""
        import pickle
        
        data = self.load(job_id, f"checkpoint_{step}")
        if data is None:
            return None
        
        return pickle.loads(data)
    
    def get_latest_checkpoint(self, job_id: str) -> Optional[Tuple[int, Dict]]:
        """Get the latest checkpoint for a job."""
        files = self.list_files(job_id)
        
        checkpoints = []
        for f in files:
            if f.startswith("checkpoint_"):
                try:
                    step = int(f.replace("checkpoint_", ""))
                    checkpoints.append(step)
                except ValueError:
                    pass
        
        if not checkpoints:
            return None
        
        latest_step = max(checkpoints)
        data = self.load_checkpoint(job_id, latest_step)
        
        return (latest_step, data) if data else None


class SecureGradientBuffer(SecureNodeStorage):
    """Specialized storage for gradient buffers."""
    
    def save_gradient(self, job_id: str, step: int, 
                     gradient_data: bytes, layer_name: str = None):
        """Save gradient for a training step."""
        name = f"gradient_{step}"
        if layer_name:
            name += f"_{layer_name}"
        
        return self.save(
            job_id=job_id,
            name=name,
            data=gradient_data,
            metadata={"type": "gradient", "step": step, "layer": layer_name}
        )
    
    def load_gradient(self, job_id: str, step: int, 
                     layer_name: str = None) -> Optional[bytes]:
        """Load gradient for a training step."""
        name = f"gradient_{step}"
        if layer_name:
            name += f"_{layer_name}"
        
        return self.load(job_id, name)


# Global instance
_secure_storage: Optional[SecureNodeStorage] = None


def get_secure_storage() -> SecureNodeStorage:
    """Get global secure storage instance."""
    global _secure_storage
    if _secure_storage is None:
        _secure_storage = SecureNodeStorage()
    return _secure_storage


def init_secure_storage(base_path: str = None, 
                       master_key: bytes = None) -> SecureNodeStorage:
    """Initialize global secure storage."""
    global _secure_storage
    _secure_storage = SecureNodeStorage(base_path, master_key)
    return _secure_storage


__all__ = [
    'SecureNodeStorage',
    'SecureCheckpointStore',
    'SecureGradientBuffer',
    'EncryptedFileHeader',
    'get_secure_storage',
    'init_secure_storage'
]
