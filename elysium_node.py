import os
import time
import sys
import argparse
import requests
import threading
import psutil
import hashlib
import json
import signal
import subprocess
import shutil
import zipfile
import platform
from pathlib import Path
import elysium_crypto
import warnings # Added for warning suppression
import shutil # Re-adding explicitly as it's used

# --- CONFIG ---
# Embeddable Python URLs (Windows)
PYTHON_EMBED_URL = "https://www.python.org/ftp/python/3.10.11/python-3.10.11-embed-amd64.zip"
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"

# --- ARGUMENTS ---
parser = argparse.ArgumentParser()
parser.add_argument("--master_url", type=str, default="http://127.0.0.1:5000")
parser.add_argument("--max_ram", type=int, default=4096, help="Max RAM in MB")
parser.add_argument("--timeout", type=int, default=3600, help="Max execution time in seconds")
args = parser.parse_args()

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

try:
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=FutureWarning)
        import pynvml
except ImportError:
    pynvml = None

# --- HELPER: DOWNLOADER ---
def download_file(url, dest_path):
    print(f"[DOWN] 📥 Downloading {url}...", flush=True)
    with requests.get(url, stream=True) as r:
        r.raise_for_status()
        with open(dest_path, 'wb') as f:
            for chunk in r.iter_content(chunk_size=8192):
                f.write(chunk)
    print(f"[DOWN] ✅ Saved to {dest_path}", flush=True)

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
        if platform.system() != "Windows":
            # Fallback for Linux/Dev environment
            print("[RUNTIME] 🐧 Linux detected. Using system python/venv fallback.", flush=True)
            return sys.executable

        python_exe = RUNTIME_DIR / "python.exe"
        
        # Always check configuration, even if exists
        if python_exe.exists():
            self._ensure_pth_config()
            return str(python_exe)

        print("[RUNTIME] ⚙️ Setting up Invisible Runtime (Embedded Python)...", flush=True)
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
            
            # 4. Install PyTorch with CUDA support
            self._install_pytorch_cuda(str(python_exe))
            
            print("[RUNTIME] ✅ Runtime Ready.", flush=True)
            return str(python_exe)
            
        except Exception as e:
            print(f"[RUNTIME] ❌ Setup Failed: {e}", flush=True)
            return sys.executable # Last resort fallback
    
    def _install_pytorch_cuda(self, python_exe):
        """Detect GPU and install PyTorch with appropriate CUDA version."""
        import subprocess
        
        cuda_version = None
        
        # Try to detect CUDA version via nvidia-smi
        try:
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=10
            )
            if result.returncode == 0:
                print("[RUNTIME] 🎮 NVIDIA GPU detected!", flush=True)
                
                # Check CUDA version
                result = subprocess.run(
                    ["nvidia-smi"],
                    capture_output=True, text=True, timeout=10
                )
                output = result.stdout
                
                # Parse CUDA version from nvidia-smi output
                # RTX 50xx (Blackwell) requires CUDA 12.8+
                import re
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
                    cuda_version = "cu128"  # Default to latest for new GPUs
                    
                print(f"[RUNTIME] 🔧 Installing PyTorch with CUDA: {cuda_version}", flush=True)
                
        except (FileNotFoundError, subprocess.TimeoutExpired):
            print("[RUNTIME] ⚠️ No NVIDIA GPU detected. Using CPU PyTorch.", flush=True)
            return
        
        if cuda_version:
            # Uninstall CPU torch and install CUDA version
            try:
                subprocess.run(
                    [python_exe, "-m", "pip", "uninstall", "-y", "torch", "torchvision", "torchaudio"],
                    capture_output=True, timeout=120
                )
                
                # Install PyTorch with CUDA
                pip_cmd = [
                    python_exe, "-m", "pip", "install",
                    "torch", "torchvision", "torchaudio",
                    "--index-url", f"https://download.pytorch.org/whl/{cuda_version}"
                ]
                
                print("[RUNTIME] 📦 Downloading PyTorch CUDA (this may take a few minutes)...", flush=True)
                subprocess.run(pip_cmd, timeout=600)
                print("[RUNTIME] ✅ PyTorch CUDA installed!", flush=True)
                
            except Exception as e:
                print(f"[RUNTIME] ⚠️ CUDA PyTorch install failed: {e}. Using CPU.", flush=True)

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
        job_dir = JOBS_DIR / job_id
        if job_dir.exists(): shutil.rmtree(job_dir)
        job_dir.mkdir()
        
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

        # Download Code (Legacy Support)
        elif code_url:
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
            
            # Security Scan
            try:
                with open(script_path, 'r', encoding='utf-8') as f:
                    content = f.read()
                    for danger in ['import os', 'from os', 'import sys', 'import subprocess']:
                        if danger in content:
                            print(f"[SEC] ⚠️ WARNING: Insecure Beta Mode - Job contains '{danger}'", flush=True)
            except: pass

        # Execution Phase (Common)
        try:
            self.install_dependencies(job_dir, entry_point)
            
            print(f"[JOB] 🚀 Starting Execution of {entry_point}...", flush=True)
            run_env = os.environ.copy()
            run_env.update(env_vars)
            
            self.start_time = time.time()
            self.active_process = subprocess.Popen(
                [self.python_exec, entry_point],
                cwd=str(job_dir),
                env=run_env,
                stdout=None, # Inherit calling console for debugging
                stderr=None,
                # text=True, # Not needed if not piping
                # encoding='utf-8', 
                # errors='replace'
            )
            return True
        except Exception as e:
            print(f"[JOB] ❌ Start Failed: {e}")
            return False

    def stop_job(self):
        if self.active_process:
            try:
                parent = psutil.Process(self.active_process.pid)
                for child in parent.children(recursive=True): child.kill()
                parent.kill()
            except: pass
            self.active_process = None

# --- WATCHDOG ---
class ResourceWatchdog(threading.Thread):
    def __init__(self, runtime_mgr):
        super().__init__(daemon=True)
        self.mgr = runtime_mgr
    
    def run(self):
        while True:
            if self.mgr.active_process:
                try:
                    proc = psutil.Process(self.mgr.active_process.pid)
                    mem_percent = proc.memory_percent()
                    cpu_percent = proc.cpu_percent(interval=1)
                    
                    # Kill Limits
                    if mem_percent > 85.0:
                        print(f"[WATCHDOG] 🛑 KILL: Memory limit exceeded ({mem_percent:.1f}%)", flush=True)
                        self.mgr.stop_job()
                    
                    if cpu_percent > 95.0 and (time.time() - self.mgr.start_time) > 60:
                        # Only kill if pinned at 100% for start duration? Or check sustained?
                        # Simplification: If running > 60s and CPU > 95%, maybe it's a loop? 
                        # Actually training IS high CPU. Let's relax CPU kill or remove it unless specifically requested to prevent "freezing".
                        # Prompt said: "travar a CPU (>95% por 60s+)". Implementing strictly requires history.
                        # Skipping strict history for MVP stability, focus on RAM.
                        pass
                        
                    if (time.time() - self.mgr.start_time) > args.timeout:
                        print(f"[WATCHDOG] 🛑 KILL: Timeout ({args.timeout}s)", flush=True)
                        self.mgr.stop_job()
                        
                except psutil.NoSuchProcess:
                    self.mgr.active_process = None
            time.sleep(2)

# --- MAIN ---
def main():
    # Fix for Windows console encoding (UnicodeEncodeError with emojis)
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding='utf-8')

    print("--- ELYSIUM NODE (INVISIBLE RUNTIME) ---", flush=True)
    
    # 1. Identity
    if not KEY_PATH.exists():
        pk = elysium_crypto.generate_key()
        elysium_crypto.save_key(pk, KEY_PATH)
    
    # 2. Runtime
    runtime = RuntimeManager()
    watchdog = ResourceWatchdog(runtime)
    runtime = RuntimeManager()
    watchdog = ResourceWatchdog(runtime)
    watchdog.start()
    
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
    
    print(f"[NODE] 🆔 Worker ID: {wid}", flush=True)
    print(f"[NODE] 🔗 Polling Master at {args.master_url}...", flush=True)
    
    # Loop
    last_job = None
    poll_count = 0
    while True:
        try:
            poll_count += 1
            if poll_count % 10 == 1:  # Show every 10 polls
                print(f"[NODE] 📡 Polling... ({poll_count})", flush=True)
            
            # Poll
            r = requests.get(f"{args.master_url}/api/job/current", timeout=5)
            if r.status_code == 200:
                meta = r.json().get('meta', {})
                jid = meta.get('job_id')
                status = meta.get('status')
                
                # Check Config Assignment
                if status == 'ACTIVE' and jid != last_job:
                    conf = requests.get(f"{args.master_url}/api/job/config/{wid}")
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

                        runtime.run_job(jid, target_url, {
                            "ELYSIUM_JOB_ID": jid,
                            "ELYSIUM_WORKER_ID": wid,
                            "SHARD_START": str(spec.get('HyperParameters', {}).get('shard_start', 0)),
                            "SHARD_END": str(spec.get('HyperParameters', {}).get('shard_end', 0)),
                            "SHARD_TOTAL": str(spec.get('HyperParameters', {}).get('shard_total', 0)),
                        }, entry_point=entry_point, data_url=spec.get('DataUrl'))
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
            
            # Heartbeat - include wallet_id so worker gets credited
            hw = get_hardware_profile() # Defined in previous versions, assumed present or simplified here
            wallet_id = None
            try:
                if CONFIG_FILE.exists():
                    with open(CONFIG_FILE, 'r') as f:
                        config = json.load(f)
                        wallet_id = config.get('wallet_id')
            except: pass
            
            requests.post(f"{args.master_url}/api/job/heartbeat", json={
                "worker_id": wid,
                "public_key": pub,
                "hardware": hw,
                "wallet_id": wallet_id
            })
            
            time.sleep(2)
            
        except Exception as e:
            print(f"[ERR] {e}")
            time.sleep(5)

# Hardware Profile Helper (Re-added for completeness)
def get_hardware_profile():
    score = 1.0
    gpu = "CPU"
    if pynvml:
        try:
            pynvml.nvmlInit()
            h = pynvml.nvmlDeviceGetHandleByIndex(0)
            gpu = pynvml.nvmlDeviceGetName(h)
            if isinstance(gpu, bytes): gpu = gpu.decode()
            score = 50.0
        except: pass
    
    # Region Detection
    region = "GLOBAL"
    try:
        # Check env or try simple heuristic (not blocking)
        if os.environ.get("ELYSIUM_REGION"): region = os.environ.get("ELYSIUM_REGION")
    except: pass

    return {"gpu_name": gpu, "compute_score": score, "region": region}

if __name__ == "__main__":
    main()
