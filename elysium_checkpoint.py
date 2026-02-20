"""
Elysium Checkpoint - Versioned Checkpoint Storage
Ensures checkpoint integrity with quorum confirmation.

Features:
- Versioned storage (never overwrites)
- Atomic writes with temp files
- Integrity verification (SHA256 checksum)
- Configurable retention
- Quorum-based promotion
"""

import os
import json
import time
import hashlib
import shutil
import threading
from pathlib import Path
from typing import Optional, Tuple, Dict, List
from dataclasses import dataclass, asdict


@dataclass
class CheckpointMetadata:
    """Metadata for a checkpoint version."""
    version: int
    step: int
    checksum: str
    size_bytes: int
    timestamp: float
    quorum_size: int
    contributors: List[str]
    is_promoted: bool = False
    
    def to_json(self) -> str:
        return json.dumps(asdict(self))
    
    @classmethod
    def from_json(cls, data: str) -> 'CheckpointMetadata':
        return cls(**json.loads(data))


class VersionedCheckpointStore:
    """
    Versioned checkpoint storage with integrity guarantees.
    
    Structure:
        checkpoints/
            v00000001.bin
            v00000001.meta
            v00000002.bin
            v00000002.meta
            latest -> v00000002  (symlink or file with version number)
    """
    
    def __init__(self, base_path: str, keep_versions: int = 5):
        self.base_path = Path(base_path)
        self.keep_versions = keep_versions
        self.base_path.mkdir(parents=True, exist_ok=True)
        
        self._lock = threading.Lock()
        self._version_counter = self._get_latest_version()
        
        self.stats = {
            "saves": 0,
            "loads": 0,
            "integrity_failures": 0,
            "promotions": 0
        }
    
    def _get_latest_version(self) -> int:
        """Find highest version number in storage."""
        versions = list(self.base_path.glob("v*.bin"))
        if not versions:
            return 0
        
        max_ver = 0
        for v in versions:
            try:
                ver = int(v.stem[1:])
                max_ver = max(max_ver, ver)
            except ValueError:
                pass
        return max_ver
    
    def save(self, weights: bytes, step: int, 
             contributors: List[str] = None,
             quorum_size: int = 1) -> Tuple[str, int]:
        """
        Save checkpoint with integrity verification.
        
        Returns:
            (path, version) tuple
        """
        with self._lock:
            self._version_counter += 1
            version = self._version_counter
            
            filename = f"v{version:08d}"
            bin_path = self.base_path / f"{filename}.bin"
            meta_path = self.base_path / f"{filename}.meta"
            temp_path = self.base_path / f"{filename}.tmp"
            
            # Compute checksum
            checksum = hashlib.sha256(weights).hexdigest()
            
            # Atomic write
            with open(temp_path, 'wb') as f:
                f.write(weights)
            
            # Verify written data
            with open(temp_path, 'rb') as f:
                written_checksum = hashlib.sha256(f.read()).hexdigest()
            
            if checksum != written_checksum:
                temp_path.unlink()
                raise IOError("Checkpoint write verification failed!")
            
            # Rename to final location
            temp_path.rename(bin_path)
            
            # Write metadata
            metadata = CheckpointMetadata(
                version=version,
                step=step,
                checksum=checksum,
                size_bytes=len(weights),
                timestamp=time.time(),
                quorum_size=quorum_size,
                contributors=contributors or []
            )
            
            with open(meta_path, 'w') as f:
                f.write(metadata.to_json())
            
            self.stats["saves"] += 1
            
            # Cleanup old versions
            self._cleanup()
            
            return str(bin_path), version
    
    def load(self, version: int = None) -> Optional[Tuple[bytes, CheckpointMetadata]]:
        """
        Load checkpoint by version, or latest if version=None.
        Verifies integrity before returning.
        """
        with self._lock:
            if version is None:
                version = self._find_latest_valid()
                if version is None:
                    return None
            
            filename = f"v{version:08d}"
            bin_path = self.base_path / f"{filename}.bin"
            meta_path = self.base_path / f"{filename}.meta"
            
            if not bin_path.exists() or not meta_path.exists():
                return None
            
            # Load metadata
            with open(meta_path, 'r') as f:
                metadata = CheckpointMetadata.from_json(f.read())
            
            # Load weights
            with open(bin_path, 'rb') as f:
                weights = f.read()
            
            # Verify integrity
            actual_checksum = hashlib.sha256(weights).hexdigest()
            if actual_checksum != metadata.checksum:
                self.stats["integrity_failures"] += 1
                print(f"[CHECKPOINT] ❌ Integrity check failed for v{version}")
                return None
            
            self.stats["loads"] += 1
            return weights, metadata
    
    def _find_latest_valid(self) -> Optional[int]:
        """Find most recent checkpoint that passes integrity check."""
        versions = sorted(self.base_path.glob("v*.bin"), reverse=True)
        
        for v in versions:
            try:
                ver = int(v.stem[1:])
                meta_path = v.with_suffix('.meta')
                
                if not meta_path.exists():
                    continue
                
                with open(meta_path, 'r') as f:
                    metadata = CheckpointMetadata.from_json(f.read())
                
                with open(v, 'rb') as f:
                    checksum = hashlib.sha256(f.read()).hexdigest()
                
                if checksum == metadata.checksum:
                    return ver
                    
            except Exception:
                continue
        
        return None
    
    def promote(self, version: int) -> bool:
        """
        Mark a checkpoint as promoted (confirmed by quorum).
        Promoted checkpoints are preferred for recovery.
        """
        with self._lock:
            meta_path = self.base_path / f"v{version:08d}.meta"
            
            if not meta_path.exists():
                return False
            
            with open(meta_path, 'r') as f:
                metadata = CheckpointMetadata.from_json(f.read())
            
            metadata.is_promoted = True
            
            with open(meta_path, 'w') as f:
                f.write(metadata.to_json())
            
            # Update latest symlink/pointer
            latest_path = self.base_path / "latest"
            with open(latest_path, 'w') as f:
                f.write(str(version))
            
            self.stats["promotions"] += 1
            return True
    
    def get_latest_promoted(self) -> Optional[int]:
        """Get the most recent promoted checkpoint version."""
        versions = sorted(self.base_path.glob("v*.meta"), reverse=True)
        
        for v in versions:
            try:
                with open(v, 'r') as f:
                    metadata = CheckpointMetadata.from_json(f.read())
                
                if metadata.is_promoted:
                    return metadata.version
                    
            except Exception:
                continue
        
        return None
    
    def _cleanup(self):
        """Remove old checkpoints, keeping only keep_versions most recent."""
        versions = sorted(self.base_path.glob("v*.bin"))
        
        if len(versions) <= self.keep_versions:
            return
        
        to_remove = versions[:-self.keep_versions]
        
        for v in to_remove:
            meta_path = v.with_suffix('.meta')
            
            # Don't remove promoted checkpoints
            if meta_path.exists():
                try:
                    with open(meta_path, 'r') as f:
                        metadata = CheckpointMetadata.from_json(f.read())
                    if metadata.is_promoted:
                        continue
                except Exception:
                    pass
            
            v.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
    
    def list_versions(self) -> List[Dict]:
        """List all available checkpoint versions with metadata."""
        result = []
        versions = sorted(self.base_path.glob("v*.meta"))
        
        for v in versions:
            try:
                with open(v, 'r') as f:
                    metadata = CheckpointMetadata.from_json(f.read())
                result.append(asdict(metadata))
            except Exception:
                pass
        
        return result
    
    def get_stats(self) -> Dict:
        return {
            **self.stats,
            "total_versions": len(list(self.base_path.glob("v*.bin"))),
            "latest_version": self._version_counter,
            "storage_path": str(self.base_path)
        }


# Convenience functions
def compute_checkpoint_hash(weights: bytes) -> str:
    """Compute SHA256 hash of weights."""
    return hashlib.sha256(weights).hexdigest()


def verify_checkpoint_integrity(path: str) -> bool:
    """Verify a checkpoint file against its metadata."""
    bin_path = Path(path)
    meta_path = bin_path.with_suffix('.meta')
    
    if not bin_path.exists() or not meta_path.exists():
        return False
    
    try:
        with open(meta_path, 'r') as f:
            metadata = CheckpointMetadata.from_json(f.read())
        
        with open(bin_path, 'rb') as f:
            checksum = hashlib.sha256(f.read()).hexdigest()
        
        return checksum == metadata.checksum
    except Exception:
        return False


__all__ = [
    'VersionedCheckpointStore',
    'CheckpointMetadata',
    'compute_checkpoint_hash',
    'verify_checkpoint_integrity'
]
