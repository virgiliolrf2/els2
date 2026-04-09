import os
import time
import sys
import argparse
import requests
import threading
import psutil
import hashlib
import json
import logging
import signal
import subprocess
import shutil
import zipfile
import platform
from pathlib import Path
import elysium_crypto
import warnings

# Fix Windows console encoding early (before any emoji prints at module level)
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

# Sandbox and security imports
try:
    from elysium_sandbox import SandboxedProcess, SandboxConfig, PayloadVerifier
    HAS_SANDBOX = True
except ImportError:
    HAS_SANDBOX = False

# Worker token auth
try:
    from elysium_auth import generate_worker_token
    HAS_AUTH = True
except ImportError:
    HAS_AUTH = False

# mTLS authentication
try:
    from elysium_mtls import NodeAuthenticator
    from elysium_crypto_v2 import Ed25519Keypair
    HAS_MTLS = True
except ImportError:
    HAS_MTLS = False

logger = logging.getLogger(__name__)

# --- CONFIG ---
# Embeddable Python URLs (Windows)
PYTHON_EMBED_URL = "https://www.python.org/ftp/python/3.10.11/python-3.10.11-embed-amd64.zip"
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"

# --- ARGUMENTS ---
parser = argparse.ArgumentParser()
parser.add_argument("--master_url", type=str, default="http://127.0.0.1:5000")
parser.add_argument("--max_ram", type=int, default=0, help="Max RAM in MB (0=auto: 75%% of system)")
parser.add_argument("--timeout", type=int, default=3600, help="Max execution time in seconds")
parser.add_argument("--max_gpu_percent", type=int, default=95, help="Max GPU utilization percent before pausing")
parser.add_argument("--idle_threshold", type=int, default=15, help="External GPU usage percent to trigger pause")
parser.add_argument("--mode", type=str, choices=["training", "inference", "both"], default="training", help="Worker mode")
parser.add_argument("--inference_port", type=int, default=8080, help="Port for local inference server")
parser.add_argument("--inference_model", type=str, default=None, help="Model path or HF ID to serve for inference")
parser.add_argument("--public_ip", type=str, default=None, help="Public/routable IP for inference (overrides NAT detection)")
args = parser.parse_args()

# --- AUTO-DETECT RAM ---
if args.max_ram == 0:
    args.max_ram = int(psutil.virtual_memory().total * 0.75 / (1024 * 1024))
    print(f"[NODE] Auto-detected RAM limit: {args.max_ram} MB")

# --- PATHS ---
# Handle PyInstaller frozen path
if getattr(sys, 'frozen', False):
    BASE_DIR = Path(sys._MEIPASS) # Internal temp dir for resources
    EXEC_DIR = Path(sys.executable).parent # Where the exe lives
else:
    BASE_DIR = Path.cwd().resolve()
    EXEC_DIR = BASE_DIR

WORKSPACE = EXEC_DIR / "node_workspace"
RUNTIME_DIR = EXEC_DIR / "elysium_runtime" # Embedded Python lives here
JOBS_DIR = EXEC_DIR / "jobs"
KEY_PATH = EXEC_DIR / "elysium_node_key.pem"
NODE_ID_PATH = EXEC_DIR / "node_id.txt"
CONFIG_FILE = EXEC_DIR / "elysium_config.json"

for d in [WORKSPACE, JOBS_DIR]:
    if not d.exists(): d.mkdir(parents=True, exist_ok=True)


# ═══════════════════════════════════════════════════════════════════════════════
# RoleManager — Handles dynamic role transitions from SwarmAllocator
# ═══════════════════════════════════════════════════════════════════════════════

class RoleManager:
    """
    Manages worker role transitions based on SwarmAllocator instructions
    received via heartbeat response. Implements a 4-state FSM:
    STABLE → DRAINING → PRELOADING → TRANSITIONING → STABLE
    """

    VALID_ROLES = {"trainer", "inference", "aggregator", "pipeline_stage",
                   "validator", "preprocessor", "standby"}

    def __init__(self, initial_mode: str = "training"):
        # Map CLI mode to role
        role_map = {"training": "trainer", "inference": "inference", "both": "trainer"}
        self.current_role = role_map.get(initial_mode, "trainer")
        self.transition_state = "stable"
        self.preload_complete = False
        self.idle_since = None
        self._target_role = None
        self._drain_deadline = 0.0
        self._preload_instructions = {}
        self._is_busy = False  # Set by training/inference loops

    def set_busy(self, busy: bool):
        """Called by training/inference loops to signal active work."""
        self._is_busy = busy
        if busy:
            self.idle_since = None
        elif self.idle_since is None:
            self.idle_since = time.time()

    def process_heartbeat_response(self, response: dict):
        """Parse role_assignment from heartbeat response."""
        ra = response.get("role_assignment")
        if not ra:
            return

        assigned_role = ra.get("assigned_role", "")
        if assigned_role not in self.VALID_ROLES:
            return

        # Only start transition if we're stable and role is different
        if assigned_role != self.current_role and self.transition_state == "stable":
            self._target_role = assigned_role
            self._drain_deadline = ra.get("drain_deadline", time.time() + 30)
            self._preload_instructions = ra.get("preload_instructions", {})
            self.transition_state = "draining"
            print(f"[ROLE] Transition started: {self.current_role} → {assigned_role}", flush=True)

    def tick(self):
        """Advance FSM state. Called in main loop (~2s interval)."""
        if self.transition_state == "draining":
            # Check if work is drained or deadline expired
            if not self._is_busy or time.time() > self._drain_deadline:
                self.transition_state = "preloading"
                self._start_preload()

        elif self.transition_state == "preloading":
            if self.preload_complete:
                self.transition_state = "transitioning"
                self._finalize_transition()

        elif self.transition_state == "transitioning":
            # Transition complete
            old = self.current_role
            self.current_role = self._target_role
            self.transition_state = "stable"
            self.preload_complete = False
            self._target_role = None
            print(f"[ROLE] Transition complete: {old} → {self.current_role}", flush=True)

    def _start_preload(self):
        """Begin preloading resources for the new role."""
        # For most roles, preload is instant
        # Inference requires model download — handled asynchronously
        if self._target_role == "inference":
            model_id = self._preload_instructions.get("model_id", "")
            if model_id:
                print(f"[ROLE] Preloading inference model: {model_id}", flush=True)
                # In production: trigger async model download here
                # For now, mark complete immediately (model will be loaded on first request)
            self.preload_complete = True
        else:
            # Trainer, aggregator, validator, preprocessor, standby — no preload needed
            self.preload_complete = True

    def _finalize_transition(self):
        """Final setup before switching to new role."""
        pass  # Subsystem registration handled by master via allocator notifications

    def get_heartbeat_fields(self) -> dict:
        """Fields to include in heartbeat payload."""
        return {
            "current_role": self.current_role,
            "transition_ack": self.transition_state,
            "preload_complete": self.preload_complete,
            "idle_since": self.idle_since,
        }


# --- EXIT CLEANUP (atexit) ---
import atexit

def _node_exit_cleanup():
    try:
        print("[NODE] Exit cleanup...", flush=True)
    except Exception:
        pass
    try:
        from elysium_cleanup import cleanup_training_artifacts, cleanup_gpu
        cleanup_training_artifacts(jobs_dir=str(JOBS_DIR))
        cleanup_gpu()
    except Exception:
        pass

atexit.register(_node_exit_cleanup)

# --- STARTUP CLEANUP (remove orphaned artifacts from previous session) ---
try:
    from elysium_cleanup import cleanup_training_artifacts
    _startup_cleaned = cleanup_training_artifacts(jobs_dir=str(JOBS_DIR))
    if _startup_cleaned:
        print(f"[NODE] Startup cleanup: removed {len(_startup_cleaned)} leftover artifacts")
except ImportError:
    pass

try:
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=FutureWarning)
        import pynvml
except ImportError:
    pynvml = None

# --- HELPER: DOWNLOADER ---
def download_file(url, dest_path, retries=3):
    """Download a file with retry logic and progress indication."""
    for attempt in range(1, retries + 1):
        try:
            print(f"[DOWN] 📥 Downloading {url} (attempt {attempt}/{retries})...", flush=True)
            with requests.get(url, stream=True, timeout=30) as r:
                r.raise_for_status()
                total = int(r.headers.get('content-length', 0))
                downloaded = 0
                last_pct = -1
                with open(dest_path, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = int(downloaded / total * 100)
                            if pct >= last_pct + 10:  # Print every 10%
                                print(f"[DOWN] ... {pct}% ({downloaded // (1024*1024)}MB / {total // (1024*1024)}MB)", flush=True)
                                last_pct = pct
            print(f"[DOWN] ✅ Saved to {dest_path}", flush=True)
            return
        except Exception as e:
            print(f"[DOWN] ⚠️ Download failed (attempt {attempt}): {e}", flush=True)
            # Clean up partial file
            if os.path.exists(dest_path):
                try: os.remove(dest_path)
                except OSError: pass
            if attempt == retries:
                raise
            time.sleep(2 * attempt)  # Exponential backoff

# --- NVIDIA-SMI PATH HELPER ---
def _find_nvidia_smi():
    """Find nvidia-smi executable, checking common Windows paths if not in PATH."""
    if shutil.which("nvidia-smi"):
        return "nvidia-smi"
    # Common Windows install locations
    candidates = [
        r"C:\Windows\System32\nvidia-smi.exe",
        r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        os.path.join(os.environ.get("ProgramFiles", ""), "NVIDIA Corporation", "NVSMI", "nvidia-smi.exe"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None

# --- RUNTIME MANAGER ---
class RuntimeManager:
    def __init__(self):
        self.python_exec = self._setup_embedded_runtime()
        self.active_process = None
        self.start_time = 0

    def _ensure_pth_config(self):
        """Ensures the ._pth file has 'import site' uncommented to enable pip."""
        try:
            pth_files = list(RUNTIME_DIR.glob("*._pth"))
            if pth_files:
                pth_file = pth_files[0]
                with open(pth_file, 'r') as f: content = f.read()
                
                if "#import site" in content:
                    print("[RUNTIME] 🛠️ Enabling 'import site' in ._pth config...", flush=True)
                    content = content.replace("#import site", "import site")
                    with open(pth_file, 'w') as f: f.write(content)
        except Exception as e:
            print(f"[RUNTIME] ⚠️ Failed to update .pth config: {e}")

    def _setup_embedded_runtime(self):
        """
        Sets up a standalone Python environment.
        On Windows: Downloads Python Embeddable Zip.
        On Linux/Mac: Falls back to system python or venv (per pivot request constraint).
        """
        global pynvml

        if platform.system() != "Windows":
            # Fallback for Linux/Dev environment
            print("[RUNTIME] 🐧 Linux detected. Using system python/venv fallback.", flush=True)
            return sys.executable

        python_exe = RUNTIME_DIR / "python.exe"

        # Already set up — just validate
        if python_exe.exists():
            self._ensure_pth_config()
            self._ensure_pynvml(str(python_exe))
            return str(python_exe)

        print("[RUNTIME] ⚙️ Setting up Invisible Runtime (Embedded Python)...", flush=True)
        print("[RUNTIME] This is a one-time setup. Please wait...", flush=True)
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)

        # 1. Download Python Zip
        zip_path = RUNTIME_DIR / "python.zip"
        try:
            download_file(PYTHON_EMBED_URL, zip_path)
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                zip_ref.extractall(RUNTIME_DIR)
            os.remove(zip_path)

            # 2. Fix import site (Crucial for pip)
            self._ensure_pth_config()

            # 3. Install Pip
            get_pip_path = RUNTIME_DIR / "get-pip.py"
            download_file(GET_PIP_URL, get_pip_path)
            subprocess.check_call([str(python_exe), str(get_pip_path)])

            # 4. Install pynvml early so hardware detection works
            self._ensure_pynvml(str(python_exe))

            # 5. Install PyTorch with CUDA support
            self._install_pytorch_cuda(str(python_exe))

            # 6. Mark setup complete
            setup_marker = RUNTIME_DIR / ".setup_complete"
            setup_marker.touch()

            print("[RUNTIME] ✅ Runtime Ready.", flush=True)
            return str(python_exe)

        except Exception as e:
            print(f"[RUNTIME] ❌ Setup Failed: {e}", flush=True)
            # Clean up broken runtime so next launch retries from scratch
            if RUNTIME_DIR.exists():
                setup_marker = RUNTIME_DIR / ".setup_complete"
                if not setup_marker.exists():
                    print("[RUNTIME] Cleaning up incomplete runtime...", flush=True)
                    try: shutil.rmtree(RUNTIME_DIR)
                    except OSError: pass
            return sys.executable  # Last resort fallback

    def _ensure_pynvml(self, python_exe):
        """Install pynvml into the embedded runtime and import it."""
        global pynvml
        if pynvml is not None:
            return
        try:
            subprocess.run(
                [python_exe, "-m", "pip", "install", "pynvml"],
                capture_output=True, timeout=120
            )
            import pynvml as _pynvml
            pynvml = _pynvml
            print("[RUNTIME] ✅ pynvml installed for GPU detection.", flush=True)
        except Exception:
            print("[RUNTIME] ⚠️ Could not install pynvml. Using nvidia-smi fallback.", flush=True)
    
    def _install_pytorch_cuda(self, python_exe):
        """Detect GPU and install PyTorch with appropriate CUDA version."""
        import re

        cuda_version = None
        nvsmi = _find_nvidia_smi()

        if not nvsmi:
            print("[RUNTIME] ⚠️ nvidia-smi not found. Installing CPU PyTorch.", flush=True)
            self._install_pytorch_cpu(python_exe)
            return

        # Try to detect CUDA version via nvidia-smi
        try:
            result = subprocess.run(
                [nvsmi, "--query-gpu=driver_version", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=10
            )
            if result.returncode == 0:
                print("[RUNTIME] 🎮 NVIDIA GPU detected!", flush=True)

                # Check CUDA version
                result = subprocess.run(
                    [nvsmi], capture_output=True, text=True, timeout=10
                )
                output = result.stdout

                # Parse CUDA version from nvidia-smi output
                cuda_match = re.search(r'CUDA Version:\s*(\d+)\.(\d+)', output)
                if cuda_match:
                    major = int(cuda_match.group(1))
                    minor = int(cuda_match.group(2))

                    if major >= 12 and minor >= 8:
                        cuda_version = "cu128"  # Blackwell (RTX 50xx)
                    elif major >= 12 and minor >= 4:
                        cuda_version = "cu124"  # Ada Lovelace (RTX 40xx)
                    elif major >= 12:
                        cuda_version = "cu121"
                    elif major >= 11 and minor >= 8:
                        cuda_version = "cu118"
                    else:
                        cuda_version = "cu118"
                else:
                    cuda_version = "cu124"  # Safe default for modern GPUs

                print(f"[RUNTIME] 🔧 Installing PyTorch with CUDA: {cuda_version}", flush=True)
            else:
                print("[RUNTIME] ⚠️ nvidia-smi returned error. Installing CPU PyTorch.", flush=True)
                self._install_pytorch_cpu(python_exe)
                return

        except (FileNotFoundError, subprocess.TimeoutExpired):
            print("[RUNTIME] ⚠️ No NVIDIA GPU detected. Installing CPU PyTorch.", flush=True)
            self._install_pytorch_cpu(python_exe)
            return

        if cuda_version:
            try:
                # Install CUDA PyTorch directly (don't uninstall first — fresh runtime has nothing)
                pip_cmd = [
                    python_exe, "-m", "pip", "install",
                    "torch", "torchvision", "torchaudio",
                    "--index-url", f"https://download.pytorch.org/whl/{cuda_version}"
                ]

                print("[RUNTIME] 📦 Downloading PyTorch CUDA (this may take a few minutes)...", flush=True)
                result = subprocess.run(pip_cmd, timeout=900, capture_output=True, text=True)
                if result.returncode == 0:
                    print("[RUNTIME] ✅ PyTorch CUDA installed!", flush=True)
                else:
                    print(f"[RUNTIME] ⚠️ CUDA install failed. Falling back to CPU PyTorch.", flush=True)
                    print(f"[RUNTIME] pip error: {result.stderr[-500:]}", flush=True)
                    self._install_pytorch_cpu(python_exe)

            except Exception as e:
                print(f"[RUNTIME] ⚠️ CUDA PyTorch install failed: {e}. Falling back to CPU.", flush=True)
                self._install_pytorch_cpu(python_exe)

    def _install_pytorch_cpu(self, python_exe):
        """Fallback: install CPU-only PyTorch."""
        try:
            pip_cmd = [
                python_exe, "-m", "pip", "install",
                "torch", "torchvision", "torchaudio",
                "--index-url", "https://download.pytorch.org/whl/cpu"
            ]
            print("[RUNTIME] 📦 Installing PyTorch CPU...", flush=True)
            subprocess.run(pip_cmd, timeout=600)
            print("[RUNTIME] ✅ PyTorch CPU installed.", flush=True)
        except Exception as e:
            print(f"[RUNTIME] ❌ PyTorch CPU install also failed: {e}", flush=True)

    def install_dependencies(self, job_dir, script_name="train.py"):
        """Installs dependencies listed in requirements.txt or heuristically detected."""
        req_file = job_dir / "requirements.txt"
        packages = []
        
        if req_file.exists():
            print("[RUNTIME] 📦 Found requirements.txt", flush=True)
            subprocess.call([self.python_exec, "-m", "pip", "install", "-r", str(req_file)], cwd=str(RUNTIME_DIR))
            return

        # Heuristic scan
        try:
            script_path = job_dir / script_name
            if not script_path.exists():
                print(f"[RUNTIME] ⚠️ Script {script_name} not found for dependency scan.", flush=True)
                return

            with open(script_path, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # Check if els library is present - if so, force peft and trl
            els_dir = job_dir / "els"
            if els_dir.exists():
                packages.extend(['peft', 'trl'])
                print("[RUNTIME] 📦 ELS detected - adding peft and trl dependencies.", flush=True)
            
            
            common_libs = {
                'torch': 'torch', 
                'numpy': 'numpy', 
                'pandas': 'pandas', 
                'transformers': 'transformers', 
                'sklearn': 'scikit-learn',
                'datasets': 'datasets',
                'dill': 'dill',
                'hivemind': 'hivemind',
                'accelerate': 'accelerate',
                'requests': 'requests',
                'peft': 'peft',
                'trl': 'trl',
            }
            for lib, pkg in common_libs.items():
                if f"import {lib}" in content or f"from {lib}" in content:
                    if pkg not in packages:
                        packages.append(pkg)
            
            if packages:
                print(f"[RUNTIME] 📦 Auto-installing: {packages}", flush=True)
                # Install into the embedded Lib/site-packages
                cmd = [self.python_exec, "-m", "pip", "install"] + packages
                subprocess.call(cmd, cwd=str(RUNTIME_DIR))
                
        except Exception as e:
            print(f"[RUNTIME] ⚠️ Dependency check warning: {e}")

    def run_job(self, job_id, code_url, env_vars={}, entry_point="train.py", data_url=None):
        # Pre-flight cleanup: offload dir + GPU cache + stale jobs
        try:
            from elysium_cleanup import cleanup_training_artifacts, cleanup_gpu
            cleanup_training_artifacts(jobs_dir=str(JOBS_DIR))
            cleanup_gpu()
            print("[JOB] Pre-flight cleanup complete", flush=True)
        except Exception:
            pass

        job_dir = JOBS_DIR / job_id
        job_dir.mkdir(exist_ok=True)
        
        # Download Data Shard
        if data_url:
            try:
                if data_url.startswith("/"): data_url = f"{args.master_url}{data_url}"
                print(f"[JOB] 📥 Downloading Data Shard: {data_url}...", flush=True)
                download_file(data_url, job_dir / "data.json")
            except Exception as e:
                print(f"[JOB] ❌ Data Download Failed: {e}", flush=True)
                return False
        
        # Download Payload (The new way - Secure JSON)
        if code_url and (code_url.endswith('.pkl') or code_url.endswith('.json')):
             try:
                is_json = code_url.endswith('.json')
                filename = "job_config.json" if is_json else "payload.pkl"
                
                if code_url.startswith("/"): code_url = f"{args.master_url}{code_url}"
                print(f"[JOB] 📥 Downloading Configuration: {code_url}...", flush=True)
                download_file(code_url, job_dir / filename)
                
                # Check for runner script in workspace, copy it to job dir
                runner_src = EXEC_DIR / "elysium_runner.py"
                if not runner_src.exists():
                    runner_src = BASE_DIR / "elysium_runner.py" # Fallback
                
                if runner_src.exists():
                    shutil.copy(runner_src, job_dir / "elysium_runner.py")
                else:
                    print("[JOB] ❌ CRITICAL: elysium_runner.py not found in Node directory!")
                    return False

                # Copy elysium_logging.py
                logging_src = EXEC_DIR / "elysium_logging.py"
                if not logging_src.exists():
                    logging_src = BASE_DIR / "elysium_logging.py"
                
                if logging_src.exists():
                    shutil.copy(logging_src, job_dir / "elysium_logging.py")
                else:
                    print("[JOB] ⚠️ elysium_logging.py not found. Runner may fail.", flush=True)
                
                # Make els module available to job via PYTHONPATH (avoid copying)
                els_src = EXEC_DIR / "els"
                if not els_src.exists():
                    els_src = BASE_DIR / "els"

                if els_src.exists():
                    els_parent = str(els_src.parent)
                    existing = env_vars.get("PYTHONPATH", "")
                    env_vars["PYTHONPATH"] = f"{els_parent}{os.pathsep}{existing}" if existing else els_parent
                    print(f"[JOB] 📦 ELS library linked via PYTHONPATH: {els_parent}", flush=True)
                else:
                    print("[JOB] ⚠️ els module not found. Training may fail.", flush=True)
                    
                entry_point = "elysium_runner.py"
             except Exception as e:
                print(f"[JOB] ❌ Payload Download Failed: {e}", flush=True)
                return False

        # Download Code (Legacy Support) — disabled by default for security
        elif code_url:
            print(f"[JOB] ⚠️ Legacy code download is disabled for security. "
                  f"Use JSON config payloads instead.", flush=True)
            print(f"[JOB] Set ELYSIUM_ALLOW_LEGACY=1 to enable (NOT recommended).", flush=True)
            if not os.environ.get("ELYSIUM_ALLOW_LEGACY"):
                return False
            try:
                if code_url.startswith("/"): code_url = f"{args.master_url}{code_url}"
                print(f"[JOB] 📥 Downloading payload...", flush=True)
                r = requests.get(code_url)

                script_path = job_dir / entry_point
                if code_url.endswith('.zip'):
                    zip_path = job_dir / "source.zip"
                    with open(zip_path, 'wb') as f: f.write(r.content)
                    with zipfile.ZipFile(zip_path, 'r') as z: z.extractall(job_dir)
                else:
                    with open(script_path, 'wb') as f: f.write(r.content)
            except Exception as e:
                print(f"[JOB] ❌ Legacy Download Failed: {e}", flush=True)
                return False

        # Execution Phase (Common) — with sandbox isolation
        try:
            self.install_dependencies(job_dir, entry_point)

            print(f"[JOB] 🚀 Starting Execution of {entry_point}...", flush=True)
            run_env = os.environ.copy()
            run_env.update(env_vars)

            self.start_time = time.time()

            if HAS_SANDBOX:
                # Sandboxed execution with OS-level resource limits
                sandbox_config = SandboxConfig(
                    max_memory_bytes=args.max_ram * 1024 * 1024,
                    max_execution_seconds=args.timeout,
                )
                self._sandbox = SandboxedProcess(sandbox_config)
                self._sandbox.set_workspace(job_dir)

                if self._sandbox.start(
                    cmd=[self.python_exec, entry_point],
                    cwd=str(job_dir),
                    env=run_env,
                ):
                    self.active_process = self._sandbox._process
                    print(f"[JOB] 🛡️ Process sandboxed (PID={self._sandbox.pid})", flush=True)
                else:
                    print(f"[JOB] ⚠️ Sandbox start failed, falling back to direct execution", flush=True)
                    self._sandbox = None
                    self.active_process = subprocess.Popen(
                        [self.python_exec, entry_point],
                        cwd=str(job_dir), env=run_env,
                        stdout=None, stderr=None,
                    )
            else:
                self._sandbox = None
                self.active_process = subprocess.Popen(
                    [self.python_exec, entry_point],
                    cwd=str(job_dir), env=run_env,
                    stdout=None, stderr=None,
                )

            return True
        except Exception as e:
            print(f"[JOB] ❌ Start Failed: {e}")
            logger.exception("Job start failed")
            return False

    def stop_job(self):
        if self.active_process:
            # Use sandbox cleanup if available (terminates via Job Object/cgroup)
            if hasattr(self, '_sandbox') and self._sandbox is not None:
                try:
                    self._sandbox.cleanup(secure_wipe=True)
                    print("[JOB] Sandbox cleaned up securely", flush=True)
                except Exception as e:
                    logger.warning(f"Sandbox cleanup failed: {e}")
                self._sandbox = None
            else:
                try:
                    parent = psutil.Process(self.active_process.pid)
                    for child in parent.children(recursive=True):
                        child.kill()
                    parent.kill()
                except psutil.NoSuchProcess:
                    pass  # Process already exited
                except Exception as e:
                    logger.warning(f"Process termination failed: {e}")
            self.active_process = None
            # Post-stop cleanup: offload dir + GPU cache
            try:
                from elysium_cleanup import cleanup_training_artifacts, cleanup_gpu
                cleanup_training_artifacts()
                cleanup_gpu()
            except Exception:
                pass

# --- WATCHDOG ---
class ResourceWatchdog(threading.Thread):
    def __init__(self, runtime_mgr):
        super().__init__(daemon=True)
        self.mgr = runtime_mgr
        self.max_gpu_percent = int(os.environ.get('ELYSIUM_MAX_GPU_PERCENT', str(args.max_gpu_percent)))
        self.idle_threshold = int(os.environ.get('ELYSIUM_IDLE_THRESHOLD', str(args.idle_threshold)))
        self.training_paused = False
        self._training_pid = None
        self._inference_pid = None

    def _check_external_gpu_usage(self):
        """Check if non-Elysium processes are using significant GPU."""
        if not pynvml:
            return 0
        try:
            pynvml.nvmlInit()
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            # Get per-process GPU usage to exclude our own training/inference processes
            our_pids = set()
            for pid in (self._training_pid, self._inference_pid):
                if pid:
                    our_pids.add(pid)
                    try:
                        parent = psutil.Process(pid)
                        for child in parent.children(recursive=True):
                            our_pids.add(child.pid)
                    except Exception:
                        pass
            # Sum GPU memory used by non-Elysium processes
            external_mem = 0
            try:
                procs = pynvml.nvmlDeviceGetComputeRunningProcesses(handle)
                total_mem = pynvml.nvmlDeviceGetMemoryInfo(handle).total
                for p in procs:
                    if p.pid not in our_pids:
                        external_mem += (p.usedGpuMemory or 0)
                pynvml.nvmlShutdown()
                # Return external usage as percentage of total VRAM
                if total_mem > 0:
                    return int(external_mem / total_mem * 100)
                return 0
            except Exception:
                # Fallback: if per-process query fails, never pause
                pynvml.nvmlShutdown()
                return 0
        except Exception:
            return 0

    def _pause_training(self):
        """Pause the training process to free GPU for user."""
        if self.training_paused or not self._training_pid:
            return
        try:
            proc = psutil.Process(self._training_pid)
            proc.suspend()
            self.training_paused = True
            print("[WATCHDOG] Training paused — external GPU usage detected.", flush=True)
        except Exception as e:
            print(f"[WATCHDOG] Failed to pause training: {e}", flush=True)

    def _resume_training(self):
        """Resume training when GPU is available again."""
        if not self.training_paused or not self._training_pid:
            return
        try:
            proc = psutil.Process(self._training_pid)
            proc.resume()
            self.training_paused = False
            print("[WATCHDOG] Training resumed — GPU available.", flush=True)
        except Exception as e:
            print(f"[WATCHDOG] Failed to resume training: {e}", flush=True)

    def set_training_pid(self, pid):
        """Set the PID of the current training/inference process for pause/resume."""
        self._training_pid = pid

    def set_inference_pid(self, pid):
        """Set the PID of the inference server process."""
        self._inference_pid = pid

    def run(self):
        while True:
            if self.mgr.active_process:
                try:
                    proc = psutil.Process(self.mgr.active_process.pid)
                    mem_percent = proc.memory_percent()
                    cpu_percent = proc.cpu_percent(interval=1)

                    # Kill Limits
                    if mem_percent > 85.0:
                        print(f"[WATCHDOG] KILL: Memory limit exceeded ({mem_percent:.1f}%)", flush=True)
                        self.mgr.stop_job()

                    if cpu_percent > 95.0 and (time.time() - self.mgr.start_time) > 60:
                        pass

                    if (time.time() - self.mgr.start_time) > args.timeout:
                        print(f"[WATCHDOG] KILL: Timeout ({args.timeout}s)", flush=True)
                        self.mgr.stop_job()

                    # GPU utilization check — pause/resume based on external usage
                    gpu_usage = self._check_external_gpu_usage()
                    if gpu_usage > self.max_gpu_percent:
                        # GPU is over the limit — pause training to yield to user
                        self._pause_training()
                    elif self.training_paused and gpu_usage < self.idle_threshold:
                        # GPU usage dropped below idle threshold — safe to resume
                        self._resume_training()

                except psutil.NoSuchProcess:
                    self.mgr.active_process = None
                    self.training_paused = False
                    self._training_pid = None
            time.sleep(2)

# --- INFERENCE SERVER ---
class InferenceServer:
    """Manages a local `els serve` subprocess for inference workloads."""

    def __init__(self, python_exec, port=8080):
        self.python_exec = python_exec
        self.port = port
        self.process = None
        self.model_id = None
        self._healthy = False
        self.measured_capacity = 0.0  # tokens/sec, updated via benchmark

    def start(self, model_path):
        """Launch `els serve --model <path> --port <port>` as subprocess."""
        if self.process and self.process.poll() is None:
            print(f"[INFERENCE] Server already running on port {self.port}", flush=True)
            return True

        self.model_id = os.path.basename(model_path) if os.path.sep in str(model_path) else str(model_path)
        cmd = [
            self.python_exec, "-m", "els", "serve",
            "--model", str(model_path),
            "--port", str(self.port),
            "--host", "0.0.0.0",
        ]
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        print(f"[INFERENCE] Starting server: {' '.join(cmd)}", flush=True)
        try:
            self.process = subprocess.Popen(
                cmd, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1,
            )
            # Wait a bit for startup
            time.sleep(3)
            if self.process.poll() is not None:
                out = self.process.stdout.read() if self.process.stdout else ""
                # Fallback to system python if embedded runtime lacks els
                if "No module named els" in out and self.python_exec != sys.executable:
                    print(f"[INFERENCE] Embedded runtime missing els, falling back to system Python", flush=True)
                    self.python_exec = sys.executable
                    cmd[0] = sys.executable
                    self.process = subprocess.Popen(
                        cmd, env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True, bufsize=1,
                    )
                    time.sleep(3)
                    if self.process.poll() is not None:
                        out = self.process.stdout.read() if self.process.stdout else ""
                        print(f"[INFERENCE] Server exited immediately: {out[:500]}", flush=True)
                        self.process = None
                        return False
                else:
                    print(f"[INFERENCE] Server exited immediately: {out[:500]}", flush=True)
                    self.process = None
                    return False
            print(f"[INFERENCE] Server started (PID {self.process.pid}) on port {self.port}", flush=True)
            return True
        except Exception as e:
            print(f"[INFERENCE] Failed to start server: {e}", flush=True)
            self.process = None
            return False

    def stop(self):
        """Kill the inference subprocess."""
        if self.process:
            try:
                parent = psutil.Process(self.process.pid)
                for child in parent.children(recursive=True):
                    child.kill()
                parent.kill()
            except (psutil.NoSuchProcess, Exception):
                pass
            self.process = None
            self._healthy = False
            print("[INFERENCE] Server stopped.", flush=True)

    def health_check(self):
        """GET /health on localhost:port — returns True if healthy."""
        if not self.process or self.process.poll() is not None:
            self._healthy = False
            return False
        try:
            r = requests.get(f"http://127.0.0.1:{self.port}/health", timeout=3)
            self._healthy = r.status_code == 200
            return self._healthy
        except Exception:
            self._healthy = False
            return False

    @property
    def is_running(self):
        return self.process is not None and self.process.poll() is None

    @property
    def pid(self):
        return self.process.pid if self.process else None

    def measure_capacity(self):
        """Benchmark inference speed by sending a short test prompt and measuring tokens/sec."""
        if not self._healthy:
            return
        try:
            t0 = time.time()
            r = requests.post(
                f"http://127.0.0.1:{self.port}/v1/chat/completions",
                json={
                    "messages": [{"role": "user", "content": "Say hello"}],
                    "max_tokens": 32,
                    "stream": False,
                },
                timeout=30,
            )
            elapsed = time.time() - t0
            if r.status_code == 200:
                data = r.json()
                usage = data.get("usage", {})
                total_tokens = usage.get("completion_tokens", 0) or usage.get("total_tokens", 0)
                if total_tokens > 0 and elapsed > 0:
                    self.measured_capacity = round(total_tokens / elapsed, 1)
                    print(f"[INFERENCE] Capacity benchmark: {self.measured_capacity} tok/s", flush=True)
        except Exception:
            pass  # Don't fail on benchmark errors

    def drain_output(self):
        """Read and print any available output from the inference process."""
        if self.process and self.process.stdout:
            try:
                import select
                # Non-blocking read
                while True:
                    line = self.process.stdout.readline()
                    if not line:
                        break
                    print(f"[INFERENCE] {line.strip()}", flush=True)
            except Exception:
                pass


# --- MAIN ---
def main():
    print("--- ELYSIUM NODE (INVISIBLE RUNTIME) ---", flush=True)
    
    # 1. Identity
    if not KEY_PATH.exists():
        pk = elysium_crypto.generate_key()
        elysium_crypto.save_key(pk, KEY_PATH)
    
    # 2. Runtime
    runtime = RuntimeManager()
    watchdog = ResourceWatchdog(runtime)
    watchdog.start()

    # 2.1 Inference Server (if mode is inference or both)
    inference_server = None
    if args.mode in ("inference", "both") and args.inference_model:
        inference_server = InferenceServer(runtime.python_exec, port=args.inference_port)
        if inference_server.start(args.inference_model):
            print(f"[NODE] Inference server started for model: {args.inference_model}", flush=True)
            # Track inference PID in watchdog for GPU yield
            if inference_server.pid:
                watchdog.set_training_pid(inference_server.pid)
        else:
            print("[NODE] WARNING: Inference server failed to start, falling back to training-only", flush=True)
            inference_server = None

    # 2.2 RoleManager for SwarmAllocator dynamic role assignment
    role_manager = RoleManager(initial_mode=args.mode)
    print(f"[NODE] RoleManager initialized (initial role: {role_manager.current_role})", flush=True)

    # 2.5 P2P DHT Initialization
    # Start a DHT node on localhost. Initial peers would be a known bootstrap node.
    # For this MVP, we might run a separate DHT process or just init locally.
    # To keep "Invisible Runtime" clean, we'll try to use the embedded python if possible,
    # but hivemind needs a running event loop.
    # For now, let's just log it. Real P2P requires a proper async loop structure.
    print("[NODE] 🕸️ Joining P2P Swarm...", flush=True)
    # dht = hivemind.DHT(initial_peers=[...], start=True) 
    # Global 'dht' object would be here.

    
    # 3. Register
    pk = elysium_crypto.load_key(KEY_PATH)
    pub = elysium_crypto.get_public_key_pem(pk)
    wid = hashlib.sha256(pub.encode()).hexdigest()[:12]
    
    # Load wallet_id from config for credit attribution
    _node_wallet_id = None
    try:
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, 'r') as f:
                _node_wallet_id = json.load(f).get('wallet_id')
    except Exception:
        pass

    print(f"[NODE] Worker ID: {wid} (Wallet: {_node_wallet_id or 'not linked'})", flush=True)
    print(f"[NODE] Polling Master at {args.master_url}...", flush=True)

    # Generate worker token for authenticated requests
    worker_token = None
    if HAS_AUTH:
        worker_token = generate_worker_token(wid)
        print(f"[NODE] 🔐 Worker token generated for authenticated API calls", flush=True)

    # mTLS Registration with Master
    node_authenticator = None
    if HAS_MTLS:
        try:
            mtls_keypair = Ed25519Keypair.generate()
            node_authenticator = NodeAuthenticator(
                identity_keypair=mtls_keypair,
                storage_path=str(EXEC_DIR / ".elysium" / "auth")
            )

            if not node_authenticator.is_authenticated() or node_authenticator.needs_renewal():
                print("[NODE] Registering with Master via mTLS...", flush=True)
                # Step 1: Request challenge
                challenge_resp = requests.post(
                    f"{args.master_url}/api/node/register/challenge",
                    json={"public_key": node_authenticator.get_public_key().hex()},
                    timeout=10
                )
                if challenge_resp.status_code == 200:
                    challenge_data = challenge_resp.json()
                    challenge_bytes = bytes.fromhex(challenge_data["challenge"])
                    ca_public_key = bytes.fromhex(challenge_data["ca_public_key"])

                    # Step 2: Sign challenge and get certificate
                    signature = node_authenticator.sign_challenge(challenge_bytes)
                    cert_resp = requests.post(
                        f"{args.master_url}/api/node/register/certificate",
                        json={
                            "challenge_id": challenge_data["challenge_id"],
                            "signature": signature.hex()
                        },
                        timeout=10
                    )
                    if cert_resp.status_code == 200:
                        cert_data = cert_resp.json()
                        from elysium_mtls import NodeCertificate
                        cert = NodeCertificate.from_bytes(bytes.fromhex(cert_data["certificate"]))
                        node_authenticator.set_master_public_key(ca_public_key)
                        node_authenticator.store_certificate(cert)
                        print(f"[NODE] mTLS certificate obtained. Node ID: {cert.node_id}, expires: {cert.expires_at}", flush=True)
                    else:
                        print(f"[NODE] mTLS certificate request failed: {cert_resp.status_code}", flush=True)
                else:
                    print(f"[NODE] mTLS challenge request failed: {challenge_resp.status_code}", flush=True)
            else:
                print("[NODE] mTLS certificate valid, skipping re-registration", flush=True)
        except Exception as e:
            print(f"[NODE] mTLS registration failed (non-fatal): {e}", flush=True)
            node_authenticator = None

    def _auth_headers():
        """Return headers with worker authentication."""
        h = {"X-Worker-ID": wid}
        if worker_token:
            h["X-Worker-Token"] = worker_token
        # Include mTLS headers if authenticated
        if node_authenticator and node_authenticator.is_authenticated():
            try:
                mtls_headers = node_authenticator.create_auth_header(b"")
                h.update(mtls_headers)
            except Exception:
                pass
        return h

    # ── Async Heartbeat Daemon ──────────────────────────────────────
    # Runs in a background thread so heartbeat NEVER blocks the training loop.
    # The main loop updates the shared payload dict; the daemon POSTs it.
    class _HeartbeatDaemon(threading.Thread):
        """Non-blocking heartbeat sender. Runs every 2s in a daemon thread."""

        def __init__(self, master_url, auth_headers_fn):
            super().__init__(daemon=True, name="heartbeat-daemon")
            self._master_url = master_url
            self._auth_headers = auth_headers_fn
            self._stop = threading.Event()
            self._lock = threading.Lock()
            self._payload = {}
            self._last_response = None
            self._rtt_ms = 0.0
            self._consecutive_failures = 0

        def update(self, data: dict):
            with self._lock:
                self._payload = data

        @property
        def last_response(self):
            return self._last_response

        @property
        def rtt_ms(self):
            return self._rtt_ms

        def stop(self):
            self._stop.set()

        def run(self):
            while not self._stop.is_set():
                try:
                    with self._lock:
                        data = dict(self._payload)
                    if data:
                        t0 = time.time()
                        resp = requests.post(
                            f"{self._master_url}/api/job/heartbeat",
                            json=data,
                            headers=self._auth_headers(),
                            timeout=5,
                        )
                        self._rtt_ms = (time.time() - t0) * 1000.0
                        if resp.status_code == 200:
                            self._last_response = resp.json()
                            self._consecutive_failures = 0
                        else:
                            self._consecutive_failures += 1
                except requests.exceptions.Timeout:
                    self._consecutive_failures += 1
                    if self._consecutive_failures % 5 == 0:
                        print(f"[NODE] Heartbeat timeout ({self._consecutive_failures}x)", flush=True)
                except Exception as e:
                    self._consecutive_failures += 1
                    if self._consecutive_failures % 10 == 0:
                        print(f"[NODE] Heartbeat error ({self._consecutive_failures}x): {e}", flush=True)

                self._stop.wait(2)  # Non-blocking 2-second sleep

    _hb_daemon = _HeartbeatDaemon(args.master_url, _auth_headers)
    _hb_daemon.start()
    print("[NODE] Heartbeat daemon started (async, 2s interval, timeout=5s)", flush=True)

    # Loop
    last_job = None
    poll_count = 0
    while True:
        try:
            poll_count += 1
            if poll_count % 10 == 1:  # Show every 10 polls
                mode_label = f" [{args.mode}]" if args.mode != "training" else ""
                print(f"[NODE] 📡 Polling...{mode_label} ({poll_count})", flush=True)

            # Drain inference server output
            if inference_server and inference_server.is_running:
                inference_server.drain_output()

            # Training poll — skip if inference-only mode
            if args.mode != "inference":
                r = requests.get(f"{args.master_url}/api/job/current", headers=_auth_headers(), timeout=5)
                if r.status_code != 200 and poll_count % 10 == 1:
                    print(f"[NODE] ⚠️ Poll returned {r.status_code}: {r.text[:100]}", flush=True)
                if r.status_code == 200:
                    meta = r.json().get('meta', {})
                    jid = meta.get('job_id')
                    status = meta.get('status')

                    # Check Config Assignment
                    if status == 'ACTIVE' and jid != last_job:
                        conf = requests.get(f"{args.master_url}/api/job/config/{wid}",
                                            headers=_auth_headers())
                        if conf.status_code == 200 and conf.json().get('status') == 'ASSIGNED':
                            print(f"[NODE] 🆕 Job Assigned: {jid}")
                            runtime.stop_job()

                            # Use the specific worker config assigned by Master
                            spec = conf.json().get('config')

                            # Determine Entry Point
                            entry_point = "train.py"
                            algo_spec = spec.get('AlgorithmSpecification', {})
                            if 'ContainerEntrypoint' in algo_spec:
                                ep = algo_spec['ContainerEntrypoint']
                                if isinstance(ep, list) and len(ep) > 0:
                                    entry_point = ep[0]
                                elif isinstance(ep, str):
                                    entry_point = ep

                            # Determine URL (Config or Code)
                            target_url = spec.get('ConfigUrl') or spec.get('CodeUrl')

                            # Prepare Env variables based on Spec
                            run_env = {
                                "ELYSIUM_JOB_ID": jid,
                                "ELYSIUM_WORKER_ID": wid,
                                "SHARD_START": str(spec.get('HyperParameters', {}).get('shard_start', 0)),
                                "SHARD_END": str(spec.get('HyperParameters', {}).get('shard_end', 0)),
                                "SHARD_TOTAL": str(spec.get('HyperParameters', {}).get('shard_total', 0)),
                                "PYTHONUNBUFFERED": "1",
                                "PYTHONIOENCODING": "utf-8",
                            }

                            # Pass master URL so runner connects to the correct port
                            run_env["ELYSIUM_MASTER_URL"] = args.master_url

                            # Pass worker auth token so runner can authenticate with master
                            if worker_token:
                                run_env["ELYSIUM_WORKER_TOKEN"] = worker_token
                                run_env["ELYSIUM_WORKER_AUTH_ID"] = wid

                            # Pass HF Token from environment dictionary
                            if "Environment" in spec and "HF_TOKEN" in spec["Environment"]:
                                run_env["HF_TOKEN"] = spec["Environment"]["HF_TOKEN"]
                            elif os.environ.get("HF_TOKEN"):
                                run_env["HF_TOKEN"] = os.environ.get("HF_TOKEN")

                            # Pipeline-parallel: pass stage assignment via environment
                            if "Environment" in spec:
                                for env_key in ("ELYSIUM_PIPELINE_STAGE",
                                                "ELYSIUM_P2P_PORT"):
                                    if env_key in spec["Environment"]:
                                        run_env[env_key] = spec["Environment"][env_key]

                            started = runtime.run_job(jid, target_url, run_env, entry_point=entry_point, data_url=spec.get('DataUrl'))
                            if started and runtime.active_process:
                                watchdog.set_training_pid(runtime.active_process.pid)
                            last_job = jid

                    # Global Stop
                    if status != 'ACTIVE' and runtime.active_process:
                        runtime.stop_job()
                        last_job = None

                # Stream Output
                if runtime.active_process:
                    # If piping is disabled (None), checking stdout will fail or be None
                    if runtime.active_process.stdout:
                        line = runtime.active_process.stdout.readline()
                        if line: print(f"[JOB] {line.strip()}", flush=True)

                        if runtime.active_process.poll() is not None:
                             # Drain
                            remaining = runtime.active_process.stdout.read()
                            if remaining: print(f"[JOB] {remaining.strip()}", flush=True)
                            runtime.active_process = None
                    else:
                        # Not piping, just check if dead
                        if runtime.active_process.poll() is not None:
                             print(f"[JOB] 🏁 Process exited with code {runtime.active_process.returncode}", flush=True)
                             runtime.active_process = None
            
            # ── Heartbeat (async via daemon thread) ──
            # Build payload and hand off to daemon — NEVER blocks this loop.
            hw = get_hardware_profile()
            wallet_id = None
            try:
                if CONFIG_FILE.exists():
                    with open(CONFIG_FILE, 'r') as f:
                        config = json.load(f)
                        wallet_id = config.get('wallet_id')
            except (json.JSONDecodeError, IOError):
                pass

            heartbeat_data = {
                "worker_id": wid,
                "public_key": pub,
                "hardware": hw,
                "wallet_id": wallet_id,
                "worker_mode": args.mode,
                **role_manager.get_heartbeat_fields(),
            }

            heartbeat_data["network"] = {
                "send_ts": time.time(),
                "rtt_ms": _hb_daemon.rtt_ms,
                "estimated_bandwidth_mbps": hw.get("bandwidth_mbps", 0.0),
            }

            # GPU utilization
            try:
                import subprocess as _sp
                _nvout = _sp.check_output(
                    ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                    timeout=3
                ).decode().strip()
                heartbeat_data["gpu_utilization"] = float(_nvout.split("\n")[0]) / 100.0
            except Exception:
                heartbeat_data["gpu_utilization"] = 0.0

            # TEE attestation every 30 minutes
            if poll_count % 900 == 0 or poll_count == 0:
                try:
                    from verification.tee_attestation import TEEAttestationVerifier
                    _tee = TEEAttestationVerifier()
                    _node_path = Path(__file__).resolve()
                    _code_bytes = _node_path.read_bytes() if _node_path.exists() else b""
                    att = _tee.generate_attestation(_code_bytes, input_hash="0" * 64, output_hash="0" * 64)
                    if att:
                        heartbeat_data["tee_attestation"] = att.to_dict()
                except Exception:
                    pass

            # Inference info
            if inference_server and inference_server.is_running:
                heartbeat_data["inference_port"] = args.inference_port
                heartbeat_data["inference_models"] = [inference_server.model_id] if inference_server.model_id else []
                heartbeat_data["inference_capacity"] = inference_server.measured_capacity
                if getattr(args, 'public_ip', None):
                    heartbeat_data["inference_ip"] = args.public_ip
                if poll_count % 5 == 0:
                    if not inference_server.health_check():
                        print("[NODE] Inference server health check failed, restarting...", flush=True)
                        inference_server.stop()
                        inference_server.start(args.inference_model)
                    elif poll_count % 150 == 0:
                        inference_server.measure_capacity()

            # Hand off to daemon (non-blocking)
            _hb_daemon.update(heartbeat_data)

            # Process daemon's last response (role assignment, chaos tier)
            _hb_json = _hb_daemon.last_response
            if _hb_json:
                try:
                    role_manager.process_heartbeat_response(_hb_json)
                    role_manager.tick()
                    if _hb_json.get('chaos_tier') and poll_count % 30 == 0:
                        print(f"[NODE] Chaos tier: {_hb_json['chaos_tier'].get('tier_label', '?')}", flush=True)
                except Exception:
                    pass

            time.sleep(2)
            
        except Exception as e:
            print(f"[ERR] {e}")
            time.sleep(5)

# ── Unified GPU score table (same as elysium_app.py) ──
_GPU_SCORE_TABLE = [
    ("H200",400),("H100",300),("A100 80GB",150),("A100",120),
    ("L40S",110),("L40",100),("A6000",90),("A5500",85),("A5000",80),("A4500",65),("A4000",55),("A2000",25),
    ("V100",50),("T4",20),("P100",40),("P40",30),
    ("5090",120),("5080",85),("5070 Ti",65),("5070",55),("5060 Ti",40),("5060",30),
    ("4090",60),("4080 SUPER",50),("4080",45),
    ("4070 Ti SUPER",42),("4070 Ti",40),("4070 SUPER",38),("4070",35),
    ("4060 Ti",28),("4060",25),("4050",18),
    ("3090 Ti",35),("3090",30),("3080 Ti",28),("3080",25),
    ("3070 Ti",22),("3070",20),("3060 Ti",18),("3060",15),
    ("2080 Ti",20),("2080 SUPER",18),("2080",16),
    ("2070 SUPER",14),("2070",12),("2060 SUPER",11),("2060",10),
    ("1660 Ti",8),("1660 SUPER",8),("1660",7),("1650 Ti",5),("1650 SUPER",6),("1650",5),
    ("1080 Ti",12),("1080",10),("1070 Ti",8),("1070",7),
    ("A770",12),("A750",10),("A580",7),
    ("Apple M4",15),("Apple M3",12),("Apple M2",8),("Apple M1",5),
]

def _gpu_compute_score(name, vram_mb=0):
    upper = name.upper()
    for pattern, score in _GPU_SCORE_TABLE:
        if pattern.upper() in upper:
            return float(score)
    if vram_mb >= 24000: return 30.0
    if vram_mb >= 16000: return 20.0
    if vram_mb >= 8000:  return 12.0
    if vram_mb >= 4000:  return 5.0
    if vram_mb > 0:      return 3.0
    return 1.0

# Hardware Profile Helper
def get_hardware_profile():
    """
    Detect all available compute hardware using the Universal Device Manager.
    Falls back to legacy NVIDIA-only detection if DeviceManager unavailable.
    """
    # Try universal device detection first
    try:
        from services.device_manager import DeviceManager
        dm = DeviceManager(log_fn=lambda msg, **kw: print(f"[NODE] {msg}", flush=True))
        dp = dm.detect()
        profile = {
            "gpu_name": dm.get_gpu_name(),
            "gpu_count": dp.gpu_count,
            "vram_mb": dp.total_vram_mb,
            "compute_score": dp.compute_score,
            "cpu_name": dp.cpu_name,
            "cpu_cores": dp.cpu_cores,
            "cpu_threads": dp.cpu_threads,
            "ram_mb": dp.ram_mb,
            "os": f"{dp.os_name} {dp.os_version[:20]}",
            "region": dp.region,
            # Extended fields for universal device support
            "device_type": dp.device_type.value,
            "torch_device": dp.torch_device,
            "supported_backends": dp.supported_backends,
            "supported_dtypes": dp.supported_dtypes,
            "estimated_tflops": dp.estimated_tflops,
            "has_unified_memory": dp.has_unified_memory,
            "gpu_vendor": dp.gpus[0].vendor if dp.gpus else "none",
        }
        # Scale compute_score by GPU usage cap so master sees effective capacity
        gpu_cap_pct = int(os.environ.get('ELYSIUM_MAX_GPU_PERCENT', '100'))
        gpu_cap = max(10, min(100, gpu_cap_pct)) / 100.0
        profile["compute_score_raw"] = profile["compute_score"]
        profile["compute_score"] = profile["compute_score"] * gpu_cap
        profile["gpu_cap_percent"] = gpu_cap_pct
        return profile
    except Exception as _dm_err:
        print(f"[NODE] DeviceManager unavailable ({_dm_err}), using legacy detection", flush=True)

    # Legacy NVIDIA-only fallback
    profile = {
        "gpu_name": "CPU",
        "gpu_count": 0,
        "vram_mb": 0,
        "compute_score": 1.0,
        "cpu_name": platform.processor() or "Unknown",
        "cpu_cores": psutil.cpu_count(logical=False) or 1,
        "cpu_threads": psutil.cpu_count(logical=True) or 1,
        "ram_mb": int(psutil.virtual_memory().total / (1024 * 1024)),
        "os": f"{platform.system()} {platform.release()}",
        "region": os.environ.get("ELYSIUM_REGION", "GLOBAL"),
        "device_type": "cpu",
        "torch_device": "cpu",
        "supported_backends": ["cpu"],
    }

    # Try pynvml first (most reliable when available)
    if pynvml:
        try:
            pynvml.nvmlInit()
            gpu_count = pynvml.nvmlDeviceGetCount()
            profile["gpu_count"] = gpu_count
            if gpu_count > 0:
                h = pynvml.nvmlDeviceGetHandleByIndex(0)
                name = pynvml.nvmlDeviceGetName(h)
                if isinstance(name, bytes): name = name.decode()
                profile["gpu_name"] = name
                mem_info = pynvml.nvmlDeviceGetMemoryInfo(h)
                profile["vram_mb"] = int(mem_info.total / (1024 * 1024))
                profile["device_type"] = "cuda"
                profile["torch_device"] = "cuda"
                profile["supported_backends"] = ["cuda", "cpu"]
            pynvml.nvmlShutdown()
        except Exception:
            pass

    # Fallback to nvidia-smi if pynvml didn't detect anything
    if profile["gpu_name"] == "CPU":
        nvsmi = _find_nvidia_smi()
        if nvsmi:
            try:
                result = subprocess.run(
                    [nvsmi, "--query-gpu=name,memory.total,count", "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=10
                )
                if result.returncode == 0 and result.stdout.strip():
                    line = result.stdout.strip().split('\n')[0]
                    parts = [p.strip() for p in line.split(',')]
                    profile["gpu_name"] = parts[0] if len(parts) > 0 else "Unknown GPU"
                    profile["vram_mb"] = int(float(parts[1])) if len(parts) > 1 else 0
                    profile["gpu_count"] = int(parts[2]) if len(parts) > 2 else 1
                    profile["device_type"] = "cuda"
                    profile["torch_device"] = "cuda"
                    profile["supported_backends"] = ["cuda", "cpu"]
            except Exception:
                pass

    # Compute score — use name-based lookup for accuracy, VRAM as fallback
    raw_score = _gpu_compute_score(profile["gpu_name"], profile["vram_mb"])

    # Multi-GPU: sum scores for all GPUs
    if profile["gpu_count"] > 1 and pynvml:
        try:
            pynvml.nvmlInit()
            total = 0.0
            for i in range(profile["gpu_count"]):
                h = pynvml.nvmlDeviceGetHandleByIndex(i)
                gname = pynvml.nvmlDeviceGetName(h)
                if isinstance(gname, bytes): gname = gname.decode()
                mem = pynvml.nvmlDeviceGetMemoryInfo(h)
                total += _gpu_compute_score(gname, int(mem.total / (1024 * 1024)))
            pynvml.nvmlShutdown()
            raw_score = total
        except Exception:
            # Fallback: multiply single score by count
            raw_score *= profile["gpu_count"]

    # Scale compute_score by GPU usage cap so master sees effective capacity
    gpu_cap_pct = int(os.environ.get('ELYSIUM_MAX_GPU_PERCENT', '100'))
    gpu_cap = max(10, min(100, gpu_cap_pct)) / 100.0
    profile["compute_score_raw"] = raw_score
    profile["compute_score"] = raw_score * gpu_cap
    profile["gpu_cap_percent"] = gpu_cap_pct

    return profile

if __name__ == "__main__":
    main()
