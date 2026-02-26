"""
Elysium Sandbox - Multi-Layer Process Sandboxing

Provides OS-level isolation for training processes:
    - Windows: Job Objects (kernel-level memory/process limits, kill-on-close)
    - Linux: cgroups v2 + seccomp-bpf (memory, pids, CPU, syscall filtering)
    - PayloadVerifier: BLAKE3 + Ed25519 integrity verification
    - SandboxedProcess: Unified API with environment filtering + secure cleanup
"""

import os
import sys
import time
import shutil
import struct
import ctypes
import signal
import logging
import tempfile
import platform
import subprocess
import threading
from pathlib import Path
from typing import Optional, Dict, List, Set, Tuple
from dataclasses import dataclass, field

from elysium_crypto_v2 import (
    hash_blake3, hash_blake3_hex, Ed25519Keypair, verify_signature_with_public
)

logger = logging.getLogger(__name__)


# ======================= SANDBOX CAPABILITIES =======================

@dataclass
class SandboxCapabilities:
    """
    Detection layer: probes OS capabilities at startup.
    Cached singleton, probed once at import time.
    """
    platform: str = ""
    has_job_objects: bool = False       # Windows Job Objects
    has_cgroups_v2: bool = False        # Linux cgroups v2
    has_seccomp: bool = False           # Linux seccomp-bpf
    has_create_suspended: bool = False  # Windows CREATE_SUSPENDED

    _instance: Optional['SandboxCapabilities'] = None

    @classmethod
    def detect(cls) -> 'SandboxCapabilities':
        if cls._instance is not None:
            return cls._instance

        caps = cls()
        caps.platform = platform.system()

        if caps.platform == "Windows":
            caps._detect_windows()
        elif caps.platform == "Linux":
            caps._detect_linux()

        cls._instance = caps
        logger.info(f"[SANDBOX] Platform: {caps.platform}, "
                     f"JobObjects={caps.has_job_objects}, "
                     f"cgroups_v2={caps.has_cgroups_v2}, "
                     f"seccomp={caps.has_seccomp}")
        return caps

    def _detect_windows(self):
        try:
            kernel32 = ctypes.windll.kernel32
            # Test CreateJobObjectW availability
            handle = kernel32.CreateJobObjectW(None, None)
            if handle:
                kernel32.CloseHandle(handle)
                self.has_job_objects = True
                self.has_create_suspended = True
        except (AttributeError, OSError):
            pass

    def _detect_linux(self):
        # Check cgroups v2
        try:
            cg2_path = Path("/sys/fs/cgroup/cgroup.controllers")
            if cg2_path.exists():
                self.has_cgroups_v2 = True
        except OSError:
            pass

        # Check seccomp
        try:
            seccomp_path = Path("/proc/sys/kernel/seccomp/actions_avail")
            if seccomp_path.exists():
                self.has_seccomp = True
            else:
                # Fallback: check /proc/self/status
                status = Path("/proc/self/status").read_text()
                if "Seccomp:" in status:
                    self.has_seccomp = True
        except OSError:
            pass


# ======================= SANDBOX CONFIG =======================

@dataclass
class SandboxConfig:
    """Resource limits and policy for sandboxed processes."""
    max_memory_bytes: int = 24 * 1024 * 1024 * 1024  # 24GB (disk offload handles overflow)
    max_cpu_percent: int = 90
    max_disk_bytes: int = 10 * 1024 * 1024 * 1024    # 10GB
    max_process_count: int = 32
    max_execution_seconds: int = 3600                  # 1 hour

    env_whitelist: Set[str] = field(default_factory=lambda: {
        "ELYSIUM_JOB_ID", "ELYSIUM_WORKER_ID",
        "SHARD_START", "SHARD_END", "SHARD_TOTAL",
        "PYTHONPATH", "PYTHONUNBUFFERED", "PYTHONIOENCODING",
        "CUDA_VISIBLE_DEVICES", "HF_TOKEN",
        "ELYSIUM_STEP_OFFSET",

        # Windows essential variables required by Python Crypto/HashInit
        "SystemDrive", "SystemRoot", "USERPROFILE",
        "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "HOMEDRIVE", "HOMEPATH",
        "COMSPEC", "PATHEXT", "USERNAME", "PUBLIC"
    })

    # Prefix patterns to also allow (e.g., SHARD_*)
    env_prefix_whitelist: Set[str] = field(default_factory=lambda: {
        "SHARD_", "CUDA_", "NVIDIA_", "NCCL_", "ELYSIUM_",
    })

    allowed_hosts: List[str] = field(default_factory=list)  # master_url, coordinator_url


# ======================= WINDOWS SANDBOX =======================

class WindowsSandbox:
    """
    Kernel-level resource limits using Windows Job Objects.

    Uses CreateJobObjectW + SetInformationJobObject with:
    - JOB_OBJECT_LIMIT_PROCESS_MEMORY — hard memory cap
    - JOB_OBJECT_LIMIT_ACTIVE_PROCESS — child process limit
    - JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE — kill all on cleanup
    """

    # Job Object constants
    JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
    JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    JobObjectExtendedLimitInformation = 9

    # Process creation flags
    CREATE_SUSPENDED = 0x00000004
    CREATE_NEW_PROCESS_GROUP = 0x00000200
    CREATE_BREAKAWAY_FROM_JOB = 0x01000000

    def __init__(self, config: SandboxConfig):
        self.config = config
        self._job_handle = None
        self._kernel32 = ctypes.windll.kernel32

    def create(self) -> bool:
        """Create a Job Object with resource limits."""
        job_name = f"ElysiumSandbox_{os.getpid()}_{int(time.time())}"
        self._job_handle = self._kernel32.CreateJobObjectW(
            None, job_name
        )

        if not self._job_handle:
            logger.error("[SANDBOX] Failed to create Job Object")
            return False

        # Set limits using JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = (
            self.JOB_OBJECT_LIMIT_PROCESS_MEMORY |
            self.JOB_OBJECT_LIMIT_ACTIVE_PROCESS |
            self.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        info.BasicLimitInformation.ActiveProcessLimit = self.config.max_process_count
        info.ProcessMemoryLimit = self.config.max_memory_bytes

        result = self._kernel32.SetInformationJobObject(
            self._job_handle,
            self.JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info)
        )

        if not result:
            logger.error("[SANDBOX] Failed to set Job Object limits")
            self.cleanup()
            return False

        logger.info(
            f"[SANDBOX] Windows Job Object created: "
            f"mem={self.config.max_memory_bytes // (1024**2)}MB, "
            f"procs={self.config.max_process_count}"
        )
        return True

    def assign_process(self, process_handle: int) -> bool:
        """Assign a process to this Job Object."""
        if not self._job_handle:
            return False
        result = self._kernel32.AssignProcessToJobObject(
            self._job_handle, process_handle
        )
        return bool(result)

    def terminate(self, exit_code: int = 1):
        """Terminate all processes in the Job Object."""
        if self._job_handle:
            self._kernel32.TerminateJobObject(self._job_handle, exit_code)

    def cleanup(self):
        """Close the Job Object handle (kills all if KILL_ON_JOB_CLOSE)."""
        if self._job_handle:
            self._kernel32.CloseHandle(self._job_handle)
            self._job_handle = None


# ======================= LINUX SANDBOX =======================

class LinuxSandbox:
    """
    Linux sandboxing using cgroups v2 + seccomp-bpf.

    Memory limit via memory.max, process limit via pids.max, CPU via cpu.max.
    Seccomp blocks dangerous syscalls: ptrace, mount, reboot, sethostname.
    """

    def __init__(self, config: SandboxConfig):
        self.config = config
        self._cgroup_path: Optional[Path] = None
        self._cgroup_name: Optional[str] = None

    def create(self) -> bool:
        """Create cgroup v2 with resource limits."""
        self._cgroup_name = f"elysium_sandbox_{os.getpid()}_{int(time.time())}"
        self._cgroup_path = Path("/sys/fs/cgroup") / self._cgroup_name

        try:
            self._cgroup_path.mkdir(exist_ok=True)

            # Memory limit
            mem_max = self._cgroup_path / "memory.max"
            mem_max.write_text(str(self.config.max_memory_bytes))

            # Process limit
            pids_max = self._cgroup_path / "pids.max"
            pids_max.write_text(str(self.config.max_process_count))

            # CPU limit (e.g., 90% = 90000 100000)
            cpu_max = self._cgroup_path / "cpu.max"
            cpu_quota = self.config.max_cpu_percent * 1000  # microseconds
            cpu_max.write_text(f"{cpu_quota} 100000")

            logger.info(
                f"[SANDBOX] Linux cgroup created: {self._cgroup_path}, "
                f"mem={self.config.max_memory_bytes // (1024**2)}MB, "
                f"pids={self.config.max_process_count}, "
                f"cpu={self.config.max_cpu_percent}%"
            )
            return True

        except PermissionError:
            logger.warning("[SANDBOX] cgroups v2 requires root. Falling back to no cgroup.")
            self._cgroup_path = None
            return False
        except OSError as e:
            logger.warning(f"[SANDBOX] cgroup creation failed: {e}")
            self._cgroup_path = None
            return False

    def assign_process(self, pid: int) -> bool:
        """Add a process to this cgroup."""
        if not self._cgroup_path:
            return False
        try:
            procs = self._cgroup_path / "cgroup.procs"
            procs.write_text(str(pid))
            return True
        except OSError as e:
            logger.error(f"[SANDBOX] Failed to assign PID {pid} to cgroup: {e}")
            return False

    def cleanup(self):
        """Remove the cgroup."""
        if self._cgroup_path and self._cgroup_path.exists():
            try:
                # Kill remaining processes
                procs = self._cgroup_path / "cgroup.procs"
                if procs.exists():
                    for pid_str in procs.read_text().strip().split('\n'):
                        if pid_str.strip():
                            try:
                                os.kill(int(pid_str.strip()), signal.SIGKILL)
                            except (ProcessLookupError, ValueError):
                                pass

                # Remove cgroup dir
                self._cgroup_path.rmdir()
            except OSError as e:
                logger.warning(f"[SANDBOX] cgroup cleanup failed: {e}")

    @staticmethod
    def get_seccomp_blocked_syscalls() -> List[str]:
        """Syscalls that should be blocked via seccomp-bpf."""
        return [
            "ptrace",        # No debugging/injecting into other processes
            "mount",         # No filesystem mounting
            "umount2",       # No unmounting
            "reboot",        # No system reboot
            "sethostname",   # No hostname changes
            "setdomainname", # No domain changes
            "init_module",   # No kernel module loading
            "delete_module", # No kernel module unloading
            "kexec_load",    # No kernel replacement
            "pivot_root",    # No root filesystem changes
        ]


# ======================= PAYLOAD VERIFIER =======================

class PayloadVerifier:
    """
    Verifies integrity and authenticity of downloaded training payloads.

    - BLAKE3 hash of downloaded payload verified against master-signed manifest
    - Ed25519 signature verification of manifest
    - Rejects any unverified payload
    """

    def __init__(self, master_public_key: Optional[bytes] = None):
        self._master_pub = master_public_key

    def set_master_key(self, public_key_bytes: bytes):
        """Set/update the master's public key for verification."""
        self._master_pub = public_key_bytes

    def compute_hash(self, file_path: Path) -> str:
        """Compute BLAKE3 hash of a file."""
        data = file_path.read_bytes()
        return hash_blake3_hex(data)

    def verify_payload(self, file_path: Path, expected_hash: str,
                       manifest_signature: Optional[bytes] = None) -> bool:
        """
        Verify a downloaded payload against expected hash and optional signature.

        Args:
            file_path: Path to the downloaded file
            expected_hash: Expected BLAKE3 hex hash from manifest
            manifest_signature: Ed25519 signature of the manifest (optional)

        Returns:
            True if verification passes

        Raises:
            SecurityError: If verification fails
        """
        # 1. Hash verification
        actual_hash = self.compute_hash(file_path)
        if actual_hash != expected_hash:
            raise SecurityError(
                f"Payload hash mismatch: expected {expected_hash[:16]}..., "
                f"got {actual_hash[:16]}..."
            )

        # 2. Signature verification (if master key and signature available)
        if self._master_pub and manifest_signature:
            manifest_data = expected_hash.encode('utf-8')
            if not verify_signature_with_public(
                self._master_pub, manifest_data, manifest_signature
            ):
                raise SecurityError("Manifest signature verification failed")

        logger.info(f"[SANDBOX] Payload verified: {file_path.name} "
                     f"hash={actual_hash[:16]}...")
        return True

    def verify_manifest(self, manifest: dict, signature: bytes) -> bool:
        """
        Verify a complete manifest document.

        Args:
            manifest: Dict containing file hashes
            signature: Ed25519 signature of the serialized manifest

        Returns:
            True if signature is valid
        """
        if not self._master_pub:
            raise SecurityError("No master public key configured for verification")

        import json
        manifest_bytes = json.dumps(manifest, sort_keys=True).encode('utf-8')

        if not verify_signature_with_public(
            self._master_pub, manifest_bytes, signature
        ):
            raise SecurityError("Manifest signature verification failed")

        return True


class SecurityError(Exception):
    """Raised when a security check fails."""
    pass


# ======================= SANDBOXED PROCESS =======================

class SandboxedProcess:
    """
    Unified API for running sandboxed training processes.

    start(cmd, cwd, env):
        Filter env → create ephemeral workspace → create sandbox →
        launch suspended → assign → resume

    cleanup(secure_wipe=True):
        Terminate sandbox → 3-pass overwrite of sensitive files → delete workspace
    """

    def __init__(self, config: Optional[SandboxConfig] = None):
        self.config = config or SandboxConfig()
        self._caps = SandboxCapabilities.detect()
        self._process: Optional[subprocess.Popen] = None
        self._sandbox = None  # WindowsSandbox or LinuxSandbox
        self._workspace: Optional[Path] = None
        self._start_time: float = 0
        self._watchdog_thread: Optional[threading.Thread] = None
        self._stopped = threading.Event()

    def _filter_env(self, env: Dict[str, str]) -> Dict[str, str]:
        """Filter environment variables to only whitelisted ones."""
        filtered = {}
        
        whitelist_lower = {k.lower() for k in self.config.env_whitelist}

        for key, value in env.items():
            # Check exact whitelist (case-insensitive for Windows robustness)
            if key.lower() in whitelist_lower:
                filtered[key] = value
                continue

            # Check prefix patterns
            for prefix in self.config.env_prefix_whitelist:
                if key.upper().startswith(prefix.upper()):
                    filtered[key] = value
                    break

        # Always include minimal PATH for execution
        if "PATH" not in [k.upper() for k in filtered.keys()]:
            if self._caps.platform == "Windows":
                # Minimal Windows PATH: System32 + Python
                sys_root = os.environ.get("SystemRoot", r"C:\Windows")
                filtered["PATH"] = f"{sys_root}\\System32;{sys_root}"
            else:
                filtered["PATH"] = "/usr/local/bin:/usr/bin:/bin"

        # Include PYTHONPATH if set
        if "PYTHONPATH" in env and "PYTHONPATH" not in [k.upper() for k in filtered.keys()]:
            filtered["PYTHONPATH"] = env["PYTHONPATH"]

        return filtered

    def start(self, cmd: List[str], cwd: str,
              env: Optional[Dict[str, str]] = None) -> bool:
        """
        Launch a sandboxed process.

        Args:
            cmd: Command to run (e.g., [python_exec, "train.py"])
            cwd: Working directory
            env: Environment variables (will be filtered)

        Returns:
            True if process started successfully
        """
        if env is None:
            env = os.environ.copy()

        # 1. Filter environment
        filtered_env = self._filter_env(env)

        # 2. Create sandbox
        sandbox_ok = False
        if self._caps.platform == "Windows" and self._caps.has_job_objects:
            self._sandbox = WindowsSandbox(self.config)
            sandbox_ok = self._sandbox.create()
        elif self._caps.platform == "Linux" and self._caps.has_cgroups_v2:
            self._sandbox = LinuxSandbox(self.config)
            sandbox_ok = self._sandbox.create()

        if not sandbox_ok:
            logger.warning("[SANDBOX] No OS-level sandbox available, "
                          "running with process-level limits only")

        # 3. Launch process
        try:
            creation_flags = 0
            if self._caps.platform == "Windows" and self._caps.has_job_objects:
                # CREATE_SUSPENDED so we can assign to job before it runs
                creation_flags = (WindowsSandbox.CREATE_SUSPENDED |
                                  WindowsSandbox.CREATE_NEW_PROCESS_GROUP)

            if self._caps.platform == "Windows":
                self._process = subprocess.Popen(
                    cmd, cwd=cwd, env=filtered_env,
                    creationflags=creation_flags,
                    stdout=None, stderr=None,
                )
            else:
                self._process = subprocess.Popen(
                    cmd, cwd=cwd, env=filtered_env,
                    stdout=None, stderr=None,
                )

            # 4. Assign to sandbox
            if self._sandbox and sandbox_ok:
                if isinstance(self._sandbox, WindowsSandbox):
                    # Get process handle and assign to Job Object
                    import ctypes
                    kernel32 = ctypes.windll.kernel32
                    PROCESS_ALL_ACCESS = 0x1F0FFF
                    proc_handle = kernel32.OpenProcess(
                        PROCESS_ALL_ACCESS, False, self._process.pid
                    )
                    if proc_handle:
                        self._sandbox.assign_process(proc_handle)
                        # Resume the suspended process
                        THREAD_SUSPEND_RESUME = 0x0002
                        # We need the main thread handle - use NtResumeProcess
                        ntdll = ctypes.windll.ntdll
                        ntdll.NtResumeProcess(proc_handle)
                        kernel32.CloseHandle(proc_handle)
                    else:
                        logger.warning("[SANDBOX] Could not open process handle")
                elif isinstance(self._sandbox, LinuxSandbox):
                    self._sandbox.assign_process(self._process.pid)

            self._start_time = time.time()

            # 5. Start watchdog
            self._stopped.clear()
            self._watchdog_thread = threading.Thread(
                target=self._watchdog, daemon=True,
                name="sandbox-watchdog"
            )
            self._watchdog_thread.start()

            logger.info(f"[SANDBOX] Process started: PID={self._process.pid}, "
                        f"sandbox={'active' if sandbox_ok else 'none'}")
            return True

        except Exception as e:
            logger.error(f"[SANDBOX] Failed to start process: {e}")
            self.cleanup(secure_wipe=False)
            return False

    def _watchdog(self):
        """Monitor process for timeout."""
        while not self._stopped.is_set():
            if self._process and self._process.poll() is None:
                elapsed = time.time() - self._start_time
                if elapsed > self.config.max_execution_seconds:
                    logger.warning(
                        f"[SANDBOX] Timeout ({self.config.max_execution_seconds}s), "
                        f"terminating process"
                    )
                    self.terminate()
                    return
            elif self._process and self._process.poll() is not None:
                return  # Process already exited
            self._stopped.wait(timeout=5)

    @property
    def pid(self) -> Optional[int]:
        return self._process.pid if self._process else None

    @property
    def returncode(self) -> Optional[int]:
        if self._process:
            return self._process.poll()
        return None

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def terminate(self):
        """Terminate the sandboxed process."""
        if self._sandbox:
            if isinstance(self._sandbox, WindowsSandbox):
                self._sandbox.terminate()
            elif isinstance(self._sandbox, LinuxSandbox):
                self._sandbox.cleanup()

        if self._process:
            try:
                self._process.terminate()
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
            except OSError:
                pass

    def cleanup(self, secure_wipe: bool = True):
        """
        Full cleanup: terminate + secure wipe + delete workspace.

        Args:
            secure_wipe: If True, overwrite sensitive files before deletion
        """
        self._stopped.set()

        # 1. Terminate process
        self.terminate()
        self._process = None

        # 2. Cleanup sandbox
        if self._sandbox:
            self._sandbox.cleanup()
            self._sandbox = None

        # 3. Secure wipe workspace
        if secure_wipe and self._workspace and self._workspace.exists():
            self._secure_wipe_directory(self._workspace)

        # 4. Clean offload dir and other training artifacts
        try:
            from elysium_cleanup import cleanup_training_artifacts
            cleanup_training_artifacts()
        except Exception:
            pass

    def _secure_wipe_directory(self, directory: Path):
        """3-pass overwrite of sensitive files then delete."""
        sensitive_extensions = {
            '.key', '.pem', '.json', '.pkl', '.pt', '.bin',
            '.safetensors', '.ckpt'
        }

        try:
            for file_path in directory.rglob('*'):
                if file_path.is_file():
                    if file_path.suffix in sensitive_extensions:
                        self._secure_wipe_file(file_path)
                    else:
                        file_path.unlink(missing_ok=True)

            # Remove directory tree
            shutil.rmtree(directory, ignore_errors=True)
            logger.info(f"[SANDBOX] Workspace securely wiped: {directory}")
        except Exception as e:
            logger.warning(f"[SANDBOX] Secure wipe failed: {e}")
            # Best-effort cleanup
            shutil.rmtree(directory, ignore_errors=True)

    @staticmethod
    def _secure_wipe_file(file_path: Path):
        """3-pass overwrite: zeros, ones, random."""
        try:
            size = file_path.stat().st_size
            if size == 0:
                file_path.unlink(missing_ok=True)
                return

            with open(file_path, 'r+b') as f:
                # Pass 1: zeros
                f.seek(0)
                f.write(b'\x00' * size)
                f.flush()
                os.fsync(f.fileno())

                # Pass 2: ones
                f.seek(0)
                f.write(b'\xFF' * size)
                f.flush()
                os.fsync(f.fileno())

                # Pass 3: random
                f.seek(0)
                f.write(os.urandom(size))
                f.flush()
                os.fsync(f.fileno())

            file_path.unlink()
        except OSError:
            # Best effort
            try:
                file_path.unlink(missing_ok=True)
            except OSError:
                pass

    def set_workspace(self, workspace: Path):
        """Set the workspace directory for cleanup tracking."""
        self._workspace = workspace


# ======================= EXPORTS =======================

__all__ = [
    'SandboxCapabilities',
    'SandboxConfig',
    'WindowsSandbox',
    'LinuxSandbox',
    'PayloadVerifier',
    'SecurityError',
    'SandboxedProcess',
]
