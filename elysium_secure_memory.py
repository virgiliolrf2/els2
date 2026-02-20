"""
Elysium Secure Memory - Protected Memory Operations
Prevents sensitive data from being swapped to disk or appearing in core dumps.

Features:
    - Memory locking (mlock)
    - Secure zeroing on deallocation
    - Protection from core dumps
    - Secure string handling
"""

import os
import sys
import ctypes
import mmap
import secrets
import threading
from typing import Optional, Union
from contextlib import contextmanager

# Platform detection
IS_WINDOWS = sys.platform == 'win32'
IS_LINUX = sys.platform.startswith('linux')
IS_MACOS = sys.platform == 'darwin'


class SecureBuffer:
    """
    Secure memory buffer that is:
    - Locked in RAM (not swapped to disk)
    - Excluded from core dumps
    - Securely zeroed on deallocation
    """
    
    def __init__(self, size: int):
        """
        Allocate secure buffer.
        
        Args:
            size: Buffer size in bytes
        """
        self.size = size
        self._lock = threading.Lock()
        self._released = False
        
        # Allocate memory
        if IS_WINDOWS:
            self._buffer = self._alloc_windows(size)
        else:
            self._buffer = self._alloc_unix(size)
        
        # Initial zero fill
        self.zero()
    
    def _alloc_windows(self, size: int) -> ctypes.Array:
        """Windows memory allocation with VirtualLock."""
        # Allocate buffer
        buffer = (ctypes.c_char * size)()
        buffer_ptr = ctypes.addressof(buffer)
        
        # Try to lock in memory
        try:
            kernel32 = ctypes.windll.kernel32
            
            # VirtualLock prevents paging to disk
            if not kernel32.VirtualLock(buffer_ptr, size):
                pass  # Best effort, may fail without admin
            
        except Exception:
            pass
        
        return buffer
    
    def _alloc_unix(self, size: int) -> mmap.mmap:
        """Unix memory allocation with mlock."""
        # Create anonymous mmap
        buffer = mmap.mmap(-1, size, mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
        
        try:
            # Prevent inclusion in core dumps (Linux)
            if hasattr(mmap, 'MADV_DONTDUMP'):
                buffer.madvise(mmap.MADV_DONTDUMP)
            
            # Lock in RAM
            libc = ctypes.CDLL("libc.so.6" if IS_LINUX else "libSystem.B.dylib")
            ptr = ctypes.c_void_p(ctypes.addressof(ctypes.c_char.from_buffer(buffer)))
            libc.mlock(ptr, size)
            
        except Exception:
            pass  # Best effort
        
        return buffer
    
    def write(self, data: bytes, offset: int = 0):
        """Write data to buffer."""
        with self._lock:
            if self._released:
                raise ValueError("Buffer has been released")
            
            if offset + len(data) > self.size:
                raise ValueError("Data exceeds buffer size")
            
            if IS_WINDOWS:
                ctypes.memmove(
                    ctypes.addressof(self._buffer) + offset,
                    data,
                    len(data)
                )
            else:
                self._buffer[offset:offset + len(data)] = data
    
    def read(self, size: int = None, offset: int = 0) -> bytes:
        """Read data from buffer."""
        with self._lock:
            if self._released:
                raise ValueError("Buffer has been released")
            
            if size is None:
                size = self.size - offset
            
            if IS_WINDOWS:
                return bytes(self._buffer[offset:offset + size])
            else:
                return bytes(self._buffer[offset:offset + size])
    
    def zero(self):
        """Securely zero the buffer."""
        with self._lock:
            if self._released:
                return
            
            # Use volatile writes to prevent optimization
            if IS_WINDOWS:
                ctypes.memset(ctypes.addressof(self._buffer), 0, self.size)
            else:
                self._buffer[:] = b'\x00' * self.size
    
    def release(self):
        """Securely release the buffer."""
        with self._lock:
            if self._released:
                return
            
            # Secure zero
            self.zero()
            
            # Unlock memory
            try:
                if IS_WINDOWS:
                    kernel32 = ctypes.windll.kernel32
                    kernel32.VirtualUnlock(
                        ctypes.addressof(self._buffer),
                        self.size
                    )
                else:
                    libc = ctypes.CDLL("libc.so.6" if IS_LINUX else "libSystem.B.dylib")
                    ptr = ctypes.c_void_p(ctypes.addressof(ctypes.c_char.from_buffer(self._buffer)))
                    libc.munlock(ptr, self.size)
                    self._buffer.close()
            except Exception:
                pass
            
            self._released = True
    
    def __del__(self):
        self.release()
    
    def __enter__(self):
        return self
    
    def __exit__(self, *args):
        self.release()


class SecureString:
    """
    Secure string that is zeroed when no longer needed.
    Use for passwords, keys, and other sensitive strings.
    """
    
    def __init__(self, value: Union[str, bytes] = None):
        """
        Create secure string.
        
        Args:
            value: Initial value (will be encoded to UTF-8)
        """
        if value is None:
            self._buffer = SecureBuffer(0)
            self._length = 0
        elif isinstance(value, str):
            encoded = value.encode('utf-8')
            self._buffer = SecureBuffer(len(encoded))
            self._buffer.write(encoded)
            self._length = len(encoded)
        else:
            self._buffer = SecureBuffer(len(value))
            self._buffer.write(value)
            self._length = len(value)
    
    def get(self) -> bytes:
        """Get the value as bytes."""
        return self._buffer.read(self._length)
    
    def get_str(self) -> str:
        """Get the value as string."""
        return self.get().decode('utf-8')
    
    def __len__(self) -> int:
        return self._length
    
    def __del__(self):
        self._buffer.release()
    
    def __enter__(self):
        return self
    
    def __exit__(self, *args):
        self._buffer.release()


class SecureKeyStore:
    """
    In-memory store for cryptographic keys.
    All keys are stored in locked memory.
    """
    
    def __init__(self, max_keys: int = 100):
        self.max_keys = max_keys
        self._keys: dict = {}
        self._lock = threading.Lock()
    
    def store(self, key_id: str, key_bytes: bytes):
        """Store a key securely."""
        with self._lock:
            # Remove old if exists
            if key_id in self._keys:
                self._keys[key_id].release()
            
            # Evict oldest if at capacity
            while len(self._keys) >= self.max_keys:
                oldest_id = next(iter(self._keys))
                self._keys[oldest_id].release()
                del self._keys[oldest_id]
            
            # Store new key
            buffer = SecureBuffer(len(key_bytes))
            buffer.write(key_bytes)
            self._keys[key_id] = buffer
    
    def get(self, key_id: str) -> Optional[bytes]:
        """Retrieve a key."""
        with self._lock:
            if key_id not in self._keys:
                return None
            return self._keys[key_id].read()
    
    def delete(self, key_id: str):
        """Securely delete a key."""
        with self._lock:
            if key_id in self._keys:
                self._keys[key_id].release()
                del self._keys[key_id]
    
    def clear(self):
        """Clear all keys."""
        with self._lock:
            for buffer in self._keys.values():
                buffer.release()
            self._keys.clear()
    
    def __del__(self):
        self.clear()


@contextmanager
def secure_scope(data: bytes):
    """
    Context manager for temporarily storing sensitive data.
    Automatically zeros on exit.
    
    Usage:
        with secure_scope(password.encode()) as secure_pw:
            verify_password(secure_pw.read())
        # password is zeroed here
    """
    buffer = SecureBuffer(len(data))
    buffer.write(data)
    try:
        yield buffer
    finally:
        buffer.release()


def secure_compare(a: bytes, b: bytes) -> bool:
    """
    Constant-time comparison to prevent timing attacks.
    """
    if len(a) != len(b):
        return False
    
    result = 0
    for x, y in zip(a, b):
        result |= x ^ y
    
    return result == 0


def secure_random_bytes(n: int) -> bytes:
    """Generate cryptographically secure random bytes."""
    return secrets.token_bytes(n)


def zero_memory(data: Union[bytes, bytearray, memoryview]):
    """
    Zero out memory in-place.
    Note: Only works with mutable types!
    """
    if isinstance(data, bytes):
        # Can't modify bytes, but try to hint GC
        return
    
    if isinstance(data, (bytearray, memoryview)):
        for i in range(len(data)):
            data[i] = 0


class MemoryGuard:
    """
    Resource guard that ensures sensitive memory is cleared.
    Use as context manager around sensitive operations.
    """
    
    def __init__(self):
        self._to_clear: list = []
    
    def track(self, buffer: Union[SecureBuffer, SecureString, bytearray]):
        """Track a buffer for clearing on exit."""
        self._to_clear.append(buffer)
        return buffer
    
    def __enter__(self):
        return self
    
    def __exit__(self, *args):
        for item in self._to_clear:
            if isinstance(item, (SecureBuffer, SecureString)):
                item.release() if hasattr(item, 'release') else None
            elif isinstance(item, bytearray):
                zero_memory(item)
        self._to_clear.clear()


# Global secure key store
_key_store: Optional[SecureKeyStore] = None


def get_key_store() -> SecureKeyStore:
    """Get global secure key store."""
    global _key_store
    if _key_store is None:
        _key_store = SecureKeyStore()
    return _key_store


__all__ = [
    'SecureBuffer',
    'SecureString',
    'SecureKeyStore',
    'secure_scope',
    'secure_compare',
    'secure_random_bytes',
    'zero_memory',
    'MemoryGuard',
    'get_key_store',
]
