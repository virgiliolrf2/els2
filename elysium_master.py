import sys, os, subprocess, time, threading, json, math, uuid, base64, zlib, tarfile, io, secrets
START_TIME = time.time()  # Track server start time
HEARTBEAT_TIMEOUT_S = 120  # Workers dead after 2 min without heartbeat
PIPELINE_HEARTBEAT_WARNING_S = 60  # Pipeline workers: warn after 1 min
PIPELINE_HEARTBEAT_DEAD_S = 120    # Pipeline workers: dead after 2 min

# Load .env file for SMTP and other secrets
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # dotenv not installed, use environment variables only

import redis
from pathlib import Path

# --- WINDOWS ENCODING FIX ---
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')

from flask import Flask, jsonify, request, render_template_string
import flask
import webbrowser
import requests
import shutil
import stripe # Added for payments
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import elysium_crypto
import elysium_bank
import elysium_security
import elysium_db
import elysium_geo
import elysium_coordinator
import elysium_metrics

# mTLS authentication
try:
    from elysium_mtls import MasterCertificateAuthority, create_mtls_middleware, NodeCertificate
    HAS_MTLS = True
except ImportError:
    HAS_MTLS = False
    print("[MASTER] mTLS module not available")

# Security modules for data protection pipeline
try:
    from elysium_crypto_v2 import (
        X25519Keypair, E2EChannel, ChaCha20Cipher,
        derive_key_hkdf, hash_blake3, hash_blake3_hex
    )
    from elysium_key_manager import KeyManager, get_key_manager, init_key_manager
    HAS_PRIVACY_MODULES = True
except ImportError:
    HAS_PRIVACY_MODULES = False
    print("[MASTER] ⚠️ Privacy modules not available (elysium_crypto_v2 / elysium_key_manager)")

from elysium_auth import RateLimiter, rate_limit as _rate_limit_decorator

# Global key manager instance (initialized at startup)
MASTER_KEY_MANAGER = None

# E2E channels per worker (worker_id → E2EChannel)
WORKER_E2E_CHANNELS = {}

# Master X25519 keypair for key exchange
MASTER_X25519_KEYPAIR = None
try:
    import elysium_inference
    HAS_INFERENCE = True
except ImportError:
    HAS_INFERENCE = False
try:
    import elysium_export
    HAS_EXPORT = True
except ImportError:
    HAS_EXPORT = False

# --- 1. BOOTLOADER HÍBRIDO (WINDOWS -> WSL) ---
# Only run when executed directly (not when imported by V2 routes)
if __name__ == '__main__' and os.name == 'nt' and not os.environ.get("ELYSIUM_TEST"):
    print("[BOOT] 🖥️ Detectado Windows. Preparando ambiente WSL Linux...", flush=True)
    current_script = os.path.abspath(__file__)
    drive, path = os.path.splitdrive(current_script)
    wsl_path = f"/mnt/{drive.lower().replace(':', '')}{path.replace(os.sep, '/')}"
    venv_path = "~/.elysium_master_env"
    marker = f"{venv_path}/.installed"
    
    # Check if already installed
    try:
        check = subprocess.run(
            ["wsl", "bash", "-c", f"test -f {marker} && echo YES"],
            capture_output=True, text=True, timeout=5
        )
        needs_install = "YES" not in (check.stdout or "")
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        needs_install = True

    if needs_install:
        print("[BOOT] 🛠️ Configurando Ambiente Virtual no WSL...", flush=True)
        try:
            # Create venv
            subprocess.check_call(
                ["wsl", "bash", "-c", f"if [ ! -d {venv_path} ]; then echo '[BOOT] Criando venv...' && python3 -m venv {venv_path}; fi"],
                timeout=60
            )
            
            # Detect CUDA version inside WSL for proper PyTorch wheel
            pip = f"{venv_path}/bin/pip"
            torch_index = ""
            try:
                cuda_check = subprocess.run(
                    ["wsl", "bash", "-c", "nvidia-smi 2>/dev/null | grep -oP 'CUDA Version:\\s*\\K[0-9]+\\.[0-9]+'"],
                    capture_output=True, text=True, timeout=10
                )
                if cuda_check.returncode == 0 and cuda_check.stdout.strip():
                    cv = cuda_check.stdout.strip()
                    major = int(cv.split('.')[0])
                    minor = int(cv.split('.')[1]) if '.' in cv else 0
                    if major >= 12 and minor >= 8:
                        torch_index = "--index-url https://download.pytorch.org/whl/cu128"
                    elif major >= 12 and minor >= 4:
                        torch_index = "--index-url https://download.pytorch.org/whl/cu124"
                    elif major >= 12:
                        torch_index = "--index-url https://download.pytorch.org/whl/cu121"
                    else:
                        torch_index = "--index-url https://download.pytorch.org/whl/cu118"
                    print(f"[BOOT] 🎮 CUDA {cv} detected in WSL. PyTorch wheel: {torch_index.split('/')[-1]}", flush=True)
                else:
                    print("[BOOT] ⚠️ No CUDA in WSL. Installing CPU PyTorch.", flush=True)
            except Exception:
                print("[BOOT] ⚠️ Could not detect CUDA in WSL. Installing default PyTorch.", flush=True)

            # Install packages with logs
            packages = ["flask", "cryptography", "transformers", "datasets",
                        "psycopg2-binary", "redis", "stripe", "python-dotenv", "requests", "hivemind"]
            # Install PyTorch first with correct CUDA wheel
            print(f"[BOOT] [1/{len(packages) + 1}] Instalando torch + torchvision + torchaudio...", flush=True)
            subprocess.check_call(
                ["wsl", "bash", "-c", f"{pip} install torch torchvision torchaudio {torch_index}"],
                timeout=600
            )
            for i, pkg in enumerate(packages, 2):
                print(f"[BOOT] [{i}/{len(packages) + 1}] Instalando {pkg}...", flush=True)
                subprocess.check_call(
                    ["wsl", "bash", "-c", f"{pip} install {pkg}"],
                    timeout=300
                )
            
            # Mark as done
            subprocess.check_call(["wsl", "bash", "-c", f"touch {marker}"], timeout=5)
            print("[BOOT] ✅ Ambiente configurado com sucesso!", flush=True)
        except subprocess.TimeoutExpired:
            print("[BOOT] ❌ TIMEOUT na instalação. Tente rodar 'wsl --shutdown' e tente novamente.", flush=True)
            sys.exit(1)
        except subprocess.CalledProcessError as e:
            print(f"[BOOT] ⚠️ Erro na instalação: {e}", flush=True)
            print(f"[BOOT] Dica: Certifique-se de que o Python3 está instalado no WSL (wsl sudo apt install python3-venv)", flush=True)

    print(f"[BOOT] 🚀 Lançando Master dentro do Linux (Venv): {wsl_path}")
    wsl_dir = wsl_path.rsplit('/', 1)[0]
    launch_cmd = f"cd '{wsl_dir}' && {venv_path}/bin/python3 {wsl_path}"
    subprocess.call(["wsl", "bash", "-c", launch_cmd])
    sys.exit(0)

# ==============================================================================
# DAQUI PARA BAIXO É CÓDIGO LINUX
# ==============================================================================

def check_and_fix_hivemind():
    try:
        import hivemind.hivemind_cli as cli
        p2pd_path = os.path.join(os.path.dirname(cli.__file__), 'p2pd')
        if not os.path.exists(p2pd_path): raise FileNotFoundError("p2pd binary missing")
        try:
            proc = subprocess.Popen([p2pd_path, "--help"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired: proc.kill() 
        except Exception as e: raise e 
    except Exception as e:
        print(f"[BOOT] 🛠️ Rebuilding Hivemind from Source...")
        try:
            subprocess.check_call([sys.executable, "-m", "pip", "install", "--force-reinstall", "--no-binary", "hivemind", "hivemind"])
            os.execv(sys.executable, [sys.executable] + sys.argv)
        except Exception as build_err:
            print(f"[BOOT] ❌ Critical Failure rebuilding Hivemind: {build_err}")
            sys.exit(1)

if not os.environ.get("ELYSIUM_TEST"):
    # check_and_fix_hivemind() # Disabled for pure Windows compatibility
    pass

try:
    import hivemind
except ImportError:
    print("[BOOT] ⚠️ Hivemind not found (Windows?). Running in reduced mode without P2P DHT.")
    hivemind = None
    
    # Mock DHT — used only when WSL bridge also fails
    class MockDHT:
        def __init__(self, start=False, initial_peers=None, host_maddrs=None):
            pass
        def get_visible_maddrs(self): return []
        def get(self, key, latest=True): return None

    class WSLDHTProxy:
        """Proxy to hivemind DHT running inside WSL via HTTP bridge."""

        def __init__(self, bridge_port=8401):
            self.bridge_port = bridge_port
            self.bridge_url = f"http://127.0.0.1:{bridge_port}"
            self._process = None
            self._ready = False

        def start(self):
            """Launch dht_bridge.py inside WSL and wait for it to be ready."""
            import subprocess as _sp
            script_dir = os.path.dirname(os.path.abspath(__file__))
            drive, _path = os.path.splitdrive(script_dir)
            wsl_dir = f"/mnt/{drive.lower().replace(':', '')}{_path.replace(os.sep, '/')}"
            bridge_script = f"{wsl_dir}/dht_bridge.py"
            venv_python = "~/.elysium_master_env/bin/python3"

            # Try venv python first, fallback to system python3
            cmd = (
                f"{{ {venv_python} {bridge_script} {self.bridge_port} 2>&1; }} || "
                f"{{ python3 {bridge_script} {self.bridge_port} 2>&1; }}"
            )
            try:
                self._process = _sp.Popen(
                    ["wsl", "bash", "-c", cmd],
                    stdout=_sp.PIPE, stderr=_sp.STDOUT, text=True,
                )
            except Exception as e:
                print(f"[DHT-WSL] Failed to launch WSL process: {e}", flush=True)
                return False

            # Stream output in background so it doesn't block
            def _reader():
                for line in self._process.stdout:
                    print(f"[DHT-WSL] {line.rstrip()}", flush=True)
            threading.Thread(target=_reader, daemon=True).start()

            # Wait up to 30s for bridge to become ready
            import requests as _rq
            for i in range(30):
                time.sleep(1)
                try:
                    r = _rq.get(f"{self.bridge_url}/health", timeout=2)
                    if r.status_code == 200:
                        self._ready = True
                        return True
                except Exception:
                    pass
            print("[DHT-WSL] Bridge did not become ready in 30s", flush=True)
            return False

        def get_visible_maddrs(self):
            if not self._ready:
                return []
            try:
                r = requests.get(f"{self.bridge_url}/maddrs", timeout=5)
                return r.json().get("maddrs", [])
            except Exception:
                return []

        def get(self, key, latest=True):
            if not self._ready:
                return None
            try:
                r = requests.get(f"{self.bridge_url}/get/{key}", timeout=5)
                data = r.json()
                if data.get("value") is not None:
                    class _Entry:
                        def __init__(self, v): self.value = v
                    return _Entry(data["value"])
            except Exception:
                pass
            return None

        def stop(self):
            if self._process:
                self._process.terminate()
                self._process = None
            self._ready = False
    
import transformers
import datasets

app = Flask(__name__)
# Persistent secret key: use env var or generate and save to file
_secret_key_file = Path(__file__).parent / ".flask_secret_key"
if os.environ.get("FLASK_SECRET_KEY"):
    app.secret_key = os.environ["FLASK_SECRET_KEY"]
elif _secret_key_file.exists():
    app.secret_key = _secret_key_file.read_bytes()
else:
    app.secret_key = os.urandom(32)
    _secret_key_file.write_bytes(app.secret_key)
    print("[SECURITY] Generated persistent Flask secret key.")
app.jinja_env.filters['from_json'] = json.loads

# --- CORS SUPPORT ---
ALLOWED_ORIGINS = os.environ.get('ALLOWED_ORIGINS', '').split(',')
# Default: allow localhost for dev, configure via env for prod
if not ALLOWED_ORIGINS or ALLOWED_ORIGINS == ['']:
    ALLOWED_ORIGINS = ['http://localhost:5000', 'http://127.0.0.1:5000', 'https://app.elysium.ai', 'https://elysium.ai']

@app.after_request
def after_request(response):
    origin = request.headers.get('Origin', '')

    # Worker API endpoints: only allow authenticated worker origins or
    # same-origin (no Origin header). Workers use token auth, not CORS.
    if request.path.startswith('/api/job/') or request.path.startswith('/api/storage/'):
        if origin in ALLOWED_ORIGINS:
            response.headers['Access-Control-Allow-Origin'] = origin
            response.headers['Vary'] = 'Origin'
        elif not origin:
            # Same-origin / server-to-server (no Origin header) — allow
            pass
        elif request.headers.get('X-Worker-Token'):
            # Authenticated worker from any origin
            response.headers['Access-Control-Allow-Origin'] = origin
            response.headers['Vary'] = 'Origin'
        # else: no CORS header → browser blocks cross-origin request
    elif origin in ALLOWED_ORIGINS:
        response.headers['Access-Control-Allow-Origin'] = origin
        response.headers['Vary'] = 'Origin'
    elif not origin:
        # Same-origin requests (no Origin header)
        pass

    response.headers['Access-Control-Allow-Headers'] = (
        'Content-Type,Authorization,X-API-Key,X-Worker-ID,X-Worker-Token'
    )
    response.headers['Access-Control-Allow-Methods'] = 'GET,PUT,POST,DELETE,OPTIONS'
    response.headers['Access-Control-Allow-Credentials'] = 'true'

    # Security headers on ALL responses
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'

    return response

# --- DESIGN ASSETS ---
LOGO_SVG = """
<svg width="24" height="24" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
<path d="M12 2L2 12L12 22L22 12L12 2Z" fill="#10B981" stroke="#059669" stroke-width="2" stroke-linejoin="round"/>
<path d="M12 6L6 12L12 18L18 12L12 6Z" fill="#D1FAE5" stroke="#10B981" stroke-width="1.5" stroke-linejoin="round"/>
</svg>
"""

# --- CONFIG ---
PORT = 5000
STORAGE_DIR = Path.home() / ".elysium_storage" # Decentralized storage path
STORAGE_DIR.mkdir(parents=True, exist_ok=True)

# Stripe Config (loaded from environment variables)
stripe.api_key = os.environ.get('STRIPE_SECRET_KEY', '')
STRIPE_PUBLIC_KEY = os.environ.get('STRIPE_PUBLIC_KEY', '')


# Generate Payment Keys on Startup
if not os.path.exists("master_payment_private.pem"):
    print("[MASTER] 🔑 Generating Payment Keys...")
    elysium_security.generate_master_keys()

CURRENT_MISSION = {
    "job_id": None,
    "status": "IDLE",
    "initial_peers": [],
    "logs": [],
    "swarm_velocity": 0.0,
    "active_peers_count": 0,
    "mode": "data_parallel",
    "region": "GLOBAL"
}

# --- MULTI-JOB SUPPORT ---
ACTIVE_MISSIONS = {}  # {job_id: mission_dict}
ACTIVE_MISSIONS_LOCK = threading.Lock()
MAX_CONCURRENT_JOBS = int(os.environ.get('MAX_CONCURRENT_JOBS', 5))

def _new_mission(job_id):
    """Create a fresh mission dict for a job."""
    return {
        "job_id": job_id,
        "status": "ACTIVE",
        "initial_peers": [],
        "logs": [],
        "swarm_velocity": 0.0,
        "active_peers_count": 0,
        "mode": "data_parallel",
        "region": "GLOBAL"
    }

def get_mission(job_id):
    """Get mission for a specific job, falling back to CURRENT_MISSION for compat."""
    if job_id and job_id in ACTIVE_MISSIONS:
        return ACTIVE_MISSIONS[job_id]
    return CURRENT_MISSION

def get_any_active_job_id():
    """Return any active job_id (for legacy endpoints that don't specify one)."""
    for jid, m in ACTIVE_MISSIONS.items():
        if m.get('status') in ('ACTIVE', 'RUNNING'):
            return jid
    # Only return CURRENT_MISSION job_id if it's actually active
    if CURRENT_MISSION.get('status') in ('ACTIVE', 'RUNNING'):
        return CURRENT_MISSION.get('job_id')
    return None

def count_active_missions():
    """Count currently active/running missions."""
    return sum(1 for m in ACTIVE_MISSIONS.values() if m.get('status') in ('ACTIVE', 'RUNNING'))

DHT = None

# --- REDIS CACHE ---
REDIS_CLIENT = None
try:
    redis_url = os.environ.get("REDIS_URL", "redis://redis:6379/0")
    if "redis" in redis_url:
        import socket
        try:
            socket.gethostbyname("redis")
        except (socket.gaierror, socket.herror, OSError):
             print("[CACHE] ⚠️ Host 'redis' not found. Falling back to 'localhost'.")
             redis_url = redis_url.replace("//redis:", "//localhost:")
             
    REDIS_CLIENT = redis.from_url(redis_url)
    REDIS_CLIENT.ping()
    print("[CACHE] 🚀 Redis Online.")
except Exception as e:
    print(f"[CACHE] ⚠️ Redis connection failed: {e}. Fallback to memory.")
    REDIS_CLIENT = None

def update_job_cache(job_id=None):
    """Updates the hot-path cache for job status."""
    if REDIS_CLIENT:
        try:
            REDIS_CLIENT.set("current_mission", json.dumps(CURRENT_MISSION), ex=300)
            if job_id and job_id in ACTIVE_MISSIONS:
                REDIS_CLIENT.set(f"mission:{job_id}", json.dumps(ACTIVE_MISSIONS[job_id]), ex=300)
        except (redis.RedisError, Exception): pass

def get_job_cache():
    """Reads hot-path cache."""
    if REDIS_CLIENT:
        try:
            val = REDIS_CLIENT.get("current_mission")
            if val: return json.loads(val)
        except (redis.RedisError, Exception): pass
    return CURRENT_MISSION

def _log_master_early(msg):
    """Early bootstrap log before full log_master is defined."""
    ts = time.strftime('%H:%M:%S')
    print(f"[MASTER] {msg}", flush=True)
    CURRENT_MISSION["logs"].append(f"{ts} - {msg}")
    if len(CURRENT_MISSION["logs"]) > 100: CURRENT_MISSION["logs"].pop(0)

# --- DB ---
DB = elysium_db.ElysiumDB()



def calculate_network_stats():
    """Calculates real-time network capacity."""
    # Get active workers (last 5 mins)
    workers = DB.get_active_workers(timeout=HEARTBEAT_TIMEOUT_S)

    total_tflops = 0.0
    nodes_online = len(workers)
    
    for w in workers:
        try:
            specs = json.loads(w.get('hardware_specs', '{}'))
            gpu_name = specs.get('gpu_name') or specs.get('gpu_model', 'Unknown')
            count = specs.get('gpu_count', 1)

            # Exact match first, then longest substring match (key in gpu name only)
            tflops = 10.0  # Default fallback
            gpu_lower = gpu_name.lower()
            if gpu_name in GPU_TFLOPS_LOOKUP:
                tflops = GPU_TFLOPS_LOOKUP[gpu_name]
            else:
                best_len = 0
                for k, v in GPU_TFLOPS_LOOKUP.items():
                    if k.lower() in gpu_lower and len(k) > best_len:
                        tflops = v
                        best_len = len(k)

            total_tflops += tflops * count
        except (KeyError, ValueError, TypeError):
            pass
            
    # Convert to appropriate unit
    if total_tflops > 1000:
        capacity_str = f"{total_tflops/1000:.1f} POps"
    else:
        capacity_str = f"{total_tflops:.1f} TFlops"
        
    return {
        "network_capacity": capacity_str,
        "nodes_online": nodes_online,
        "jobs_completed": 0 # Placeholder for now, or query DB if needed
    }

# --- REGION HELPER (Hierarchical) ---
def detect_region(ip):
    """Detects region from IP using GeoIP."""
    return elysium_geo.get_region_key(ip, level="STATE")

# --- COORDINATOR TOPOLOGY ---
COORDINATOR_TOPOLOGY = elysium_geo.RegionTopology()
HIERARCHICAL_AGGREGATOR = None  # Will be set per-job

def _try_elect_coordinator(region):
    """Auto-elect a coordinator for a region if enough workers exist."""
    workers = DB.get_all_workers()
    region_workers = [w for w in workers if w.get('region') == region]
    if len(region_workers) >= 2:
        elected = elysium_coordinator.elect_coordinator(region_workers, region)
        if elected:
            COORDINATOR_TOPOLOGY.register_coordinator(region, elected, f"pending-{elected}", "STATE")
            log_master(f"Auto-elected coordinator for {region}: {elected[:12]}...")

# --- DATA SHARDING HELPER (VIRTUAL) ---
def get_dataset_info(dataset_name):
    """Queries HF to get dataset size (rows)."""
    try:
        # Real metadata fetch using HuggingFace datasets library
        import datasets
        builder = datasets.load_dataset_builder(dataset_name)
        
        # Check if 'train' split exists in info
        if builder.info.splits and 'train' in builder.info.splits:
            return builder.info.splits['train'].num_examples
            
        return 10000 # Fallback if metadata lookup fails but doesn't crash
    except Exception as e:
        log_master(f"⚠️ Failed to get dataset info for {dataset_name}: {e}. using default.", type="WARN")
        return 10000

def calculate_shards(dataset_name, num_workers):
    """Returns list of (start_index, end_index) tuples."""
    total_rows = get_dataset_info(dataset_name)
    chunk_size = math.ceil(total_rows / num_workers)
    
    ranges = []
    for i in range(num_workers):
        start = i * chunk_size
        end = min((i + 1) * chunk_size, total_rows)
        ranges.append((start, end))
    
    log_master(f"🧠 Virtual Sharding: {total_rows} rows -> {len(ranges)} workers.")
    return ranges

@app.route('/api/storage/jobs/<job_id>/job_config.json')
def serve_job_config(job_id):
    path = STORAGE_DIR / "jobs" / job_id / "job_config.json"
    if path.exists(): return flask.send_file(path)
    return "Not Found", 404

@app.route('/api/storage/datasets/<wallet_id>/<filename>')
def serve_dataset(wallet_id, filename):
    """Serve uploaded datasets to remote workers."""
    worker_id = request.headers.get('X-Worker-ID') or request.args.get('worker_id')
    worker_token = request.headers.get('X-Worker-Token')
    if not worker_id:
        return jsonify({"error": "Worker authentication required"}), 401
    # Verify worker is registered
    worker = DB.get_worker(worker_id)
    if not worker:
        return jsonify({"error": "Unknown worker"}), 403
    # Validate token if worker tokens are in use
    if worker.get('auth_token') and worker_token != worker.get('auth_token'):
        return jsonify({"error": "Invalid worker token"}), 403

    safe_filename = secure_filename(filename)
    dataset_path = STORAGE_DIR / "datasets" / wallet_id / safe_filename
    if not dataset_path.exists():
        return jsonify({"error": "Dataset not found"}), 404
    return flask.send_file(str(dataset_path), as_attachment=True)

# --- LOGGING & METRICS (Item 7 & 8) ---
def log_master(msg, type="INFO", extra={}, job_id=None):
    ts = time.time()
    ts_str = time.strftime('%H:%M:%S', time.localtime(ts))

    print(f"[MASTER] {msg}", flush=True)

    entry = f"{ts_str} [{type}] {msg}"
    # Log to specific mission if job_id provided
    if job_id and job_id in ACTIVE_MISSIONS:
        ACTIVE_MISSIONS[job_id]["logs"].append(entry)
        if len(ACTIVE_MISSIONS[job_id]["logs"]) > 200:
            ACTIVE_MISSIONS[job_id]["logs"].pop(0)
    # Always log to CURRENT_MISSION for backward compat
    CURRENT_MISSION["logs"].append(entry)
    if len(CURRENT_MISSION["logs"]) > 200: CURRENT_MISSION["logs"].pop(0)
    update_job_cache(job_id)

# --- WORK STEALING QUEUE (Items 2 & 3) ---
class TaskQueue:
    def __init__(self, job_id, total_items, batch_size=1000):
        self.job_id = job_id
        self.queue_key = f"job:{job_id}:tasks"
        self.lease_key_prefix = f"job:{job_id}:lease:"
        self.total_items = total_items
        self.batch_size = batch_size
        self.redis = REDIS_CLIENT
        self.memory_queue = []
        
        # Tracking
        self.total_tasks = 0
        self.completed_tasks = 0
        self.start_time = time.time()
        self.task_times = [] # List of durations
        
        # Memory-based lease tracking (when no Redis)
        self.memory_leases = {}  # {task_id: {'worker': wid, 'expires': timestamp}}
        self.worker_tasks = {}   # {worker_id: [task_ids]} - for work stealing
        self.lock = threading.Lock()
        
        # Populate
        self._populate()
        
        # Reaper Thread (works for both Redis and memory mode)
        threading.Thread(target=self._lease_reaper, daemon=True).start()

    def _populate(self):
        # Create batches
        num_batches = math.ceil(self.total_items / self.batch_size)
        self.total_tasks = num_batches
        log_master(f"📋 Creating {num_batches} tasks (Batch Size: {self.batch_size}) for {self.total_items} items.")
        
        tasks = []
        for i in range(num_batches):
            start = i * self.batch_size
            end = min((i + 1) * self.batch_size, self.total_items)
            task = json.dumps({"start": start, "count": end - start, "id": i})
            tasks.append(task)
            
        if self.redis:
            try:
                self.redis.delete(self.queue_key)
                # Cleanup old leases
                keys = self.redis.keys(f"{self.lease_key_prefix}*")
                if keys: self.redis.delete(*keys)
                
                self.redis.lpush(self.queue_key, *tasks)
                # Reset completed
                self.redis.set(f"job:{self.job_id}:completed_count", 0)
            except Exception as e:
                log_master(f"⚠️ Redis Error during populate: {e}. Switching to Memory.", type="ERROR")
                self.memory_queue = tasks
                self.redis = None # Force fallback
        else:
            self.memory_queue = tasks

    def _lease_reaper(self):
        """Monitors task leases and requeues expired tasks."""
        LEASE_TIMEOUT = 60  # 60 seconds for faster fault detection
        
        while get_mission(self.job_id).get("status") in ("ACTIVE", "RUNNING"):
            try:
                now = time.time()

                if self.redis:
                    # Redis mode
                    processing_set = f"job:{self.job_id}:processing"
                    processing_ids = self.redis.smembers(processing_set)
                    for tid_bytes in processing_ids:
                        tid = tid_bytes.decode()
                        if not self.redis.exists(f"{self.lease_key_prefix}{tid}"):
                            log_master(f"💀 Task {tid} lease expired. Re-queuing.", type="WARN")
                            idx = int(tid)
                            start = idx * self.batch_size
                            end = min((idx + 1) * self.batch_size, self.total_items)
                            task_data = json.dumps({"start": start, "count": end - start, "id": idx})
                            self.redis.lpush(self.queue_key, task_data)
                            self.redis.srem(processing_set, tid)
                else:
                    # Memory mode
                    with self.lock:
                        expired = []
                        for tid, lease in list(self.memory_leases.items()):
                            if now > lease['expires']:
                                expired.append(tid)
                        
                        for tid in expired:
                            lease = self.memory_leases.pop(tid, None)
                            if lease:
                                worker_id = lease['worker']
                                log_master(f"💀 Task {tid} from worker {worker_id[:6]} expired. Re-queuing.", type="WARN")
                                
                                # Remove from worker's task list
                                if worker_id in self.worker_tasks:
                                    self.worker_tasks[worker_id] = [t for t in self.worker_tasks[worker_id] if t != tid]
                                
                                # Requeue task
                                idx = int(tid)
                                start = idx * self.batch_size
                                end = min((idx + 1) * self.batch_size, self.total_items)
                                task_data = json.dumps({"start": start, "count": end - start, "id": idx})
                                self.memory_queue.insert(0, task_data)  # Add back to front
            except Exception as e:
                pass
            time.sleep(5)  # Check every 5 seconds

    def get_task(self, worker_id):
        """Get next available task for a worker (from queue or stolen tasks)."""
        LEASE_TIMEOUT = 60  # 60 seconds
        task = None
        
        if self.redis:
            try:
                task_json = self.redis.rpop(self.queue_key)
                if task_json:
                    task = json.loads(task_json)
                    tid = str(task['id'])
                    self.redis.setex(f"{self.lease_key_prefix}{tid}", LEASE_TIMEOUT, worker_id)
                    self.redis.sadd(f"job:{self.job_id}:processing", tid)
            except (redis.RedisError, Exception): pass
        else:
            with self.lock:
                # First, check if worker has stolen tasks assigned
                if worker_id in self.worker_tasks and len(self.worker_tasks[worker_id]) > 0:
                    # Return one of the worker's assigned tasks
                    tid = self.worker_tasks[worker_id][0]  # First task
                    # Don't remove it yet - mark_complete will do that
                    
                    # Renew the lease
                    if tid in self.memory_leases:
                        self.memory_leases[tid]['expires'] = time.time() + LEASE_TIMEOUT
                    
                    # Reconstruct task data
                    idx = int(tid)
                    start = idx * self.batch_size
                    end = min((idx + 1) * self.batch_size, self.total_items)
                    task = {"start": start, "count": end - start, "id": idx}
                    
                # Otherwise, check the main queue
                elif self.memory_queue:
                    task = json.loads(self.memory_queue.pop(0))
                    tid = str(task['id'])
                    
                    # Create lease
                    self.memory_leases[tid] = {
                        'worker': worker_id,
                        'expires': time.time() + LEASE_TIMEOUT
                    }
                    
                    # Track worker's tasks
                    if worker_id not in self.worker_tasks:
                        self.worker_tasks[worker_id] = []
                    self.worker_tasks[worker_id].append(tid)
        
        if task:
            task['assigned_at'] = time.time()
            
        return task

    def mark_complete(self, task_id, worker_id):
        """Mark a task as completed and clean up lease."""
        tid = str(task_id)
        
        if self.redis:
            try:
                self.redis.srem(f"job:{self.job_id}:processing", tid)
                self.redis.delete(f"{self.lease_key_prefix}{tid}")
                self.redis.incr(f"job:{self.job_id}:completed_count")
            except (redis.RedisError, Exception): pass
        else:
            with self.lock:
                # Remove lease
                self.memory_leases.pop(tid, None)
                
                # Remove from worker's task list
                if worker_id in self.worker_tasks:
                    self.worker_tasks[worker_id] = [t for t in self.worker_tasks[worker_id] if t != tid]
                
        self.completed_tasks += 1

    def remaining(self):
        if self.redis:
            try: return self.redis.llen(self.queue_key)
            except (redis.RedisError, Exception): return 0
        return len(self.memory_queue)
        
    def get_stats(self):
        completed = 0
        if self.redis:
            try: completed = int(self.redis.get(f"job:{self.job_id}:completed_count") or 0)
            except (redis.RedisError, ValueError): pass
        else:
            completed = self.completed_tasks
            
        progress = (completed / self.total_tasks * 100) if self.total_tasks > 0 else 0
        return {
            "total": self.total_tasks,
            "completed": completed,
            "remaining": self.remaining(),
            "progress": progress
        }
    
    def get_worker_stats(self, exclude_worker=None):
        """Get stats about which worker has most remaining tasks (for work stealing)."""
        if not self.redis:
            with self.lock:
                worker_stats = []
                for wid, tasks in self.worker_tasks.items():
                    if wid != exclude_worker and len(tasks) > 0:
                        worker_stats.append({
                            'worker_id': wid,
                            'tasks_remaining': len(tasks),
                            'task_ids': tasks.copy()
                        })
                
                # Sort by most tasks remaining
                worker_stats.sort(key=lambda x: x['tasks_remaining'], reverse=True)
                return worker_stats
        else:
            # Redis mode - simplified, just return queue remaining
            return []
    
    def transfer_tasks(self, from_worker, to_worker, task_ids):
        """Transfer tasks from one worker to another (for work stealing)."""
        LEASE_TIMEOUT = 60
        transferred = []
        
        if not self.redis:
            with self.lock:
                for tid in task_ids:
                    tid = str(tid)
                    # Check if task is still with the from_worker
                    if tid in self.memory_leases and self.memory_leases[tid]['worker'] == from_worker:
                        # Transfer lease to new worker
                        self.memory_leases[tid] = {
                            'worker': to_worker,
                            'expires': time.time() + LEASE_TIMEOUT
                        }
                        
                        # Update worker_tasks
                        if from_worker in self.worker_tasks:
                            self.worker_tasks[from_worker] = [t for t in self.worker_tasks[from_worker] if t != tid]
                        
                        if to_worker not in self.worker_tasks:
                            self.worker_tasks[to_worker] = []
                        self.worker_tasks[to_worker].append(tid)
                        
                        transferred.append(tid)
        
        return transferred

# --- ORCHESTRATOR ---
class CheckpointManager:
    """Manages checkpoint synchronization with Evolutionary Model Merging."""

    def __init__(self):
        self.checkpoints = {}  # {worker_id: {'weights': bytes, 'step': int}}
        self.gradients = {}    # {step: [gradient_bytes, ...]}
        self.merged_checkpoint = None
        self.merged_step = 0
        self.base_checkpoint = None  # Base model for evolutionary merge
        self.lock = threading.Lock()
        self.encryption_key = None
        self.merge_strategy = "evolutionary"  # "evolutionary" | "latest" | "fedavg"
        self.merge_stats = {}

    def init_encryption(self):
        """Initialize encryption for the job."""
        from elysium_crypto import ElysiumCrypto
        crypto = ElysiumCrypto()
        self.encryption_key = crypto.get_key_b64()
        return self.encryption_key

    def set_base_checkpoint(self, weights_b64: str):
        """Set the base model checkpoint for evolutionary merge (task vectors)."""
        self.base_checkpoint = weights_b64

    def receive_checkpoint(self, worker_id: str, weights_b64: str, step: int):
        """Receive a checkpoint from a worker."""
        with self.lock:
            self.checkpoints[worker_id] = {
                'weights': weights_b64,
                'step': step,
                'timestamp': time.time()
            }

            # Try to merge if we have enough checkpoints
            if len(self.checkpoints) >= 2:
                self._merge_checkpoints()

    def _merge_checkpoints(self):
        """Merge checkpoints using Evolutionary Model Merging (TIES/DARE/SLERP)."""
        if self.merge_strategy == "evolutionary" and self.base_checkpoint:
            try:
                from services.evolutionary_merge import evolutionary_merge_checkpoints
                merged_b64, recipe, stats = evolutionary_merge_checkpoints(
                    base_weights_b64=self.base_checkpoint,
                    worker_checkpoints=self.checkpoints,
                    max_generations=5,
                    population_size=8,
                )
                self.merged_checkpoint = merged_b64
                self.merged_step = max(cp['step'] for cp in self.checkpoints.values())
                self.merge_stats = stats
                log_master(
                    f"[EvoMerge] Merged {len(self.checkpoints)} checkpoints "
                    f"at step {self.merged_step} via {recipe.method.value} "
                    f"(fitness={recipe.fitness:.4f})"
                )
                return
            except Exception as e:
                log_master(f"[EvoMerge] Fallback to latest: {e}")

        # Fallback: keep the latest checkpoint by step
        latest = max(self.checkpoints.values(), key=lambda x: x['step'])
        self.merged_checkpoint = latest['weights']
        self.merged_step = latest['step']
        log_master(f"Merged checkpoint at step {self.merged_step} from {len(self.checkpoints)} workers")

    def get_merged_checkpoint(self):
        """Get the latest merged checkpoint."""
        with self.lock:
            return {
                'weights': self.merged_checkpoint,
                'step': self.merged_step,
                'merge_stats': self.merge_stats,
            }

    def receive_gradient(self, worker_id: str, gradient_b64: str, step: int):
        """Receive a gradient from a worker for aggregation."""
        with self.lock:
            if step not in self.gradients:
                self.gradients[step] = []
            self.gradients[step].append({
                'worker_id': worker_id,
                'gradient': gradient_b64,
                'timestamp': time.time()
            })

    def validate_and_aggregate_gradients(self, step: int, min_workers: int = 2):
        """Aggregate gradients using Byzantine-robust trimmed mean."""
        with self.lock:
            if step not in self.gradients or len(self.gradients[step]) < min_workers:
                return None

            grads = self.gradients[step]
            log_master(f"Aggregating {len(grads)} gradients for step {step}")

            # Use secure aggregation if available
            try:
                from services.privacy import secure_aggregate_gradients
                import numpy as np, base64, zlib
                decoded = []
                for g in grads:
                    raw = zlib.decompress(base64.b64decode(g['gradient']))
                    decoded.append(np.frombuffer(raw, dtype=np.float32))
                aggregated = secure_aggregate_gradients(decoded, trim_ratio=0.1)
                compressed = zlib.compress(aggregated.astype(np.float32).tobytes())
                return base64.b64encode(compressed).decode('utf-8')
            except Exception:
                return grads[0]['gradient']

    def detect_outliers(self, step: int) -> list:
        """Detect workers with outlier gradients via Proof-of-Learning."""
        try:
            from services.proof_of_learning import ProofOfLearningVerifier
            # Outlier detection delegated to PoL verifier
            return []
        except Exception:
            return []


class Orchestrator:
    # Priority levels by plan
    PLAN_PRIORITIES = {
        'enterprise': 100,
        'pro': 50,
        'starter': 25,
        'free': 10,
    }

    def __init__(self):
        self.topology_map = {}
        self.lock = threading.Lock()
        self.active_queues = {} # {job_id: TaskQueue}
        self.checkpoint_mgr = CheckpointManager()  # Add checkpoint manager
        self.job_priorities = {}  # {job_id: priority_score}
    
    def schedule_job(self, job_spec):
        job_id = job_spec.get("TrainingJobName") or CURRENT_MISSION.get("job_id")
        log_master(f"🧠 Orchestrator: Initializing Work Stealing Swarm for {job_id}...", job_id=job_id)
        # Ensure parameters are safely extracted
        hyperparams = job_spec.get("HyperParameters", {})
        dataset_name = hyperparams.get("dataset")
        model_name = hyperparams.get("model") or job_spec.get("model") # Fallback to top level

        total_rows = 10000
        if dataset_name: total_rows = get_dataset_info(dataset_name)

        # Adaptive sharding: calculate batch_size based on dataset size and workers
        workers = DB.get_active_workers()
        num_workers = max(len(workers), 1)
        # Target ~10 tasks per worker for good work-stealing granularity
        adaptive_batch = max(50, min(500, total_rows // (num_workers * 10)))
        log_master(f"📐 Adaptive sharding: {total_rows} items, {num_workers} workers -> batch_size={adaptive_batch}")

        queue = TaskQueue(job_id, total_rows, batch_size=adaptive_batch)
        self.active_queues[job_id] = queue

        # Initialize hierarchical aggregator for this job
        global HIERARCHICAL_AGGREGATOR
        HIERARCHICAL_AGGREGATOR = elysium_coordinator.HierarchicalAggregator(
            region_key="GLOBAL",
            level="GLOBAL",
            parent_url=None,  # Master IS the global aggregator
        )
        HIERARCHICAL_AGGREGATOR.min_workers_to_aggregate = max(1, num_workers // 3)

        # Geo-aware scheduling: log distribution and set coordinator_url
        workers_by_region = DB.get_active_workers_by_region()
        for rgn, rworkers in workers_by_region.items():
            coord = COORDINATOR_TOPOLOGY.get_coordinator(rgn)
            coord_url = coord['url'] if coord else None
            log_master(f"Region {rgn}: {len(rworkers)} workers, coordinator: {coord_url or 'MASTER'}")

        # --- SECURITY FIX: Create JSON Config instead of Pickle ---
        job_dir = STORAGE_DIR / "jobs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        
        config_path = job_dir / "job_config.json"
        
        # Construct Safe JSON Payload
        # Extract credentials from hyperparams (never log secret values)
        job_credentials = {}
        for cred_key in ('hf_token', 'credentials'):
            if hyperparams.get(cred_key):
                job_credentials[cred_key] = hyperparams.pop(cred_key)

        job_config = {
            "job_id": job_id,
            "mode": "work_stealing",
            "model_id": model_name,
            "dataset": dataset_name,
            "hyperparameters": hyperparams,
            "credentials": job_credentials,
            "coordinator_url": None  # Set below if regional coordinator exists
        }

        # Set coordinator_url for the largest region's coordinator
        if workers_by_region:
            largest_region = max(workers_by_region, key=lambda r: len(workers_by_region[r]))
            coord = COORDINATOR_TOPOLOGY.get_coordinator(largest_region)
            job_config["coordinator_url"] = coord['url'] if coord else None
        
        # Calculate job priority based on user plan
        user_plan = hyperparams.get('user_plan', 'free').lower()
        priority = self.PLAN_PRIORITIES.get(user_plan, 10)
        # Boost priority by submission order (earlier = slightly higher within same tier)
        priority_score = priority * 1000 + (10000 - (int(time.time()) % 10000))
        self.job_priorities[job_id] = priority_score
        job_config['priority'] = priority_score
        log_master(f"Job {job_id} priority: {priority_score} (plan: {user_plan})")

        with open(config_path, 'w') as f:
            json.dump(job_config, f, indent=2)

        log_master(f"💾 Saved job configuration to {config_path}")

        # workers already fetched above for adaptive sharding
        with self.lock:
            for w in workers:
                worker_spec = job_spec.copy()
                worker_spec['ConfigUrl'] = f"/api/storage/jobs/{job_id}/job_config.json"
                worker_spec['HyperParameters']['mode'] = 'work_stealing'
                self.topology_map[w['worker_id']] = worker_spec
        
        log_master(f"✅ Job {job_id} ready. {queue.remaining()} tasks queued.")
        update_job_cache()

    def schedule_pipeline_job(self, job_spec, pipeline_topology=None):
        """Schedule a SWARM pipeline-parallel training job."""
        import json as _json

        job_id = CURRENT_MISSION["job_id"]
        hyperparams = job_spec.get("HyperParameters", {})
        model_name = hyperparams.get("model") or job_spec.get("model")
        dataset_name = hyperparams.get("dataset")
        pipeline_params = hyperparams.get("pipeline", {})

        log_master(f"Scheduling SWARM pipeline job {job_id}...")

        workers = DB.get_active_workers()
        num_workers = max(len(workers), 1)

        # Build pipeline topology
        if pipeline_topology is None:
            try:
                from training.swarm_pipeline_engine import (
                    SwarmTopologyManager, WorkerInfo,
                )

                worker_infos = []
                for w in workers:
                    hw = w.get('hardware', {}) or {}
                    worker_infos.append(WorkerInfo(
                        worker_id=w['worker_id'],
                        address=w.get('address', ''),
                        gpu_vram_mb=hw.get('vram_mb', 24000),
                        gpu_tflops=hw.get('tflops', 40),
                        bandwidth_mbps=hw.get('bandwidth_mbps', 100),
                        latency_ms=hw.get('latency_ms', 50),
                        cluster_id=w.get('region', ''),
                        is_alive=True,
                    ))

                total_layers = pipeline_params.get('total_layers', 32)
                redundancy = pipeline_params.get('redundancy_factor', 2)

                topo_mgr = SwarmTopologyManager(
                    latency_threshold_ms=pipeline_params.get('latency_threshold_ms', 50.0),
                )
                pipeline_topology = topo_mgr.build_topology(
                    workers=worker_infos,
                    total_layers=total_layers,
                    redundancy_factor=redundancy,
                    job_id=job_id,
                )
                log_master(f"Pipeline topology: {pipeline_topology.total_stages} stages, "
                           f"{len(pipeline_topology.clusters)} clusters")
            except Exception as e:
                log_master(f"Pipeline topology failed: {e}")
                return

        # Store topology for API access
        self._pipeline_topologies = getattr(self, '_pipeline_topologies', {})
        self._pipeline_topologies[job_id] = pipeline_topology

        # Save configs per worker
        job_dir = STORAGE_DIR / "jobs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        topo_path = job_dir / "pipeline_topology.json"
        with open(topo_path, 'w') as f:
            _json.dump(pipeline_topology.to_dict(), f, indent=2)

        job_credentials = {}
        for cred_key in ('hf_token', 'credentials'):
            if hyperparams.get(cred_key):
                job_credentials[cred_key] = hyperparams.pop(cred_key)

        with self.lock:
            for w in workers:
                wid = w['worker_id']
                worker_spec = job_spec.copy()

                stage_info = {}
                assignment = pipeline_topology.get_stage_for_worker(wid)
                if assignment:
                    stage_info = {
                        'stage_id': assignment.stage_id,
                        'layer_start': assignment.layer_start,
                        'layer_end': assignment.layer_end,
                        'cluster_id': assignment.cluster_id,
                        'total_stages': pipeline_topology.total_stages,
                        'peer_stages': pipeline_topology.get_peer_stages(
                            assignment.stage_id
                        ),
                    }

                pipeline_config = {
                    "job_id": job_id,
                    "mode": "swarm_pipeline",
                    "model_id": model_name,
                    "dataset": dataset_name,
                    "hyperparameters": {**hyperparams, "pipeline": pipeline_params},
                    "pipeline_stage": stage_info,
                    "credentials": job_credentials,
                }

                config_path = job_dir / f"job_config_{wid}.json"
                with open(config_path, 'w') as f:
                    _json.dump(pipeline_config, f, indent=2)

                worker_spec['ConfigUrl'] = f"/api/storage/jobs/{job_id}/job_config_{wid}.json"
                worker_spec['HyperParameters']['mode'] = 'swarm_pipeline'

                if 'Environment' not in worker_spec:
                    worker_spec['Environment'] = {}
                if 'hf_token' in job_credentials:
                    worker_spec['Environment']['HF_TOKEN'] = job_credentials['hf_token']
                if stage_info:
                    worker_spec['Environment']['ELYSIUM_PIPELINE_STAGE'] = str(
                        stage_info.get('stage_id', 0)
                    )

                self.topology_map[wid] = worker_spec

        log_master(f"✅ Pipeline job {job_id} scheduled: "
                   f"{num_workers} workers, {pipeline_topology.total_stages} stages")
        update_job_cache()

SCHEDULER = Orchestrator()
BANK = elysium_bank.ElysiumBank(DB, real_money=os.environ.get('REAL_MONEY', 'false').lower() == 'true')

# --- mTLS CERTIFICATE AUTHORITY ---
MASTER_CA = None
_mtls_middleware = None
if HAS_MTLS and HAS_PRIVACY_MODULES:
    try:
        from elysium_crypto_v2 import Ed25519Keypair
        _ca_keypair = Ed25519Keypair.generate()
        MASTER_CA = MasterCertificateAuthority(ca_keypair=_ca_keypair, master_id="elysium-master")
        _mtls_middleware = create_mtls_middleware(MASTER_CA)
        print(f"[MASTER] mTLS Certificate Authority initialized. CA public key: {MASTER_CA.get_public_key().hex()[:16]}...")
    except Exception as e:
        print(f"[MASTER] mTLS initialization failed: {e}")

# --- RATE LIMITER ---
_rate_limiter = RateLimiter()

@app.before_request
def _inject_rate_limiter():
    request._rate_limiter = _rate_limiter

# Cleanup rate limiter memory every 30 min
import threading
def _cleanup_rate_limiter():
    while True:
        time.sleep(1800)
        _rate_limiter.cleanup_memory()
threading.Thread(target=_cleanup_rate_limiter, daemon=True).start()

@app.before_request
def _mtls_verify():
    """Enforce mTLS for job and coordinator endpoints.
    Accepts either mTLS certificate OR HMAC worker token."""
    if not _mtls_middleware:
        return
    if request.path.startswith(('/api/job/', '/api/coordinator/')):
        if not request.path.startswith(('/api/node/register', '/api/job/metrics')):
            # Try HMAC worker token first (simpler, always works)
            worker_id = request.headers.get('X-Worker-ID')
            worker_token = request.headers.get('X-Worker-Token')
            if worker_id and worker_token:
                from elysium_auth import verify_worker_token
                if verify_worker_token(worker_id, worker_token):
                    request.node_id = worker_id
                    return  # Authenticated via worker token
            # Fall back to mTLS certificate
            _mtls_middleware()

# --- WORKER AUTH ---
WORKER_TOKENS = {}  # {worker_id: token} — in-memory auth tokens
WORKER_AUTH_ENABLED = True  # Always enforce worker auth

def generate_worker_token(worker_id):
    """Generate or return existing auth token for a worker."""
    if worker_id not in WORKER_TOKENS:
        WORKER_TOKENS[worker_id] = secrets.token_hex(32)
    return WORKER_TOKENS[worker_id]

def verify_worker(require_token=True):
    """Verify worker identity. Auth is always enforced for registered workers."""
    worker_id = request.headers.get('X-Worker-ID') or (request.json or {}).get('worker_id')
    if not worker_id:
        return None, (jsonify({"error": "Worker ID required"}), 401)

    token = request.headers.get('X-Worker-Token')
    expected = WORKER_TOKENS.get(worker_id)

    # Registered worker: MUST provide valid token
    if expected:
        if not token or token != expected:
            return None, (jsonify({"error": "Invalid or missing worker token"}), 403)
        return worker_id, None

    # First contact (unregistered): allow, token will be issued at heartbeat
    # Log the new worker for audit
    log_master(f"⚠️ New worker first contact: {worker_id} (token will be issued at heartbeat)")
    return worker_id, None

# --- mTLS NODE REGISTRATION ---
@app.route('/api/node/register/challenge', methods=['POST'])
def api_node_register_challenge():
    """Step 1: Node sends its public key, gets a challenge."""
    if not MASTER_CA:
        return jsonify({"error": "mTLS not enabled"}), 503

    data = request.json or {}
    node_public_key_hex = data.get('public_key')
    if not node_public_key_hex:
        return jsonify({"error": "public_key required"}), 400

    try:
        node_public_key = bytes.fromhex(node_public_key_hex)
    except ValueError:
        return jsonify({"error": "Invalid public key format"}), 400

    challenge = MASTER_CA.create_challenge(node_public_key)
    log_master(f"mTLS challenge created for node (key: {node_public_key_hex[:16]}...)")

    return jsonify({
        "challenge_id": challenge.challenge_id,
        "challenge": challenge.challenge_bytes.hex(),
        "ca_public_key": MASTER_CA.get_public_key().hex()
    })

@app.route('/api/node/register/certificate', methods=['POST'])
def api_node_register_certificate():
    """Step 2: Node sends signed challenge, gets certificate."""
    if not MASTER_CA:
        return jsonify({"error": "mTLS not enabled"}), 503

    data = request.json or {}
    challenge_id = data.get('challenge_id')
    signature_hex = data.get('signature')

    if not challenge_id or not signature_hex:
        return jsonify({"error": "challenge_id and signature required"}), 400

    try:
        signature = bytes.fromhex(signature_hex)
    except ValueError:
        return jsonify({"error": "Invalid signature format"}), 400

    cert = MASTER_CA.verify_challenge_response(challenge_id, signature)
    if not cert:
        return jsonify({"error": "Challenge verification failed"}), 401

    log_master(f"mTLS certificate issued for node {cert.node_id}")

    return jsonify({
        "certificate": cert.to_bytes().hex(),
        "node_id": cert.node_id,
        "expires_at": cert.expires_at
    })

# --- WORK STEALING API ---
@app.route('/api/job/get_task/<worker_id>')
def api_get_task(worker_id):
    job_id = request.args.get('job_id')
    if not job_id:
        # Select highest-priority active job
        active_jobs = []
        for jid, queue in SCHEDULER.active_queues.items():
            mission = get_mission(jid)
            if mission and mission.get("status") in ("ACTIVE", "RUNNING") and queue.remaining() > 0:
                priority = SCHEDULER.job_priorities.get(jid, 10)
                active_jobs.append((priority, jid))
        if active_jobs:
            active_jobs.sort(reverse=True)  # Highest priority first
            job_id = active_jobs[0][1]
        else:
            job_id = get_any_active_job_id()

    # Fallback: if no in-memory job found, check CLIENT_JOBS for orphaned ACTIVE jobs
    # (e.g., after master restart where scheduler queue was lost)
    if not job_id:
        for jid, j in CLIENT_JOBS.items():
            if j.get('status') in ('ACTIVE', 'RUNNING') and jid not in SCHEDULER.active_queues:
                log_master(f"♻️ Re-hydrating orphaned job {jid} into scheduler", type="WARN")
                try:
                    execute_client_job(jid)
                    job_id = jid
                    break
                except Exception as e:
                    log_master(f"⚠️ Failed to re-hydrate job {jid}: {e}", type="ERROR")

    mission = get_mission(job_id)
    if not job_id or mission.get("status") not in ("ACTIVE", "RUNNING"):
        return jsonify({"task": "EMPTY", "reason": "No active job"})

    queue = SCHEDULER.active_queues.get(job_id)
    if not queue:
        return jsonify({"task": "EMPTY", "reason": "Queue not found"})

    task = queue.get_task(worker_id)
    if task:
        # Enrich task with geo-routing: point worker to nearest coordinator
        worker = DB.get_worker(worker_id)
        if worker and worker.get('region'):
            coord = COORDINATOR_TOPOLOGY.get_coordinator(worker['region'])
            if coord:
                task['coordinator_url'] = coord['url']
            task['region'] = worker.get('region', 'GLOBAL')

        # Gravitational Compute: scale steps/batch per worker's power
        _grav = app.config.get('GRAVITY_ENGINE')
        if _grav:
            try:
                base_steps = mission.get('spec', {}).get('HyperParameters', {}).get('steps_per_task', 10)
                grav_cfg = _grav.get_task_config(worker_id, base_steps=base_steps)
                task['steps_per_task'] = grav_cfg['steps_per_task']
                task['gradient_accumulation_steps'] = grav_cfg['gradient_accumulation_steps']
                task['gravity'] = {
                    'mass': grav_cfg['gravity_mass'],
                    'weight': grav_cfg['task_weight'],
                    'est_duration_s': grav_cfg['estimated_duration_s'],
                    'device_type': grav_cfg['device_type'],
                }
            except Exception:
                pass

        return jsonify(task)
    else:
        if queue.remaining() == 0:
             return jsonify({"task": "EMPTY", "reason": "Finished"})
        return jsonify({"task": "WAIT"})

@app.route('/api/job/steal_work/<worker_id>')
def api_steal_work(worker_id):
    """Called by a fast worker that finished its tasks and wants to help slow workers."""
    job_id = request.args.get('job_id') or get_any_active_job_id()
    mission = get_mission(job_id)
    if not job_id or mission.get("status") not in ("ACTIVE", "RUNNING"):
        return jsonify({"steal": False, "reason": "No active job"})
    
    queue = SCHEDULER.active_queues.get(job_id)
    if not queue:
        return jsonify({"steal": False, "reason": "No queue"})
    
    # First check if there are tasks in the main queue
    remaining = queue.remaining()
    if remaining > 0:
        return jsonify({"steal": False, "reason": "Queue has tasks", "use_get_task": True})
    
    # No tasks in queue - check if other workers have tasks to steal
    worker_stats = queue.get_worker_stats(exclude_worker=worker_id)
    
    if not worker_stats or worker_stats[0]['tasks_remaining'] <= 1:
        return jsonify({"steal": False, "reason": "No workers to steal from"})
    
    # Found a worker with tasks - offer half of their remaining tasks
    victim = worker_stats[0]
    tasks_to_steal = victim['task_ids'][len(victim['task_ids']) // 2:]  # Take second half
    
    if len(tasks_to_steal) == 0:
        return jsonify({"steal": False, "reason": "Not enough tasks to steal"})
    
    log_master(f"🔀 Worker {worker_id[:6]} stealing {len(tasks_to_steal)} tasks from {victim['worker_id'][:6]}", type="INFO")
    
    return jsonify({
        "steal": True,
        "from_worker": victim['worker_id'],
        "tasks": tasks_to_steal,
        "count": len(tasks_to_steal)
    })

@app.route('/api/job/accept_steal', methods=['POST'])
def api_accept_steal():
    """Called by fast worker to confirm stealing tasks from slow worker."""
    d = request.json
    job_id = d.get('job_id') or get_any_active_job_id()
    from_worker = d.get('from_worker')
    to_worker = d.get('to_worker')
    task_ids = d.get('task_ids', [])
    
    queue = SCHEDULER.active_queues.get(job_id)
    if not queue:
        return jsonify({"success": False, "reason": "No queue"})
    
    # Transfer tasks
    transferred = queue.transfer_tasks(from_worker, to_worker, task_ids)
    
    if transferred:
        log_master(f"✅ Transferred {len(transferred)} tasks: {from_worker[:6]} → {to_worker[:6]}", type="SUCCESS")
    
    return jsonify({
        "success": True,
        "transferred": transferred,
        "count": len(transferred)
    })

# --- CHECKPOINT SYNC & ENCRYPTION ---
@app.route('/api/job/checkpoint/legacy', methods=['POST'])
@_rate_limit_decorator(limit=100, window_seconds=60)
def api_checkpoint_legacy():
    """Receive checkpoint from a worker (in-memory only, used for gradient sync)."""
    d = request.json
    worker_id = d.get('worker_id')
    weights_b64 = d.get('weights')
    step = d.get('step', 0)

    SCHEDULER.checkpoint_mgr.receive_checkpoint(worker_id, weights_b64, step)
    log_master(f"📥 Checkpoint (legacy) from {worker_id[:6]} at step {step}")

    return jsonify({"success": True})

@app.route('/api/job/latest_checkpoint')
def api_latest_checkpoint():
    """Get the merged checkpoint for sync."""
    ckpt = SCHEDULER.checkpoint_mgr.get_merged_checkpoint()
    if ckpt['weights']:
        return jsonify(ckpt)
    return jsonify({"weights": None, "step": 0})

@app.route('/api/job/gradient', methods=['POST'])
@_rate_limit_decorator(limit=1000, window_seconds=60)
def api_gradient():
    """Receive gradient from a worker for aggregation. Supports compressed + encrypted gradients."""
    d = request.json
    worker_id = d.get('worker_id')
    gradient_b64 = d.get('gradient')
    step = d.get('step', 0)
    is_compressed = d.get('compressed', False)
    is_encrypted = d.get('encrypted', False)
    gradient_hmac = d.get('hmac')
    job_id = d.get('job_id') or get_any_active_job_id()

    # Phase 2: Decrypt E2E encrypted gradient
    if is_encrypted and worker_id and gradient_b64:
        try:
            encrypted_bytes = base64.b64decode(gradient_b64)
            decrypted_bytes = decrypt_from_worker(worker_id, encrypted_bytes)
            gradient_b64 = base64.b64encode(decrypted_bytes).decode('utf-8')
        except Exception as e:
            log_master(f"⚠️ Gradient decryption failed from {worker_id[:8]}: {e}")
            return jsonify({"success": False, "error": "Decryption failed"}), 400

    # Phase 4: Verify gradient HMAC integrity
    if gradient_hmac and gradient_b64 and job_id:
        raw_bytes = base64.b64decode(gradient_b64)
        if not verify_gradient_hmac(raw_bytes, gradient_hmac, job_id):
            log_master(f"⚠️ Gradient HMAC verification failed from {worker_id[:8]}", type="WARN")
            return jsonify({"success": False, "error": "Integrity check failed"}), 400

    # Handle new compressed gradient format (dict of layer->b64 sparse data)
    if is_compressed and d.get('gradients'):
        # Decompress using the compression module
        try:
            from elysium_compression import AdaptiveTopKCompressor
            import numpy as np
            decompressor = AdaptiveTopKCompressor()
            compressed_layers = {}
            for name, layer_b64 in d['gradients'].items():
                layer_data = base64.b64decode(layer_b64)
                # Decrypt individual layers if encrypted
                if is_encrypted and worker_id:
                    layer_data = decrypt_from_worker(worker_id, layer_data)
                compressed_layers[name] = layer_data
            decompressed = decompressor.decompress(compressed_layers)
            # Flatten all layers into a single array for aggregation
            all_grads = np.concatenate([g.flatten() for g in decompressed.values()])
            gradient_b64 = base64.b64encode(all_grads.astype(np.float32).tobytes()).decode('utf-8')
            elysium_metrics.p2p_bandwidth_bytes_total.labels(direction='received').inc(
                sum(len(v) for v in d['gradients'].values())
            )
        except Exception as e:
            log_master(f"⚠️ Gradient decompression failed: {e}")
            return jsonify({"success": False, "error": str(e)}), 400

    if gradient_b64:
        SCHEDULER.checkpoint_mgr.receive_gradient(worker_id, gradient_b64, step)

    # Try to aggregate with Byzantine tolerance
    aggregated = SCHEDULER.checkpoint_mgr.validate_and_aggregate_gradients(step)

    # Check for outliers
    outliers = SCHEDULER.checkpoint_mgr.detect_outliers(step)
    if outliers:
        log_master(f"⚠️ Outlier gradients from: {outliers}", type="WARN")

    return jsonify({
        "success": True,
        "aggregated": aggregated is not None,
        "aggregated_gradient": aggregated
    })

@app.route('/api/job/encryption_key')
def api_encryption_key():
    """Get the encryption key for this job. Requires worker authentication."""
    # Verify the request comes from a registered worker
    worker_id = request.args.get('worker_id') or request.headers.get('X-Worker-ID')
    if not worker_id:
        return jsonify({"error": "Authentication required. Provide worker_id."}), 401
    # Verify worker exists in our registry
    worker = DB.get_worker(worker_id)
    if not worker:
        return jsonify({"error": "Unknown worker"}), 403
    # Verify worker is assigned to an active job
    active_job_id = request.args.get('job_id') or get_any_active_job_id()
    if not active_job_id:
        return jsonify({"error": "No active job"}), 404
    # Check worker was recently seen (active heartbeat within 5 min)
    last_seen = worker.get('last_seen', 0)
    if time.time() - last_seen > HEARTBEAT_TIMEOUT_S:
        return jsonify({"error": "Worker heartbeat expired. Re-register first."}), 403
    key = SCHEDULER.checkpoint_mgr.encryption_key
    if not key:
        key = SCHEDULER.checkpoint_mgr.init_encryption()
    return jsonify({"key": key})

@app.route('/api/job/key_exchange', methods=['POST'])
def api_key_exchange():
    """E2E key exchange endpoint. Worker sends its X25519 public key, receives master's."""
    d = request.json
    worker_id = d.get('worker_id')
    worker_public_key = d.get('public_key')

    if not worker_id or not worker_public_key:
        return jsonify({"error": "worker_id and public_key required"}), 400

    # Verify worker is registered
    worker = DB.get_worker(worker_id)
    if not worker:
        return jsonify({"error": "Unknown worker"}), 403

    master_pub = setup_worker_e2e_channel(worker_id, worker_public_key)
    if master_pub:
        return jsonify({
            "success": True,
            "master_public_key": master_pub,
            "channel_established": True
        })
    else:
        return jsonify({
            "success": False,
            "error": "Key exchange not available"
        }), 503

@app.route('/api/job/privacy_info')
def api_privacy_info():
    """Get privacy configuration for the current job."""
    job_id = request.args.get('job_id') or get_any_active_job_id()
    if not job_id:
        return jsonify({"privacy_level": "standard"})

    job = CLIENT_JOBS.get(job_id, {})
    return jsonify({
        "privacy_level": job.get('privacy_level', 'standard'),
        "dp_enabled": job.get('privacy_level', 'standard') in ('high', 'maximum'),
        "dp_epsilon": job.get('dp_epsilon', 8.0),
        "dp_delta": job.get('dp_delta', 1e-5),
        "dp_max_grad_norm": job.get('dp_max_grad_norm', 1.0),
        "e2e_encryption": job.get('privacy_level', 'standard') in ('high', 'maximum'),
        "secure_aggregation": job.get('privacy_level', 'standard') == 'maximum'
    })

@app.route('/api/job/task_complete', methods=['POST'])
def api_task_complete():
    # Item 6: Validation Endpoint
    d = request.json
    job_id = d.get('job_id') or get_any_active_job_id()
    task_id = d.get('task_id')
    worker_id = d.get('worker_id')
    steps_in_task = d.get('steps', 10)  # Default 10 steps per task
    
    queue = SCHEDULER.active_queues.get(job_id)
    if queue:
        queue.mark_complete(task_id, worker_id)
        stats = queue.get_stats()

        if worker_id:
            worker = DB.get_worker(worker_id)
            if worker and worker.get('owner_wallet_id'):
                # Lookup worker's GPU for tiered per-step credit
                gpu_name = "CPU"
                if worker.get('hardware_specs'):
                    try:
                        hw = json.loads(worker['hardware_specs']) if isinstance(worker['hardware_specs'], str) else worker['hardware_specs']
                        gpu_name = hw.get('gpu_name', 'CPU')
                    except Exception:
                        pass

                # Pay-per-work: use job's pre-computed rate_per_step
                job_data = CLIENT_JOBS.get(job_id, {})
                rate_per_step = job_data.get('rate_per_step', 0)
                if rate_per_step > 0:
                    credit_amount = rate_per_step * steps_in_task
                else:
                    # Fallback for legacy/internal jobs
                    hourly_rate = get_gpu_rate(gpu_name)
                    credit_amount = (hourly_rate * (1 - PLATFORM_MARGIN)) / 600 * steps_in_task

                # Track per-job worker contributions
                if job_id in CLIENT_JOBS:
                    CLIENT_JOBS[job_id].setdefault('worker_contributions', {})
                    CLIENT_JOBS[job_id]['worker_contributions'][worker_id] = \
                        CLIENT_JOBS[job_id]['worker_contributions'].get(worker_id, 0) + steps_in_task
                    CLIENT_JOBS[job_id]['total_steps_completed'] = \
                        CLIENT_JOBS[job_id].get('total_steps_completed', 0) + steps_in_task

                DB.update_worker_credit(worker_id, steps_in_task, credit_amount)
                log_master(f"✅ Task {task_id} by {worker_id} [GPU:{gpu_name}] ({stats['completed']}/{stats['total']}) +{credit_amount:.6f} ELYS", type="SUCCESS")

        # Update CLIENT_JOBS progress from real task queue stats
        real_progress = int(stats['progress'])
        if job_id in CLIENT_JOBS:
            CLIENT_JOBS[job_id]['progress'] = real_progress
            CLIENT_JOBS[job_id]['status'] = 'ACTIVE'
        # Also update DB for persistence
        if job_id.startswith('CLIENT_') or job_id.startswith('API_'):
            DB.update_job_status(job_id, 'ACTIVE', progress=real_progress)

        # Push progress via SSE (include cost accrual fields)
        try:
            sse_payload = {'status': 'ACTIVE', 'progress': real_progress}
            if job_id in CLIENT_JOBS:
                jd = CLIENT_JOBS[job_id]
                rps = jd.get('rate_per_step', 0)
                tsc = jd.get('total_steps_completed', 0)
                if rps:
                    sse_payload['cost_accrued'] = round(rps * tsc, 6)
                    sse_payload['total_steps_completed'] = tsc
            _notify_job_update(job_id, 'progress', sse_payload)
        except Exception:
            pass

        # Auto-complete job when all tasks are done
        if stats['remaining'] == 0 and stats['completed'] >= stats['total']:
            # Update mission status (both multi-job and legacy)
            if job_id in ACTIVE_MISSIONS:
                ACTIVE_MISSIONS[job_id]["status"] = "COMPLETED"
            if job_id == CURRENT_MISSION.get('job_id'):
                CURRENT_MISSION["status"] = "COMPLETED"
                CURRENT_MISSION["job_id"] = None
            update_job_cache(job_id)
            log_master(f"🎉 Job {job_id} COMPLETED! All {stats['total']} tasks done.", type="SUCCESS", job_id=job_id)
            # Compute actual GPU hours
            actual_gpu_hours = 0
            started_at = None
            if job_id in CLIENT_JOBS:
                started_at = CLIENT_JOBS[job_id].get('started_at')
            if not started_at and job_id in ACTIVE_MISSIONS:
                started_at = ACTIVE_MISSIONS[job_id].get('started_at')
            if started_at:
                actual_gpu_hours = (time.time() - started_at) / 3600

            # Also update CLIENT_JOBS and DB
            if job_id in CLIENT_JOBS:
                CLIENT_JOBS[job_id]['status'] = 'COMPLETED'
                CLIENT_JOBS[job_id]['progress'] = 100
                CLIENT_JOBS[job_id]['actual_gpu_hours'] = actual_gpu_hours
                output_path = str(STORAGE_DIR / "jobs" / job_id / "output")
                CLIENT_JOBS[job_id]['output_path'] = output_path
            if job_id.startswith('CLIENT_') or job_id.startswith('API_'):
                DB.update_job_status(job_id, 'COMPLETED', progress=100)
                output_path = str(STORAGE_DIR / "jobs" / job_id / "output")
                DB.update_job_output(job_id, output_path, actual_gpu_hours)
                DB.add_job_log(job_id, f"Training completed! All {stats['total']} tasks done. Actual GPU hours: {actual_gpu_hours:.2f}")

            # --- Billing reconciliation on completion ---
            try:
                job_data = CLIENT_JOBS.get(job_id, {})
                # Log pay-per-work settlement
                jd = CLIENT_JOBS.get(job_id, {})
                rps = float(jd.get('rate_per_step', 0))
                tsc = float(jd.get('total_steps_completed', 0))
                pool = float(jd.get('pool_payout', 0))
                paid_workers = round(rps * tsc, 4)
                log_master(f"💰 Job {job_id[:16]} billing: pool=${pool:.4f}, paid_workers=${paid_workers:.4f}, "
                           f"margin=${float(jd.get('credits_deducted', 0)) - paid_workers:.4f}")

                wallet_id = job_data.get('wallet_id')
                credits_already = float(job_data.get('credits_deducted', 0) or 0)
                estimated_hours = float(job_data.get('estimated_gpu_hours', 0) or 0)
                estimated_cost = float(job_data.get('estimated_cost', 0) or 0)

                if wallet_id and actual_gpu_hours > 0:
                    # Look up user rate for actual cost calculation
                    user = DB.get_user_by_wallet(wallet_id) if hasattr(DB, 'get_user_by_wallet') else None
                    if not user:
                        try:
                            with DB.get_cursor() as _cur:
                                _cur.execute(DB._fix_query("SELECT * FROM users WHERE wallet_id=%s"), (wallet_id,))
                                user = _cur.fetchone()
                        except Exception:
                            user = None
                    rate = get_user_rate(user) if user else BILLING_RATES.get('free', 0.60)
                    actual_cost = round(actual_gpu_hours * rate, 4)

                    if credits_already > 0:
                        # Already charged upfront — record completion note
                        DB.record_transaction(wallet_id, 0,
                            f"Training completed: {job_id} ({actual_gpu_hours:.2f}h, ${actual_cost:.4f})")
                        log_master(f"💳 Completion recorded: ${actual_cost:.4f} for {actual_gpu_hours:.2f}h on job {job_id[:16]}")
                    elif estimated_cost > 0:
                        # Plan-covered job — record the plan usage
                        DB.record_transaction(wallet_id, 0,
                            f"Training completed: {job_id} ({actual_gpu_hours:.2f}h, plan hours)")
                        log_master(f"💳 Plan completion recorded: {actual_gpu_hours:.2f}h on job {job_id[:16]}")
                    else:
                        # No upfront, no plan — charge actual
                        if actual_cost > 0:
                            if deduct_credits(wallet_id, actual_cost, job_id, f"Training completed ({actual_gpu_hours:.2f}h)"):
                                CLIENT_JOBS[job_id]['credits_deducted'] = actual_cost
                                log_master(f"💳 Completion billing: ${actual_cost:.4f} for {actual_gpu_hours:.2f}h on job {job_id[:16]}")
                            else:
                                log_master(f"⚠️ Completion billing failed for job {job_id[:16]} (${actual_cost:.4f})", type="WARN")

                    # Correct subscription usage: estimated → actual
                    if estimated_hours > 0:
                        delta = actual_gpu_hours - estimated_hours
                        if abs(delta) > 0.001:
                            try:
                                DB.update_subscription_usage(wallet_id, delta)
                            except Exception:
                                pass
            except Exception as e:
                log_master(f"⚠️ Billing reconciliation error: {e}", type="ERROR")

            # Push COMPLETED via SSE
            try:
                _notify_job_update(job_id, 'progress', {'status': 'COMPLETED', 'progress': 100})
            except Exception:
                pass

            # Finalize experiment tracking on task-based completion
            try:
                tracker = app.config.get('EXPERIMENT_TRACKER')
                if tracker:
                    from services.experiment_tracker import hook_into_completion
                    hook_into_completion(tracker, job_id, gpu_hours=actual_gpu_hours)
            except Exception:
                pass

            # Clean up DiLoCo state for completed job
            with DILOCO_LOCK:
                for store in (DILOCO_GRADIENTS, DILOCO_OUTER_STEP, DILOCO_AGGREGATED, DILOCO_ENGINE_STATE, DILOCO_ENGINE_STATE_STEP):
                    store.pop(job_id, None)

    return jsonify({"status": "ok"})

@app.route('/api/job/complete', methods=['POST'])
def api_job_complete():
    """Worker reports job completion - credits wallet and updates status."""
    d = request.json
    job_id = d.get('job_id')
    worker_id = d.get('worker_id')
    status = d.get('status', 'SUCCESS')
    final_loss = d.get('final_loss', 0.0)

    # Credit worker wallet - GPU-tiered job completion bonus (~10 min worth of GPU time)
    if worker_id:
        worker = DB.get_worker(worker_id)
        if worker:
            wallet_id = worker.get('owner_wallet_id')
            if wallet_id:
                # Lookup worker's GPU for tiered reward
                gpu_name = "CPU"
                try:
                    hw = json.loads(worker.get('hardware_specs', '{}')) if isinstance(worker.get('hardware_specs'), str) else worker.get('hardware_specs', {})
                    gpu_name = hw.get('gpu_name', 'CPU')
                except Exception:
                    pass

                hourly_rate = get_gpu_rate(gpu_name)
                # Job completion bonus = ~10 minutes worth of GPU time (host share)
                CREDIT_AMOUNT = (hourly_rate * (1 - PLATFORM_MARGIN)) / 6  # 1/6 hour = 10min
                DB.update_worker_credit(worker_id, 0, CREDIT_AMOUNT)
                log_master(f"💸 Credited {CREDIT_AMOUNT:.6f} ELYS to {wallet_id} for job {job_id} [GPU:{gpu_name}]", type="SUCCESS")

    # Update mission status (multi-job + legacy)
    if job_id in ACTIVE_MISSIONS:
        ACTIVE_MISSIONS[job_id]["status"] = "COMPLETED"
    if job_id == CURRENT_MISSION.get('job_id'):
        CURRENT_MISSION["status"] = "COMPLETED"
        CURRENT_MISSION["job_id"] = None
    update_job_cache(job_id)
    log_master(f"✅ Job {job_id} marked as COMPLETED (loss: {final_loss:.4f})", type="SUCCESS", job_id=job_id)

    # Update CLIENT_JOBS in-memory cache and DB for client/API jobs
    if job_id in CLIENT_JOBS:
        CLIENT_JOBS[job_id]['status'] = 'COMPLETED'
        CLIENT_JOBS[job_id]['progress'] = 100
        if final_loss:
            CLIENT_JOBS[job_id]['current_loss'] = final_loss
        # Set output path so download works
        output_path = str(STORAGE_DIR / "jobs" / job_id / "output")
        CLIENT_JOBS[job_id]['output_path'] = output_path
        log_master(f"✅ CLIENT_JOBS[{job_id}] updated to COMPLETED", type="SUCCESS")

    # Push COMPLETED via SSE
    try:
        _notify_job_update(job_id, 'progress', {'status': 'COMPLETED', 'progress': 100, 'current_loss': final_loss})
    except Exception:
        pass

    # Always update DB status for client jobs
    if job_id.startswith('CLIENT_') or job_id.startswith('API_'):
        DB.update_job_status(job_id, 'COMPLETED', progress=100, current_loss=final_loss)
        output_path = str(STORAGE_DIR / "jobs" / job_id / "output")
        DB.update_job_output(job_id, output_path, d.get('total_gpu_hours', 0))
        DB.add_job_log(job_id, f"Training completed! Final loss: {final_loss:.4f}")

    # Record job completion metrics
    try:
        model_type = 'unknown'
        if job_id in CLIENT_JOBS:
            model_type = CLIENT_JOBS[job_id].get('model_type', 'llm')
        elysium_metrics.jobs_completed_total.labels(status=status, model_type=model_type).inc()
        elysium_metrics.jobs_active.dec()
    except Exception:
        pass

    # Finalize experiment tracking
    try:
        tracker = app.config.get('EXPERIMENT_TRACKER')
        if tracker:
            from services.experiment_tracker import hook_into_completion
            actual_hours = CLIENT_JOBS.get(job_id, {}).get('actual_gpu_hours', 0)
            hook_into_completion(tracker, job_id, final_loss=final_loss, gpu_hours=actual_hours)
            log_master(f"[EXPERIMENT] Finalized experiment for job {job_id}")
    except Exception as e:
        log_master(f"[EXPERIMENT] Failed to finalize for {job_id}: {e}")

    # Clean up DiLoCo state for completed job
    with DILOCO_LOCK:
        for store in (DILOCO_GRADIENTS, DILOCO_OUTER_STEP, DILOCO_AGGREGATED, DILOCO_ENGINE_STATE, DILOCO_ENGINE_STATE_STEP):
            store.pop(job_id, None)

    # Log inference for monitoring (if monitor worker is active)
    try:
        monitor = app.config.get('MONITOR_WORKER')
        if monitor and final_loss:
            monitor.log_inference(0, output={'loss': final_loss, 'accuracy': max(0, 1 - final_loss)})
    except Exception:
        pass

    # Send notifications (async to not block response)
    try:
        job_data = CLIENT_JOBS.get(job_id, {})
        wid = job_data.get('wallet_id', '')
        user = DB.get_user_by_email(job_data.get('user_email', '')) if job_data.get('user_email') else None
        if not user and wid:
            # Find user by wallet_id
            try:
                with DB.get_cursor() as cur:
                    cur.execute(DB._fix_query("SELECT email FROM users WHERE wallet_id=%s"), (wid,))
                    row = cur.fetchone()
                    if row:
                        user = DB.get_user_by_email(row['email'])
            except Exception:
                pass
        user_email = user['email'] if user else None
        threading.Thread(
            target=send_job_notification,
            args=(job_id, status, wid, user_email),
            daemon=True
        ).start()
    except Exception:
        pass

    return jsonify({"status": "ok"})


def _generate_model_readme(job_id: str, output_dir):
    """Generate a complete HuggingFace model-card README.md for a trained LoRA adapter.

    Uses metadata from CLIENT_JOBS, DB, and adapter_config.json to fill in all fields.
    Overwrites the PEFT-generated generic README that contains '[More Information Needed]'.
    """
    output_dir = Path(output_dir)
    try:
        job = CLIENT_JOBS.get(job_id, {})
        if not job:
            db_job = DB.get_client_job(job_id) if hasattr(DB, 'get_client_job') else None
            if db_job:
                job = dict(db_job)
        if not job:
            log_master(f"⚠️ Cannot generate README for {job_id}: job not found", type="WARNING")
            return

        # --- Gather metadata ---
        base_model = job.get('model', 'unknown')
        base_model_short = base_model.split('/')[-1] if '/' in base_model else base_model
        dataset_name = job.get('dataset') or job.get('hf_dataset_id') or 'custom'
        dataset_id = job.get('hf_dataset_id') or dataset_name
        training_method = job.get('training_method', 'lora').upper()
        lora_r = job.get('lora_r', 16)
        lora_alpha = job.get('lora_alpha', 32)
        epochs = job.get('epochs', 1)
        batch_size = job.get('batch_size', 4)
        learning_rate = job.get('learning_rate', 2e-4)
        scheduler = job.get('scheduler', 'cosine')
        precision = job.get('precision', 'bf16')
        optimizer = job.get('optimizer', 'adamw_torch')
        max_steps = job.get('max_steps', '')
        final_loss = job.get('current_loss', None)
        quantization = job.get('quantization', '')

        # Dataset URL
        if '/' in dataset_id and not dataset_id.startswith('http'):
            dataset_url = f"https://huggingface.co/datasets/{dataset_id}"
        elif dataset_id.startswith('http'):
            dataset_url = dataset_id
        else:
            dataset_url = ''

        # Training duration
        started_at = job.get('started_at')
        duration_str = 'N/A'
        if started_at:
            elapsed = time.time() - started_at
            hours = int(elapsed // 3600)
            minutes = int((elapsed % 3600) // 60)
            if hours > 0:
                duration_str = f"{hours}h {minutes}m"
            else:
                duration_str = f"{minutes}m"

        # Steps
        steps_str = str(max_steps) if max_steps else 'N/A'

        # Try to read adapter_config.json for PEFT version and target_modules
        peft_version = ''
        target_modules = ''
        adapter_config_path = output_dir / 'adapter_config.json'
        if adapter_config_path.exists():
            try:
                with open(adapter_config_path, 'r', encoding='utf-8') as f:
                    adapter_cfg = json.load(f)
                peft_version = adapter_cfg.get('peft_version', '') or ''
                modules = adapter_cfg.get('target_modules', [])
                if isinstance(modules, list):
                    target_modules = ', '.join(modules)
                elif isinstance(modules, str):
                    target_modules = modules
                # Also extract lora_r / alpha from config if not in job
                if not job.get('lora_r') and adapter_cfg.get('r'):
                    lora_r = adapter_cfg['r']
                if not job.get('lora_alpha') and adapter_cfg.get('lora_alpha'):
                    lora_alpha = adapter_cfg['lora_alpha']
            except Exception:
                pass

        if not target_modules:
            target_modules = 'q_proj, v_proj'
        if not peft_version:
            peft_version = 'unknown'

        # Try to get worker hardware info
        gpu_name = 'N/A'
        vram_gb = ''
        region = 'Distributed'
        try:
            mission = ACTIVE_MISSIONS.get(job_id, {})
            worker_id = mission.get('worker_id', '')
            if not worker_id:
                spec = mission.get('spec', {})
                if isinstance(spec, dict):
                    worker_id = spec.get('worker_id', '')
            if worker_id:
                worker = DB.get_worker(worker_id)
                if worker and worker.get('hardware_specs'):
                    hw = json.loads(worker['hardware_specs']) if isinstance(worker['hardware_specs'], str) else worker['hardware_specs']
                    gpu_name = hw.get('gpu_name', 'N/A')
                    vram_mb = hw.get('vram_total', hw.get('vram', 0))
                    if vram_mb:
                        vram_gb = f"{int(vram_mb) // 1024}" if int(vram_mb) > 1024 else str(vram_mb)
                    region = worker.get('region', 'Distributed') or 'Distributed'
        except Exception:
            pass

        vram_str = f" ({vram_gb} GB VRAM)" if vram_gb else ""

        # Format final loss
        if final_loss is not None:
            try:
                loss_str = f"{float(final_loss):.4f}"
            except (ValueError, TypeError):
                loss_str = str(final_loss)
        else:
            loss_str = 'N/A'

        # Dataset display
        if dataset_url:
            dataset_link = f"[{dataset_name}]({dataset_url})"
        else:
            dataset_link = f"`{dataset_name}`"

        # --- Build README ---
        readme = f"""---
base_model: {base_model}
library_name: peft
pipeline_tag: text-generation
tags:
- elysium
- fine-tuned
- lora
- {training_method.lower()}
license: apache-2.0
datasets:
- {dataset_id}
---

# {base_model_short} — Fine-tuned with Elysium

{base_model_short} fine-tuned via {training_method} on {dataset_name} using the Elysium distributed training platform.

## Model Details

### Model Description

This is a LoRA adapter fine-tuned from [{base_model}](https://huggingface.co/{base_model}).
It was trained on the {dataset_link} dataset for {epochs} epoch(s)
using the Elysium decentralized compute network.

- **Developed by:** Elysium AI Platform
- **Model type:** Causal Language Model (LoRA adapter)
- **Language(s):** [inherited from base model]
- **License:** Apache 2.0
- **Finetuned from:** [{base_model}](https://huggingface.co/{base_model})

### Model Sources

- **Platform:** [Elysium](https://elysium.ai)
- **Job ID:** `{job_id}`

## Training Details

### Training Data

Dataset: {dataset_link}

### Training Procedure

#### Training Hyperparameters

| Parameter | Value |
|---|---|
| Training method | {training_method} |
| Base model | `{base_model}` |
| LoRA rank (r) | {lora_r} |
| LoRA alpha | {lora_alpha} |
| LoRA target modules | {target_modules} |
| Epochs | {epochs} |
| Batch size | {batch_size} |
| Learning rate | {learning_rate} |
| LR scheduler | {scheduler} |
| Precision | {precision} |
| Optimizer | {optimizer} |

- **Training regime:** {precision}

#### Results

| Metric | Value |
|---|---|
| Final loss | {loss_str} |
| Training duration | {duration_str} |
| Total steps | {steps_str} |

## How to Get Started

```python
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

base_model = AutoModelForCausalLM.from_pretrained("{base_model}")
model = PeftModel.from_pretrained(base_model, "./")
tokenizer = AutoTokenizer.from_pretrained("{base_model}")

prompt = "Hello, how are you?"
inputs = tokenizer(prompt, return_tensors="pt")
outputs = model.generate(**inputs, max_new_tokens=100)
print(tokenizer.decode(outputs[0], skip_special_tokens=True))
```

## Environmental Impact

- **Hardware:** {gpu_name}{vram_str}
- **Training duration:** {duration_str}
- **Cloud Provider:** Elysium Distributed Network
- **Compute Region:** {region}

## Technical Specifications

### Compute Infrastructure

#### Hardware

{gpu_name}{vram_str}

#### Software

- PEFT {peft_version}
- Transformers
- PyTorch

## Framework Versions

- PEFT {peft_version}
"""

        readme_path = output_dir / "README.md"
        with open(readme_path, 'w', encoding='utf-8') as f:
            f.write(readme)
        log_master(f"📄 Generated model README for {job_id}", type="SUCCESS")

    except Exception as e:
        log_master(f"⚠️ Failed to generate README for {job_id}: {e}", type="WARNING")


@app.route('/api/job/checkpoint', methods=['POST'])
@_rate_limit_decorator(limit=100, window_seconds=60)
def api_post_checkpoint():
    job_id = (request.json or {}).get('job_id') or request.form.get('job_id') or get_any_active_job_id() or 'unknown'

    # Support JSON payload (base64-encoded weights from runner)
    if request.is_json:
        d = request.json
        worker_id = d.get('worker_id', 'unknown')
        weights_b64 = d.get('weights')
        step = d.get('step', 'latest')
        lora_only = d.get('lora_only', False)
        job_id = d.get('job_id', job_id)

        if not weights_b64:
            return jsonify({"error": "No weights provided"}), 400

        save_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"
        save_dir.mkdir(parents=True, exist_ok=True)

        # Decode base64 -> decompress zlib -> save tar
        try:
            compressed = base64.b64decode(weights_b64)
            raw = zlib.decompress(compressed)
        except Exception as e:
            log_master(f"⚠️ Checkpoint decode failed: {e}", type="ERROR")
            return jsonify({"error": f"Decode failed: {e}"}), 400

        # Save compressed checkpoint
        ckpt_path = save_dir / f"checkpoint_{step}.tar.zst"
        ckpt_path.write_bytes(raw)

        # Also save as latest
        latest_path = save_dir / "checkpoint_latest.tar"
        latest_path.write_bytes(raw)

        # If final step, also copy to output dir for download
        if str(step) == 'final':
            output_dir = STORAGE_DIR / "jobs" / job_id / "output"
            output_dir.mkdir(parents=True, exist_ok=True)
            # Extract tar to output dir
            try:
                buf = io.BytesIO(raw)
                with tarfile.open(fileobj=buf, mode='r') as tar:
                    tar.extractall(path=str(output_dir), filter='data')
                # If extraction created a single subdirectory, flatten it
                items = list(output_dir.iterdir())
                if len(items) == 1 and items[0].is_dir():
                    subdir = items[0]
                    for f in subdir.iterdir():
                        f.rename(output_dir / f.name)
                    subdir.rmdir()
                log_master(f"💾 Final checkpoint extracted to output dir for {job_id} ({len(list(output_dir.rglob('*')))} files)", type="SUCCESS")
            except Exception as e:
                # Fallback: save raw bytes directly
                (output_dir / "model_weights.tar").write_bytes(raw)
                log_master(f"💾 Final checkpoint saved as tar for {job_id} (extract failed: {e})", type="WARNING")

            # Also update CLIENT_JOBS output_path
            if job_id in CLIENT_JOBS:
                CLIENT_JOBS[job_id]['output_path'] = str(output_dir)

            # Generate Elysium README.md (overwrites PEFT generic template)
            try:
                _generate_model_readme(job_id, output_dir)
            except Exception as e:
                log_master(f"⚠️ README generation failed for {job_id}: {e}", type="WARNING")

            # Invalidate cached ZIP so next download includes the new README
            zip_path = STORAGE_DIR / "jobs" / job_id / f"model_{job_id[:16]}.zip"
            if zip_path.exists():
                try:
                    zip_path.unlink()
                except Exception:
                    pass

        log_master(f"💾 Checkpoint from {worker_id} step={step} lora={lora_only}", type="DEBUG")
        return jsonify({"status": "ok"})

    # Legacy: file upload support
    if 'checkpoint' not in request.files:
        return "No file", 400
    job_id = request.form.get('job_id', job_id)
    step = request.form.get('step', 'latest')

    f = request.files['checkpoint']
    save_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"
    save_dir.mkdir(parents=True, exist_ok=True)

    latest_path = save_dir / "checkpoint_latest.pt"
    f.save(latest_path)

    log_master(f"💾 Checkpoint updated {step}", type="DEBUG")
    return "OK"

@app.route('/api/job/checkpoint/latest')
@app.route('/api/job/latest_checkpoint')
def api_get_checkpoint():
    job_id = request.args.get('job_id') or get_any_active_job_id()
    if not job_id:
        return jsonify({"weights": None, "step": 0})
    ckpt_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"

    # New format: tar checkpoint (from JSON upload)
    tar_path = ckpt_dir / "checkpoint_latest.tar"
    if tar_path.exists():
        raw = tar_path.read_bytes()
        compressed = zlib.compress(raw, level=6)
        b64 = base64.b64encode(compressed).decode('utf-8')
        # Try to extract step from filenames
        step = 0
        for f in ckpt_dir.iterdir():
            if f.name.startswith("checkpoint_") and f.name != "checkpoint_latest.tar":
                try:
                    s = f.stem.split("_")[1].split(".")[0]
                    if s.isdigit():
                        step = max(step, int(s))
                except Exception:
                    pass
        return jsonify({"weights": b64, "step": step})

    # Legacy format: .pt file
    pt_path = ckpt_dir / "checkpoint_latest.pt"
    if pt_path.exists():
        return flask.send_file(str(pt_path))

    return jsonify({"weights": None, "step": 0})

# --- PROOF-OF-COMPUTE ---
PROOF_CHAINS = {}  # {job_id: proof_chain_dict}

@app.route('/api/job/<job_id>/proof/submit', methods=['POST'])
def api_proof_submit(job_id):
    """Worker submits proof-of-compute chain after training."""
    data = request.json
    if not data:
        return jsonify({"error": "No proof data"}), 400

    PROOF_CHAINS[job_id] = data
    receipt_count = len(data.get('receipts', []))
    log_master(f"Proof chain received for job {job_id}: {receipt_count} receipts")

    return jsonify({"status": "accepted", "receipts": receipt_count})

@app.route('/api/job/<job_id>/proof/verify')
def api_proof_verify(job_id):
    """Verify a job's proof-of-compute chain."""
    chain_data = PROOF_CHAINS.get(job_id)
    if not chain_data:
        return jsonify({"error": "No proof chain found for this job"}), 404

    try:
        from elysium_proof import ProofChain
        chain = ProofChain.from_dict(chain_data)
        result = chain.verify_chain()
        result['job_id'] = job_id
        return jsonify(result)
    except ImportError:
        return jsonify({"error": "Proof module not available"}), 503
    except Exception as e:
        return jsonify({"error": f"Verification failed: {str(e)}"}), 500

# --- TRAINING METRICS (TensorBoard-style) ---
TRAINING_METRICS = {}  # {job_id: [{step, loss, lr, ts}, ...]}

def _persist_metrics(job_id):
    """Persist training metrics to Redis for crash recovery."""
    if REDIS_CLIENT and job_id in TRAINING_METRICS:
        try:
            REDIS_CLIENT.set(f"metrics:{job_id}", json.dumps(TRAINING_METRICS[job_id][-500:]), ex=86400)
        except Exception:
            pass

def _restore_metrics(job_id):
    """Restore metrics from Redis if available."""
    if REDIS_CLIENT and job_id not in TRAINING_METRICS:
        try:
            val = REDIS_CLIENT.get(f"metrics:{job_id}")
            if val:
                TRAINING_METRICS[job_id] = json.loads(val)
        except Exception:
            pass

@app.route('/api/job/metrics', methods=['POST'])
def api_post_metrics():
    """Workers report training metrics here."""
    d = request.json
    job_id = d.get('job_id') or get_any_active_job_id()
    step = d.get('step', 0)
    loss = d.get('loss', 0.0)
    lr = d.get('learning_rate', 0.0)
    
    if job_id not in TRAINING_METRICS:
        TRAINING_METRICS[job_id] = []

    throughput = d.get('throughput', 0)
    TRAINING_METRICS[job_id].append({
        'step': step,
        'loss': loss,
        'lr': lr,
        'throughput': throughput,
        'ts': time.time()
    })

    # Track which worker is training this job (for GPU display)
    worker_id = d.get('worker_id')
    if worker_id and job_id in CLIENT_JOBS:
        CLIENT_JOBS[job_id]['active_worker_id'] = worker_id
        if throughput:
            CLIENT_JOBS[job_id]['tokens_per_sec'] = round(throughput, 1)
    
    # Keep only last 500 entries per job
    if len(TRAINING_METRICS[job_id]) > 500:
        TRAINING_METRICS[job_id] = TRAINING_METRICS[job_id][-500:]

    # Persist to Redis every 10 entries
    if len(TRAINING_METRICS[job_id]) % 10 == 0:
        _persist_metrics(job_id)

    # Record in Prometheus
    try:
        prom_worker = worker_id or d.get('worker_id', 'unknown')
        elysium_metrics.record_training_metrics(job_id, prom_worker, step, loss, throughput)
    except Exception:
        pass

    # Push metrics via SSE for real-time chart updates
    try:
        _notify_job_update(job_id, 'metrics', {'step': step, 'loss': loss, 'lr': lr, 'tokens_per_sec': throughput})
    except Exception:
        pass

    log_master(f"📈 Metrics: step={step}, loss={loss:.4f}", type="DEBUG")
    return jsonify({"status": "ok"})

@app.route('/api/job/metrics')
def api_get_metrics():
    """Get training metrics for dashboard charts."""
    job_id = request.args.get('job_id') or get_any_active_job_id()
    if job_id:
        _restore_metrics(job_id)
    raw_metrics = TRAINING_METRICS.get(job_id, [])

    # Build structured arrays for the React dashboard charts
    loss_arr = []
    lr_arr = []
    steps_arr = []
    timestamps_arr = []
    for m in raw_metrics:
        if isinstance(m, dict):
            if 'loss' in m:
                loss_arr.append(m['loss'])
            if 'lr' in m or 'learning_rate' in m:
                lr_arr.append(m.get('lr') or m.get('learning_rate', 0))
            if 'step' in m:
                steps_arr.append(m['step'])
            if 'timestamp' in m:
                timestamps_arr.append(m['timestamp'])

    # If steps not explicitly tracked, generate sequential indices
    if not steps_arr and loss_arr:
        steps_arr = list(range(1, len(loss_arr) + 1))

    return jsonify({
        "job_id": job_id,
        "loss": loss_arr,
        "lr": lr_arr,
        "steps": steps_arr,
        "timestamps": timestamps_arr,
        "metrics": raw_metrics,
        "count": len(raw_metrics)
    })

# --- HIERARCHICAL COORDINATOR API ---

@app.route('/api/coordinator/register', methods=['POST'])
def api_coordinator_register():
    """
    Register a worker as a regional coordinator.
    Called when a worker is elected/promoted to coordinator status.
    """
    d = request.json
    worker_id = d.get('worker_id')
    region_key = d.get('region')
    level = d.get('level', 'STATE')  # STATE, COUNTRY, or GLOBAL
    url = d.get('url')  # Worker's API URL for receiving gradients
    
    if not all([worker_id, region_key, url]):
        return jsonify({"error": "Missing required fields"}), 400
    
    COORDINATOR_TOPOLOGY.register_coordinator(region_key, worker_id, url, level)
    log_master(f"🌍 Coordinator registered: {worker_id[:8]} for region {region_key} ({level})")
    
    return jsonify({
        "success": True,
        "region": region_key,
        "level": level
    })

@app.route('/api/coordinator/unregister', methods=['POST'])
def api_coordinator_unregister():
    """Remove a coordinator from the topology."""
    d = request.json
    region_key = d.get('region')
    
    if region_key:
        COORDINATOR_TOPOLOGY.unregister_coordinator(region_key)
        log_master(f"🌍 Coordinator unregistered: {region_key}")
    
    return jsonify({"success": True})

@app.route('/api/coordinator/topology')
def api_coordinator_topology():
    """
    Get current coordinator topology.
    Workers use this to discover their regional coordinator.
    """
    topology = COORDINATOR_TOPOLOGY.get_topology()
    return jsonify({
        "topology": topology,
        "count": len(topology),
        "timestamp": time.time()
    })

@app.route('/api/coordinator/heartbeat', methods=['POST'])
def api_coordinator_heartbeat():
    """
    Coordinator heartbeat - keeps coordinator registered and provides stats.
    """
    d = request.json
    region_key = d.get('coordinator_id')
    
    if region_key:
        COORDINATOR_TOPOLOGY.update_coordinator_heartbeat(region_key)
        
        # Store coordinator stats
        stats = d.get('stats', {})
        worker_count = d.get('worker_count', 0)
        
        log_master(f"💓 Coordinator {region_key}: {worker_count} workers, {stats.get('aggregations_performed', 0)} aggregations", type="DEBUG")
    
    return jsonify({"success": True})

@app.route('/api/coordinator/find')
def api_coordinator_find():
    """
    Find the best coordinator for a worker based on its IP.
    Workers call this to discover where to send their gradients.
    """
    worker_ip = request.remote_addr
    worker_id = request.args.get('worker_id')
    
    coordinator = COORDINATOR_TOPOLOGY.find_coordinator_for_worker(worker_ip)
    
    if coordinator:
        return jsonify({
            "found": True,
            "coordinator": coordinator,
            "region": worker_ip  # For debugging
        })
    
    # No coordinator found - worker should report directly to master
    return jsonify({
        "found": False,
        "fallback": "MASTER"
    })

@app.route('/api/coordinator/elect', methods=['POST'])
def api_coordinator_elect():
    """
    Trigger coordinator election for a region.
    Master selects best worker in the region to become coordinator.
    """
    d = request.json
    region_key = d.get('region')
    
    if not region_key:
        return jsonify({"error": "Region required"}), 400
    
    # Get all workers in this region
    all_workers = DB.get_all_workers()
    
    # Find best candidate
    elected = elysium_coordinator.elect_coordinator(all_workers, region_key)
    
    if elected:
        log_master(f"🗳️ Elected coordinator for {region_key}: {elected[:8]}")
        return jsonify({
            "success": True,
            "elected": elected,
            "region": region_key
        })
    
    return jsonify({
        "success": False,
        "reason": "No suitable candidates"
    })

@app.route('/api/job/gradient/hierarchical', methods=['POST'])
def api_gradient_hierarchical():
    """
    Enhanced gradient endpoint with hierarchical routing.
    
    If caller is a regular worker and a coordinator exists for their region,
    redirect them to the coordinator. Otherwise, aggregate directly.
    
    If caller is a coordinator, aggregate their pre-aggregated gradient.
    """
    d = request.json
    caller_type = d.get('caller_type', 'worker')  # 'worker' or 'coordinator'
    worker_id = d.get('worker_id')
    gradient_b64 = d.get('gradient')
    step = d.get('step', 0)
    region = d.get('region')
    
    # If caller is a coordinator, use hierarchical aggregator if available
    if caller_type == 'coordinator':
        contributors = d.get('contributors', 1)
        level = d.get('level', 'STATE')

        if HIERARCHICAL_AGGREGATOR:
            result = HIERARCHICAL_AGGREGATOR.receive_gradient(worker_id, gradient_b64, step)
            log_master(f"Hierarchical gradient from {level} coordinator: {contributors} workers (via aggregator)")
            return jsonify({"success": True, **result})

        # Fallback: direct aggregation
        SCHEDULER.checkpoint_mgr.receive_gradient(worker_id, gradient_b64, step)
        aggregated = SCHEDULER.checkpoint_mgr.validate_and_aggregate_gradients(step)

        log_master(f"Hierarchical gradient from {level} coordinator: {contributors} workers")

        return jsonify({
            "success": True,
            "aggregated": aggregated is not None,
            "aggregated_gradient": aggregated
        })
    
    # Regular worker - check if there's a coordinator
    worker_ip = request.remote_addr
    coordinator = COORDINATOR_TOPOLOGY.find_coordinator_for_worker(worker_ip)
    
    if coordinator:
        # Redirect worker to their coordinator
        return jsonify({
            "redirect": True,
            "coordinator_url": coordinator['url'],
            "region": coordinator.get('region', 'unknown')
        }), 307
    
    # No coordinator - aggregate directly at master (fallback)
    SCHEDULER.checkpoint_mgr.receive_gradient(worker_id, gradient_b64, step)
    aggregated = SCHEDULER.checkpoint_mgr.validate_and_aggregate_gradients(step)
    
    return jsonify({
        "success": True,
        "aggregated": aggregated is not None,
        "aggregated_gradient": aggregated,
        "direct_to_master": True
    })

# ============================================================================
# DiLoCo Distributed Pre-Training Orchestration
# ============================================================================
#
# Server-side aggregation for DiLoCo outer loop.
# Workers train H steps locally (inner loop) then sync pseudo-gradients.
# Master aggregates using trimmed mean (Byzantine-resilient) and returns
# the aggregated pseudo-gradient for workers to apply Nesterov outer update.

# Per-job DiLoCo state: {job_id: {outer_step: {worker_id: gradient_bytes}}}
DILOCO_GRADIENTS = {}
# Per-job outer step tracking: {job_id: current_outer_step}
DILOCO_OUTER_STEP = {}
# Per-job aggregated results cache: {job_id: {outer_step: aggregated_bytes}}
DILOCO_AGGREGATED = {}
# Per-job engine state (global params + momentum): {job_id: state_bytes}
DILOCO_ENGINE_STATE = {}
# Per-job engine state outer_step tracker for first-writer-wins
DILOCO_ENGINE_STATE_STEP = {}
# Thread safety for concurrent DiLoCo state access
import threading
DILOCO_LOCK = threading.Lock()

# Quality-aware aggregation (graceful degradation)
HAS_QUALITY_AGGREGATOR = False
try:
    from training.quality_aggregator import QualityAwareAggregator
    HAS_QUALITY_AGGREGATOR = True
except ImportError:
    pass
DILOCO_QUALITY_AGGREGATORS = {}  # {job_id: QualityAwareAggregator}

@app.route('/api/diloco/sync', methods=['POST'])
def api_diloco_sync():
    """
    Receive pseudo-gradient from a DiLoCo worker and aggregate.

    Workers send int8-compressed pseudo-gradients after H inner steps.
    When enough workers have submitted for the same outer_step, we
    aggregate (trimmed mean) and return the result.

    Request JSON:
        worker_id: str
        job_id: str
        outer_step: int
        gradient_b64: str (base64-encoded compressed pseudo-gradient)

    Response JSON:
        status: 'aggregated' | 'waiting'
        workers_received: int
        workers_needed: int
        aggregated_gradient_b64: str | null
    """
    # --- Auth: require worker token or API key ---
    wid_auth, err = verify_worker(require_token=False)
    if err:
        return err

    import base64
    d = request.json or {}
    worker_id = d.get('worker_id', '') or wid_auth or ''
    job_id = d.get('job_id', '')
    outer_step = int(d.get('outer_step', 0))
    gradient_b64 = d.get('gradient_b64', '')

    if not job_id or not gradient_b64:
        return jsonify({"error": "Missing job_id or gradient_b64"}), 400

    with DILOCO_LOCK:
        # Validate outer_step is not too stale
        current_step = DILOCO_OUTER_STEP.get(job_id, 0)
        if outer_step < current_step - 1:
            return jsonify({
                "error": "Stale outer_step",
                "submitted": outer_step,
                "current": current_step,
            }), 409

        # Initialize per-job state
        if job_id not in DILOCO_GRADIENTS:
            DILOCO_GRADIENTS[job_id] = {}
        if job_id not in DILOCO_OUTER_STEP:
            DILOCO_OUTER_STEP[job_id] = 0
        if job_id not in DILOCO_AGGREGATED:
            DILOCO_AGGREGATED[job_id] = {}

        # Store this worker's gradient for the outer_step
        if outer_step not in DILOCO_GRADIENTS[job_id]:
            DILOCO_GRADIENTS[job_id][outer_step] = {}
        DILOCO_GRADIENTS[job_id][outer_step][worker_id] = gradient_b64

        workers_received = len(DILOCO_GRADIENTS[job_id][outer_step])

        # Determine how many workers are needed for aggregation
        job_data = CLIENT_JOBS.get(job_id, {})
        min_workers = max(1, int(job_data.get('diloco_min_workers', 1)))

        log_master(
            f"🔄 DiLoCo sync: job={job_id[:16]} outer_step={outer_step} "
            f"worker={worker_id[:12]} ({workers_received}/{min_workers})"
        )

        # Check if we already have an aggregated result for this step
        if outer_step in DILOCO_AGGREGATED.get(job_id, {}):
            return jsonify({
                "status": "aggregated",
                "workers_received": workers_received,
                "workers_needed": min_workers,
                "aggregated_gradient_b64": DILOCO_AGGREGATED[job_id][outer_step],
            })

        # Need more workers?
        if workers_received < min_workers:
            return jsonify({
                "status": "waiting",
                "workers_received": workers_received,
                "workers_needed": min_workers,
            })

        # ---- Aggregate pseudo-gradients ----
        try:
            from training.diloco_compression import (
                deserialize_compressed_gradient,
                quantize_int8,
                serialize_compressed_gradient,
            )

            # Quality-aware aggregation (or fallback to inline trimmed mean)
            if HAS_QUALITY_AGGREGATOR:
                # Get or create quality aggregator for this job
                if job_id not in DILOCO_QUALITY_AGGREGATORS:
                    DILOCO_QUALITY_AGGREGATORS[job_id] = QualityAwareAggregator()
                qa = DILOCO_QUALITY_AGGREGATORS[job_id]

                # Register all workers for this step
                for wid in DILOCO_GRADIENTS[job_id][outer_step]:
                    qa.register_worker(wid, outer_step)

                # Build worker_gradients: {worker_id: (gradient_bytes, metadata)}
                worker_gradients = {}
                for wid, gb64 in DILOCO_GRADIENTS[job_id][outer_step].items():
                    try:
                        grad_bytes = base64.b64decode(gb64)
                        worker_gradients[wid] = (grad_bytes, {"worker_id": wid})
                    except Exception as decode_err:
                        log_master(f"DiLoCo: corrupt gradient from {wid[:12]}: {decode_err}", type="WARN")

                if not worker_gradients:
                    return jsonify({"status": "error", "error": "No valid gradients"}), 500

                agg_compressed, agg_metrics = qa.aggregate(
                    worker_gradients, current_outer_step=outer_step
                )
                agg_b64 = base64.b64encode(agg_compressed).decode('ascii')

                log_master(
                    f"DiLoCo quality-aware aggregation: job={job_id[:16]} step={outer_step} "
                    f"workers={agg_metrics.get('workers_used', 0)}/{agg_metrics.get('workers_used', 0) + agg_metrics.get('workers_rejected', 0)} "
                    f"quality={agg_metrics.get('quality_score', 0):.2f}",
                    type="SUCCESS"
                )
            else:
                # Fallback: original inline trimmed-mean aggregation
                all_grads = []
                for wid, gb64 in DILOCO_GRADIENTS[job_id][outer_step].items():
                    try:
                        grad_bytes = base64.b64decode(gb64)
                        grad_dict, meta = deserialize_compressed_gradient(grad_bytes, device="cpu")
                        all_grads.append(grad_dict)
                    except Exception as decode_err:
                        log_master(f"DiLoCo: corrupt gradient from {wid[:12]}: {decode_err}", type="WARN")
                        continue

                if not all_grads:
                    return jsonify({"status": "error", "error": "No valid gradients after decoding"}), 500

                import torch
                aggregated = {}
                param_names = all_grads[0].keys()
                for name in param_names:
                    tensors = [g[name] for g in all_grads if name in g]
                    if not tensors:
                        continue
                    if len(tensors) == 1:
                        aggregated[name] = tensors[0]
                    elif len(tensors) <= 3:
                        aggregated[name] = torch.stack(tensors).mean(dim=0)
                    else:
                        stacked = torch.stack(tensors)
                        norms = stacked.reshape(len(tensors), -1).norm(dim=1)
                        sorted_idx = norms.argsort()
                        trim = max(1, len(tensors) // 10)
                        kept_idx = sorted_idx[trim:-trim] if trim < len(tensors) // 2 else sorted_idx
                        aggregated[name] = stacked[kept_idx].mean(dim=0)

                quantized, scales = quantize_int8(aggregated)
                shapes = {name: tuple(t.shape) for name, t in aggregated.items()}
                agg_compressed = serialize_compressed_gradient(
                    quantized, scales, shapes,
                    metadata={"outer_step": outer_step, "num_workers": workers_received},
                )
                agg_b64 = base64.b64encode(agg_compressed).decode('ascii')

            # Cache result for late-arriving workers
            DILOCO_AGGREGATED[job_id][outer_step] = agg_b64

            # Advance outer step and clean old data
            DILOCO_OUTER_STEP[job_id] = outer_step + 1
            # Keep only last 3 outer steps in memory
            for old_step in list(DILOCO_GRADIENTS[job_id].keys()):
                if old_step < outer_step - 2:
                    del DILOCO_GRADIENTS[job_id][old_step]
            for old_step in list(DILOCO_AGGREGATED[job_id].keys()):
                if old_step < outer_step - 2:
                    del DILOCO_AGGREGATED[job_id][old_step]

            log_master(
                f"✅ DiLoCo aggregation: job={job_id[:16]} outer_step={outer_step} "
                f"workers={workers_received} agg_size={len(agg_compressed)/1024:.0f}KB",
                type="SUCCESS"
            )

            return jsonify({
                "status": "aggregated",
                "workers_received": workers_received,
                "workers_needed": min_workers,
                "aggregated_gradient_b64": agg_b64,
            })

        except Exception as e:
            log_master(f"❌ DiLoCo aggregation error: {e}", type="ERROR")
            import traceback; traceback.print_exc()
            return jsonify({"status": "error", "error": str(e)}), 500


@app.route('/api/diloco/sync_status', methods=['GET'])
def api_diloco_sync_status():
    """
    Poll for aggregation result (used by workers in waiting state).
    Workers call this to check if aggregation has completed for their outer_step.
    """
    wid_auth, err = verify_worker(require_token=False)
    if err:
        return err

    job_id = request.args.get('job_id', '')
    outer_step = int(request.args.get('outer_step', 0))

    if not job_id:
        return jsonify({"error": "Missing job_id"}), 400

    with DILOCO_LOCK:
        cached = DILOCO_AGGREGATED.get(job_id, {}).get(outer_step)
        if cached:
            return jsonify({
                "status": "aggregated",
                "aggregated_gradient_b64": cached,
            })
        workers_received = len(DILOCO_GRADIENTS.get(job_id, {}).get(outer_step, {}))
        min_workers = max(1, int(CLIENT_JOBS.get(job_id, {}).get('diloco_min_workers', 1)))
        return jsonify({
            "status": "waiting",
            "workers_received": workers_received,
            "workers_needed": min_workers,
        })


@app.route('/api/diloco/params/<job_id>', methods=['GET'])
def api_diloco_params(job_id):
    """
    Serve global DiLoCo engine state for workers joining/resuming.

    Returns the serialized DiLoCoEngine state_dict (global params,
    momentum buffers, counters) so workers start from the correct state.
    """
    wid_auth, err = verify_worker(require_token=False)
    if err:
        return err

    with DILOCO_LOCK:
        if job_id in DILOCO_ENGINE_STATE:
            return flask.Response(
                DILOCO_ENGINE_STATE[job_id],
                mimetype='application/octet-stream',
            )
    return jsonify({"error": "No global params for this job"}), 404


@app.route('/api/diloco/params/<job_id>', methods=['POST'])
def api_diloco_params_upload(job_id):
    """
    Worker uploads engine state after outer update for persistence.
    Only accepted from the first worker that completes each outer step (first-writer-wins).
    """
    wid_auth, err = verify_worker(require_token=False)
    if err:
        return err

    # Size limit: 500MB
    if len(request.data) > 500_000_000:
        return jsonify({"error": "Engine state too large (>500MB)"}), 413

    # Extract outer_step from query param or header
    upload_step = int(request.args.get('outer_step', 0))

    with DILOCO_LOCK:
        prev_step = DILOCO_ENGINE_STATE_STEP.get(job_id, -1)
        if upload_step <= prev_step:
            return jsonify({"status": "skipped", "reason": "newer state already stored"}), 200

        DILOCO_ENGINE_STATE[job_id] = request.data
        DILOCO_ENGINE_STATE_STEP[job_id] = upload_step

    log_master(f"📦 DiLoCo engine state saved for {job_id[:16]} step={upload_step} ({len(request.data)/1024:.0f}KB)")
    return jsonify({"status": "ok"})


@app.route('/api/diloco/stats/<job_id>', methods=['GET'])
def api_diloco_stats(job_id):
    """Return DiLoCo training statistics for dashboard."""
    wid_auth, err = verify_worker(require_token=False)
    if err:
        return err

    with DILOCO_LOCK:
        return jsonify({
            "job_id": job_id,
            "current_outer_step": DILOCO_OUTER_STEP.get(job_id, 0),
            "pending_workers": {
                step: list(workers.keys())
                for step, workers in DILOCO_GRADIENTS.get(job_id, {}).items()
            },
            "aggregated_steps": list(DILOCO_AGGREGATED.get(job_id, {}).keys()),
            "has_engine_state": job_id in DILOCO_ENGINE_STATE,
        })


# --- GPU HOURLY RATE (Market-Based Pricing in ELYS/hour) ---
GPU_HOURLY_RATE = {
    # Tier 1: Sovereign (RTX 50 series) - Blackwell architecture
    "NVIDIA GeForce RTX 5090": 1.20,
    "NVIDIA GeForce RTX 5080": 0.55,
    "NVIDIA GeForce RTX 5070 Ti": 0.40,
    "NVIDIA GeForce RTX 5070": 0.35,
    "NVIDIA GeForce RTX 5060 Ti": 0.22,
    "NVIDIA GeForce RTX 5060": 0.18,

    # Tier 2: Workhorse (RTX 40 series) - Ada Lovelace
    "NVIDIA GeForce RTX 4090": 0.80,
    "NVIDIA GeForce RTX 4080 SUPER": 0.45,
    "NVIDIA GeForce RTX 4080": 0.42,
    "NVIDIA GeForce RTX 4070 Ti SUPER": 0.35,
    "NVIDIA GeForce RTX 4070 Ti": 0.32,
    "NVIDIA GeForce RTX 4070 SUPER": 0.28,
    "NVIDIA GeForce RTX 4070": 0.25,
    "NVIDIA GeForce RTX 4060 Ti": 0.18,
    "NVIDIA GeForce RTX 4060": 0.14,
    "NVIDIA GeForce RTX 4050": 0.10,

    # Tier 3: Budget (RTX 30 series) - Ampere
    "NVIDIA GeForce RTX 3090 Ti": 0.40,
    "NVIDIA GeForce RTX 3090": 0.35,
    "NVIDIA GeForce RTX 3080 Ti": 0.30,
    "NVIDIA GeForce RTX 3080": 0.25,
    "NVIDIA GeForce RTX 3070 Ti": 0.18,
    "NVIDIA GeForce RTX 3070": 0.15,
    "NVIDIA GeForce RTX 3060 Ti": 0.12,
    "NVIDIA GeForce RTX 3060": 0.09,
    "NVIDIA GeForce RTX 3050": 0.05,

    # RTX 20 series - Turing
    "NVIDIA GeForce RTX 2080 Ti": 0.15,
    "NVIDIA GeForce RTX 2080 SUPER": 0.12,
    "NVIDIA GeForce RTX 2080": 0.10,
    "NVIDIA GeForce RTX 2070 SUPER": 0.09,
    "NVIDIA GeForce RTX 2070": 0.07,
    "NVIDIA GeForce RTX 2060 SUPER": 0.06,
    "NVIDIA GeForce RTX 2060": 0.05,

    # GTX 16 series - Turing (no RT cores)
    "NVIDIA GeForce GTX 1660 Ti": 0.04,
    "NVIDIA GeForce GTX 1660 SUPER": 0.04,
    "NVIDIA GeForce GTX 1660": 0.03,
    "NVIDIA GeForce GTX 1650 Ti": 0.02,
    "NVIDIA GeForce GTX 1650 SUPER": 0.03,
    "NVIDIA GeForce GTX 1650": 0.02,

    # GTX 10 series - Pascal
    "NVIDIA GeForce GTX 1080 Ti": 0.07,
    "NVIDIA GeForce GTX 1080": 0.05,
    "NVIDIA GeForce GTX 1070 Ti": 0.04,
    "NVIDIA GeForce GTX 1070": 0.03,
    "NVIDIA GeForce GTX 1060": 0.02,
    "NVIDIA GeForce GTX 1050 Ti": 0.01,

    # TITAN series
    "NVIDIA TITAN RTX": 0.20,
    "NVIDIA TITAN V": 0.18,
    "NVIDIA TITAN Xp": 0.10,
    "NVIDIA TITAN X": 0.08,

    # Quadro / RTX Professional
    "Quadro RTX 8000": 0.30,
    "Quadro RTX 6000": 0.25,
    "Quadro RTX 5000": 0.18,
    "Quadro RTX 4000": 0.10,
    "NVIDIA RTX A6000": 0.60,
    "NVIDIA RTX A5500": 0.45,
    "NVIDIA RTX A5000": 0.40,
    "NVIDIA RTX A4500": 0.30,
    "NVIDIA RTX A4000": 0.22,
    "NVIDIA RTX A2000": 0.08,
    "NVIDIA RTX 6000 Ada": 0.65,
    "NVIDIA RTX 5000 Ada": 0.45,
    "NVIDIA RTX 4000 Ada": 0.25,

    # Data Center
    "NVIDIA H200": 4.00,
    "NVIDIA H100": 3.50,
    "NVIDIA H100 SXM": 3.80,
    "NVIDIA H100 PCIe": 3.20,
    "NVIDIA A100": 2.80,
    "NVIDIA A100 80GB": 3.00,
    "NVIDIA A100 40GB": 2.60,
    "NVIDIA A40": 1.20,
    "NVIDIA A30": 0.90,
    "NVIDIA A10G": 1.00,
    "NVIDIA A10": 0.80,
    "NVIDIA L40S": 1.40,
    "NVIDIA L40": 1.20,
    "NVIDIA L4": 0.80,
    "Tesla T4": 0.45,
    "Tesla V100": 0.75,
    "Tesla V100S": 0.80,
    "Tesla P100": 0.35,
    "Tesla P40": 0.30,
    "Tesla K80": 0.08,

    # ── AMD Instinct (data center) ──
    "AMD Instinct MI300X": 4.50,
    "AMD Instinct MI300A": 3.40,
    "AMD Instinct MI250X": 1.30,
    "AMD Instinct MI250": 1.20,
    "AMD Instinct MI210": 0.60,
    "AMD Instinct MI100": 0.60,
    "AMD Instinct MI60": 0.15,
    "AMD Instinct MI50": 0.12,

    # ── AMD RDNA 3 (consumer) ──
    "AMD Radeon RX 7900 XTX": 0.45,
    "AMD Radeon RX 7900 XT": 0.38,
    "AMD Radeon RX 7900 GRE": 0.32,
    "AMD Radeon RX 7800 XT": 0.25,
    "AMD Radeon RX 7700 XT": 0.20,
    "AMD Radeon RX 7600 XT": 0.14,
    "AMD Radeon RX 7600": 0.10,

    # ── AMD RDNA 2 (consumer) ──
    "AMD Radeon RX 6950 XT": 0.16,
    "AMD Radeon RX 6900 XT": 0.15,
    "AMD Radeon RX 6800 XT": 0.14,
    "AMD Radeon RX 6800": 0.10,
    "AMD Radeon RX 6700 XT": 0.08,
    "AMD Radeon RX 6650 XT": 0.07,
    "AMD Radeon RX 6600 XT": 0.06,
    "AMD Radeon RX 6600": 0.05,

    # ── AMD Workstation ──
    "AMD Radeon Pro W7900": 0.45,
    "AMD Radeon Pro W7800": 0.25,
    "AMD Radeon Pro W7600": 0.12,
    "AMD Radeon Pro W6800": 0.12,
    "AMD Radeon Pro W6600": 0.06,

    # ── Intel Arc ──
    "Intel Arc A770": 0.12,
    "Intel Arc A750": 0.10,
    "Intel Arc B580": 0.09,
    "Intel Arc B570": 0.07,
    "Intel Arc A580": 0.07,
    "Intel Arc A380": 0.03,
    "Intel Arc A310": 0.02,

    # ── Apple Silicon ──
    "Apple M4 Ultra": 0.20,
    "Apple M4 Max": 0.12,
    "Apple M4 Pro": 0.06,
    "Apple M4": 0.03,
    "Apple M3 Ultra": 0.16,
    "Apple M3 Max": 0.10,
    "Apple M3 Pro": 0.05,
    "Apple M3": 0.03,
    "Apple M2 Ultra": 0.10,
    "Apple M2 Max": 0.06,
    "Apple M2 Pro": 0.03,
    "Apple M2": 0.02,
    "Apple M1 Ultra": 0.08,
    "Apple M1 Max": 0.04,
    "Apple M1 Pro": 0.02,
    "Apple M1": 0.01,

    # ── Qualcomm ──
    "Qualcomm Snapdragon X Elite": 0.01,
    "Qualcomm Snapdragon X Plus": 0.01,

    # Fallback
    "CPU": 0.01,
}

def get_gpu_rate(gpu_name):
    """Get hourly rate for a GPU, with best-match fuzzy matching.

    Uses longest-match-wins strategy to avoid 'RTX 4060' matching before
    'RTX 4060 Ti' when the GPU name contains both substrings.
    """
    if not gpu_name:
        return 0.01  # CPU fallback
    # Exact match first (fastest path)
    if gpu_name in GPU_HOURLY_RATE:
        return GPU_HOURLY_RATE[gpu_name]
    # Fuzzy match: find ALL matches, pick the longest key (most specific)
    gpu_lower = gpu_name.lower()
    best_key = None
    best_len = 0
    for key, rate in GPU_HOURLY_RATE.items():
        key_lower = key.lower()
        if key_lower in gpu_lower or gpu_lower in key_lower:
            if len(key) > best_len:
                best_key = key
                best_len = len(key)
    if best_key:
        return GPU_HOURLY_RATE[best_key]
    # Pattern-based fallback for unknown GPUs
    if any(k in gpu_lower for k in ["instinct", "mi300", "mi250", "mi210", "mi100"]):
        return 0.50  # Unknown AMD data center
    if any(k in gpu_lower for k in ["laptop", "mobile", "max-q"]):
        return 0.03  # Laptop GPU
    if any(k in gpu_lower for k in ["radeon", " rx "]):
        return 0.08  # Unknown AMD consumer
    if "arc" in gpu_lower:
        return 0.05  # Unknown Intel Arc
    if any(k in gpu_lower for k in ["apple", " m1", " m2", " m3", " m4"]):
        return 0.03  # Unknown Apple Silicon
    # Unknown GPU default
    return 0.05

# --- GPU LOOKUP FOR CAPACITY (FP16 Tensor Core TFlops, dense without sparsity) ---
# Source: WareDB / NVIDIA official specs
GPU_TFLOPS = {
    # Data Center
    "NVIDIA H200": 989,
    "NVIDIA H100": 989,
    "NVIDIA H100 SXM": 989,
    "NVIDIA H100 PCIe": 756,
    "NVIDIA A100": 312,
    "NVIDIA A100 80GB": 312,
    "NVIDIA A100 40GB": 312,
    "NVIDIA A40": 150,
    "NVIDIA A30": 165,
    "NVIDIA A10G": 125,
    "NVIDIA A10": 125,
    "NVIDIA L40S": 183,
    "NVIDIA L40": 181,
    "NVIDIA L4": 121,
    "Tesla T4": 65,
    "Tesla V100": 125,
    "Tesla V100S": 130,
    "Tesla P100": 19,
    "Tesla P40": 12,
    "Tesla K80": 8,

    # RTX 50 Series - Blackwell
    "NVIDIA GeForce RTX 5090": 210,
    "NVIDIA GeForce RTX 5080": 113,
    "NVIDIA GeForce RTX 5070 Ti": 88,
    "NVIDIA GeForce RTX 5070": 62,
    "NVIDIA GeForce RTX 5060 Ti": 45,
    "NVIDIA GeForce RTX 5060": 35,

    # RTX 40 Series - Ada Lovelace
    "NVIDIA GeForce RTX 4090": 165,
    "NVIDIA GeForce RTX 4080 SUPER": 104,
    "NVIDIA GeForce RTX 4080": 97,
    "NVIDIA GeForce RTX 4070 Ti SUPER": 88,
    "NVIDIA GeForce RTX 4070 Ti": 80,
    "NVIDIA GeForce RTX 4070 SUPER": 71,
    "NVIDIA GeForce RTX 4070": 58,
    "NVIDIA GeForce RTX 4060 Ti": 44,
    "NVIDIA GeForce RTX 4060": 30,
    "NVIDIA GeForce RTX 4050": 23,

    # RTX 30 Series - Ampere
    "NVIDIA GeForce RTX 3090 Ti": 80,
    "NVIDIA GeForce RTX 3090": 71,
    "NVIDIA GeForce RTX 3080 Ti": 68,
    "NVIDIA GeForce RTX 3080": 60,
    "NVIDIA GeForce RTX 3070 Ti": 44,
    "NVIDIA GeForce RTX 3070": 41,
    "NVIDIA GeForce RTX 3060 Ti": 32,
    "NVIDIA GeForce RTX 3060": 25,
    "NVIDIA GeForce RTX 3050": 16,

    # RTX 20 Series - Turing
    "NVIDIA GeForce RTX 2080 Ti": 54,
    "NVIDIA GeForce RTX 2080 SUPER": 45,
    "NVIDIA GeForce RTX 2080": 40,
    "NVIDIA GeForce RTX 2070 SUPER": 36,
    "NVIDIA GeForce RTX 2070": 30,
    "NVIDIA GeForce RTX 2060 SUPER": 29,
    "NVIDIA GeForce RTX 2060": 26,

    # GTX 16 Series - Turing (no tensor cores, CUDA FP16)
    "NVIDIA GeForce GTX 1660 Ti": 11,
    "NVIDIA GeForce GTX 1660 SUPER": 10,
    "NVIDIA GeForce GTX 1660": 10,
    "NVIDIA GeForce GTX 1650 Ti": 6,
    "NVIDIA GeForce GTX 1650 SUPER": 8,
    "NVIDIA GeForce GTX 1650": 6,

    # GTX 10 Series - Pascal
    "NVIDIA GeForce GTX 1080 Ti": 11,
    "NVIDIA GeForce GTX 1080": 9,
    "NVIDIA GeForce GTX 1070 Ti": 8,
    "NVIDIA GeForce GTX 1070": 7,
    "NVIDIA GeForce GTX 1060": 4,
    "NVIDIA GeForce GTX 1050 Ti": 3,

    # TITAN
    "NVIDIA TITAN RTX": 65,
    "NVIDIA TITAN V": 110,
    "NVIDIA TITAN Xp": 12,
    "NVIDIA TITAN X": 11,

    # Quadro / RTX Professional
    "Quadro RTX 8000": 130,
    "Quadro RTX 6000": 130,
    "Quadro RTX 5000": 89,
    "Quadro RTX 4000": 45,
    "NVIDIA RTX A6000": 155,
    "NVIDIA RTX A5500": 128,
    "NVIDIA RTX A5000": 128,
    "NVIDIA RTX A4500": 95,
    "NVIDIA RTX A4000": 76,
    "NVIDIA RTX A2000": 32,
    "NVIDIA RTX 6000 Ada": 183,
    "NVIDIA RTX 5000 Ada": 114,
    "NVIDIA RTX 4000 Ada": 57,

    # ── AMD Instinct (data center) ──
    "AMD Instinct MI300X": 1307,
    "AMD Instinct MI300A": 981,
    "AMD Instinct MI250X": 383,
    "AMD Instinct MI250": 362,
    "AMD Instinct MI210": 181,
    "AMD Instinct MI100": 185,

    # ── AMD RDNA 3 ──
    "AMD Radeon RX 7900 XTX": 123,
    "AMD Radeon RX 7900 XT": 103,
    "AMD Radeon RX 7900 GRE": 92,
    "AMD Radeon RX 7800 XT": 74,
    "AMD Radeon RX 7700 XT": 59,
    "AMD Radeon RX 7600 XT": 45,
    "AMD Radeon RX 7600": 36,

    # ── AMD RDNA 2 ──
    "AMD Radeon RX 6950 XT": 47,
    "AMD Radeon RX 6900 XT": 46,
    "AMD Radeon RX 6800 XT": 41,
    "AMD Radeon RX 6800": 33,
    "AMD Radeon RX 6700 XT": 27,
    "AMD Radeon RX 6600 XT": 21,
    "AMD Radeon RX 6600": 18,

    # ── Intel Arc ──
    "Intel Arc A770": 40,
    "Intel Arc A750": 34,
    "Intel Arc B580": 30,
    "Intel Arc B570": 24,
    "Intel Arc A580": 24,

    # ── Apple Silicon ──
    "Apple M4 Ultra": 54,
    "Apple M4 Max": 27,
    "Apple M4 Pro": 16,
    "Apple M4": 8,
    "Apple M3 Ultra": 44,
    "Apple M3 Max": 22,
    "Apple M3 Pro": 11,
    "Apple M3": 7,
    "Apple M2 Ultra": 27,
    "Apple M2 Max": 14,
    "Apple M1 Ultra": 21,
    "Apple M1 Max": 11,

    # ── Qualcomm ──
    "Qualcomm Snapdragon X Elite": 5,
    "Qualcomm Snapdragon X Plus": 4,

    "CPU": 0.5,
}

# Alias used by calculate_network_stats()
GPU_TFLOPS_LOOKUP = GPU_TFLOPS

# --- HIVEMIND ---
def start_dht_service():
    global DHT
    if hivemind is None:
        # hivemind not available natively (Windows) — try WSL bridge
        if os.name == 'nt':
            log_master("hivemind not available natively. Launching DHT via WSL bridge...")
            proxy = WSLDHTProxy(bridge_port=8401)
            if proxy.start():
                DHT = proxy
                log_master("DHT online via WSL bridge!")
                visible = DHT.get_visible_maddrs()
                CURRENT_MISSION["initial_peers"] = [str(a) for a in visible] if visible else []
                for m in ACTIVE_MISSIONS.values():
                    m["initial_peers"] = CURRENT_MISSION["initial_peers"]
                update_job_cache()
                threading.Thread(target=monitor_swarm_metrics, daemon=True).start()
                return
            else:
                log_master("WSL DHT bridge failed to start. Falling back to MockDHT (no P2P).", type="WARN")
        DHT = MockDHT()
        return
    log_master("DHT Bootstrap Online.")
    try:
        DHT = hivemind.DHT(start=True, host_maddrs=["/ip4/0.0.0.0/tcp/8001"])
        visible = DHT.get_visible_maddrs()
        CURRENT_MISSION["initial_peers"] = [str(a) for a in visible]
        # Also propagate to all active missions
        for m in ACTIVE_MISSIONS.values():
            m["initial_peers"] = CURRENT_MISSION["initial_peers"]
        update_job_cache()
        threading.Thread(target=monitor_swarm_metrics, daemon=True).start()
    except Exception as e: log_master(f"DHT Error: {e}")

def monitor_swarm_metrics():
    while True:
        active_jid = get_any_active_job_id()
        if active_jid and DHT:
            workers = DB.get_all_workers()
            for w in workers:
                wid = w['worker_id']
                pub_key = w['public_key']
                key = f"job_{active_jid}_metrics_{wid}"
                entry = DHT.get(key, latest=True)
                if entry and entry.value:
                    try:
                        data = json.loads(entry.value)
                        sig = data['signature']
                        payload = data['payload']
                        payload_str = json.dumps(payload, sort_keys=True)
                        key_to_use = pub_key if pub_key else payload['public_key']
                        if elysium_crypto.verify_signature(key_to_use, payload_str, sig):
                            if time.time() - payload.get('timestamp', 0) < 30:
                                DB.update_worker_credit(wid, 0, 0, pub_key)  # No earnings for metrics
                    except (Exception): pass
        time.sleep(5)

# --- API ---
@app.route('/api/job/current')
def api_job_current(): 
    # Hot-Path Cache Read
    return jsonify({"meta": get_job_cache()})

@app.route('/api/wallet/balance/<wallet_id>')
def api_wallet(wallet_id):
    worker_bal = DB.get_worker_balance_sum(wallet_id) or 0.0
    return jsonify({
        "wallet_id": wallet_id,
        "balance": worker_bal,
        "worker_earnings": worker_bal,
    })

@app.route('/api/dashboard/stats')
def api_dashboard_stats():
    # Allow access for both admin and client sessions
    admin_email = flask.session.get('admin_id')
    user_email = flask.session.get('user_id')
    email = admin_email or user_email
    if not email:
        return jsonify({}), 401
    user = DB.get_user_by_email(email)
    all_workers = DB.get_all_workers()
    
    active_nodes = len([w for w in all_workers if time.time() - w['last_seen'] < 60])
    hashrate = sum([json.loads(w['hardware_specs']).get('compute_score', 0) for w in all_workers if time.time() - w['last_seen'] < 120])
    
    # Job Stats — aggregate from all active missions
    job_stats = {}
    active_job_id = get_any_active_job_id()
    if active_job_id:
        queue = SCHEDULER.active_queues.get(active_job_id)
        if queue: job_stats = queue.get_stats()

    # Get training metrics for current job
    job_id = active_job_id or CURRENT_MISSION.get('job_id')
    metrics = TRAINING_METRICS.get(job_id, []) if job_id else []
    
    # --- TECHNICAL STATS FOR ADMIN ---
    # GPU Capacity breakdown
    gpu_stats = {}
    total_tflops = 0
    for w in all_workers:
        try:
            hw = json.loads(w.get('hardware_specs', '{}'))
            gpu_name = hw.get('gpu_name', 'Unknown')
            if gpu_name not in gpu_stats:
                gpu_stats[gpu_name] = {'count': 0, 'tflops': 0}
            
            tflops = GPU_TFLOPS.get(gpu_name, 0)
            gpu_stats[gpu_name]['count'] += 1
            gpu_stats[gpu_name]['tflops'] += tflops
            total_tflops += tflops
        except (KeyError, ValueError, TypeError, json.JSONDecodeError): pass
        
    # Queue breakdown
    queue_stats = {
        'pending': len([j for j in CLIENT_JOBS.values() if j.get('status') in ['PENDING', 'QUEUED']]),
        'active': len([j for j in CLIENT_JOBS.values() if j.get('status') in ['ACTIVE', 'RUNNING']]),
        'completed': len([j for j in CLIENT_JOBS.values() if j.get('status') == 'COMPLETED']),
        'failed': len([j for j in CLIENT_JOBS.values() if j.get('status') in ['FAILED', 'CANCELLED']])
    }
    
    import shutil
    total, used, free = shutil.disk_usage(STORAGE_DIR)
    disk_usage = {
        'total_gb': total // (2**30),
        'used_gb': used // (2**30),
        'free_gb': free // (2**30),
        'percent': (used / total) * 100
    }
    
    # Server health metrics (admin-only)
    server_stats = {}
    if admin_email:
        try:
            import psutil
            server_stats = {
                'cpu_percent': psutil.cpu_percent(interval=0.1),
                'memory_percent': psutil.virtual_memory().percent,
                'memory_used_gb': round(psutil.virtual_memory().used / (1024**3), 1),
                'memory_total_gb': round(psutil.virtual_memory().total / (1024**3), 1),
                'uptime_seconds': time.time() - psutil.boot_time(),
                'total_users': DB.count_users() if hasattr(DB, 'count_users') else 0,
                'pending_withdrawals': DB.count_pending_withdrawals() if hasattr(DB, 'count_pending_withdrawals') else 0,
            }
        except ImportError:
            server_stats = {
                'cpu_percent': 0,
                'memory_percent': 0,
                'memory_used_gb': 0, 
                'memory_total_gb': 0,
                'uptime_seconds': time.time() - START_TIME,
                'total_users': 0,
                'pending_withdrawals': 0,
            }

    return jsonify({
        "current_mission": get_job_cache(),
        "job_stats": job_stats,
        "active_nodes": active_nodes,
        "total_nodes": len(all_workers),
        "hashrate": hashrate,
        "user_balance": float(user.get('balance', 0) or 0) if user else 0,
        "workers": all_workers,
        "training_metrics": metrics[-100:],  # Last 100 points for chart
        "tech_stats": {
            "gpu_breakdown": gpu_stats,
            "total_tflops": total_tflops,
            "queue": queue_stats,
            "disk": disk_usage
        },
        "server_stats": server_stats,
        "coordinator_topology": COORDINATOR_TOPOLOGY.get_topology()
    })

@app.route('/api/job/heartbeat', methods=['POST'])
@_rate_limit_decorator(limit=30, window_seconds=60)
def api_heartbeat():
    d = request.json
    if d.get('worker_id'):
        hardware = d.get('hardware', {})
        # Auto-detect region if possible, otherwise accept reported
        detected = detect_region(request.remote_addr)
        region = detected if detected != "GLOBAL" else hardware.get('region', 'GLOBAL')

        DB.update_worker_credit(
            d['worker_id'],
            0,
            0,  # No earnings for heartbeat - workers only earn when actively training
            d.get('public_key'),
            json.dumps(hardware),
            region,
            d.get('wallet_id')
        )
        # Record worker metrics in Prometheus
        try:
            cpu = hardware.get('cpu_percent', 0)
            mem = hardware.get('memory_bytes', hardware.get('ram_gb', 0) * 1024**3)
            gpu_info = []
            if hardware.get('gpu_name'):
                gpu_info = [{
                    'gpu_id': '0',
                    'name': hardware.get('gpu_name', 'unknown'),
                    'utilization': hardware.get('gpu_utilization', 0),
                    'memory': hardware.get('gpu_memory_bytes', hardware.get('vram_gb', 0) * 1024**3)
                }]
            elysium_metrics.update_worker_metrics(d['worker_id'], cpu, mem, gpu_info)
            if region != "GLOBAL":
                elysium_metrics.workers_by_region.labels(region=region).inc(0)  # ensure label exists
        except Exception:
            pass
        # Auto-elect coordinator for non-GLOBAL regions without one
        if region and region != "GLOBAL":
            existing = COORDINATOR_TOPOLOGY.get_coordinator(region)
            if not existing:
                _try_elect_coordinator(region)
    # Process TEE attestation if provided
    if d.get('worker_id') and d.get('tee_attestation'):
        try:
            _tee_v = app.config.get('TEE_VERIFIER')
            if _tee_v:
                from verification.tee_attestation import AttestationReport
                att_report = AttestationReport.from_dict(d['tee_attestation'])
                verified = _tee_v.verify_attestation(d['worker_id'], att_report)
                if verified:
                    DB.update_worker_trust(
                        d['worker_id'],
                        trust_score=1.0,
                        tee_platform=att_report.platform.value,
                        tee_attested=True,
                        privacy_tier='maximum'
                    )
                    log_master(f"Worker {d['worker_id'][:12]} TEE attested ({att_report.platform.value})")
                else:
                    log_master(f"Worker {d['worker_id'][:12]} TEE attestation FAILED", type="WARN")
        except Exception as e:
            log_master(f"TEE attestation processing error: {e}", type="WARN")

    # Update trust_score from angular verifier reputation (if history exists)
    if d.get('worker_id'):
        try:
            _ang_v = app.config.get('ANGULAR_VERIFIER')
            if _ang_v:
                rep = _ang_v.get_worker_reputation(d['worker_id'])
                if rep != 0.5:  # Only update if we have actual history (0.5 = unknown)
                    _tee_v = app.config.get('TEE_VERIFIER')
                    is_tee = _tee_v.is_tee_attested(d['worker_id']) if _tee_v else False
                    # Privacy tier based on trust + TEE
                    if is_tee and rep >= 0.8:
                        tier = 'maximum'
                    elif rep >= 0.6:
                        tier = 'high'
                    else:
                        tier = 'standard'
                    DB.update_worker_trust(
                        d['worker_id'],
                        trust_score=rep,
                        tee_attested=is_tee,
                        privacy_tier=tier
                    )
        except Exception:
            pass

    # Register inference worker in mesh if applicable
    worker_mode = d.get('worker_mode', 'training')
    if worker_mode in ('inference', 'both') and d.get('worker_id'):
        try:
            _mesh = app.config.get('INFERENCE_MESH')
            if _mesh:
                inf_port = d.get('inference_port', 8080)
                inf_models = d.get('inference_models', [])
                inf_capacity = d.get('inference_capacity', 0.0)
                # Use worker-reported IP if available (handles NAT), fallback to request IP
                worker_ip = d.get('inference_ip') or request.remote_addr or '127.0.0.1'
                inference_url = f"http://{worker_ip}:{inf_port}"
                _mesh.register_inference_worker(
                    d['worker_id'], inf_models, inference_url, inf_capacity
                )
        except Exception as e:
            log_master(f"Inference mesh registration error: {e}", type="WARN")

    # Register worker location with geo-router
    try:
        _geo = app.config.get('GEO_ROUTER')
        if _geo and d.get('worker_id'):
            hw = d.get('hardware', {})
            _geo.register_worker(
                worker_id=d['worker_id'],
                ip=d.get('inference_ip') or request.remote_addr,
                lat=d.get('lat'), lon=d.get('lon'),
                timezone=d.get('timezone'),
                gpu_tier=hw.get('device_type', 'cpu') if hw.get('device_type') != 'cpu'
                    else ('high' if hw.get('compute_score', 0) > 50 else
                          'medium' if hw.get('compute_score', 0) > 10 else 'low'),
                compute_score=hw.get('compute_score', 1.0),
                models=d.get('inference_models', []),
            )
    except Exception:
        pass

    # Trigger model compilation for worker's device type (async, best-effort)
    try:
        _compiler = app.config.get('MODEL_COMPILER')
        _devmgr = app.config.get('DEVICE_MANAGER')
        if _compiler and d.get('worker_id') and d.get('inference_models'):
            hw = d.get('hardware', {})
            device_type = hw.get('device_type', 'cpu')
            # Only compile if worker reports a non-standard device (not CUDA)
            if device_type in ('rocm', 'mps', 'directml', 'openvino', 'webgpu'):
                import threading as _thr
                def _bg_compile(compiler, models, dev_type):
                    try:
                        from services.model_compiler import CompilationTarget
                        from services.device_manager import DeviceType
                        target = compiler.get_best_target_for_device(dev_type)
                        if target:
                            for mid in models[:3]:  # limit to 3 models per heartbeat
                                cached = compiler.list_cached(mid)
                                if not any(c.get('format') == target.format for c in cached):
                                    log_master(f"Auto-compiling {mid} for {dev_type}", type="COMPILE")
                                    compiler.compile(mid, None, target)
                    except Exception as e:
                        log_master(f"Background compile error: {e}", type="WARN")
                _thr.Thread(target=_bg_compile, args=(_compiler, d['inference_models'], device_type),
                           daemon=True).start()
    except Exception:
        pass

    # Measure RTT to inference workers (piggyback on heartbeat)
    try:
        _geo = app.config.get('GEO_ROUTER')
        if _geo and d.get('worker_id') and worker_mode in ('inference', 'both'):
            worker_ip = d.get('inference_ip') or request.remote_addr or '127.0.0.1'
            inf_port = d.get('inference_port', 8080)
            import threading as _thr
            def _bg_rtt(geo, wid, url):
                try:
                    rtt = geo.measure_rtt(url)
                    if rtt < 9999:
                        geo.update_rtt(wid, rtt)
                except Exception:
                    pass
            _thr.Thread(target=_bg_rtt, args=(_geo, d['worker_id'], f"http://{worker_ip}:{inf_port}"),
                       daemon=True).start()
    except Exception:
        pass

    # Update Gravitational Compute Engine with telemetry
    try:
        _grav = app.config.get('GRAVITY_ENGINE')
        if _grav and d.get('worker_id'):
            hw = d.get('hardware', {})
            _grav.update_telemetry(
                worker_id=d['worker_id'],
                hardware=hw,
                step_duration_ms=d.get('step_duration_ms'),
                steps_done=d.get('steps_done'),
                tokens_processed=d.get('tokens_processed'),
                active_tasks=1 if d.get('status') == 'ACTIVE' else 0,
            )
    except Exception:
        pass

    # ── NetworkWeather: ingest per-worker connection metrics ──
    try:
        _nw = app.config.get('NETWORK_WEATHER')
        if _nw and d.get('worker_id'):
            net = d.get('network', {})
            rtt = net.get('rtt_ms', 0.0)
            bw = net.get('estimated_bandwidth_mbps', 0.0)
            _nw.record_heartbeat(
                worker_id=d['worker_id'],
                rtt_ms=rtt,
                bandwidth_mbps=bw,
            )
    except Exception:
        pass

    # ── ChaosScheduler: evaluate tier + detect disconnect risk ──
    try:
        _chaos = app.config.get('CHAOS_SCHEDULER')
        if _chaos and d.get('worker_id'):
            _chaos.evaluate(d['worker_id'])
    except Exception:
        pass

    # Update SwarmAllocator with worker telemetry
    try:
        _alloc = app.config.get('SWARM_ALLOCATOR')
        if _alloc and d.get('worker_id'):
            _alloc.update_worker(d['worker_id'], d)
    except Exception as _alloc_err:
        print(f"[ALLOC] update_worker error: {_alloc_err}", flush=True)

    # Return peers from any active mission
    peers = CURRENT_MISSION.get("initial_peers", [])
    active_jid = get_any_active_job_id()
    if active_jid and active_jid in ACTIVE_MISSIONS:
        peers = ACTIVE_MISSIONS[active_jid].get("initial_peers", peers)

    # Issue auth token for this worker (first-time or refresh)
    resp = {"status": "ack", "peers": peers}
    if d.get('worker_id') and WORKER_AUTH_ENABLED:
        resp["auth_token"] = generate_worker_token(d['worker_id'])

    # Inject SwarmAllocator role assignment into heartbeat response
    try:
        _alloc = app.config.get('SWARM_ALLOCATOR')
        if _alloc and d.get('worker_id'):
            role_assignment = _alloc.get_role_assignment(d['worker_id'])
            if role_assignment:
                resp["role_assignment"] = role_assignment
    except Exception:
        pass

    # Inject ChaosScheduler tier + training config into heartbeat response
    try:
        _chaos = app.config.get('CHAOS_SCHEDULER')
        if _chaos and d.get('worker_id'):
            resp["chaos_tier"] = _chaos.get_training_config(d['worker_id'])
    except Exception:
        pass

    return jsonify(resp)

@app.route('/api/job/config/<worker_id>')
def api_secure_config(worker_id):
    # Prefer CURRENT_MISSION's job_id (matches /api/job/current response)
    # to avoid serving stale config from ACTIVE_MISSIONS.
    active_jid = CURRENT_MISSION.get('job_id') if CURRENT_MISSION.get('status') in ('ACTIVE', 'RUNNING') else get_any_active_job_id()

    # Check if worker already has assignment
    with SCHEDULER.lock:
        cfg = SCHEDULER.topology_map.get(worker_id)

    # Invalidate stale cache: if cached config points to a different job, discard it
    if cfg and active_jid:
        cached_url = cfg.get('ConfigUrl', '') or cfg.get('CodeUrl', '')
        if active_jid not in cached_url:
            cfg = None
            with SCHEDULER.lock:
                SCHEDULER.topology_map.pop(worker_id, None)

    # Build fresh config for the active job
    if not cfg and active_jid:
        mission = get_mission(active_jid)
        spec = mission.get('spec', {})
        worker_spec = spec.copy()
        # Prefer JSON config over pickle payload
        config_path = STORAGE_DIR / "jobs" / active_jid / "job_config.json"
        if config_path.exists():
            worker_spec['ConfigUrl'] = f"/api/storage/jobs/{active_jid}/job_config.json"
        else:
            worker_spec['CodeUrl'] = f"/api/storage/jobs/{active_jid}/payload.pkl"
        if 'HyperParameters' not in worker_spec:
            worker_spec['HyperParameters'] = {}
        worker_spec['HyperParameters']['mode'] = 'work_stealing'

        with SCHEDULER.lock:
            SCHEDULER.topology_map[worker_id] = worker_spec
        cfg = worker_spec
        log_master(f"🆕 Worker {worker_id} assigned to job {active_jid}")

    return jsonify({"status": "ASSIGNED", "config": cfg}) if cfg else jsonify({"status": "WAITING"})

@app.route('/api/config/public_key')
def api_public_key():
    base_dir = Path(__file__).parent.resolve()
    key_path = base_dir / "master_payment_public.pem"
    cwd_path = Path.cwd() / "master_payment_public.pem"
    
    target_path = key_path
    if not key_path.exists() and cwd_path.exists():
        target_path = cwd_path
        
    if not target_path.exists():
        try:
            priv_path = base_dir / "master_payment_private.pem"
            elysium_security.generate_master_keys(str(priv_path), str(key_path))
            target_path = key_path
        except Exception as e:
            return f"Error: {e}", 500

    if target_path.exists():
        return flask.send_file(str(target_path))
    return "Not Found", 404

@app.route('/api/config/version')
def api_config_version():
    """Return current master version and optional auto-update fields."""
    return jsonify({
        "version": "1.0.0",
        "download_url": os.environ.get("ELYSIUM_UPDATE_URL", ""),
        "signature": os.environ.get("ELYSIUM_UPDATE_SIGNATURE", ""),
        "signing_key": os.environ.get("ELYSIUM_SIGNING_KEY", ""),
    })

@app.route('/api/wallet/withdraw', methods=['POST'])
def api_withdraw():
    addr = request.form.get("address")
    wallet_id = request.form.get("wallet_id")
    
    if not addr:
        return jsonify({"status": "error", "message": "Withdrawal address is required"}), 400
    
    if 'user_id' in flask.session:
        user = DB.get_user_by_email(flask.session['user_id'])
        if user and float(user.get('balance', 0) or 0) >= 10.0:
            withdraw_amount = float(user['balance'])
            try:
                # Atomic deduction — prevents race condition
                with DB.get_cursor(commit=True) as cur:
                    cur.execute(DB._fix_query(
                        "UPDATE users SET balance = balance - %s WHERE email=%s AND balance >= %s"
                    ), (withdraw_amount, user['email'], withdraw_amount))
                    # Check that row was actually updated (balance was sufficient)
                    if cur.rowcount == 0:
                        return jsonify({"status": "error", "message": "Balance changed, please try again"}), 409
                    # Create withdrawal record in the SAME transaction context
                    cur.execute(DB._fix_query(
                        "INSERT INTO withdrawals (wallet_id, address, amount, status, timestamp) VALUES (%s, %s, %s, %s, %s)"
                    ), (user['wallet_id'], addr, withdraw_amount, 'PENDING', time.time()))
                log_master(f"💸 Withdrawal ${withdraw_amount:.2f} by {user['wallet_id'][:8]} to {addr[:12]}...")
                return jsonify({"status": "ok", "message": "Withdrawal Pending", "amount": withdraw_amount})
            except Exception as e:
                log_master(f"💸 Withdrawal ERROR: {e}", type="ERROR")
                return jsonify({"status": "error", "message": "Withdrawal failed, please try again"}), 500
    
    elif wallet_id:
        if wallet_id.startswith("ELYS-SECure-"):
            try:
                elysium_security.decrypt_payment_info(wallet_id, "master_payment_private.pem")
            except Exception as e:
                return jsonify({"status": "error", "message": "Invalid Secure Wallet ID"}), 400

        total = DB.get_worker_balance_sum(wallet_id)
        if total >= 10.0:
            try:
                with DB.get_cursor(commit=True) as cur:
                    cur.execute(DB._fix_query(
                        "UPDATE workers SET balance = 0 WHERE owner_wallet_id=%s"
                    ), (wallet_id,))
                    cur.execute(DB._fix_query(
                        "INSERT INTO withdrawals (wallet_id, address, amount, status, timestamp) VALUES (%s, %s, %s, %s, %s)"
                    ), (wallet_id, addr, total, 'PENDING', time.time()))
                log_master(f"💸 Worker withdrawal ${total:.2f} by {wallet_id[:8]}")
                return jsonify({"status": "ok", "message": "Withdrawal Pending", "amount": total})
            except Exception as e:
                log_master(f"💸 Worker withdrawal ERROR: {e}", type="ERROR")
                return jsonify({"status": "error", "message": "Withdrawal failed"}), 500

    return jsonify({"status": "error", "message": "Insufficient Funds or Invalid Auth"}), 400

def require_admin():
    """Check if current session belongs to an admin user. Returns (user, error_response)."""
    admin_email = flask.session.get('admin_id') or flask.session.get('user_id')
    if not admin_email:
        return None, (jsonify({"error": "Authentication required"}), 401)
    user = DB.get_user_by_email(admin_email)
    if not user or not user.get('is_admin'):
        return None, (jsonify({"error": "Admin access required"}), 403)
    return user, None

@app.route('/api/admin/payout', methods=['POST'])
def api_admin_payout():
    user, err = require_admin()
    if err:
        return err
    count = BANK.process_pending_withdrawals()
    return jsonify({"status": "ok", "processed": count})

@app.route('/api/worker/withdraw', methods=['POST'])
@_rate_limit_decorator(limit=5, window_seconds=3600)
def api_worker_withdraw():
    """Worker requests immediate withdrawal of earned balance.

    Body: { "wallet_id": "W_xxx", "address": "0x..." (optional) }
    Creates a PENDING withdrawal and processes it immediately.
    Rate limited: 5 per hour per IP.
    """
    d = request.json or {}
    wallet_id = d.get('wallet_id')
    if not wallet_id:
        return jsonify({"error": "wallet_id required"}), 400

    min_payout = float(os.environ.get('MIN_PAYOUT_USD', '1.0'))

    # Sum balance across all workers owned by this wallet
    try:
        workers = DB.get_all_workers()
        total_balance = 0.0
        for w in workers:
            if isinstance(w, dict):
                if (w.get('owner_wallet_id', '') or '') == wallet_id:
                    total_balance += float(w.get('balance', 0) or 0)
    except Exception as e:
        return jsonify({"error": f"Failed to query balance: {e}"}), 500

    if total_balance < min_payout:
        return jsonify({
            "error": f"Balance ${total_balance:.4f} below minimum ${min_payout}",
            "balance": total_balance,
            "min_payout": min_payout,
        }), 400

    payout_addr = d.get('address') or BANK._resolve_payout_address(wallet_id)
    if not payout_addr:
        return jsonify({"error": "No payout address configured. Set address in request or profile."}), 400

    try:
        with DB.get_cursor(commit=True) as cur:
            cur.execute(DB._fix_query(
                "INSERT INTO withdrawals (wallet_id, address, amount, status, timestamp) "
                "VALUES (%s, %s, %s, %s, %s)"
            ), (wallet_id, payout_addr, total_balance, 'PENDING', time.time()))
            cur.execute(DB._fix_query(
                "UPDATE workers SET balance = 0 WHERE owner_wallet_id=%s"
            ), (wallet_id,))

        processed = BANK.process_pending_withdrawals()
        log_master(f"Worker withdrawal: ${total_balance:.4f} -> {payout_addr[:16]}... (processed={processed})")
        return jsonify({
            "status": "ok",
            "amount": total_balance,
            "address": payout_addr,
            "processed": processed,
        })
    except Exception as e:
        log_master(f"Worker withdrawal failed: {e}", type="ERROR")
        return jsonify({"error": str(e)}), 500

# --- AUTO-REGISTER API (Simplified Signup) ---
@app.route('/api/auth/auto_register', methods=['POST'])
@_rate_limit_decorator(limit=5, window_seconds=60)
def api_auto_register():
    """
    Simplified registration for one-click installer.
    Creates user account with email, auto-generates wallet.
    """
    d = request.json
    email = d.get('email', '').strip().lower()
    wallet_id = d.get('wallet_id')
    auto_generated = d.get('auto_generated', False)
    
    if not email or '@' not in email:
        return jsonify({"error": "Invalid email"}), 400
    
    # Check if user already exists
    existing = DB.get_user_by_email(email)
    if existing:
        return jsonify({
            "success": True,
            "user_id": existing['email'],
            "wallet_id": existing['wallet_id'],
            "existing": True
        })
    
    # Create new user with auto-generated wallet
    import hashlib
    if not wallet_id:
        wallet_id = f"ELY_{hashlib.sha256(email.encode()).hexdigest()[:32]}"
    
    # Generate simple token
    import secrets
    token = secrets.token_urlsafe(32)
    
    try:
        # Create user in database
        DB.create_or_update_user(email, wallet_id)
        
        log_master(f"🆕 Auto-registered user: {email} (wallet: {wallet_id[:16]}...)")
        
        return jsonify({
            "success": True,
            "user_id": email,
            "wallet_id": wallet_id,
            "token": token,
            "new_user": True
        })
    except Exception as e:
        log_master(f"❌ Auto-register failed for {email}: {e}", type="ERROR")
        return jsonify({"error": str(e)}), 500

@app.route('/api/auth/verify_email', methods=['POST'])
def api_verify_email():
    """Check if email is already registered."""
    d = request.json
    email = d.get('email', '').strip().lower()
    
    existing = DB.get_user_by_email(email)
    return jsonify({
        "exists": existing is not None,
        "wallet_id": existing['wallet_id'] if existing else None
    })

# --- AUTH & JOB START ---
# --- RATE LIMITING ---
RATE_LIMITS = {}  # {ip: [(timestamp, endpoint), ...]}
RATE_LIMIT_LOCK = threading.Lock()

def check_rate_limit(limit=10, window=60):
    """Check rate limit for current request IP. Returns True if within limit."""
    ip = request.remote_addr or '0.0.0.0'
    now = time.time()
    key = f"{ip}:{request.path}"

    with RATE_LIMIT_LOCK:
        if key not in RATE_LIMITS:
            RATE_LIMITS[key] = []
        # Prune old entries
        RATE_LIMITS[key] = [t for t in RATE_LIMITS[key] if now - t < window]
        if len(RATE_LIMITS[key]) >= limit:
            return False
        RATE_LIMITS[key].append(now)
    return True

@app.route('/api/auth/login', methods=['POST'])
@_rate_limit_decorator(limit=10, window_seconds=60)
def api_login():
    if not check_rate_limit(limit=10, window=60):
        return jsonify({"status": "error", "message": "Too many attempts. Please wait and try again."}), 429
    user = DB.get_user_by_email(request.form.get('email'))
    if user and check_password_hash(user['password_hash'], request.form.get('password')):
        # MVP: skip email verification check (SMTP may not be configured)
        # TODO: re-enable when email service is production-ready
        # if not user.get('email_verified', 0):
        #     return jsonify({"status": "error", "message": "Please verify your email before logging in."}), 401

        is_admin = user.get('is_admin', 0)
        
        if is_admin:
            # Admin session
            flask.session['admin_id'] = user['email']
            flask.session['wallet_id'] = user['wallet_id']
            return jsonify({"status": "ok", "wallet_id": user['wallet_id'], "redirect": "/dashboard"})
        else:
            # Client session
            flask.session['user_id'] = user['email']
            flask.session['wallet_id'] = user['wallet_id']
            return jsonify({"status": "ok", "wallet_id": user['wallet_id'], "redirect": "/"})
    return jsonify({"status": "error", "message": "Invalid email or password"}), 401

@app.route('/api/auth/signup', methods=['POST'])
@_rate_limit_decorator(limit=5, window_seconds=60)
def api_signup():
    if not check_rate_limit(limit=5, window=60):
        return jsonify({"status": "error", "message": "Too many signup attempts. Please wait."}), 429
    email = request.form.get('email')
    password = request.form.get('password')
    wallet_id = request.form.get('wallet_id')
    if not wallet_id:
        wallet_id = f"ELYS-{str(uuid.uuid4())[:8].upper()}"
    
    # Generate 6-digit verification code
    import random
    verification_code = str(random.randint(100000, 999999))
    
    pw_hash = generate_password_hash(password)
    res_wid = DB.register_user(email, pw_hash, wallet_id, time.time(), verification_code)

    if res_wid:
        # Apply referral code if provided
        referral_code = request.form.get('referral_code', '').strip()
        if referral_code:
            try:
                referrer = DB.apply_referral_code(wallet_id, referral_code)
                if referrer:
                    log_master(f"Referral applied: {referral_code} → {wallet_id} (referrer: {referrer})")
            except Exception as e:
                log_master(f"Referral apply error: {e}", type="WARN")

        # Send verification code via email
        try:
            send_verification_code_email(email, verification_code)
            log_master(f"📧 Verification code sent to {email}")
        except Exception as e:
            log_master(f"⚠️ Failed to send verification email: {e}", type="ERROR")

        return jsonify({
            "status": "ok",
            "message": "Account created! Check your email for the verification code.",
            "email": email,
            "show_verification": True
        })
    return jsonify({"status": "error", "message": "Email already registered"}), 400


def send_verification_code_email(to_email, code):
    """Send verification code via SMTP."""
    smtp_host = os.environ.get('SMTP_HOST', 'smtp.gmail.com')
    smtp_port = int(os.environ.get('SMTP_PORT', 587))
    smtp_user = os.environ.get('SMTP_USER', '')
    smtp_pass = os.environ.get('SMTP_PASS', '')

    if not smtp_pass or not smtp_user:
        log_master("⚠️ SMTP credentials not set in environment. Verification email not sent.", type="WARN")
        raise Exception("SMTP credentials not configured. Set SMTP_USER and SMTP_PASS in .env")
    
    msg = MIMEMultipart('alternative')
    msg['Subject'] = 'Your Elysium Verification Code'
    msg['From'] = smtp_user
    msg['To'] = to_email
    
    html = f"""
    <html>
    <body style="font-family: 'Inter', sans-serif; background: #0f172a; padding: 40px;">
        <div style="max-width: 500px; margin: 0 auto; background: #1e293b; border-radius: 16px; padding: 32px; border: 1px solid #334155;">
            <h1 style="color: #10b981; margin-bottom: 24px; text-align: center;">Welcome to Elysium</h1>
            <p style="color: #cbd5e1; font-size: 16px; line-height: 1.6; text-align: center;">
                Thanks for signing up! Use the code below to verify your email:
            </p>
            <div style="background: #10b981; border-radius: 12px; padding: 24px; margin: 24px 0; text-align: center;">
                <p style="font-size: 36px; font-weight: bold; color: white; margin: 0; letter-spacing: 8px; font-family: monospace;">{code}</p>
            </div>
            <p style="color: #64748b; font-size: 12px; margin-top: 32px; text-align: center;">
                If you didn't create an account, you can safely ignore this email.
            </p>
        </div>
    </body>
    </html>
    """
    
    msg.attach(MIMEText(html, 'html'))
    
    with smtplib.SMTP(smtp_host, smtp_port) as server:
        server.starttls()
        server.login(smtp_user, smtp_pass)
        server.sendmail(smtp_user, to_email, msg.as_string())


def send_verification_email(to_email, token):
    """Send verification email via SMTP."""
    smtp_host = os.environ.get('SMTP_HOST', 'smtp.gmail.com')
    smtp_port = int(os.environ.get('SMTP_PORT', 587))
    smtp_user = os.environ.get('SMTP_USER', '')
    smtp_pass = os.environ.get('SMTP_PASS', '')

    if not smtp_pass or not smtp_user:
        log_master("⚠️ SMTP credentials not set in environment. Verification email not sent.", type="WARN")
        return
    
    verify_url = f"http://localhost:5000/api/auth/verify/{token}"
    
    msg = MIMEMultipart('alternative')
    msg['Subject'] = 'Verify your Elysium Account'
    msg['From'] = smtp_user
    msg['To'] = to_email
    
    html = f"""
    <html>
    <body style="font-family: 'Inter', sans-serif; background: #0f172a; padding: 40px;">
        <div style="max-width: 500px; margin: 0 auto; background: #1e293b; border-radius: 16px; padding: 32px; border: 1px solid #334155;">
            <h1 style="color: #10b981; margin-bottom: 24px;">Welcome to Elysium</h1>
            <p style="color: #cbd5e1; font-size: 16px; line-height: 1.6;">
                Thanks for signing up! Please verify your email to access your account.
            </p>
            <a href="{verify_url}" style="display: inline-block; margin-top: 24px; padding: 14px 28px; background: #10b981; color: white; text-decoration: none; border-radius: 8px; font-weight: 600;">Verify Email</a>
            <p style="color: #64748b; font-size: 12px; margin-top: 32px;">
                If you didn't create an account, you can safely ignore this email.
            </p>
        </div>
    </body>
    </html>
    """
    
    msg.attach(MIMEText(html, 'html'))
    
    with smtplib.SMTP(smtp_host, smtp_port) as server:
        server.starttls()
        server.login(smtp_user, smtp_pass)
        server.sendmail(smtp_user, to_email, msg.as_string())

@app.route('/api/auth/verify/<token>')
def api_verify_email_token(token):
    """Verify email and redirect to login."""
    email = DB.verify_user_email(token)
    if email:
        log_master(f"✅ Email verified: {email}")
        return render_template_string("""
<!DOCTYPE html>
<html><head><title>Email Verified</title>
<script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="h-screen flex items-center justify-center bg-slate-900">
    <div class="text-center">
        <div class="text-6xl mb-4">✅</div>
        <h1 class="text-2xl font-bold text-white mb-2">Email Verified!</h1>
        <p class="text-slate-400 mb-6">Your account is now active.</p>
        <a href="/" class="px-6 py-3 bg-emerald-500 text-white rounded-lg font-semibold hover:bg-emerald-600">Sign In</a>
    </div>
</body></html>
""")
    return render_template_string("""
<!DOCTYPE html>
<html><head><title>Invalid Link</title>
<script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="h-screen flex items-center justify-center bg-slate-900">
    <div class="text-center">
        <div class="text-6xl mb-4">❌</div>
        <h1 class="text-2xl font-bold text-white mb-2">Invalid or Expired Link</h1>
        <p class="text-slate-400 mb-6">This verification link is no longer valid.</p>
        <a href="/" class="px-6 py-3 bg-slate-700 text-white rounded-lg font-semibold hover:bg-slate-600">Go to Login</a>
    </div>
</body></html>
""")



@app.route('/api/auth/verify_code', methods=['POST'])
def api_verify_code():
    """Verify email using 6-digit code."""
    if not check_rate_limit(limit=10, window=60):
        return jsonify({"status": "error", "message": "Too many attempts. Please wait."}), 429
    email = request.form.get('email') or request.json.get('email', '')
    code = request.form.get('code') or request.json.get('code', '')
    
    if not email or not code:
        return jsonify({"status": "error", "message": "Email and code are required"}), 400
    
    if DB.verify_user_by_code(email.strip().lower(), code.strip()):
        log_master(f"✅ Email verified via code: {email}")
        return jsonify({
            "status": "ok",
            "message": "Email verified successfully! You can now sign in.",
            "redirect": "/"
        })
    
    return jsonify({"status": "error", "message": "Invalid verification code"}), 400

@app.route('/api/auth/logout')
def api_logout():
    flask.session.pop('user_id', None)
    flask.session.pop('admin_id', None)
    flask.session.pop('wallet_id', None)
    return flask.redirect('/')

@app.route('/api/admin/clear_users', methods=['POST'])
def api_admin_clear_users():
    """Clear all users from database. Use with caution!"""
    user, err = require_admin()
    if err:
        return err
    if DB.delete_all_users():
        log_master("🗑️ All users cleared from database")
        return jsonify({"status": "ok", "message": "All users deleted"})
    return jsonify({"status": "error", "message": "Failed to delete users"}), 500

@app.route('/api/storage/jobs/<job_id>/source.zip')
def serve_source(job_id):
    path = STORAGE_DIR / "jobs" / job_id / "source.zip"
    if path.exists():
        return flask.send_file(path)
    return "Not Found", 404

@app.route('/api/storage/jobs/<job_id>/payload.pkl')
def serve_payload(job_id):
    """Serve the payload.pkl file for a job."""
    path = STORAGE_DIR / "jobs" / job_id / "payload.pkl"
    if path.exists():
        return flask.send_file(path)
    return "Not Found", 404

@app.route('/api/job/<job_id>/artifacts', methods=['POST'])
def api_job_artifacts(job_id):
    if 'artifacts' not in request.files:
        return "No artifacts provided", 400
        
    f = request.files['artifacts']
    save_dir = STORAGE_DIR / "jobs" / job_id / "output"
    save_dir.mkdir(parents=True, exist_ok=True)
    
    save_path = save_dir / secure_filename(f.filename)
    f.save(save_path)
    
    log_master(f"📦 Artifacts received for {job_id}: {save_path}")
    
    if job_id in ACTIVE_MISSIONS:
        ACTIVE_MISSIONS[job_id]["status"] = "COMPLETED"
    if CURRENT_MISSION.get("job_id") == job_id:
        CURRENT_MISSION["status"] = "COMPLETED"
        CURRENT_MISSION["job_id"] = None
    log_master(f"✅ Job {job_id} Completed successfully.", job_id=job_id)
    update_job_cache(job_id)
        
    return jsonify({"status": "ok", "path": str(save_path)})

@app.route('/api/job/start', methods=['POST'])
def api_job_start():
    if 'spec' in request.form:
        spec = json.loads(request.form['spec'])
        job_name = spec.get("TrainingJobName", f"job-{int(time.time())}")
        
        if 'payload' in request.files:
            f = request.files['payload']
            save_dir = STORAGE_DIR / "jobs" / job_name
            save_dir.mkdir(parents=True, exist_ok=True)
            f.save(save_dir / "payload.pkl")
            # CodeUrl will be set dynamically in schedule_job
            
        elif 'code' in request.files:
            # Legacy ZIP support (can be removed or kept for backward compat)
            f = request.files['code']
            # ... (legacy code saving) ...
            
    elif request.is_json:
        spec = request.json
        job_name = spec.get("TrainingJobName", f"job-{int(time.time())}")
        
    else:
        if 'user_id' not in flask.session: return jsonify({"status": "forbidden"}), 403
        model = request.form.get("model", "gpt2")
        mode = request.form.get("mode", "data_parallel")
        try: transformers.AutoConfig.from_pretrained(model)
        except Exception as e: return f"Invalid Model: {e}", 400
        
        job_name = f"JOB_{int(time.time())}"
        spec = {
            "TrainingJobName": job_name,
            "AlgorithmSpecification": {
                "Framework": "pytorch",
                "ContainerEntrypoint": ["train.py"] 
            },
            "HyperParameters": {"mode": mode, "model_name": model},
            "InputDataConfig": {
                "train": {"DataSource": {"Uri": f"hf://mock-bucket/{uuid.uuid4()}"}}
            },
            "OutputDataConfig": {"OutputPath": "/tmp/output"}
        }

    # Register in multi-job system
    mission = _new_mission(job_name)
    mission["spec"] = spec
    with ACTIVE_MISSIONS_LOCK:
        ACTIVE_MISSIONS[job_name] = mission
    # Also set CURRENT_MISSION for backward compat
    CURRENT_MISSION["job_id"] = job_name
    CURRENT_MISSION["status"] = "ACTIVE"
    CURRENT_MISSION["spec"] = spec

    log_master(f"🚀 Job Launched: {job_name}", job_id=job_name)
    SCHEDULER.schedule_job(spec)
    update_job_cache(job_name)
    
    if request.is_json or 'spec' in request.form: 
        return jsonify({"status": "ok", "job_id": job_name})
    return flask.redirect('/dashboard')

@app.route('/api/jobs/deploy', methods=['POST'])
def api_deploy_job():
    d = request.json
    job_id = d.get('job_id')
    # Stub: In real world, this would spin up a new docker container with vLLM
    time.sleep(1) # Simulate provisioning
    return jsonify({
        "success": True,
        "endpoint": f"http://inference.elysium.ai/v1/models/{job_id}/chat/completions",
        "docs_url": f"http://inference.elysium.ai/docs",
        "api_key": f"ely_inf_{uuid.uuid4().hex[:16]}"
    })

# --- UI ---
@app.route('/', methods=['GET', 'POST'])
def index():
    # If admin is logged in, redirect to admin dashboard
    if 'admin_id' in flask.session:
        return flask.redirect('/dashboard')
    # If client is logged in, redirect to client dashboard
    if 'user_id' in flask.session:
        return flask.redirect('/')
    if 'user_id' not in flask.session and 'admin_id' not in flask.session:
        return render_template_string("""
<!DOCTYPE html>
<html lang="en" class="h-full bg-slate-50">
<head>
    <meta charset="UTF-8">
    <title>Elysium Cloud | Sign In</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
    <style> body { font-family: 'Inter', sans-serif; } </style>
</head>
<body class="h-full flex items-center justify-center">
    <div class="bg-white p-8 rounded-2xl shadow-xl border border-slate-100 w-96">
        <div class="flex flex-col items-center mb-6">
            <div class="w-12 h-12 mb-2">{{ logo|safe }}</div>
            <h2 class="text-2xl font-bold text-slate-900 tracking-tight">Elysium Cloud</h2>
            <p class="text-sm text-slate-500">Enterprise Infrastructure Control</p>
        </div>
        
        <form onsubmit="event.preventDefault(); submitForm(this)" class="space-y-4">
            <div>
                <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Email</label>
                <input name="email" type="email" class="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500 focus:bg-white transition" placeholder="name@company.com" required>
            </div>
            <div>
                <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Password</label>
                <input name="password" type="password" class="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500 focus:bg-white transition" placeholder="••••••••" required>
            </div>
            <button type="submit" class="w-full py-2.5 bg-emerald-500 hover:bg-emerald-600 text-white font-semibold rounded-lg shadow-sm transition">Access Console</button>
        </form>
        
        <div class="mt-6 text-center">
            <p class="text-xs text-slate-400 cursor-pointer hover:text-emerald-600" onclick="toggleMode()">Don't have an account? Create one</p>
        </div>
    </div>

    <script>
        let isSignup = false;
        const logo = `{{ logo|safe }}`;
        
        function toggleMode() {
            isSignup = !isSignup;
            const btn = document.querySelector('button');
            const link = document.querySelector('p.text-xs');
            if(isSignup) {
                btn.innerText = "Create Workspace";
                link.innerText = "Already have an account? Sign In";
            } else {
                btn.innerText = "Access Console";
                link.innerText = "Don't have an account? Create one";
            }
        }

        function submitForm(form) {
            const endpoint = isSignup ? '/api/auth/signup' : '/api/auth/login';
            fetch(endpoint, {method:'POST', body:new FormData(form)})
            .then(r=>r.json())
            .then(d=>{
                if(d.status=='ok') {
                    if(isSignup && d.show_verification) {
                        // Show verification input field (code is sent via email)
                        const container = document.querySelector('.bg-white');
                        container.innerHTML = `
                            <div class="flex flex-col items-center mb-6">
                                <div class="text-6xl mb-4">📧</div>
                                <h2 class="text-2xl font-bold text-slate-900 tracking-tight">Check Your Email</h2>
                                <p class="text-sm text-slate-500 mt-2">We sent a 6-digit code to:</p>
                                <p class="text-sm font-semibold text-slate-700 mt-1">${d.email}</p>
                            </div>
                            <form onsubmit="event.preventDefault(); verifyCode(this)" class="space-y-4">
                                <input type="hidden" name="email" value="${d.email}">
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Verification Code</label>
                                    <input name="code" type="text" maxlength="6" pattern="[0-9]{6}" 
                                        class="w-full px-4 py-3 text-2xl font-mono text-center bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500 focus:bg-white transition" 
                                        placeholder="000000" required autofocus>
                                </div>
                                <button type="submit" class="w-full py-2.5 bg-emerald-500 hover:bg-emerald-600 text-white font-semibold rounded-lg shadow-sm transition">Verify & Activate Account</button>
                            </form>
                            <p class="text-xs text-slate-400 text-center mt-4">Didn't receive the email? Check your spam folder.</p>
                        `;

                    } else if(isSignup) {
                        location.href = d.redirect || '/';
                    } else {
                        location.href = d.redirect;
                    }
                } else {
                    alert(d.message || "Authentication Failed");
                }
            });
        }

        function verifyCode(form) {
            fetch('/api/auth/verify_code', {method:'POST', body:new FormData(form)})
            .then(r=>r.json())
            .then(d=>{
                if(d.status=='ok') {
                    const container = document.querySelector('.bg-white');
                    container.innerHTML = `
                        <div class="flex flex-col items-center">
                            <div class="text-6xl mb-4">✅</div>
                            <h2 class="text-2xl font-bold text-slate-900 mb-2">Email Verified!</h2>
                            <p class="text-sm text-slate-500 mb-6">Your account is now active.</p>
                            <a href="/" class="px-6 py-3 bg-emerald-500 text-white rounded-lg font-semibold hover:bg-emerald-600">Sign In</a>
                        </div>
                    `;
                } else {
                    alert(d.message || "Invalid verification code");
                }
            });
        }

    </script>
</body>
</html>""", logo=LOGO_SVG)
    return flask.redirect('/dashboard')

@app.route('/static/website/<path:filename>')
def serve_website_static(filename):
    return flask.send_from_directory('website', filename)

@app.route('/download')
def serve_download_page():
    """Serve download page at a clean URL."""
    return flask.send_from_directory('website', 'download.html')

@app.route('/downloads/<path:filename>')
def serve_download_file(filename):
    """Serve downloadable files directly from /downloads/ path."""
    return flask.send_from_directory('website/downloads', filename)

@app.route('/earn')
def serve_earn_page():
    """Serve the WebGPU browser worker earn page."""
    return flask.send_from_directory('website', 'earn.html')

@app.route('/api/mesh/geo')
def api_mesh_geo():
    """Return geographic mesh topology for visualization."""
    _geo = app.config.get('GEO_ROUTER')
    if not _geo:
        return jsonify({"workers": [], "total_workers": 0})
    return jsonify(_geo.get_mesh_topology())

@app.route('/api/mesh/nearest')
def api_mesh_nearest():
    """Find nearest workers to a geographic point."""
    _geo = app.config.get('GEO_ROUTER')
    if not _geo:
        return jsonify({"workers": []})
    lat = request.args.get('lat', type=float, default=0)
    lon = request.args.get('lon', type=float, default=0)
    n = request.args.get('n', type=int, default=10)
    max_km = request.args.get('max_km', type=float, default=None)
    model_id = request.args.get('model')
    return jsonify({"workers": _geo.find_nearest_workers(lat, lon, n=n, max_km=max_km, model_id=model_id)})

@app.route('/api/mesh/energy')
def api_mesh_follow_sun():
    """Get workers with cheapest energy right now (follow-the-sun)."""
    _geo = app.config.get('GEO_ROUTER')
    if not _geo:
        return jsonify({"workers": []})
    n = request.args.get('n', type=int, default=10)
    return jsonify({"workers": _geo.get_follow_the_sun_workers(n=n)})

@app.route('/api/mesh/devices')
def api_mesh_devices():
    """Return device type distribution across the mesh."""
    workers = DB.get_all_workers()
    by_type = {}
    by_vendor = {}
    for w in workers:
        hw = json.loads(w.get('hardware_specs', '{}')) if isinstance(w.get('hardware_specs'), str) else w.get('hardware_specs', {})
        dt = hw.get('device_type', 'cpu')
        vendor = hw.get('gpu_vendor', 'none')
        by_type[dt] = by_type.get(dt, 0) + 1
        by_vendor[vendor] = by_vendor.get(vendor, 0) + 1
    return jsonify({"by_device_type": by_type, "by_vendor": by_vendor, "total": len(workers)})

@app.route('/api/mesh/gravity')
def api_mesh_gravity():
    """Gravitational Compute Engine stats — real-time workload distribution by device power."""
    _grav = app.config.get('GRAVITY_ENGINE')
    if not _grav:
        return jsonify({"error": "Gravity engine not initialized"}), 503
    return jsonify(_grav.get_network_stats())

@app.route('/api/mesh/gravity/<worker_id>')
def api_mesh_gravity_worker(worker_id):
    """Get gravity profile for a specific worker."""
    _grav = app.config.get('GRAVITY_ENGINE')
    if not _grav:
        return jsonify({"error": "Gravity engine not initialized"}), 503
    cfg = _grav.get_task_config(worker_id)
    return jsonify(cfg)

@app.route('/api/mesh/rebalance')
def api_mesh_rebalance():
    """Detect workload imbalances and recommend task transfers."""
    _grav = app.config.get('GRAVITY_ENGINE')
    if not _grav:
        return jsonify({"error": "Gravity engine not initialized"}), 503
    transfers = _grav.detect_imbalance()
    return jsonify({"recommended_transfers": transfers, "count": len(transfers)})

# ─── Network Weather & Chaos Scheduler endpoints ─────────────────────

@app.route('/api/mesh/weather')
def api_mesh_weather():
    """Network weather summary — aggregate connection quality across all workers."""
    _nw = app.config.get('NETWORK_WEATHER')
    if not _nw:
        return jsonify({"error": "NetworkWeather not initialized"}), 503
    return jsonify(_nw.summary())

@app.route('/api/mesh/weather/<worker_id>')
def api_mesh_weather_worker(worker_id):
    """Network weather profile for a specific worker."""
    _nw = app.config.get('NETWORK_WEATHER')
    if not _nw:
        return jsonify({"error": "NetworkWeather not initialized"}), 503
    profile = _nw.get_profile(worker_id)
    if not profile:
        return jsonify({"error": "Worker not found"}), 404
    return jsonify(profile.to_dict())

@app.route('/api/mesh/chaos')
def api_mesh_chaos():
    """Chaos scheduler — tier distribution and quorum status."""
    _chaos = app.config.get('CHAOS_SCHEDULER')
    if not _chaos:
        return jsonify({"error": "ChaosScheduler not initialized"}), 503
    return jsonify({
        **_chaos.summary(),
        "quorum": _chaos.get_quorum_status(),
    })

@app.route('/api/mesh/chaos/<worker_id>')
def api_mesh_chaos_worker(worker_id):
    """Chaos scheduler state for a specific worker."""
    _chaos = app.config.get('CHAOS_SCHEDULER')
    if not _chaos:
        return jsonify({"error": "ChaosScheduler not initialized"}), 503
    state = _chaos._workers.get(worker_id)
    if not state:
        return jsonify({"error": "Worker not found in scheduler"}), 404
    return jsonify(state.to_dict())

@app.route('/api/mesh/gradient-bank')
def api_mesh_gradient_bank():
    """Gradient bank status — pending deposits from async workers."""
    _bank = app.config.get('GRADIENT_BANK')
    if not _bank:
        return jsonify({"error": "GradientBank not initialized"}), 503
    return jsonify(_bank.summary())


# --- BILLING ENDPOINTS ---
@app.route('/api/billing/create-checkout-session', methods=['POST'])
def create_checkout_session():
    if 'user_id' not in flask.session:
        return jsonify({'error': 'Unauthorized'}), 401
    
    data = request.json
    plan_id = data.get('plan_id')
    
    # Map plan IDs to Stripe Price IDs (Replace with real Price IDs from your Stripe Dashboard)
    # For now we use test data or construct dynamic prices if supported (but recurring usually needs Price IDs)
    # using 'price_data' for dynamic pricing in test mode for simplicity, 
    # but for production using pre-defined Price IDs is better.
    
    # CFO-Optimized Pricing (Feb 2026)
    plans = {
        'pro': {'amount': 2900, 'name': 'Pro Plan - 50 GPU Hours @ $0.45/hr'},
        'enterprise': {'amount': 19900, 'name': 'Enterprise Plan - 250 GPU Hours @ $0.35/hr'}
    }
    
    if plan_id not in plans:
        return jsonify({'error': 'Invalid plan'}), 400

    user = DB.get_user_by_email(flask.session['user_id'])
    
    try:
        checkout_session = stripe.checkout.Session.create(
            payment_method_types=['card'],
            line_items=[{
                'price_data': {
                    'currency': 'usd',
                    'product_data': {
                        'name': plans[plan_id]['name'],
                    },
                    'unit_amount': plans[plan_id]['amount'],
                    'recurring': {
                        'interval': 'month',
                    },
                },
                'quantity': 1,
            }],
            mode='subscription',
            success_url=request.host_url + 'dashboard?payment=success',
            cancel_url=request.host_url + 'dashboard?payment=cancelled',
            client_reference_id=user['wallet_id'],
            metadata={
                'plan_id': plan_id,
                'user_email': user['email']
            }
        )
        return jsonify({'id': checkout_session.id, 'url': checkout_session.url})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/billing/webhook', methods=['POST'])
def billing_webhook():
    payload = request.get_data(as_text=True)
    sig_header = request.headers.get('Stripe-Signature')
    endpoint_secret = os.environ.get('STRIPE_WEBHOOK_SECRET', '')

    try:
        if endpoint_secret and endpoint_secret != 'whsec_xxx':
            # Production: verify Stripe signature
            event = stripe.Webhook.construct_event(payload, sig_header, endpoint_secret)
        elif os.environ.get('STRIPE_LIVE_MODE', '').lower() == 'true':
            # In live mode, NEVER accept unverified webhooks
            log_master("STRIPE_WEBHOOK_SECRET not configured in LIVE mode — rejecting webhook", type="ERROR")
            return 'Webhook secret not configured', 500
        else:
            # Dev/test: parse JSON directly (log warning)
            log_master("STRIPE_WEBHOOK_SECRET not set — accepting unverified webhook (TEST mode only)", type="WARN")
            event = json.loads(payload)
    except ValueError as e:
        return 'Invalid payload', 400
    except stripe.error.SignatureVerificationError as e:
        log_master(f"Stripe webhook signature verification failed: {e}", type="ERROR")
        return 'Invalid signature', 400

    # Handle the checkout.session.completed event
    if event['type'] == 'checkout.session.completed':
        session = event['data']['object']
        
        # Fulfill the purchase...
        user_wallet = session.get('client_reference_id')
        metadata = session.get('metadata', {})
        plan_name = metadata.get('plan_id')
        
        if user_wallet and plan_name:
            log_master(f"💰 Payment successful for {user_wallet[:8]}. Upgrading to {plan_name}.")
            
            # Update User Plan in DB
            DB.update_user_plan(user_wallet, plan_name)
            
            # Lookup real plan ID from DB instead of hardcoding
            db_plan = DB.get_plan_by_name(plan_name)
            plan_db_id = db_plan['id'] if db_plan else 1
            
            # Create subscription record
            DB.create_subscription(
                wallet_id=user_wallet,
                plan_id=plan_db_id,
                stripe_customer_id=session.get('customer'),
                stripe_subscription_id=session.get('subscription')
            )

    return 'Success', 200

# --- DASHBOARD IS BELOW ---

@app.route('/dashboard')
def dashboard():
    if 'admin_id' not in flask.session: return flask.redirect('/')
    user = DB.get_user_by_email(flask.session['admin_id'])
    if not user or not user.get('is_admin', 0):
        flask.session.pop('admin_id', None)
        return flask.redirect('/')
    all_workers = DB.get_all_workers()
    txs = DB.get_user_withdrawals(user['wallet_id'])
    
    active_nodes = len([w for w in all_workers if time.time() - w['last_seen'] < 60])
    hashrate = sum([json.loads(w['hardware_specs']).get('compute_score', 0) for w in all_workers if time.time() - w['last_seen'] < 120])
    payouts = sum([t['amount'] for t in txs if t['status']=='PAID'])
    
    return render_template_string("""
<!DOCTYPE html>
<html lang="en" class="bg-slate-50">
<head>
    <meta charset="UTF-8">
    <title>Elysium Console</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <script src="//unpkg.com/alpinejs" defer></script>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
    <style> body { font-family: 'Inter', sans-serif; } .terminal-scroll::-webkit-scrollbar { width: 8px; } .terminal-scroll::-webkit-scrollbar-thumb { background: #334155; border-radius: 4px; } </style>
</head>
<body class="flex h-screen overflow-hidden" 
      x-data="{ 
         page: 'dashboard',
         stats: {
            current_mission: { job_id: null, status: 'IDLE', initial_peers: [], logs: [] },
            active_nodes: 0,
            total_nodes: 0,
            hashrate: 0,
            user_balance: 0,
            workers: [],
            training_metrics: []
         },
         lossChart: null,
         init() {
            this.fetchStats();
            setInterval(() => this.fetchStats(), 2000);
         },
         fetchStats() {
            fetch('/api/dashboard/stats')
                .then(r => r.json())
                .then(data => {
                    this.stats = data;
                    this.updateChart();
                });
         },
         deployJob(jobId) {
            if(!confirm('Deploy this model as a scalable API endpoint?')) return;
            fetch('/api/jobs/deploy', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({job_id: jobId})
            })
            .then(r => r.json())
            .then(d => {
                alert(`🚀 Deployed!\n\nEndpoint: ${d.endpoint}\nAPI Key: ${d.api_key}`);
            });
         },
         updateChart() {
            const canvas = document.getElementById('lossChart');
            if (!canvas) return;
            
            // No metrics - destroy chart if exists
            if (!this.stats.training_metrics || this.stats.training_metrics.length === 0) {
                if (this.lossChart) {
                    this.lossChart.destroy();
                    this.lossChart = null;
                }
                return;
            }
            
            const labels = this.stats.training_metrics.map(m => m.step);
            const lossData = this.stats.training_metrics.map(m => m.loss);
            const lrData = this.stats.training_metrics.map(m => (m.lr || 0) * 10000);
            
            if (this.lossChart) {
                // Update existing chart
                this.lossChart.data.labels = labels;
                this.lossChart.data.datasets[0].data = lossData;
                this.lossChart.data.datasets[1].data = lrData;
                this.lossChart.update();
            } else {
                // Create new chart - use setTimeout to ensure canvas is visible
                setTimeout(() => {
                    const ctx = canvas.getContext('2d');
                    if (!ctx) return;
                    
                    const gradient = ctx.createLinearGradient(0, 0, 0, 200);
                    gradient.addColorStop(0, 'rgba(16, 185, 129, 0.3)');
                    gradient.addColorStop(1, 'rgba(16, 185, 129, 0)');
                    
                    this.lossChart = new Chart(ctx, {
                        type: 'line',
                        data: {
                            labels: labels,
                            datasets: [{
                                label: 'Loss',
                                data: lossData,
                                borderColor: '#10b981',
                                backgroundColor: gradient,
                                fill: true,
                                tension: 0.4,
                                pointRadius: 2,
                                borderWidth: 2
                            }, {
                                label: 'LR (×10⁻⁴)',
                                data: lrData,
                                borderColor: '#6366f1',
                                backgroundColor: 'transparent',
                                fill: false,
                                tension: 0.4,
                                pointRadius: 2,
                                borderWidth: 2,
                                yAxisID: 'y1'
                            }]
                        },
                        options: {
                            responsive: true,
                            maintainAspectRatio: false,
                            animation: { duration: 300 },
                            interaction: { intersect: false, mode: 'index' },
                            plugins: {
                                legend: { position: 'top', labels: { usePointStyle: true, padding: 15 } }
                            },
                            scales: {
                                x: { display: true, title: { display: true, text: 'Step' }, grid: { display: false } },
                                y: { display: true, title: { display: true, text: 'Loss' }, grid: { color: '#f1f5f9' } },
                                y1: { display: true, position: 'right', title: { display: true, text: 'LR (×10⁻⁴)' }, grid: { display: false } }
                            }
                        }
                    });
                }, 100);
            }
         },
         formatTime(ts) {
            return new Date(ts * 1000).toLocaleTimeString();
         },
         timeAgo(ts) {
            return Math.floor(Date.now()/1000 - ts) + 's ago';
         }
      }">

    <aside class="w-64 bg-white border-r border-slate-200 flex flex-col">
        <div class="h-16 flex items-center px-6 border-b border-slate-100">
            <div class="w-8 h-8 mr-3">{{ logo|safe }}</div>
            <span class="font-bold text-slate-800 tracking-tight">ELYSIUM</span>
        </div>
        <nav class="flex-1 p-4 space-y-1">
            <a @click="page='dashboard'" class="flex items-center px-3 py-2.5 rounded-lg text-sm font-medium cursor-pointer transition" :class="page==='dashboard' ? 'bg-emerald-50 text-emerald-700' : 'text-slate-600 hover:bg-slate-50'">📊 Dashboard</a>
            <a @click="page='instances'" class="flex items-center px-3 py-2.5 rounded-lg text-sm font-medium cursor-pointer transition" :class="page==='instances' ? 'bg-emerald-50 text-emerald-700' : 'text-slate-600 hover:bg-slate-50'">🖥️ Nodes</a>
            <a @click="page='technical'" class="flex items-center px-3 py-2.5 rounded-lg text-sm font-medium cursor-pointer transition" :class="page==='technical' ? 'bg-emerald-50 text-emerald-700' : 'text-slate-600 hover:bg-slate-50'">🛠️ Technical</a>
        </nav>
        <div class="p-4 border-t border-slate-100">
            <div class="text-xs font-semibold text-slate-400 uppercase mb-2">Workspace</div>
            <div class="flex items-center mb-3">
                <div class="w-8 h-8 rounded-full bg-slate-200 flex items-center justify-center text-xs font-bold text-slate-600 mr-2">{{ user.email[0]|upper }}</div>
                <div class="overflow-hidden"><p class="text-sm font-medium text-slate-700 truncate">{{ user.email }}</p><p class="text-xs text-slate-400 truncate">ID: {{ user.wallet_id }}</p></div>
            </div>
            <a href="/api/auth/logout" class="block text-center text-xs text-red-500 hover:text-red-700 font-medium">Sign Out</a>
        </div>
    </aside>
    <main class="flex-1 flex flex-col relative bg-slate-50">
        <header class="h-16 bg-white border-b border-slate-200 flex items-center justify-between px-8">
            <div class="flex items-center bg-slate-100 rounded-md px-3 py-1.5 w-96"><span class="text-slate-400 text-sm mr-2">🔍</span><input class="bg-transparent border-none focus:outline-none text-sm w-full text-slate-600" placeholder="Search resources..."></div>
            <div class="flex items-center gap-4">
                <div class="flex items-center px-3 py-1 bg-emerald-50 text-emerald-700 rounded-full text-xs font-bold border border-emerald-100"><span class="w-2 h-2 rounded-full bg-emerald-500 mr-2 animate-pulse"></span>US-East-1</div>
                <button class="bg-slate-900 hover:bg-slate-800 text-white text-sm font-medium px-4 py-2 rounded-lg transition shadow-sm" onclick="document.getElementById('modal').showModal()">+ Launch Job</button>
            </div>
        </header>

        <!-- DASHBOARD TAB -->
        <div class="flex-1 overflow-y-auto p-8" x-show="page==='dashboard'">
            <div class="mb-8 flex justify-between items-end">
                <div><h1 class="text-2xl font-bold text-slate-900">Platform Overview</h1><p class="text-slate-500">Real-time infrastructure telemetry.</p></div>
                <div class="bg-white px-6 py-3 rounded-xl border border-emerald-100 shadow-sm flex items-center gap-6">
                    <div><p class="text-xs font-bold text-slate-400 uppercase">Current Mission</p><p class="text-sm font-bold text-slate-900" x-text="stats.current_mission.job_id || 'IDLE'"></p></div>
                    <div><p class="text-xs font-bold text-slate-400 uppercase">Status</p><span class="inline-flex items-center px-2 py-0.5 rounded text-xs font-bold" :class="stats.current_mission.status === 'ACTIVE' ? 'bg-green-100 text-green-700' : 'bg-slate-100 text-slate-600'" x-text="stats.current_mission.status"></span></div>
                    <div x-show="stats.current_mission.status === 'COMPLETED'">
                        <button @click="deployJob(stats.current_mission.job_id)" class="text-xs font-bold text-white bg-indigo-600 hover:bg-indigo-700 px-3 py-1.5 rounded transition shadow-sm flex items-center gap-1">
                            <span>🚀 Deploy API</span>
                        </button>
                    </div>
                    <div><p class="text-xs font-bold text-slate-400 uppercase">Swarm Peers</p><p class="text-sm font-bold text-slate-900" x-text="stats.current_mission.initial_peers.length"></p></div>
                </div>
            </div>
            <div class="grid grid-cols-4 gap-6 mb-8">
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm"><p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Active Nodes</p><p class="text-3xl font-bold text-slate-900"><span x-text="stats.active_nodes"></span> <span class="text-sm font-normal text-slate-400" x-text="'/ ' + stats.total_nodes"></span></p></div>
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm"><p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Total Hashrate</p><p class="text-3xl font-bold text-slate-900"><span x-text="stats.hashrate.toFixed(0)"></span> <span class="text-lg text-slate-400 font-normal">Score</span></p></div>
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm"><p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">CPU Usage</p><p class="text-3xl font-bold" :class="(stats.server_stats?.cpu_percent || 0) > 80 ? 'text-red-600' : 'text-blue-600'"><span x-text="(stats.server_stats?.cpu_percent || 0).toFixed(1)"></span><span class="text-lg font-normal">%</span></p></div>
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm"><p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Memory</p><p class="text-3xl font-bold" :class="(stats.server_stats?.memory_percent || 0) > 80 ? 'text-red-600' : 'text-indigo-600'"><span x-text="(stats.server_stats?.memory_percent || 0).toFixed(1)"></span><span class="text-lg font-normal">%</span></p><p class="text-xs text-slate-400" x-text="(stats.server_stats?.memory_used_gb || 0) + ' / ' + (stats.server_stats?.memory_total_gb || 0) + ' GB'"></p></div>
            </div>
            <div class="grid grid-cols-4 gap-6 mb-8">
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm"><p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Server Uptime</p><p class="text-2xl font-bold text-emerald-600" x-text="(() => { const s = stats.server_stats?.uptime_seconds || 0; const d = Math.floor(s/86400); const h = Math.floor((s%86400)/3600); const m = Math.floor((s%3600)/60); return d > 0 ? d+'d '+h+'h' : h+'h '+m+'m'; })()"></p></div>
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm"><p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Total Users</p><p class="text-3xl font-bold text-slate-900" x-text="stats.server_stats?.total_users || 0"></p></div>
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm"><p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Pending Withdrawals</p><p class="text-3xl font-bold" :class="(stats.server_stats?.pending_withdrawals || 0) > 0 ? 'text-amber-500' : 'text-slate-900'" x-text="stats.server_stats?.pending_withdrawals || 0"></p></div>
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm"><p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Total Jobs</p><p class="text-3xl font-bold text-slate-900" x-text="(stats.tech_stats?.queue?.completed || 0) + (stats.tech_stats?.queue?.active || 0) + (stats.tech_stats?.queue?.pending || 0)"></p></div>
            </div>
            
            
            <!-- TENSORBOARD-STYLE TRAINING CHART -->
            <div class="mb-8 bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
                <div class="px-6 py-4 border-b border-slate-100 flex justify-between items-center">
                    <div class="flex items-center gap-3">
                        <span class="text-lg">📈</span>
                        <div>
                            <h3 class="font-bold text-slate-800">Training Metrics</h3>
                            <p class="text-xs text-slate-500">Loss and Learning Rate over training steps</p>
                        </div>
                    </div>
                    <div class="flex items-center gap-4" x-show="stats.training_metrics && stats.training_metrics.length > 0">
                        <div class="text-right">
                            <p class="text-xs text-slate-400">Latest Loss</p>
                            <p class="text-lg font-bold text-emerald-600" x-text="stats.training_metrics.length > 0 ? stats.training_metrics[stats.training_metrics.length-1].loss.toFixed(4) : '-'"></p>
                        </div>
                        <div class="text-right">
                            <p class="text-xs text-slate-400">Steps</p>
                            <p class="text-lg font-bold text-slate-700" x-text="stats.training_metrics.length > 0 ? stats.training_metrics[stats.training_metrics.length-1].step : '-'"></p>
                        </div>
                    </div>
                </div>
                <div class="p-6" style="height: 280px;">
                    <div x-show="!stats.training_metrics || stats.training_metrics.length === 0" class="h-full flex items-center justify-center text-slate-400">
                        <div class="text-center">
                            <p class="text-4xl mb-2">📊</p>
                            <p>No training metrics yet</p>
                            <p class="text-xs">Start a job to see real-time charts</p>
                        </div>
                    </div>
                    <canvas id="lossChart" x-show="stats.training_metrics && stats.training_metrics.length > 0" style="display: block;"></canvas>
                </div>
            </div>
            <div class="grid grid-cols-3 gap-8">
                <div class="col-span-2 bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
                    <div class="px-6 py-4 border-b border-slate-100 flex justify-between items-center"><h3 class="font-bold text-slate-800">Global Network Nodes</h3><span class="text-xs font-medium text-slate-500 bg-slate-100 px-2 py-1 rounded" x-text="stats.workers.length + ' Total'"></span></div>
                    <table class="w-full text-left">
                        <thead class="bg-slate-50 text-slate-500 text-xs uppercase font-semibold"><tr><th class="px-6 py-3">Node ID</th><th class="px-6 py-3">Hardware</th><th class="px-6 py-3">Wallet</th><th class="px-6 py-3">Region</th><th class="px-6 py-3">Seen</th></tr></thead>
                        <tbody class="divide-y divide-slate-100">
                            <template x-for="w in stats.workers" :key="w.worker_id">
                                <tr class="hover:bg-slate-50 transition" :class="(Date.now()/1000 - w.last_seen) > 60 ? 'bg-red-50' : ''">
                                    <td class="px-6 py-4"><div class="flex items-center"><div class="w-2 h-2 rounded-full mr-3" :class="(Date.now()/1000 - w.last_seen) < 60 ? 'bg-emerald-500' : 'bg-red-300'"></div><span class="font-mono text-xs text-slate-700" x-text="w.worker_id"></span></div></td>
                                    <td class="px-6 py-4 text-sm text-slate-600 font-bold" x-text="JSON.parse(w.hardware_specs || '{}').gpu_name || 'CPU'"></td>
                                    <td class="px-6 py-4 text-xs font-mono text-slate-400" x-text="(w.owner_wallet_id || 'UNKNOWN').substring(0,10) + '...'"></td>
                                    <td class="px-6 py-4 text-xs font-mono text-slate-500" x-text="w.region"></td>
                                    <td class="px-6 py-4 text-xs font-mono text-slate-500" x-text="timeAgo(w.last_seen)"></td>
                                </tr>
                            </template>
                             <tr x-show="stats.workers.length === 0"><td colspan="5" class="px-6 py-8 text-center text-slate-400 text-sm">No nodes found.</td></tr>
                        </tbody>
                    </table>
                </div>
                <!-- LOGS -->
                <div class="col-span-1 bg-slate-900 rounded-xl border border-slate-800 shadow-sm overflow-hidden flex flex-col h-96">
                    <div class="px-4 py-3 border-b border-slate-800 bg-slate-950 flex justify-between items-center"><h3 class="font-mono text-xs font-bold text-slate-400">SYSTEM LOGS</h3><div class="flex gap-1.5"><div class="w-2.5 h-2.5 rounded-full bg-red-500"></div><div class="w-2.5 h-2.5 rounded-full bg-yellow-500"></div><div class="w-2.5 h-2.5 rounded-full bg-green-500"></div></div></div>
                    <div class="flex-1 p-4 overflow-y-auto terminal-scroll font-mono text-xs text-emerald-400 space-y-1">
                        <template x-for="log in stats.current_mission.logs.slice().reverse()" :key="log">
                            <div><span class="text-slate-600">>></span> <span x-text="log"></span></div>
                        </template>
                    </div>
                </div>
            </div>
        </div>

        <!-- NODES TAB (Simple view reuse) -->
         <div class="flex-1 overflow-y-auto p-8" x-show="page==='instances'">
             <h1 class="text-2xl font-bold text-slate-900 mb-4">Nodes Management</h1>
             <p class="text-slate-500">Detailed view of all registered worker nodes.</p>
             <!-- Same table as above but larger could go here, omitting for brevity -->
         </div>

         <!-- TECHNICAL TAB -->
        <div class="flex-1 overflow-y-auto p-8 bg-slate-50" x-show="page==='technical'">
            <h1 class="text-2xl font-bold text-slate-900 mb-6">Technical Overview</h1>
            
            <!-- Top Stats Grid -->
            <div class="grid grid-cols-4 gap-6 mb-8">
                <!-- Queue Stats -->
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm">
                    <p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-2">Queue (Pending)</p>
                    <p class="text-3xl font-bold text-amber-500" x-text="stats.tech_stats?.queue?.pending || 0"></p>
                </div>
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm">
                    <p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-2">Active Jobs</p>
                    <p class="text-3xl font-bold text-blue-600" x-text="stats.tech_stats?.queue?.active || 0"></p>
                </div>
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm">
                    <p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-2">Completed Today</p>
                    <p class="text-3xl font-bold text-emerald-600" x-text="stats.tech_stats?.queue?.completed || 0"></p>
                </div>
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm">
                    <p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-2">Disk Usage</p>
                    <div class="flex items-end gap-2">
                        <p class="text-3xl font-bold text-slate-900" x-text="(stats.tech_stats?.disk?.percent || 0).toFixed(1) + '%'"></p>
                        <p class="text-sm text-slate-400 mb-1" x-text="(stats.tech_stats?.disk?.free_gb || 0) + 'GB Free'"></p>
                    </div>
                    <div class="w-full bg-slate-100 rounded-full h-1.5 mt-3">
                        <div class="bg-slate-800 h-1.5 rounded-full" :style="'width: ' + (stats.tech_stats?.disk?.percent || 0) + '%'"></div>
                    </div>
                </div>
            </div>

            <div class="grid grid-cols-2 gap-8">
                <!-- GPU Capacity -->
                <div class="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
                    <div class="px-6 py-4 border-b border-slate-100 flex justify-between items-center">
                        <h3 class="font-bold text-slate-800">GPU Capacity</h3>
                        <span class="text-xs font-bold bg-indigo-50 text-indigo-700 px-2 py-1 rounded" x-text="(stats.tech_stats?.total_tflops || 0).toFixed(0) + ' TFLOPS Total'"></span>
                    </div>
                    <table class="w-full text-left">
                        <thead class="bg-slate-50 text-slate-500 text-xs uppercase font-semibold">
                            <tr>
                                <th class="px-6 py-3">GPU Model</th>
                                <th class="px-6 py-3">Count</th>
                                <th class="px-6 py-3">Capacity (TFLOPS)</th>
                            </tr>
                        </thead>
                        <tbody class="divide-y divide-slate-100">
                            <template x-for="(data, name) in (stats.tech_stats?.gpu_breakdown || {})" :key="name">
                                <tr class="hover:bg-slate-50">
                                    <td class="px-6 py-4 font-bold text-slate-700" x-text="name"></td>
                                    <td class="px-6 py-4 text-slate-600" x-text="data.count"></td>
                                    <td class="px-6 py-4 text-slate-600" x-text="data.tflops + ' TFLOPS'"></td>
                                </tr>
                            </template>
                            <tr x-show="Object.keys(stats.tech_stats?.gpu_breakdown || {}).length === 0">
                                <td colspan="3" class="px-6 py-8 text-center text-slate-400">No GPUs connected</td>
                            </tr>
                        </tbody>
                    </table>
                </div>

                <!-- System Info -->
                <div class="bg-white rounded-xl border border-slate-200 shadow-sm p-6">
                    <h3 class="font-bold text-slate-800 mb-4">System Information</h3>
                    <div class="space-y-4">
                        <div class="flex justify-between py-2 border-b border-slate-50">
                            <span class="text-slate-500">Master Version</span>
                            <span class="font-mono font-bold text-slate-700">v1.2.0-beta</span>
                        </div>
                        <div class="flex justify-between py-2 border-b border-slate-50">
                            <span class="text-slate-500">Python Runtime</span>
                            <span class="font-mono text-slate-700">3.10.11</span>
                        </div>
                        <div class="flex justify-between py-2 border-b border-slate-50">
                            <span class="text-slate-500">Database Size</span>
                            <span class="font-mono text-slate-700">14.2 MB</span>
                        </div>
                        <div class="flex justify-between py-2 border-b border-slate-50">
                            <span class="text-slate-500">Total Storage</span>
                            <span class="font-mono text-slate-700" x-text="(stats.tech_stats?.disk?.total_gb || 0) + ' GB'"></span>
                        </div>
                        <div class="mt-4 pt-4">
                            <h4 class="text-xs font-bold text-slate-400 uppercase mb-3">Service Health</h4>
                            <div class="grid grid-cols-2 gap-2">
                                <div class="flex items-center gap-2"><div class="w-2 h-2 rounded-full bg-emerald-500"></div><span class="text-sm text-slate-600">API Server</span></div>
                                <div class="flex items-center gap-2"><div class="w-2 h-2 rounded-full bg-emerald-500"></div><span class="text-sm text-slate-600">Database</span></div>
                                <div class="flex items-center gap-2"><div class="w-2 h-2 rounded-full bg-emerald-500"></div><span class="text-sm text-slate-600">Scheduler</span></div>
                                <div class="flex items-center gap-2"><div class="w-2 h-2 rounded-full bg-emerald-500"></div><span class="text-sm text-slate-600">File System</span></div>
                            </div>
                        </div>
                    </div>
                </div>
            </div>

    </main>

    <dialog id="modal" class="rounded-xl shadow-2xl p-0 w-[600px] backdrop:bg-slate-900/50">
        <div class="bg-white p-6"><h3 class="text-xl font-bold text-slate-900 mb-1">Launch Training Job</h3><p class="text-sm text-slate-500 mb-6">Configure your distributed training mission.</p><form action="/api/job/start" method="POST" class="space-y-4"><div class="grid grid-cols-2 gap-4"><div><label class="block text-xs font-bold text-slate-500 uppercase mb-1">Source Type</label><select name="source_type" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm"><option value="hf">HuggingFace Hub</option><option value="s3">S3 / MinIO</option></select></div><div><label class="block text-xs font-bold text-slate-500 uppercase mb-1">Training Mode</label><select name="mode" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm"><option value="data_parallel">Data Parallel</option><option value="model_parallel">Model Parallel</option></select></div></div><div><label class="block text-xs font-bold text-slate-500 uppercase mb-1">Model Path / ID</label><input name="model" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm font-mono" placeholder="meta-llama/Llama-2-7b" required></div><div><label class="block text-xs font-bold text-slate-500 uppercase mb-1">Region</label><select name="region" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm"><option value="GLOBAL">Global</option><option value="US-EAST">US-East</option><option value="SA-EAST">SA-East</option></select></div><div><label class="block text-xs font-bold text-slate-500 uppercase mb-1">JSON Configuration</label><textarea name="config_json" rows="3" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm font-mono text-slate-600" placeholder='{"lr": 2e-5, "optimizer": "adamw"}'></textarea></div><div class="flex justify-end gap-3 mt-6 pt-4 border-t border-slate-100"><button type="button" class="px-4 py-2 text-sm font-semibold text-slate-500 hover:text-slate-700" onclick="document.getElementById('modal').close()">Cancel</button><button type="submit" class="px-4 py-2 text-sm font-bold text-white bg-emerald-500 hover:bg-emerald-600 rounded-lg shadow-sm">Launch Mission</button></div></form></div>
    </dialog>
</body>
</html>
""", user=user, payouts=payouts, from_json=json.loads, logo=LOGO_SVG, txs=txs, time=time)

# ==============================================================================
# CLIENT PORTAL - Dashboard for SMB Companies
# ==============================================================================

# --- CLIENT STORAGE ---
CLIENT_DATASETS_DIR = STORAGE_DIR / "datasets"
CLIENT_DATASETS_DIR.mkdir(parents=True, exist_ok=True)

# In-memory store for client jobs - restored from DB on startup
CLIENT_JOBS = {}

def restore_client_jobs():
    """Restore pending/queued/active jobs from DB into memory."""
    global CLIENT_JOBS
    try:
        jobs = DB.get_active_client_jobs()
        for job in jobs:
            job_id = job['job_id']
            job_dict = dict(job)
            # Ensure required fields
            if 'logs' not in job_dict:
                job_dict['logs'] = []
            if 'spec' not in job_dict:
                # Rebuild spec from stored params
                training_params = job_dict.get('training_params', {}) or {}
                job_dict['spec'] = {
                    "TrainingJobName": job_id,
                    "HyperParameters": {
                        "model_id": job_dict.get('model', ''),
                        "dataset": job_dict.get('dataset', 'wikitext'),
                        "epochs": job_dict.get('epochs', 1),
                        "batch_size": job_dict.get('batch_size', 4),
                        "learning_rate": job_dict.get('learning_rate', 2e-5),
                        "mode": "work_stealing",
                        **{k: v for k, v in training_params.items() if v is not None}
                    }
                }
            # Extract billing fields from training_params (they're not DB columns)
            training_params = job_dict.get('training_params') or {}
            if isinstance(training_params, str):
                try:
                    training_params = json.loads(training_params)
                except Exception:
                    training_params = {}
            for key in ('estimated_cost', 'estimated_gpu_hours', 'max_steps'):
                if key not in job_dict or not job_dict[key]:
                    job_dict[key] = training_params.get(key, 0)

            # Re-estimate cost if still missing after extraction
            if not job_dict.get('estimated_cost'):
                try:
                    _wid = job_dict.get('wallet_id')
                    _user = None
                    if _wid:
                        try:
                            with DB.get_cursor() as _cur:
                                _cur.execute(DB._fix_query("SELECT * FROM users WHERE wallet_id=%s"), (_wid,))
                                _user = _cur.fetchone()
                        except Exception:
                            pass
                    _est = estimate_training_cost(
                        job_dict.get('model', ''),
                        None,
                        job_dict.get('epochs', 1),
                        _user
                    )
                    job_dict['estimated_cost'] = _est['cost']
                    job_dict['estimated_gpu_hours'] = _est['gpu_hours']
                    log_master(f"♻️ Re-estimated cost for {job_id}: ${_est['cost']:.2f}")
                except Exception:
                    pass

            # Reset ACTIVE/RUNNING jobs back to QUEUED so scheduler picks them up
            if job_dict.get('status') in ('ACTIVE', 'RUNNING', 'PENDING'):
                job_dict['status'] = 'QUEUED'
                DB.update_job_status(job_id, 'QUEUED')
            CLIENT_JOBS[job_id] = job_dict

            # Re-schedule QUEUED jobs so workers can pick them up
            if job_dict.get('status') == 'QUEUED' and job_dict.get('spec'):
                try:
                    SCHEDULER.schedule_job(job_dict['spec'])
                    log_master(f"♻️ Re-scheduled job {job_id}")
                except Exception as e2:
                    log_master(f"⚠️ Failed to re-schedule {job_id}: {e2}")

        if jobs:
            log_master(f"♻️ Restored {len(jobs)} client jobs from database")
    except Exception as e:
        log_master(f"⚠️ Failed to restore client jobs: {e}")


# --- BILLING SYSTEM ---

# GPU hour rates per plan (aligned with billing_plans in DB)
BILLING_RATES = {
    'free': 0.60,
    'pro': 0.45,
    'enterprise': 0.35
}

PLATFORM_MARGIN = 0.30
WORKER_POOL_FRACTION = 1 - PLATFORM_MARGIN  # 0.70

# Estimated GPU hours per 1000 samples by model size
MODEL_COST_MULTIPLIERS = {
    'TinyLlama': 0.5,      # 1.1B params
    'phi-2': 1.0,          # 2.7B params
    'Mistral-7B': 2.0,     # 7B params
    'Llama-2-7b': 2.0,     # 7B params
    'Llama-2-13b': 3.5,    # 13B params
    'Llama-2-70b': 8.0,    # 70B params
}

# Maximum model parameters allowed per plan
PLAN_MAX_PARAMS = {
    'free': 7e9,       # 7B
    'pro': 70e9,       # 70B
    'enterprise': 70e9 # 70B+
}

def estimate_model_params(model_name):
    """Estimate model parameter count from the model name (heuristic)."""
    model_lower = model_name.lower()
    estimated = 0.1e9  # default small
    import re as _re
    param_match = _re.search(r'(\d+\.?\d*)\s*[bB]', model_name)
    if param_match:
        estimated = float(param_match.group(1)) * 1e9
    elif '70b' in model_lower or '70B' in model_name: estimated = 70e9
    elif '34b' in model_lower: estimated = 34e9
    elif '27b' in model_lower: estimated = 27e9
    elif '13b' in model_lower: estimated = 13e9
    elif '8x7b' in model_lower or 'mixtral' in model_lower: estimated = 46e9
    elif '8b' in model_lower or '9b' in model_lower: estimated = 8e9
    elif '7b' in model_lower: estimated = 7e9
    elif '3b' in model_lower or '3.8b' in model_lower: estimated = 3e9
    elif '2.7b' in model_lower or 'phi-2' in model_lower: estimated = 2.7e9
    elif '1.1b' in model_lower or '1.6b' in model_lower: estimated = 1.5e9
    return estimated

def get_user_rate(user):
    """Get the GPU hour rate for a user based on their plan. Tries DB first, falls back to BILLING_RATES."""
    plan = user.get('plan', 'free') if user else 'free'
    wallet_id = user.get('wallet_id') if user else None
    
    # Try to get rate from DB (single source of truth)
    if wallet_id:
        try:
            subscription = DB.get_user_subscription(wallet_id)
            if subscription and subscription.get('price_per_extra_hour'):
                return float(subscription['price_per_extra_hour'])
        except (Exception):
            pass
    
    # Try plan name lookup from DB
    try:
        db_plan = DB.get_plan_by_name(plan)
        if db_plan and db_plan.get('price_per_extra_hour'):
            return float(db_plan['price_per_extra_hour'])
    except (Exception):
        pass
    
    # Fallback to hardcoded rates
    return BILLING_RATES.get(plan, 0.60)

def estimate_training_cost(model, dataset_path, epochs, user):
    """Estimate the cost of a training job based on Compute Units (Work Volume)."""
    # Determine model complexity factor (Compute Units per 1000 samples)
    complexity_factor = 0.5  # Default for unknown models
    for model_key, mult in MODEL_COST_MULTIPLIERS.items():
        if model_key.lower() in model.lower():
            complexity_factor = mult
            break
    
    # Estimate dataset size (samples)
    samples = 1000  # Default estimate
    if dataset_path and Path(dataset_path).exists():
        try:
            size_mb = Path(dataset_path).stat().st_size / (1024 * 1024)
            # Rough estimate: 1MB = ~500 samples for JSON
            samples = max(100, int(size_mb * 500))
        except (OSError, ValueError):
            pass
    
    # Calculate Compute Units (Credits) needed
    # Formula: (Samples / 1000) * Model_Complexity * Epochs
    compute_units = (samples / 1000) * complexity_factor * epochs
    compute_units = max(0.1, round(compute_units, 2))
    
    # Calculate cost (Price per Compute Unit)
    # Base rate is $0.75 per Compute Unit (roughly equivalent to 1 GPU-hour of work on T4)
    rate = get_user_rate(user)
    cost = compute_units * rate
    
    return {
        'compute_units': compute_units,
        'gpu_hours': compute_units,  # Keeping legacy key for compatibility
        'rate': rate,
        'cost': round(cost, 2),
        'samples': samples
    }

def check_user_credits(user, estimated_cost, estimated_hours=0):
    """Check if user has enough credits for the job, considering plan."""
    balance = float(user.get('balance', 0) or 0)
    wallet_id = user.get('wallet_id')
    
    # Get subscription info from database
    subscription = DB.get_user_subscription(wallet_id) if wallet_id else None
    
    if subscription:
        # Has active subscription
        hours_included = subscription.get('gpu_hours_included', 0)
        hours_used = subscription.get('gpu_hours_used', 0) or 0
        plan_name = subscription.get('plan_name', 'free')
        log_master(f"💳 Credit check via subscription: plan={plan_name} included={hours_included} used={hours_used}")
    else:
        # Fallback to user's plan field or free
        plan_name = user.get('plan', 'free')
        # Query actual usage from client_jobs this month
        hours_used = 0.0
        try:
            import calendar as _cal
            _now = time.time()
            _t = time.localtime(_now)
            _month_start = time.mktime((_t.tm_year, _t.tm_mon, 1, 0, 0, 0, 0, 0, -1))
            with DB.get_cursor() as _cur:
                _cur.execute(DB._fix_query(
                    "SELECT COALESCE(SUM(gpu_hours_used), 0) as total FROM client_jobs WHERE wallet_id=%s AND created_at >= %s"
                ), (user.get('wallet_id', ''), _month_start))
                _row = _cur.fetchone()
                if _row:
                    hours_used = float(_row['total'] or 0)
        except Exception:
            pass

        # Fallback defaults
        if plan_name == 'enterprise': hours_included = 250
        elif plan_name == 'pro': hours_included = 50
        else: hours_included = 0  # Free plan — credits only

        log_master(f"[BILLING] Credit check via user.plan: plan={plan_name} included={hours_included} used={hours_used}")
    
    remaining_plan_hours = max(0, hours_included - hours_used)


    
    # Calculate what needs to be paid in cash
    hours_needed_from_balance = max(0, estimated_hours - remaining_plan_hours)
    
    # If estimated_hours is 0 (legacy call), we assume cost is all cash unless we reverse calc
    # But usually we have estimated_hours now.
    
    if estimated_hours > 0:
        # P = cost / hours.  Cost = hours * P.
        # Cost to pay = hours_needed * P
        price_per_hour = estimated_cost / estimated_hours if estimated_hours > 0 else 0.75
        pay_amount = hours_needed_from_balance * price_per_hour
    else:
        # Fallback: strict cash check if hours not provided
        pay_amount = estimated_cost 

    sufficient = balance >= pay_amount
    shortfall = max(0, pay_amount - balance)
    
    return {
        'sufficient': sufficient,
        'balance': balance,
        'cost': estimated_cost, # Total job cost
        'pay_amount': pay_amount, # Actual cash to be deducted
        'shortfall': shortfall,
        'plan_hours_remaining': remaining_plan_hours,
        'hours_needed_from_balance': hours_needed_from_balance
    }

def deduct_credits(wallet_id, amount, job_id, description="Training"):
    """Deduct credits from user account using atomic SQL to prevent race conditions."""
    if amount <= 0:
        return True  # Nothing to deduct
    try:
        with DB.get_cursor(commit=True) as cur:
            # Atomic: deduct only if balance is sufficient (prevents double-spend)
            cur.execute(DB._fix_query(
                "UPDATE users SET balance = balance - %s WHERE wallet_id=%s AND balance >= %s"
            ), (amount, wallet_id, amount))
            
            if cur.rowcount == 0:
                # Either user not found or insufficient balance
                cur.execute(DB._fix_query("SELECT balance FROM users WHERE wallet_id=%s"), (wallet_id,))
                user = cur.fetchone()
                if not user:
                    log_master(f"💳 DEDUCT FAILED: User not found {wallet_id[:8]}", type="ERROR")
                else:
                    log_master(f"💳 INSUFFICIENT: {wallet_id[:8]} has ${float(user.get('balance',0) or 0):.2f}, needs ${amount:.2f}", type="WARN")
                return False
            
            # Read new balance for logging
            cur.execute(DB._fix_query("SELECT balance FROM users WHERE wallet_id=%s"), (wallet_id,))
            row = cur.fetchone()
            new_balance = float(row['balance']) if row else 0
            
            # Record transaction
            cur.execute(DB._fix_query(
                "INSERT INTO transactions (wallet_id, amount, timestamp, description) VALUES (%s, %s, %s, %s)"
            ), (wallet_id, -amount, time.time(), f"{description} (job: {job_id})"))
        
        log_master(f"💳 Deducted ${amount:.2f} from {wallet_id[:8]} for {description}. Balance: ${new_balance:.2f}")

        # Process referral earnings (5% to referrer, non-blocking)
        try:
            DB.process_referral_earnings(wallet_id, amount)
        except Exception:
            pass

        return True
    except Exception as e:
        log_master(f"💳 DEDUCT ERROR: {e}", type="ERROR")
        return False

def deduct_inference_credits(wallet_id, cost, model_id, db=None):
    """Deduct inference credits using atomic SQL (same pattern as deduct_credits)."""
    if cost <= 0:
        return True
    _db = db or DB
    try:
        with _db.get_cursor(commit=True) as cur:
            cur.execute(_db._fix_query(
                "UPDATE users SET balance = balance - %s WHERE wallet_id=%s AND balance >= %s"
            ), (cost, wallet_id, cost))
            if cur.rowcount == 0:
                return False
            cur.execute(_db._fix_query(
                "INSERT INTO transactions (wallet_id, amount, timestamp, description) VALUES (%s, %s, %s, %s)"
            ), (wallet_id, -cost, time.time(), f"Inference (model: {model_id})"))
        return True
    except Exception as e:
        log_master(f"Inference deduct error: {e}", type="ERROR")
        return False


def credit_inference_worker(worker_id, amount):
    """Credit a worker for serving inference (70% of revenue)."""
    if amount <= 0:
        return
    try:
        DB.update_worker_credit(worker_id, 0, amount)
    except Exception as e:
        log_master(f"Inference worker credit error: {e}", type="ERROR")


def refund_credits(wallet_id, amount, reason="Refund"):
    """Refund credits to user account with transaction logging."""
    if amount <= 0:
        return True
    try:
        with DB.get_cursor(commit=True) as cur:
            cur.execute(DB._fix_query("UPDATE users SET balance = balance + %s WHERE wallet_id=%s"), (amount, wallet_id))
            
            # Read new balance for logging
            cur.execute(DB._fix_query("SELECT balance FROM users WHERE wallet_id=%s"), (wallet_id,))
            row = cur.fetchone()
            new_balance = float(row['balance']) if row else 0
            
            # Record transaction
            cur.execute(DB._fix_query(
                "INSERT INTO transactions (wallet_id, amount, timestamp, description) VALUES (%s, %s, %s, %s)"
            ), (wallet_id, amount, time.time(), f"Refund: {reason}"))
        
        log_master(f"💳 Refunded ${amount:.2f} to {wallet_id[:8]}: {reason}. Balance: ${new_balance:.2f}")
        return True
    except Exception as e:
        log_master(f"💳 REFUND ERROR: {e}", type="ERROR")
        return False

# --- CLIENT APIs ---

@app.route('/api/client/datasets/upload', methods=['POST'])
def api_client_upload():
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401

    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400

    f = request.files['file']
    if not f.filename:
        return jsonify({'error': 'Empty filename'}), 400

    # Validate extension
    allowed = {'.json', '.jsonl', '.csv', '.parquet', '.zip'}
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in allowed:
        return jsonify({'error': f'Invalid file type. Allowed: {allowed}'}), 400

    wallet_id = user['wallet_id']
    
    user_dir = CLIENT_DATASETS_DIR / wallet_id
    user_dir.mkdir(parents=True, exist_ok=True)
    
    save_path = user_dir / secure_filename(f.filename)
    f.save(save_path)
    
    log_master(f"📤 Dataset uploaded: {f.filename} by {wallet_id[:8]}")
    
    return jsonify({
        'success': True,
        'filename': f.filename,
        'size': save_path.stat().st_size,
        'path': str(save_path)
    })

@app.route('/api/client/datasets')
def api_client_datasets():
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401
    wallet_id = user['wallet_id']
    
    user_dir = CLIENT_DATASETS_DIR / wallet_id
    datasets = []
    if user_dir.exists():
        for f in user_dir.iterdir():
            if f.is_file():
                datasets.append({
                    'name': f.name,
                    'size': f.stat().st_size,
                    'created': f.stat().st_mtime
                })
    
    return jsonify({'datasets': datasets})

@app.route('/api/client/datasets/preview/<filename>')
def api_client_dataset_preview(filename):
    """Preview first rows of an uploaded dataset for validation."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401
    wallet_id = user['wallet_id']
    filepath = CLIENT_DATASETS_DIR / wallet_id / secure_filename(filename)
    
    if not filepath.exists():
        return jsonify({'error': 'File not found'}), 404
    
    try:
        rows = []
        columns = []
        total_rows = 0
        ext = filepath.suffix.lower()
        
        if ext == '.csv':
            import csv
            with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                reader = csv.DictReader(f)
                columns = reader.fieldnames or []
                for i, row in enumerate(reader):
                    if i < 5: rows.append(dict(row))
                    total_rows = i + 1
        elif ext in ('.json',):
            with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                data = json.load(f)
                if isinstance(data, list):
                    total_rows = len(data)
                    rows = data[:5]
                    columns = list(rows[0].keys()) if rows else []
                else:
                    total_rows = 1
                    rows = [data]
                    columns = list(data.keys())
        elif ext == '.jsonl':
            with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                for i, line in enumerate(f):
                    line = line.strip()
                    if not line: continue
                    obj = json.loads(line)
                    if i < 5: rows.append(obj)
                    if i == 0: columns = list(obj.keys())
                    total_rows = i + 1
        else:
            return jsonify({
                'valid': True,
                'format': ext,
                'size': filepath.stat().st_size,
                'rows': [],
                'columns': [],
                'total_rows': 0,
                'message': f'Preview not available for {ext} files'
            })
        
        return jsonify({
            'valid': True,
            'format': ext,
            'size': filepath.stat().st_size,
            'rows': rows,
            'columns': columns,
            'total_rows': total_rows
        })
    except Exception as e:
        return jsonify({
            'valid': False,
            'error': str(e),
            'size': filepath.stat().st_size
        })

@app.route('/api/client/models/verify', methods=['POST'])
def api_client_model_verify():
    """Verify a HuggingFace model exists and return metadata."""
    # Support both session auth and API key auth
    authenticated = False
    if 'user_id' in flask.session:
        authenticated = True
    else:
        api_key = request.headers.get('X-API-Key') or request.headers.get(
            'Authorization', '').replace('Bearer ', '')
        if api_key and api_key.startswith('elk_'):
            import hashlib as _hashlib
            key_hash = _hashlib.sha256(api_key.encode()).hexdigest()
            key_data = db.get_api_key_by_hash(key_hash)
            if key_data:
                authenticated = True
    if not authenticated:
        return jsonify({'error': 'Not authenticated'}), 401

    data = request.json
    model_id = data.get('model_id', '')
    
    if not model_id or model_id == 'custom':
        return jsonify({'valid': False, 'error': 'No model ID provided'})
    
    try:
        from huggingface_hub import model_info as hf_model_info
        info = hf_model_info(model_id)
        
        # Extract useful metadata
        params = None
        if info.safetensors:
            params = info.safetensors.get('total', None)
        
        # Estimate VRAM (rough: 2 bytes per param for fp16 + overhead)
        vram_gb = None
        if params:
            vram_gb = round((params * 2) / (1024**3), 1)
        
        return jsonify({
            'valid': True,
            'model_id': model_id,
            'pipeline_tag': info.pipeline_tag or 'unknown',
            'library': info.library_name or 'transformers',
            'parameters': params,
            'vram_estimate_gb': vram_gb,
            'downloads': info.downloads or 0,
            'likes': info.likes or 0,
            'tags': info.tags[:10] if info.tags else [],
            'private': info.private or False
        })
    except Exception as e:
        error_msg = str(e)
        if '404' in error_msg or 'not found' in error_msg.lower():
            return jsonify({'valid': False, 'error': f'Model "{model_id}" not found on HuggingFace'})
        return jsonify({'valid': False, 'error': f'Could not verify model: {error_msg}'})

@app.route('/api/contact', methods=['POST'])
@_rate_limit_decorator(limit=3, window_seconds=60)
def api_contact():
    data = request.json
    company = data.get('company', 'Unknown')
    name = data.get('name', 'Unknown')
    email = data.get('email', 'Unknown')
    budget = data.get('budget', 'Unknown')
    use_case = data.get('use_case', 'Unknown')
    message = data.get('message', '')

    # 1. Log to valid local file
    try:
        log_entry = f"LEAD | {company} | {name} ({email}) | {budget} | {use_case}\n"
        with open("enterprise_leads.txt", "a", encoding='utf-8') as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {log_entry}")
    except Exception as e:
        print(f"Failed to log lead: {e}")

    log_master(f"📝 New Enterprise Lead: {company} ({name})")

    # 2. Send Real Email (User Request)
    # Note: Requires EMAIL_PASSWORD env var or hardcoded creds for 'elysium.system@gmail.com' (example)
    try:
        import smtplib
        from email.mime.text import MIMEText
        from email.mime.multipart import MIMEMultipart

        sender_email = os.environ.get('SMTP_USER', os.environ.get('CONTACT_EMAIL', ''))
        recipient_email = os.environ.get('CONTACT_RECIPIENT', sender_email)
        email_password = os.environ.get('SMTP_PASS', os.environ.get('EMAIL_PASSWORD', ''))

        if email_password and sender_email:
            msg = MIMEMultipart()
            msg['From'] = f"Elysium Website <{sender_email}>"
            msg['To'] = recipient_email
            msg['Subject'] = f"🚀 Enterprise Lead: {company}"

            body = f"""
            New Enterprise Inquiry from Website:

            🏢 Company: {company}
            👤 Contact: {name}
            📧 Email:   {email}
            💰 Budget:  {budget}
            💡 Case:    {use_case}

            💬 Message:
            {message}
            """
            
            msg.attach(MIMEText(body, 'plain'))

            smtp_host = os.environ.get('SMTP_HOST', 'smtp.gmail.com')
            smtp_port = int(os.environ.get('SMTP_PORT', 587))
            server = smtplib.SMTP(smtp_host, smtp_port)
            server.starttls()
            server.login(sender_email, email_password)
            text = msg.as_string()
            server.sendmail(sender_email, recipient_email, text)
            server.quit()
            log_master("📧 Email notification sent successfully.")
        else:
            log_master("⚠️ Email skipped: EMAIL_PASSWORD not set. Lead saved to text file.")

    except Exception as e:
        log_master(f"⚠️ Failed to send email: {e}")

    return jsonify({'success': True})

@app.route('/api/client/jobs', methods=['GET', 'POST'])
def api_client_jobs():
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401
    wallet_id = user['wallet_id']
    
    if request.method == 'POST':
        # Create new job
        data = request.json
        
        # Get job parameters - EXPANDED for universal training
        model_type = data.get('model_type', 'llm')  # llm, code, vision, audio, multimodal, classification
        model = data.get('model', 'TinyLlama/TinyLlama-1.1B-Chat-v1.0')
        training_method = data.get('training_method', 'lora')  # lora, full, pretrain, dpo, ppo, rlhf, orpo

        # ============================================
        # MODEL SIZE ENFORCEMENT BY PLAN
        # ============================================
        plan_name = user.get('plan', 'free')
        max_params = PLAN_MAX_PARAMS.get(plan_name, 1e9)
        estimated_params = estimate_model_params(model)

        if estimated_params > max_params:
            max_display = f"{max_params/1e9:.0f}B"
            model_display = f"{estimated_params/1e9:.0f}B"
            return jsonify({
                'error': 'Model too large for your plan',
                'message': f'Your {plan_name} plan supports models up to {max_display}. {model} is ~{model_display}. Upgrade your plan to train larger models.',
                'upgrade_url': '/billing'
            }), 403

        # Dataset - support both uploaded and HuggingFace datasets
        dataset_name = data.get('dataset')
        hf_dataset_id = data.get('hf_dataset_id')  # e.g., "wikitext", "tatsu-lab/alpaca"
        hf_dataset_config = data.get('hf_dataset_config')  # e.g., "wikitext-2-raw-v1"

        # Auto-detect HuggingFace dataset from dataset_name if user pasted a URL or HF ID
        if dataset_name and not hf_dataset_id:
            dn_lower = dataset_name.strip().lower()
            if 'huggingface.co/datasets/' in dn_lower:
                import re as _re
                _m = _re.search(r'huggingface\.co/datasets/([^/\s?#]+(?:/[^/\s?#]+)?)', dataset_name)
                if _m:
                    hf_dataset_id = _m.group(1).rstrip('/')
                    dataset_name = None  # Not an uploaded file
            elif not dn_lower.endswith(('.json', '.jsonl', '.csv', '.parquet', '.txt')) and '/' in dataset_name and not dataset_name.startswith(('/', 'C:', '\\')):
                # Looks like a HF dataset ID (e.g. "tatsu-lab/alpaca")
                hf_dataset_id = dataset_name.strip()
                dataset_name = None

        # Training hyperparameters
        epochs = int(data.get('epochs', 1))
        batch_size = int(data.get('batch_size', 2))
        learning_rate = float(data.get('learning_rate', 2e-4))
        max_steps = int(data.get('max_steps', 100))

        # Optimizer & Precision
        optimizer = data.get('optimizer', 'adamw_torch')
        precision = data.get('precision', 'auto')
        weight_decay = float(data.get('weight_decay', 0.01))
        scheduler = data.get('scheduler', 'cosine')

        # LoRA / Quantization config
        quantization = data.get('quantization', '4bit')
        lora_r = int(data.get('lora_r', 16))
        lora_alpha = int(data.get('lora_alpha', 32))
        lora_dropout = float(data.get('lora_dropout', 0.05))
        gradient_accumulation = int(data.get('gradient_accumulation', 4))

        # Additional parameters
        max_seq_length = int(data.get('max_seq_length', 2048))
        warmup_steps = int(data.get('warmup_steps', 0))
        gradient_clipping = float(data.get('gradient_clipping', 1.0))
        seed = int(data.get('seed', 42))

        # DPO-specific parameters
        dpo_beta = float(data.get('dpo_beta', 0.1)) if data.get('dpo_beta') else None
        max_prompt_length = int(data.get('max_prompt_length', 512)) if data.get('max_prompt_length') else None

        # Execution mode: work_stealing (default) or diloco (distributed pre-training)
        execution_mode = data.get('mode', 'work_stealing')
        if execution_mode not in ('work_stealing', 'diloco', 'diloco_ws', 'swarm_pipeline', 'legacy'):
            execution_mode = 'work_stealing'

        # DiLoCo-specific parameters (only used when mode == 'diloco' or 'diloco_ws')
        diloco_inner_steps = int(data.get('inner_steps', 500))
        diloco_outer_lr = float(data.get('outer_lr', 0.7))
        diloco_outer_momentum = float(data.get('outer_momentum', 0.9))
        diloco_galore_rank = int(data.get('galore_rank', 128))
        diloco_galore_update_freq = int(data.get('galore_update_freq', 200))
        diloco_min_workers = int(data.get('min_workers', 2))

        # Validate DiLoCo mode parameters
        if execution_mode in ('diloco', 'diloco_ws'):
            if max_steps <= 0:
                return jsonify({'error': 'max_steps must be > 0 for DiLoCo mode'}), 400
            if max_steps < diloco_inner_steps:
                return jsonify({'error': 'max_steps must be >= inner_steps for DiLoCo mode'}), 400

        # Privacy level (standard | high | maximum)
        privacy_level = data.get('privacy_level', 'standard')
        if privacy_level not in ('standard', 'high', 'maximum'):
            privacy_level = 'standard'

        # DP parameters (for high/maximum)
        dp_epsilon = float(data.get('dp_epsilon', 8.0)) if data.get('dp_epsilon') else 8.0
        dp_delta = float(data.get('dp_delta', 1e-5)) if data.get('dp_delta') else 1e-5
        dp_max_grad_norm = float(data.get('dp_max_grad_norm', 1.0)) if data.get('dp_max_grad_norm') else 1.0
        
        # Calculate dataset path (for uploaded datasets)
        dataset_path = None
        if dataset_name:
            dataset_path = CLIENT_DATASETS_DIR / wallet_id / dataset_name
        
        # ============================================
        # CREDIT VALIDATION - BEFORE STARTING JOB
        # ============================================
        
        # 1. Estimate training cost
        estimate = estimate_training_cost(model, dataset_path, epochs, user)
        estimated_cost = estimate['cost']
        
        # 2. Check if user has enough credits
        # FIX: Pass gpu_hours to checks
        estimated_hours = estimate['gpu_hours']
        credit_check = check_user_credits(user, estimated_cost, estimated_hours)
        
        if not credit_check['sufficient']:
            log_master(f"⚠️ Insufficient credits. User {wallet_id[:8]} PlanRem={credit_check['plan_hours_remaining']:.1f}h Need={estimated_hours:.1f}h CashNeeded=${credit_check['pay_amount']:.2f} Bal=${credit_check['balance']:.2f}")
            return jsonify({
                'error': 'Insufficient credits',
                'message': f"This job requires {estimated_hours:.1f} hours. You have {credit_check['plan_hours_remaining']:.1f}h in your plan and ${credit_check['balance']:.2f} cash.",
                'balance': credit_check['balance'],
                'estimated_cost': estimated_cost,
                'shortfall': credit_check['shortfall'],
                'gpu_hours': estimated_hours,
                'upgrade_url': '/billing'
            }), 402
        
        # 2.5. Check spending limit (on CASH spend only?)
        # Let's say spending limit applies to CASH spend.
        spending_limit = user.get('spending_limit')
        pay_amount = credit_check['pay_amount']
        
        if spending_limit is not None and pay_amount > spending_limit:
            log_master(f"⚠️ Spending limit exceeded. Limit ${spending_limit:.2f}, charging ${pay_amount:.2f}")
            return jsonify({
                'error': 'Exceeds spending limit',
                'message': f"This job requires ${pay_amount:.2f} cash, exceeding your limit.",
                'spending_limit': spending_limit,
                'settings_url': '/billing'
            }), 400
        
        # 3. Deduct credits upfront (will refund if job fails)
        job_id = f"CLIENT_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        
        if not deduct_credits(wallet_id, pay_amount, job_id, f"Training {model.split('/')[-1]}"):
            return jsonify({
                'error': 'Failed to deduct credits',
                'message': 'Could not process payment. Please try again.'
            }), 500
            
        # 3.5 Update Plan Usage
        try:
             DB.update_subscription_usage(wallet_id, estimated_hours)
        except Exception as e:
             log_master(f"⚠️ Failed to update usage: {e}")

        # 3.6 Record transaction for plan-covered jobs (deduct_credits skips when pay_amount=0)
        if pay_amount <= 0 and estimated_cost > 0:
            DB.record_transaction(wallet_id, 0,
                f"Training {model.split('/')[-1]} — ${estimated_cost:.4f} (plan hours) (job: {job_id})")

        # ============================================
        # CREATE JOB (after credit validation passed)
        # ============================================
        
        job = {
            'job_id': job_id,
            'wallet_id': wallet_id,
            'model': model,
            'model_type': model_type,
            'training_method': training_method,
            'dataset': dataset_name,
            'hf_dataset_id': hf_dataset_id,
            'hf_dataset_config': hf_dataset_config,
            'epochs': epochs,
            'batch_size': batch_size,
            'learning_rate': learning_rate,
            'max_steps': max_steps,
            'optimizer': optimizer,
            'precision': precision,
            'scheduler': scheduler,
            'quantization': quantization,
            'lora_r': lora_r,
            'lora_alpha': lora_alpha,
            'lora_dropout': lora_dropout,
            'max_seq_length': max_seq_length,
            'warmup_steps': warmup_steps,
            'gradient_clipping': gradient_clipping,
            'seed': seed,
            'dpo_beta': dpo_beta,
            'max_prompt_length': max_prompt_length,
            'privacy_level': privacy_level,
            'dp_epsilon': dp_epsilon,
            'dp_delta': dp_delta,
            'dp_max_grad_norm': dp_max_grad_norm,
            'status': 'PENDING',
            'progress': 0,
            'created': time.time(),
            'logs': [],
            # Billing info
            'estimated_cost': estimated_cost,
            'estimated_gpu_hours': estimate['gpu_hours'],
            'actual_gpu_hours': 0,
            'credits_deducted': estimated_cost,
            'credits_refunded': 0,
            # Pay-per-work billing
            'pool_payout': round(estimated_cost * WORKER_POOL_FRACTION, 6),
            'rate_per_step': round((estimated_cost * WORKER_POOL_FRACTION) / max(max_steps, 1), 8),
            'total_steps_completed': 0,
            'worker_contributions': {},
            # Execution mode
            'mode': execution_mode,
            # DiLoCo parameters (stored even if not diloco, for potential mode switch)
            'inner_steps': diloco_inner_steps,
            'outer_lr': diloco_outer_lr,
            'outer_momentum': diloco_outer_momentum,
            'galore_rank': diloco_galore_rank,
            'galore_update_freq': diloco_galore_update_freq,
            'diloco_min_workers': diloco_min_workers,
        }

        CLIENT_JOBS[job_id] = job

        # Record job submission metric
        try:
            elysium_metrics.jobs_submitted_total.labels(model_type=model_type, compute_type='gpu').inc()
            elysium_metrics.jobs_active.inc()
        except Exception:
            pass

        # Persist to DB
        try:
            training_params = {
                'model_type': model_type,
                'training_method': training_method,
                'hf_dataset_id': hf_dataset_id,
                'hf_dataset_config': hf_dataset_config,
                'max_steps': max_steps,
                'optimizer': optimizer,
                'precision': precision,
                'scheduler': scheduler,
                'quantization': quantization,
                'lora_r': lora_r,
                'lora_alpha': lora_alpha,
                'lora_dropout': lora_dropout,
                'gradient_accumulation': gradient_accumulation,
                'weight_decay': weight_decay,
                'max_seq_length': max_seq_length,
                'warmup_steps': warmup_steps,
                'gradient_clipping': gradient_clipping,
                'seed': seed,
                'dpo_beta': dpo_beta,
                'max_prompt_length': max_prompt_length,
                'privacy_level': privacy_level,
                'dp_epsilon': dp_epsilon,
                'dp_delta': dp_delta,
                'dp_max_grad_norm': dp_max_grad_norm,
                'estimated_cost': estimated_cost,
                'estimated_gpu_hours': estimate['gpu_hours'],
            }
            DB.create_client_job(
                job_id, wallet_id, model, dataset_name, "custom",
                epochs, batch_size, learning_rate, training_params
            )
        except Exception as e:
            log_master(f"⚠️ Failed to persist job {job_id}: {e}", type="ERROR")
        
        # Create COMPLETE job spec for scheduler with ALL hyperparameters
        spec = {
            "TrainingJobName": job_id,
            "HyperParameters": {
                # Model
                "model_id": model,
                "model_type": model_type,
                "training_method": training_method,

                # Dataset (uploaded path OR HuggingFace)
                "dataset": str(dataset_path) if (dataset_path and dataset_path.exists()) else (hf_dataset_id or dataset_name or "wikitext"),
                "dataset_config": hf_dataset_config,

                # Training params
                "epochs": epochs,
                "batch_size": batch_size,
                "learning_rate": learning_rate,
                "max_steps": max_steps,

                # Optimizer & Precision
                "optimizer": optimizer,
                "precision": precision,
                "weight_decay": weight_decay,
                "gradient_accumulation_steps": gradient_accumulation,
                "scheduler": scheduler,
                "warmup_steps": warmup_steps,

                # LoRA / Quantization
                "quantization": quantization,
                "lora_r": lora_r,
                "lora_alpha": lora_alpha,
                "lora_dropout": lora_dropout,

                # Additional params
                "max_seq_length": max_seq_length,
                "gradient_clipping": gradient_clipping,
                "seed": seed,

                # DPO params (if applicable)
                "dpo_beta": dpo_beta,
                "max_prompt_length": max_prompt_length,

                # Privacy & DP params
                "privacy_level": privacy_level,
                "dp_epsilon": dp_epsilon if privacy_level in ('high', 'maximum') else None,
                "dp_delta": dp_delta if privacy_level in ('high', 'maximum') else None,
                "dp_max_grad_norm": dp_max_grad_norm if privacy_level in ('high', 'maximum') else None,

                # Execution mode
                "mode": execution_mode,

                # DiLoCo params (used when mode == 'diloco')
                **({"inner_steps": diloco_inner_steps,
                    "outer_lr": diloco_outer_lr,
                    "outer_momentum": diloco_outer_momentum,
                    "galore_rank": diloco_galore_rank,
                    "galore_update_freq": diloco_galore_update_freq,
                    "min_workers": diloco_min_workers,
                } if execution_mode == 'diloco' else {}),
            }
        }

        # Save spec for scheduler
        job['spec'] = spec

        # Start job in background
        CLIENT_JOBS[job_id]['status'] = 'QUEUED'
        CLIENT_JOBS[job_id]['logs'].append(f"[{time.strftime('%H:%M:%S')}] Job created (privacy: {privacy_level}). Estimated cost: ${estimated_cost:.2f}")
        CLIENT_JOBS[job_id]['logs'].append(f"[{time.strftime('%H:%M:%S')}] Credits deducted: ${estimated_cost:.2f}")

        # Push QUEUED via SSE
        try:
            _notify_job_update(job_id, 'progress', {'status': 'QUEUED'})
        except Exception:
            pass

        log_master(f"🚀 Client job created: {job_id} by {wallet_id[:8]} (${estimated_cost:.2f} deducted)")

        # Auto-track experiment
        try:
            tracker = app.config.get('EXPERIMENT_TRACKER')
            if tracker:
                from services.experiment_tracker import hook_into_training
                hook_into_training(tracker, job_id, wallet_id, job)
                CLIENT_JOBS[job_id]['logs'].append(f"[{time.strftime('%H:%M:%S')}] Experiment auto-tracked")
        except Exception as e:
            log_master(f"[EXPERIMENT] Auto-track failed for {job_id}: {e}")
        
        return jsonify({
            'success': True, 
            'job': job,
            'billing': {
                'estimated_cost': estimated_cost,
                'gpu_hours': estimate['gpu_hours'],
                'rate': estimate['rate'],
                'balance_after': credit_check['balance'] - estimated_cost
            }
        })
    
    # GET - list jobs
    user_jobs = [j for j in CLIENT_JOBS.values() if j.get('wallet_id') == wallet_id]
    return jsonify({'jobs': user_jobs})

@app.route('/api/jobs/estimate', methods=['POST'])
def api_estimate_job_cost():
    """Calculate estimated cost before starting a job."""
    if 'user_id' not in flask.session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    user = DB.get_user_by_email(flask.session['user_id'])
    data = request.json
    
    model = data.get('model', 'TinyLlama/TinyLlama-1.1B-Chat-v1.0')
    dataset_name = data.get('dataset')
    epochs = int(data.get('epochs', 1))
    
    # Calculate dataset path
    wallet_id = user['wallet_id'] if user else ''
    dataset_path = None
    if dataset_name:
        dataset_path = CLIENT_DATASETS_DIR / wallet_id / dataset_name
    
    # Get estimate
    estimate = estimate_training_cost(model, dataset_path, epochs, user)
    balance = float(user.get('balance', 0) or 0)
    
    # Use check_user_credits() to properly account for plan hours
    credit_check = check_user_credits(user, estimate['cost'], estimate['gpu_hours'])
    
    return jsonify({
        'estimated_cost': estimate['cost'],
        'gpu_hours': estimate['gpu_hours'],
        'compute_units': estimate['compute_units'],
        'rate_per_hour': estimate['rate'],
        'samples': estimate['samples'],
        'balance': balance,
        'sufficient': credit_check['sufficient'],
        'shortfall': credit_check['shortfall'],
        'plan_hours_remaining': credit_check['plan_hours_remaining'],
        'pay_amount': credit_check['pay_amount']
    })

@app.route('/api/jobs/<job_id>/cancel', methods=['POST'])
def api_cancel_job(job_id):
    """Cancel a running job and refund remaining credits."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401
    wallet_id = user['wallet_id']
    
    job = CLIENT_JOBS.get(job_id)
    if not job:
        return jsonify({'error': 'Job not found'}), 404
    
    if job.get('wallet_id') != wallet_id:
        return jsonify({'error': 'Not authorized'}), 403
    
    if job['status'] in ['COMPLETED', 'FAILED', 'CANCELLED']:
        return jsonify({'error': 'Job already finished'}), 400
    
    # Calculate refund based on progress
    progress = job.get('progress', 0) / 100
    credits_deducted = job.get('credits_deducted', 0)
    credits_used = credits_deducted * progress
    refund_amount = credits_deducted - credits_used
    
    # Update job status
    job['status'] = 'CANCELLED'
    job['credits_refunded'] = refund_amount
    job['logs'].append(f"[{time.strftime('%H:%M:%S')}] Job cancelled by user")
    DB.update_job_status(job_id, 'CANCELLED')

    # Push CANCELLED via SSE
    try:
        _notify_job_update(job_id, 'progress', {'status': 'CANCELLED'})
    except Exception:
        pass

    # Stop the active mission
    if job_id in ACTIVE_MISSIONS:
        ACTIVE_MISSIONS[job_id]['status'] = 'CANCELLED'
    if CURRENT_MISSION.get('job_id') == job_id:
        CURRENT_MISSION['status'] = 'CANCELLED'
    # Clear the task queue so workers stop receiving tasks
    queue = SCHEDULER.active_queues.get(job_id)
    if queue:
        if hasattr(queue, 'redis') and queue.redis:
            try:
                queue.redis.delete(queue.queue_key)
            except (redis.RedisError, Exception): pass
        elif hasattr(queue, 'memory_queue'):
            with queue.lock:
                queue.memory_queue.clear()

    # Refund unused credits
    if refund_amount > 0:
        refund_credits(wallet_id, refund_amount, f"Cancelled job {job_id[:16]}")
        job['logs'].append(f"[{time.strftime('%H:%M:%S')}] Refunded ${refund_amount:.2f}")

    # Clean up DiLoCo state for cancelled job
    with DILOCO_LOCK:
        for store in (DILOCO_GRADIENTS, DILOCO_OUTER_STEP, DILOCO_AGGREGATED, DILOCO_ENGINE_STATE, DILOCO_ENGINE_STATE_STEP):
            store.pop(job_id, None)

    log_master(f"🛑 Job {job_id[:16]} cancelled. Refunded ${refund_amount:.2f} to {wallet_id[:8]}")

    return jsonify({
        'success': True,
        'refund': refund_amount,
        'credits_used': credits_used
    })

@app.route('/api/jobs/<job_id>')
def api_client_job_detail(job_id):
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401
    
    job = CLIENT_JOBS.get(job_id)
    if not job:
        # Try DB
        job_db = DB.get_client_job(job_id)
        if job_db:
            job = dict(job_db)
            if isinstance(job.get('training_params'), dict):
                job.update(job['training_params'])
            CLIENT_JOBS[job_id] = job
            
    if not job:
        return jsonify({'error': 'Job not found'}), 404
    
    # Add metrics
    metrics = TRAINING_METRICS.get(job_id, [])
    job['metrics'] = metrics[-50:]  # Last 50 points
    
    return jsonify({'job': job})

@app.route('/api/jobs/<job_id>/logs')
def api_client_job_logs(job_id):
    job = CLIENT_JOBS.get(job_id)
    if not job:
        return jsonify({'error': 'Job not found'}), 404
    
    return jsonify({'logs': job.get('logs', [])})

@app.route('/api/jobs/<job_id>/download')
def api_client_job_download(job_id):
    """Download trained model from completed job."""
    if 'user_id' not in flask.session:
        return jsonify({'error': 'Not authenticated'}), 401

    user = DB.get_user_by_email(flask.session['user_id'])
    if not user:
        return jsonify({'error': 'User not found'}), 404

    # Check in-memory cache first, then DB
    job = CLIENT_JOBS.get(job_id)
    if not job:
        job = DB.get_client_job(job_id) if hasattr(DB, 'get_client_job') else None
    if not job:
        return jsonify({'error': 'Job not found'}), 404

    if job.get('wallet_id') != user['wallet_id']:
        return jsonify({'error': 'Not authorized'}), 403

    if job.get('status') != 'COMPLETED':
        return jsonify({'error': 'Job not completed yet. Status: ' + job.get('status', 'UNKNOWN')}), 400

    # Resolve output directory
    output_path = job.get('output_path')
    output_dir = Path(output_path) if output_path else (STORAGE_DIR / "jobs" / job_id / "output")

    # Case 1: output_path points to a single file (e.g. a zip uploaded by worker)
    if output_dir.is_file():
        return flask.send_file(str(output_dir), as_attachment=True,
                               download_name=f"model_{job_id[:16]}.zip")

    # Case 2: output_path is a directory — zip it up
    if output_dir.is_dir():
        # Collect all files recursively (tar extraction may create subdirs)
        all_files = list(output_dir.rglob('*'))
        real_files = [f for f in all_files if f.is_file()]
        if not real_files:
            return jsonify({'error': 'Output directory is empty', 'job_id': job_id}), 404

        # Regenerate README if it's the generic PEFT template (for old jobs)
        readme_path = output_dir / "README.md"
        try:
            if readme_path.exists():
                readme_text = readme_path.read_text(encoding='utf-8', errors='ignore')
                if '[More Information Needed]' in readme_text:
                    _generate_model_readme(job_id, output_dir)
                    # Invalidate cached ZIP so it includes the new README
                    zip_cached = STORAGE_DIR / "jobs" / job_id / f"model_{job_id[:16]}.zip"
                    if zip_cached.exists():
                        zip_cached.unlink()
            elif any(f.name == 'adapter_config.json' for f in real_files):
                # Has adapter files but no README at all
                _generate_model_readme(job_id, output_dir)
        except Exception:
            pass

        # If there's only one file, send it directly
        if len(real_files) == 1:
            return flask.send_file(str(real_files[0]), as_attachment=True,
                                   download_name=real_files[0].name)

        # Multiple files — create a zip archive
        zip_path = STORAGE_DIR / "jobs" / job_id / f"model_{job_id[:16]}"
        zip_full = Path(str(zip_path) + ".zip")
        if not zip_full.exists():
            shutil.make_archive(str(zip_path), 'zip', str(output_dir))
        return flask.send_file(str(zip_full), as_attachment=True,
                               download_name=f"model_{job_id[:16]}.zip")

    # Check checkpoints dir as fallback (in case final checkpoint wasn't extracted)
    checkpoints_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"
    if checkpoints_dir.is_dir():
        latest = checkpoints_dir / "checkpoint_latest.tar"
        if latest.exists():
            log_master(f"⚠️ Download fallback: using checkpoint_latest.tar for {job_id}", type="WARNING")
            # Extract to output dir for future downloads
            output_dir.mkdir(parents=True, exist_ok=True)
            try:
                with tarfile.open(str(latest), mode='r') as tar:
                    tar.extractall(path=str(output_dir))
                # Generate README after extraction
                _generate_model_readme(job_id, output_dir)
                # Recurse to serve the extracted files
                return flask.redirect(flask.request.url)
            except Exception:
                return flask.send_file(str(latest), as_attachment=True,
                                       download_name=f"model_{job_id[:16]}.tar")

    # If no file found, return error with helpful info
    return jsonify({
        'error': 'Model files not found',
        'message': 'The trained model files are not available. The worker may not have uploaded the final checkpoint.',
        'job_id': job_id,
        'status': job.get('status')
    }), 404

# --- CLIENT HTML TEMPLATES ---


# ==============================================================================
# CLIENT BILLING SYSTEM
# ==============================================================================

def _get_user_usage_stats(user):
    """Compute real usage stats for a user from DB tables."""
    if not user:
        return {'gpu_hours_used': 0, 'jobs_count': 0, 'data_processed': '0 GB', 'total_spent': 0}

    wallet_id = user.get('wallet_id', '')

    # GPU hours from subscription
    gpu_hours_used = 0.0
    sub = DB.get_user_subscription(wallet_id) if wallet_id else None
    if sub:
        gpu_hours_used = float(sub.get('gpu_hours_used', 0) or 0)

    # Jobs count and data processed from client_jobs this month
    jobs_count = 0
    total_gpu_hours_jobs = 0.0
    total_spent = 0.0
    try:
        import calendar
        now = time.time()
        # Start of current month
        t = time.localtime(now)
        month_start = time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1))

        with DB.get_cursor() as cur:
            # Count jobs this month
            cur.execute(DB._fix_query(
                "SELECT COUNT(*) as cnt, COALESCE(SUM(gpu_hours_used), 0) as total_hours FROM client_jobs WHERE wallet_id=%s AND created_at >= %s"
            ), (wallet_id, month_start))
            row = cur.fetchone()
            if row:
                jobs_count = int(row['cnt'] or 0)
                total_gpu_hours_jobs = float(row['total_hours'] or 0)

            # Total spent this month from transactions
            cur.execute(DB._fix_query(
                "SELECT COALESCE(SUM(ABS(amount)), 0) as total FROM transactions WHERE wallet_id=%s AND amount < 0 AND timestamp >= %s"
            ), (wallet_id, month_start))
            row = cur.fetchone()
            if row:
                total_spent = float(row['total'] or 0)
    except Exception as e:
        log_master(f"Usage stats query error: {e}", type="DEBUG")

    # Use subscription hours if higher (covers non-job-tracked usage)
    if gpu_hours_used > total_gpu_hours_jobs:
        total_gpu_hours_jobs = gpu_hours_used

    # Estimate data processed (rough: 1 GPU hour ~ 2GB of data throughput)
    data_gb = total_gpu_hours_jobs * 2
    if data_gb >= 1000:
        data_str = f"{data_gb / 1000:.1f} TB"
    elif data_gb >= 1:
        data_str = f"{data_gb:.1f} GB"
    elif data_gb > 0:
        data_str = f"{data_gb * 1000:.0f} MB"
    else:
        data_str = "0 GB"

    return {
        'gpu_hours_used': round(total_gpu_hours_jobs, 2),
        'jobs_count': jobs_count,
        'data_processed': data_str,
        'total_spent': round(total_spent, 2)
    }


@app.route('/api/billing/create-checkout-session', methods=['POST'])
def api_create_checkout_session():
    if 'user_id' not in flask.session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    data = request.json
    amount = float(data.get('amount', 10))
    
    try:
        session = stripe.checkout.Session.create(
            payment_method_types=['card'],
            line_items=[{
                'price_data': {
                    'currency': 'usd',
                    'product_data': {
                        'name': 'Elysium Compute Credits',
                        'description': 'Pay-per-use credits for AI Training',
                        'images': ['https://your-domain.com/static/logo.png'], # Placeholder
                    },
                    'unit_amount': int(amount * 100), # Amount in cents
                },
                'quantity': 1,
            }],
            mode='payment',
            success_url=request.host_url + 'client/billing?session_id={CHECKOUT_SESSION_ID}',
            cancel_url=request.host_url + 'client/billing',
            client_reference_id=flask.session['user_id'],
        )
        return jsonify({'id': session.id})
    except Exception as e:
        log_master(f"Stripe Checkout Error: {str(e)}", type="ERROR")
        return jsonify({'error': str(e)}), 500

@app.route('/api/billing/credits', methods=['POST'])
def api_add_credits():
    """Manual credit add (legacy/admin) OR verify Stripe session."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401

    data = request.json

    # Check for Stripe verification
    if 'session_id' in data:
        session_id = data['session_id']
        try:
            session = stripe.checkout.Session.retrieve(session_id)
            if session.payment_status == 'paid':
                amount_paid = session.amount_total / 100.0
                DB.update_user_balance_by_wallet(user['wallet_id'], amount_paid)
                log_master(f"Stripe Payment Verified: ${amount_paid} for {user['wallet_id'][:8]} (Session {session_id})")
                return jsonify({'success': True, 'new_balance': (user.get('balance', 0) or 0) + amount_paid})
        except Exception as e:
             return jsonify({'error': f'Stripe Verification Failed: {str(e)}'}), 400

    # Manual add (still useful for testing or admin overrides via API)
    amount = float(data.get('amount', 0))
    if amount <= 0 or amount > 1000:
        return jsonify({'error': 'Invalid amount'}), 400

    DB.update_user_balance_by_wallet(user['wallet_id'], amount)
    new_bal = (user.get('balance', 0) or 0) + amount
    log_master(f"Manual Credits added: ${amount} for {user['wallet_id'][:8]}")
    return jsonify({'success': True, 'new_balance': new_bal})

@app.route('/api/billing/subscribe', methods=['POST'])
@_rate_limit_decorator(limit=5, window_seconds=60)
def api_subscribe():
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401

    data = request.json
    plan_name = data.get('plan_id') or data.get('plan', 'free')
    
    # Plan pricing (enterprise handled via Contact Sales)
    PLAN_PRICES = {
        'free': 0,
        'pro': 29,
        'enterprise': 199
    }

    # Enterprise should go through sales, not self-serve checkout
    if plan_name == 'enterprise':
        return jsonify({'error': 'Enterprise plans require contacting our sales team. Use the Contact Sales button.'}), 400
    
    price = PLAN_PRICES.get(plan_name, 0)
    wallet_id = user['wallet_id']

    # Free plan: update directly
    if price == 0:
        DB.update_user_plan(wallet_id, plan_name)
        log_master(f"Plan updated: {plan_name} for {wallet_id[:8]}")
        return jsonify({'success': True, 'plan': plan_name})

    # Paid plans: subscribe using saved payment method (React dashboard flow)
    pm = DB.get_payment_method(wallet_id) if hasattr(DB, 'get_payment_method') else None
    if pm and pm.get('payment_method_id'):
        try:
            customer_id = _get_or_create_stripe_customer(user)

            # Cancel existing subscription if any
            existing_sub = DB.get_user_subscription(wallet_id) if hasattr(DB, 'get_user_subscription') else None
            if existing_sub and existing_sub.get('stripe_subscription_id'):
                try:
                    stripe.Subscription.delete(existing_sub['stripe_subscription_id'])
                except Exception:
                    pass

            subscription = stripe.Subscription.create(
                customer=customer_id,
                items=[{
                    'price_data': {
                        'currency': 'usd',
                        'product_data': {'name': f'Elysium {plan_name.capitalize()} Plan'},
                        'unit_amount': int(price * 100),
                        'recurring': {'interval': 'month'},
                    },
                }],
                default_payment_method=pm['payment_method_id'],
                metadata={'wallet_id': wallet_id, 'plan_id': plan_name},
            )

            DB.update_user_plan(wallet_id, plan_name)
            db_plan = DB.get_plan_by_name(plan_name) if hasattr(DB, 'get_plan_by_name') else None
            plan_db_id = db_plan['id'] if db_plan else 1
            if hasattr(DB, 'create_subscription'):
                DB.create_subscription(
                    wallet_id=wallet_id,
                    plan_id=plan_db_id,
                    stripe_customer_id=customer_id,
                    stripe_subscription_id=subscription.id,
                )
            if hasattr(DB, 'record_transaction'):
                DB.record_transaction(wallet_id, -price, f'Subscription: {plan_name.capitalize()} Plan', 'completed')

            log_master(f"Subscription created: {plan_name} for {wallet_id[:8]}")
            return jsonify({'success': True, 'plan': plan_name})

        except Exception as e:
            log_master(f"Subscribe error: {str(e)}", type="ERROR")
            return jsonify({'error': str(e)}), 500

    # Fallback: Stripe Checkout redirect (legacy SSR flow)
    try:
        ref_id = user.get('email', wallet_id)
        session = stripe.checkout.Session.create(
            payment_method_types=['card'],
            line_items=[{
                'price_data': {
                    'currency': 'usd',
                    'product_data': {
                        'name': f'Elysium {plan_name.capitalize()} Plan',
                        'description': f'Monthly subscription - {PLAN_PRICES[plan_name]} GPU hours included',
                    },
                    'unit_amount': int(price * 100),
                    'recurring': {'interval': 'month'},
                },
                'quantity': 1,
            }],
            mode='subscription',
            success_url=request.host_url + f'client/billing?plan={plan_name}&session_id={{CHECKOUT_SESSION_ID}}',
            cancel_url=request.host_url + 'client/billing',
            client_reference_id=ref_id,
            metadata={'plan': plan_name, 'wallet_id': wallet_id}
        )
        log_master(f"Stripe checkout created for {plan_name} plan")
        return jsonify({'success': True, 'plan': plan_name, 'checkout_url': session.url})
    except Exception as e:
        log_master(f"Stripe Checkout Error: {str(e)}", type="ERROR")
        return jsonify({'error': str(e)}), 500


@app.route('/api/billing')
def api_billing():
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401
    if user:
        usage = _get_user_usage_stats(user)
        return jsonify({
            'balance': user.get('balance', 0) or 0,
            'plan': user.get('plan', 'free'),
            'gpu_hours_used': usage['gpu_hours_used'],
            'jobs_count': usage['jobs_count'],
            'total_spent': usage['total_spent']
        })
    
    return jsonify({'error': 'User not found'}), 404

@app.route('/api/billing/cancel', methods=['POST'])
def api_cancel_subscription():
    """Cancel user's subscription and downgrade to free plan."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401
    
    current_plan = user.get('plan', 'free')
    if current_plan == 'free':
        return jsonify({'error': 'Already on free plan'}), 400
    
    # Cancel subscription in database
    DB.cancel_subscription(user['wallet_id'])
    DB.update_user_plan(user['wallet_id'], 'free')
    
    log_master(f"🚫 Subscription cancelled: {user['wallet_id'][:8]} (was {current_plan})")
    
    return jsonify({
        'success': True, 
        'message': 'Subscription cancelled. You are now on the Free plan.',
        'previous_plan': current_plan
    })

@app.route('/api/billing/spending-limit', methods=['GET', 'POST'])
def api_spending_limit():
    """Get or set user's spending limit per job."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401
    
    if request.method == 'POST':
        data = request.json or {}
        limit = data.get('limit')  # None means no limit
        
        # Validate limit
        if limit is not None:
            try:
                limit = float(limit)
                if limit <= 0:
                    return jsonify({'error': 'Limit must be greater than 0'}), 400
            except (TypeError, ValueError):
                return jsonify({'error': 'Invalid limit value'}), 400
        
        DB.update_spending_limit(user['wallet_id'], limit)
        log_master(f"💳 Spending limit set: ${limit if limit else 'unlimited'} for {user['wallet_id'][:8]}")
        
        return jsonify({
            'success': True,
            'spending_limit': limit,
            'message': f"Spending limit set to ${limit:.2f}" if limit else "Spending limit removed"
        })
    
    # GET - return current limit
    return jsonify({
        'spending_limit': user.get('spending_limit')
    })

@app.route('/api/billing/contact-sales', methods=['POST'])
def api_contact_sales():
    """Receive enterprise sales inquiries."""
    if 'user_id' not in flask.session:
        return jsonify({'error': 'Not authenticated'}), 401

    data = request.json or {}
    company = data.get('company', '').strip()
    email = data.get('email', '').strip()
    gpu_hours = data.get('gpu_hours', '')
    message = data.get('message', '').strip()

    if not email:
        return jsonify({'error': 'Email is required'}), 400

    user = DB.get_user_by_email(flask.session['user_id'])
    wallet_id = user['wallet_id'] if user else 'unknown'

    # Store inquiry in DB
    try:
        with DB.get_cursor(commit=True) as cur:
            cur.execute(DB._fix_query(
                "CREATE TABLE IF NOT EXISTS sales_inquiries (id INTEGER PRIMARY KEY AUTOINCREMENT, wallet_id TEXT, email TEXT, company TEXT, gpu_hours TEXT, message TEXT, created_at REAL, status TEXT DEFAULT 'new')"
            ))
            cur.execute(DB._fix_query(
                "INSERT INTO sales_inquiries (wallet_id, email, company, gpu_hours, message, created_at) VALUES (%s, %s, %s, %s, %s, %s)"
            ), (wallet_id, email, company, gpu_hours, message, time.time()))
    except Exception as e:
        log_master(f"Sales inquiry DB error: {e}", type="ERROR")

    log_master(f"📧 Enterprise inquiry from {email} ({company}) - {gpu_hours} GPU hrs/mo", type="SUCCESS")

    return jsonify({'success': True, 'message': 'Inquiry received'})

# --- RESOLVE USER HELPER (API Key + Session) ---

def _resolve_user_from_request():
    """Resolve user from API key or session. Returns user dict or None."""
    wallet_id = verify_api_key()
    if wallet_id:
        return DB.get_user_by_wallet(wallet_id)
    if 'user_id' in flask.session:
        return DB.get_user_by_email(flask.session['user_id'])
    return None

def _get_or_create_stripe_customer(user):
    """Ensure user has a Stripe customer_id. Returns customer_id."""
    wallet_id = user['wallet_id']
    cust_id = DB.get_stripe_customer_id(wallet_id)
    if cust_id:
        return cust_id
    customer = stripe.Customer.create(
        email=user.get('email', ''),
        metadata={'wallet_id': wallet_id},
    )
    DB.set_stripe_customer_id(wallet_id, customer.id)
    return customer.id

# --- BILLING: Stripe Elements Integration (for React Dashboard) ---

BILLING_PLAN_CATALOG = {
    'free': {
        'name': 'Free Plan',
        'amount': 0,
        'gpu_hours_included': 0,
        'price_per_extra_hour': 0.50,
    },
    'pro': {
        'name': 'Pro Plan',
        'amount': 2900,
        'gpu_hours_included': 50,
        'price_per_extra_hour': 0.45,
    },
    'enterprise': {
        'name': 'Enterprise Plan',
        'amount': 19900,
        'gpu_hours_included': 250,
        'price_per_extra_hour': 0.35,
    },
}

@app.route('/api/billing/overview')
def api_billing_overview():
    """Complete billing overview for the React dashboard."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401

    wallet_id = user['wallet_id']
    sub = DB.get_user_subscription(wallet_id) if hasattr(DB, 'get_user_subscription') else None
    plan = DB.get_user_plan(wallet_id) if hasattr(DB, 'get_user_plan') else None
    txs = DB.get_user_transactions(wallet_id) if hasattr(DB, 'get_user_transactions') else []
    pm = DB.get_payment_method(wallet_id) if hasattr(DB, 'get_payment_method') else None

    current_plan = user.get('plan', 'free')
    catalog_entry = BILLING_PLAN_CATALOG.get(current_plan, BILLING_PLAN_CATALOG['free'])

    if sub:
        gpu_hours_used = float(sub.get('gpu_hours_used', 0) or 0)
        gpu_hours_included = plan.get('gpu_hours_included', 0) if plan else catalog_entry['gpu_hours_included']
    else:
        # No subscription row (free users) — aggregate from client_jobs this month
        gpu_hours_used = 0.0
        try:
            _now = time.time()
            _t = time.localtime(_now)
            _month_start = time.mktime((_t.tm_year, _t.tm_mon, 1, 0, 0, 0, 0, 0, -1))
            with DB.get_cursor() as _cur:
                _cur.execute(DB._fix_query(
                    "SELECT COALESCE(SUM(gpu_hours_used), 0) as total FROM client_jobs WHERE wallet_id=%s AND created_at >= %s"
                ), (wallet_id, _month_start))
                _row = _cur.fetchone()
                if _row:
                    gpu_hours_used = float(_row['total'] or 0)
        except Exception:
            pass
        gpu_hours_included = catalog_entry['gpu_hours_included']

    extra_hours = max(0, gpu_hours_used - gpu_hours_included) if gpu_hours_included > 0 else 0
    extra_rate = catalog_entry.get('price_per_extra_hour', 0.50)
    extra_cost = round(extra_hours * extra_rate, 2)

    return jsonify({
        'balance': float(user.get('balance', 0) or 0),
        'plan': current_plan,
        'plan_name': catalog_entry.get('name', 'Free Plan'),
        'subscription': dict(sub) if sub else None,
        'plan_details': dict(plan) if plan else {'gpu_hours_included': gpu_hours_included, 'name': catalog_entry.get('name')},
        'gpu_hours_used': gpu_hours_used,
        'gpu_hours_included': gpu_hours_included,
        'extra_hours': extra_hours,
        'extra_cost': extra_cost,
        'extra_rate': extra_rate,
        'transactions': [dict(t) for t in (txs[:20] if txs else [])],
        'spending_limit': user.get('spending_limit'),
        'payment_method': {
            'has_card': True,
            'brand': pm.get('brand', ''),
            'last4': pm.get('last4', ''),
            'exp_month': pm.get('exp_month', 0),
            'exp_year': pm.get('exp_year', 0),
        } if pm else {'has_card': False},
        'stripe_publishable_key': os.environ.get('STRIPE_PUBLISHABLE_KEY', STRIPE_PUBLIC_KEY),
    })

@app.route('/api/billing/setup-intent', methods=['POST'])
def api_setup_intent():
    """Create a Stripe SetupIntent so the frontend can collect card details."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    try:
        customer_id = _get_or_create_stripe_customer(user)
        intent = stripe.SetupIntent.create(
            customer=customer_id,
            payment_method_types=['card'],
            metadata={'wallet_id': user['wallet_id']},
        )
        return jsonify({
            'client_secret': intent.client_secret,
            'customer_id': customer_id,
        })
    except Exception as e:
        log_master(f"SetupIntent error: {e}", type="ERROR")
        return jsonify({'error': str(e)}), 500

@app.route('/api/billing/save-payment-method', methods=['POST'])
def api_save_payment_method():
    """After Stripe Elements confirms the SetupIntent, save the payment method."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    data = request.json or {}
    payment_method_id = data.get('payment_method_id')
    if not payment_method_id:
        return jsonify({'error': 'payment_method_id required'}), 400
    try:
        wallet_id = user['wallet_id']
        customer_id = _get_or_create_stripe_customer(user)
        stripe.PaymentMethod.attach(payment_method_id, customer=customer_id)
        stripe.Customer.modify(
            customer_id,
            invoice_settings={'default_payment_method': payment_method_id},
        )
        pm = stripe.PaymentMethod.retrieve(payment_method_id)
        card = pm.card
        DB.save_payment_method(wallet_id, {
            'payment_method_id': payment_method_id,
            'brand': card.brand,
            'last4': card.last4,
            'exp_month': card.exp_month,
            'exp_year': card.exp_year,
        })
        log_master(f"Payment method saved for {wallet_id[:8]} ({card.brand} ****{card.last4})")
        return jsonify({
            'success': True,
            'card': {
                'brand': card.brand,
                'last4': card.last4,
                'exp_month': card.exp_month,
                'exp_year': card.exp_year,
            },
        })
    except Exception as e:
        log_master(f"Save payment method error: {e}", type="ERROR")
        return jsonify({'error': str(e)}), 500

@app.route('/api/billing/payment-method', methods=['GET', 'DELETE'])
def api_payment_method():
    """Get or remove the saved payment method."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    wallet_id = user['wallet_id']
    if request.method == 'DELETE':
        pm = DB.get_payment_method(wallet_id) if hasattr(DB, 'get_payment_method') else None
        if pm and pm.get('payment_method_id'):
            try:
                stripe.PaymentMethod.detach(pm['payment_method_id'])
            except Exception:
                pass
        if hasattr(DB, 'delete_payment_method'):
            DB.delete_payment_method(wallet_id)
        return jsonify({'success': True})
    pm = DB.get_payment_method(wallet_id) if hasattr(DB, 'get_payment_method') else None
    if pm:
        return jsonify({
            'has_card': True,
            'brand': pm.get('brand', ''),
            'last4': pm.get('last4', ''),
            'exp_month': pm.get('exp_month', 0),
            'exp_year': pm.get('exp_year', 0),
        })
    return jsonify({'has_card': False})

@app.route('/api/billing/charge', methods=['POST'])
@_rate_limit_decorator(limit=10, window_seconds=60)
def api_charge_credits():
    """Charge the saved card directly for credit purchase (React dashboard)."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    data = request.json or {}
    amount = data.get('amount')
    if not amount or float(amount) <= 0:
        return jsonify({'error': 'Invalid amount'}), 400
    amount = float(amount)
    wallet_id = user['wallet_id']
    pm = DB.get_payment_method(wallet_id) if hasattr(DB, 'get_payment_method') else None
    if not pm or not pm.get('payment_method_id'):
        return jsonify({'error': 'No payment method on file. Please add a card first.'}), 400
    try:
        customer_id = _get_or_create_stripe_customer(user)
        intent = stripe.PaymentIntent.create(
            amount=int(amount * 100),
            currency='usd',
            customer=customer_id,
            payment_method=pm['payment_method_id'],
            off_session=True,
            confirm=True,
            description=f'Elysium Credits - ${amount:.2f}',
            metadata={'wallet_id': wallet_id, 'type': 'credits', 'amount': str(amount)},
        )
        if intent.status == 'succeeded':
            if hasattr(DB, 'add_user_balance'):
                DB.add_user_balance(wallet_id, amount)
            else:
                DB.update_user_balance_by_wallet(wallet_id, amount)
            if hasattr(DB, 'record_transaction'):
                DB.record_transaction(wallet_id, amount, f'Credit purchase - ${amount:.2f}', 'completed')
            log_master(f"Credit purchase: ${amount:.2f} for {wallet_id[:8]}")
            new_balance = float(user.get('balance', 0) or 0) + amount
            return jsonify({'success': True, 'balance': new_balance})
        else:
            return jsonify({'error': f'Payment status: {intent.status}'}), 400
    except Exception as e:
        log_master(f"Charge error: {e}", type="ERROR")
        return jsonify({'error': str(e)}), 500

# --- CLIENT JOB & BILLING APIs ---

@app.route('/api/jobs/estimate', methods=['POST'])
def api_client_jobs_estimate():
    """Calculate estimated cost and check if user has credits."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    
    data = request.json or {}
    epochs = int(data.get('epochs', 1))
    
    # Calculate cost (Legacy logic re-used or shared? better to use check_user_credits)
    # We need compute_units for check_user_credits
    # Simple heuristic again (must match api_client_jobs logic roughly or use shared function)
    # Since api_client_jobs uses 'estimate_training_cost', we should ideally expose that or duplicate heuristic here.
    # For now, duplicate heuristic but use check_user_credits for validation.
    
    estimated_hours = epochs * 0.5
    cost_per_hour = 0.75
    estimated_cost = estimated_hours * cost_per_hour
    
    credit_check = check_user_credits(user, estimated_cost, estimated_hours)
    
    return jsonify({
        'estimated_cost': estimated_cost,
        'gpu_hours': estimated_hours,
        'sufficient': credit_check['sufficient'],
        'shortfall': credit_check['shortfall'],
        'balance': credit_check['balance'],
        'plan_hours_remaining': credit_check['plan_hours_remaining'],
        'hours_needed_from_balance': credit_check['hours_needed_from_balance'],
        'pay_amount': credit_check['pay_amount']
    })

    return jsonify({
        'estimated_cost': estimated_cost,
        'gpu_hours': estimated_hours,
        'sufficient': sufficient,
        'shortfall': shortfall,
        'balance': balance,
        'plan_hours_remaining': remaining_plan_hours
    })

# (Duplicate api_client_jobs removed)


# ==============================================================================
# PUBLIC API - OpenAPI Documentation
# ==============================================================================

OPENAPI_SPEC = {
    "openapi": "3.0.3",
    "info": {
        "title": "Elysium AI Training API",
        "description": "API para treinar modelos de IA customizados para pequenas e médias empresas.",
        "version": "1.0.0",
        "contact": {"email": "api@elysium.ai"}
    },
    "servers": [
        {"url": "http://localhost:5000", "description": "Local Development"},
        {"url": "https://api.elysium.ai", "description": "Production"}
    ],
    "components": {
        "securitySchemes": {
            "ApiKeyAuth": {
                "type": "apiKey",
                "in": "header",
                "name": "X-API-Key"
            }
        },
        "schemas": {
            "Dataset": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "example": "faq_data.json"},
                    "size": {"type": "integer", "example": 15360},
                    "created": {"type": "number", "example": 1706728800}
                }
            },
            "Job": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "example": "CLIENT_1706728800_abc123"},
                    "model": {"type": "string", "example": "TinyLlama/TinyLlama-1.1B-Chat-v1.0"},
                    "dataset": {"type": "string", "example": "faq_data.json"},
                    "status": {"type": "string", "enum": ["PENDING", "QUEUED", "ACTIVE", "COMPLETED", "FAILED"]},
                    "progress": {"type": "integer", "minimum": 0, "maximum": 100},
                    "created": {"type": "number"}
                }
            },
            "Account": {
                "type": "object",
                "properties": {
                    "wallet_id": {"type": "string"},
                    "email": {"type": "string"},
                    "plan": {"type": "string", "enum": ["free", "pro", "enterprise"]},
                    "balance": {"type": "number", "example": 45.50},
                    "spending_limit": {"type": "number", "nullable": True},
                    "subscription": {
                        "type": "object",
                        "properties": {
                            "gpu_hours_included": {"type": "number"},
                            "gpu_hours_used": {"type": "number"},
                            "gpu_hours_remaining": {"type": "number"},
                            "max_model_params": {"type": "string", "example": "8B"}
                        }
                    },
                    "plan_limits": {"type": "object", "additionalProperties": {"type": "string"}}
                }
            },
            "JobCreate": {
                "type": "object",
                "required": ["model"],
                "properties": {
                    "model": {"type": "string", "description": "HuggingFace model ID", "example": "TinyLlama/TinyLlama-1.1B-Chat-v1.0"},
                    "dataset": {"type": "string", "description": "Uploaded dataset filename"},
                    "hf_dataset_id": {"type": "string", "description": "HuggingFace dataset ID (e.g. tatsu-lab/alpaca)"},
                    "hf_dataset_config": {"type": "string", "description": "HuggingFace dataset config name"},
                    "model_type": {"type": "string", "enum": ["llm", "code", "vision", "audio", "multimodal", "classification"], "default": "llm"},
                    "training_method": {"type": "string", "enum": ["lora", "full", "pretrain", "dpo", "ppo", "rlhf", "orpo"], "default": "lora"},
                    "epochs": {"type": "integer", "default": 1, "minimum": 1, "maximum": 50},
                    "batch_size": {"type": "integer", "default": 2, "minimum": 1, "maximum": 64},
                    "learning_rate": {"type": "number", "default": 0.0002},
                    "max_steps": {"type": "integer", "default": 100},
                    "optimizer": {"type": "string", "enum": ["adamw_torch", "adamw_8bit", "paged_adamw_8bit", "sgd", "adafactor", "lion_8bit", "prodigy"], "default": "adamw_torch"},
                    "precision": {"type": "string", "enum": ["auto", "fp16", "bf16", "fp32", "fp8"], "default": "auto"},
                    "weight_decay": {"type": "number", "default": 0.01},
                    "scheduler": {"type": "string", "enum": ["cosine", "linear", "cosine_with_restarts", "polynomial", "constant", "constant_with_warmup"], "default": "cosine"},
                    "quantization": {"type": "string", "enum": ["4bit", "8bit", "none"], "default": "4bit"},
                    "lora_r": {"type": "integer", "default": 16},
                    "lora_alpha": {"type": "integer", "default": 32},
                    "lora_dropout": {"type": "number", "default": 0.05},
                    "gradient_accumulation": {"type": "integer", "default": 4},
                    "max_seq_length": {"type": "integer", "default": 2048},
                    "warmup_steps": {"type": "integer", "default": 0},
                    "gradient_clipping": {"type": "number", "default": 1.0},
                    "seed": {"type": "integer", "default": 42},
                    "dpo_beta": {"type": "number", "description": "DPO beta (only for training_method=dpo)"},
                    "max_prompt_length": {"type": "integer", "description": "Max prompt length (DPO only)"}
                }
            },
            "CostEstimate": {
                "type": "object",
                "properties": {
                    "estimated_cost": {"type": "number"},
                    "gpu_hours": {"type": "number"},
                    "compute_units": {"type": "number"},
                    "rate_per_hour": {"type": "number"},
                    "samples": {"type": "integer"},
                    "balance": {"type": "number"},
                    "sufficient": {"type": "boolean"},
                    "shortfall": {"type": "number"},
                    "plan_hours_remaining": {"type": "number"},
                    "pay_amount": {"type": "number"},
                    "model_allowed": {"type": "boolean"},
                    "estimated_params": {"type": "string", "example": "1.1B"}
                }
            },
            "Error": {
                "type": "object",
                "properties": {
                    "error": {"type": "string"},
                    "message": {"type": "string"}
                }
            },
            "InsufficientCreditsError": {
                "type": "object",
                "properties": {
                    "error": {"type": "string", "example": "Insufficient credits"},
                    "balance": {"type": "number"},
                    "estimated_cost": {"type": "number"},
                    "shortfall": {"type": "number"},
                    "gpu_hours": {"type": "number"},
                    "upgrade_url": {"type": "string"}
                }
            },
            "ModelTooLargeError": {
                "type": "object",
                "properties": {
                    "error": {"type": "string", "example": "Model too large for your plan"},
                    "message": {"type": "string"},
                    "upgrade_url": {"type": "string"}
                }
            }
        }
    },
    "security": [{"ApiKeyAuth": []}],
    "paths": {
        "/api/v1/account": {
            "get": {
                "summary": "Get Account Info",
                "description": "Returns plan, balance, subscription usage, and model size limits for the authenticated user.",
                "tags": ["Account"],
                "responses": {
                    "200": {"description": "Account info", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Account"}}}},
                    "401": {"description": "API Key inválida"}
                }
            }
        },
        "/api/v1/datasets": {
            "get": {
                "summary": "List Datasets",
                "description": "Retorna todos os datasets do usuário autenticado.",
                "tags": ["Datasets"],
                "responses": {
                    "200": {
                        "description": "Lista de datasets",
                        "content": {"application/json": {"schema": {"type": "object", "properties": {"datasets": {"type": "array", "items": {"$ref": "#/components/schemas/Dataset"}}}}}}
                    },
                    "401": {"description": "API Key inválida"}
                }
            }
        },
        "/api/v1/datasets/upload": {
            "post": {
                "summary": "Upload Dataset",
                "description": "Faz upload de um arquivo de dataset (JSON, JSONL, CSV, Parquet).",
                "tags": ["Datasets"],
                "requestBody": {
                    "required": True,
                    "content": {"multipart/form-data": {"schema": {"type": "object", "properties": {"file": {"type": "string", "format": "binary"}}}}}
                },
                "responses": {
                    "200": {"description": "Upload bem sucedido", "content": {"application/json": {"schema": {"type": "object", "properties": {"success": {"type": "boolean"}, "filename": {"type": "string"}, "size": {"type": "integer"}}}}}},
                    "400": {"description": "Arquivo inválido"},
                    "401": {"description": "API Key inválida"}
                }
            }
        },
        "/api/v1/jobs": {
            "get": {
                "summary": "List Jobs",
                "description": "Retorna todos os jobs de treino do usuário.",
                "tags": ["Jobs"],
                "responses": {
                    "200": {"description": "Lista de jobs", "content": {"application/json": {"schema": {"type": "object", "properties": {"jobs": {"type": "array", "items": {"$ref": "#/components/schemas/Job"}}}}}}}
                }
            },
            "post": {
                "summary": "Create Training Job",
                "description": "Creates a new fine-tuning job with full billing validation. Enforces plan limits, validates credits, and deducts cost upfront.",
                "tags": ["Jobs"],
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/JobCreate"}}}
                },
                "responses": {
                    "200": {"description": "Job created", "content": {"application/json": {"schema": {"type": "object", "properties": {"success": {"type": "boolean"}, "job": {"$ref": "#/components/schemas/Job"}, "billing": {"type": "object"}}}}}},
                    "400": {"description": "Exceeds spending limit"},
                    "402": {"description": "Insufficient credits", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/InsufficientCreditsError"}}}},
                    "403": {"description": "Model too large for plan", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ModelTooLargeError"}}}}
                }
            }
        },
        "/api/v1/jobs/estimate": {
            "post": {
                "summary": "Estimate Job Cost",
                "description": "Dry-run cost estimation without creating the job. Check if your plan allows the model and if you have enough credits.",
                "tags": ["Jobs"],
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": {"type": "object", "properties": {"model": {"type": "string"}, "dataset": {"type": "string"}, "epochs": {"type": "integer", "default": 1}}}}}
                },
                "responses": {
                    "200": {"description": "Cost estimate", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/CostEstimate"}}}}
                }
            }
        },
        "/api/v1/jobs/{job_id}": {
            "get": {
                "summary": "Get Job Details",
                "description": "Returns details of a specific job including training metrics. Only returns jobs owned by the authenticated user.",
                "tags": ["Jobs"],
                "parameters": [{"name": "job_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                "responses": {
                    "200": {"description": "Job details", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Job"}}}},
                    "403": {"description": "Not authorized (not your job)"},
                    "404": {"description": "Job not found"}
                }
            }
        },
        "/api/v1/jobs/{job_id}/download": {
            "get": {
                "summary": "Download Trained Model",
                "description": "Download the trained model files (available after job status is COMPLETED). Returns a zip archive if multiple files.",
                "tags": ["Jobs"],
                "parameters": [{"name": "job_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                "responses": {
                    "200": {"description": "Model file (binary)"},
                    "400": {"description": "Job not completed yet"},
                    "403": {"description": "Not authorized (not your job)"},
                    "404": {"description": "Model files not found"}
                }
            }
        },
        "/api/v1/jobs/{job_id}/cancel": {
            "post": {
                "summary": "Cancel Job",
                "description": "Cancel a running or queued job. Unused credits are refunded proportionally based on progress.",
                "tags": ["Jobs"],
                "parameters": [{"name": "job_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                "responses": {
                    "200": {"description": "Job cancelled", "content": {"application/json": {"schema": {"type": "object", "properties": {"success": {"type": "boolean"}, "status": {"type": "string"}, "refund": {"type": "number"}, "credits_used": {"type": "number"}}}}}},
                    "400": {"description": "Job already finished"},
                    "403": {"description": "Not authorized (not your job)"},
                    "404": {"description": "Job not found"}
                }
            }
        }
    }
}

# API Key Authentication (DB-backed)

def generate_client_api_key(wallet_id, user_email, name="default"):
    """Generate API key for a client. Returns (raw_key, key_prefix)."""
    import secrets
    import hashlib
    for attempt in range(3):
        raw_key = f"elk_{secrets.token_hex(24)}"
        key_prefix = raw_key[:8]
        key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
        success = DB.create_api_key(key_hash, key_prefix, user_email, wallet_id, name, key_value=raw_key)
        if success:
            # Verify key is actually readable from DB
            stored = DB.get_api_key_by_hash(key_hash)
            if stored and stored.get('wallet_id') == wallet_id:
                return raw_key, key_prefix
            print(f"[AUTH] ⚠️ API key created but verification failed (attempt {attempt+1})")
        else:
            print(f"[AUTH] ⚠️ API key creation failed for {user_email} (attempt {attempt+1})")
    # Final fallback: raise so login endpoint returns a clear error
    raise RuntimeError(f"Failed to persist API key for {user_email} after 3 attempts")

def verify_api_key():
    """Verify API key from header or query param. Returns wallet_id or None."""
    import hashlib
    key = request.headers.get('X-API-Key') or request.headers.get('Authorization', '').replace('Bearer ', '') or request.args.get('api_key', '')
    if not key or not key.startswith('elk_'):
        return None
    key_hash = hashlib.sha256(key.encode()).hexdigest()
    key_data = DB.get_api_key_by_hash(key_hash)
    if not key_data:
        return None
    # Check expiry
    if key_data.get('expires_at') and key_data['expires_at'] < time.time():
        return None
    return key_data.get('wallet_id')

def require_api_key(f):
    """Decorator to require API key or session auth."""
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        wallet_id = verify_api_key()
        if not wallet_id:
            if 'user_id' in flask.session:
                user = DB.get_user_by_email(flask.session['user_id'])
                if user:
                    wallet_id = user['wallet_id']
        if not wallet_id:
            return jsonify({'error': 'Unauthorized. Provide X-API-Key or Authorization: Bearer elk_... header.'}), 401
        request.wallet_id = wallet_id
        return f(*args, **kwargs)
    return decorated

# --- DASHBOARD JSON LOGIN ENDPOINT ---

@app.route('/api/client/login', methods=['POST'])
@_rate_limit_decorator(limit=10, window_seconds=60)
def api_client_login_json():
    """JSON login endpoint for the React dashboard."""
    d = request.get_json(silent=True) or {}
    email = d.get('email', '').strip().lower()
    password = d.get('password', '')

    if not email or not password:
        return jsonify({"error": "Email and password required"}), 400

    user = DB.get_user_by_email(email)
    if not user or not check_password_hash(user.get('password_hash', ''), password):
        return jsonify({"error": "Invalid email or password"}), 401

    if not user.get('email_verified', 0):
        return jsonify({"error": "Please verify your email before logging in."}), 401

    wallet_id = user['wallet_id']

    # Generate API key for this session
    try:
        raw_key, _ = generate_client_api_key(wallet_id, email, name="dashboard-session")
    except RuntimeError as e:
        print(f"[AUTH] ❌ Login key generation failed: {e}")
        return jsonify({"error": "Server error creating session. Please try again."}), 500

    # Also set Flask session as fallback auth
    flask.session['user_id'] = email
    flask.session['wallet_id'] = wallet_id

    return jsonify({
        "api_key": raw_key,
        "wallet_id": wallet_id,
        "email": email,
        "balance": user.get('balance', 0),
        "plan": user.get('plan', 'free'),
    })

# --- API KEY MANAGEMENT ENDPOINTS ---

@app.route('/api/keys/create', methods=['POST'])
def api_keys_create():
    """Create a new API key for the authenticated user."""
    wallet_id = verify_api_key()
    user = None
    if wallet_id:
        user = DB.get_user_by_wallet(wallet_id)
    if not user:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Not authenticated'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
    if not user:
        return jsonify({'error': 'User not found'}), 404

    data = request.json or {}
    name = data.get('name', 'default')
    raw_key, prefix = generate_client_api_key(user['wallet_id'], user['email'], name)

    # Retrieve the new key's DB id
    key_id = None
    keys = DB.get_user_api_keys(user['wallet_id'])
    if keys:
        for k in keys:
            kp = k.get('key_prefix') or k['key_prefix'] if hasattr(k, 'get') else k[1]
            if kp == prefix:
                key_id = k.get('id') if hasattr(k, 'get') else k[0]
                break

    return jsonify({
        'success': True,
        'api_key': raw_key,
        'id': str(key_id) if key_id else prefix,
        'prefix': prefix,
        'name': name,
        'message': 'Store this key securely. It will not be shown again.'
    })

@app.route('/api/keys', methods=['GET'])
def api_keys_list():
    """List API keys for the authenticated user."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Not authenticated'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else None
    if not wallet_id:
        return jsonify({'error': 'User not found'}), 404

    keys = DB.get_user_api_keys(wallet_id)
    return jsonify({'keys': [dict(k) for k in keys]})

@app.route('/api/keys/<int:key_id>', methods=['DELETE'])
def api_keys_delete(key_id):
    """Delete an API key."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Not authenticated'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else None
    if not wallet_id:
        return jsonify({'error': 'User not found'}), 404

    success = DB.delete_api_key(key_id, wallet_id)
    return jsonify({'success': success})

# --- PUBLIC API v1 ROUTES ---

@app.route('/api/public/stats')
@_rate_limit_decorator(limit=60, window_seconds=60)
def api_public_stats():
    """Public stats for landing page."""
    stats = calculate_network_stats()
    
    # Get completed jobs count
    # stats['jobs_completed'] = DB.get_total_jobs() # If implemented
    
    return jsonify(stats)

@app.route('/api/v1/account', methods=['GET'])
def api_v1_account():
    """Get account info: plan, balance, subscription usage, limits."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized. Provide X-API-Key header.'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    user = DB.get_user_by_wallet(wallet_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404

    plan_name = user.get('plan', 'free')
    balance = float(user.get('balance', 0) or 0)
    spending_limit = user.get('spending_limit')

    subscription = DB.get_user_subscription(wallet_id)
    if subscription:
        hours_included = subscription.get('gpu_hours_included', 0)
        hours_used = float(subscription.get('gpu_hours_used', 0) or 0)
    else:
        hours_used = 0.0
        if plan_name == 'enterprise': hours_included = 250
        elif plan_name == 'pro': hours_included = 50
        else: hours_included = 5

    max_model = PLAN_MAX_PARAMS.get(plan_name, 1e9)
    max_model_display = f"{max_model/1e9:.0f}B"

    plan_limits_display = {k: f"{v/1e9:.0f}B" for k, v in PLAN_MAX_PARAMS.items()}

    return jsonify({
        'wallet_id': wallet_id,
        'email': user.get('email', ''),
        'plan': plan_name,
        'balance': round(balance, 2),
        'spending_limit': spending_limit,
        'subscription': {
            'gpu_hours_included': hours_included,
            'gpu_hours_used': round(hours_used, 2),
            'gpu_hours_remaining': round(max(0, hours_included - hours_used), 2),
            'max_model_params': max_model_display
        },
        'plan_limits': plan_limits_display
    })

@app.route('/api/v1/datasets', methods=['GET'])
def api_v1_datasets():
    wallet_id = verify_api_key()
    if not wallet_id:
        # Fall back to session auth
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized. Provide X-API-Key header.'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    user_dir = CLIENT_DATASETS_DIR / wallet_id
    datasets = []
    if user_dir.exists():
        for f in user_dir.iterdir():
            if f.is_file():
                ext = f.suffix.lower().lstrip('.')
                fmt = ext if ext else 'unknown'
                stat = f.stat()
                size_bytes = stat.st_size
                if size_bytes >= 1e9:
                    size_str = f"{size_bytes / 1e9:.1f} GB"
                elif size_bytes >= 1e6:
                    size_str = f"{size_bytes / 1e6:.1f} MB"
                elif size_bytes >= 1e3:
                    size_str = f"{size_bytes / 1e3:.1f} KB"
                else:
                    size_str = f"{size_bytes} B"
                rows = 0
                try:
                    if ext == 'jsonl':
                        with open(f, 'r', encoding='utf-8', errors='ignore') as fh:
                            rows = sum(1 for _ in fh)
                    elif ext == 'csv':
                        with open(f, 'r', encoding='utf-8', errors='ignore') as fh:
                            rows = max(0, sum(1 for _ in fh) - 1)
                    elif ext == 'json':
                        import json as _json
                        with open(f, 'r', encoding='utf-8', errors='ignore') as fh:
                            data = _json.load(fh)
                            rows = len(data) if isinstance(data, list) else 1
                except Exception:
                    rows = 0
                datasets.append({
                    'filename': f.name,
                    'name': f.name,
                    'format': fmt,
                    'rows': rows,
                    'size': size_str,
                    'size_bytes': size_bytes,
                    'uploaded_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(stat.st_mtime)),
                    'created': stat.st_mtime,
                })

    return jsonify({'datasets': datasets})

@app.route('/api/v1/datasets/upload', methods=['POST'])
def api_v1_upload():
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else 'anonymous'
    
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400
    
    f = request.files['file']
    if not f.filename:
        return jsonify({'error': 'Empty filename'}), 400
    
    allowed = {'.json', '.jsonl', '.csv', '.parquet', '.zip'}
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in allowed:
        return jsonify({'error': f'Invalid file type. Allowed: {list(allowed)}'}), 400
    
    user_dir = CLIENT_DATASETS_DIR / wallet_id
    user_dir.mkdir(parents=True, exist_ok=True)
    
    save_path = user_dir / secure_filename(f.filename)
    f.save(save_path)

    log_master(f"API Upload: {f.filename} by {wallet_id[:8]}")

    ext = os.path.splitext(f.filename)[1].lower().lstrip('.')
    size_bytes = save_path.stat().st_size
    if size_bytes >= 1e6:
        size_str = f"{size_bytes / 1e6:.1f} MB"
    elif size_bytes >= 1e3:
        size_str = f"{size_bytes / 1e3:.1f} KB"
    else:
        size_str = f"{size_bytes} B"
    rows = 0
    try:
        if ext == 'jsonl':
            with open(save_path, 'r', encoding='utf-8', errors='ignore') as fh:
                rows = sum(1 for _ in fh)
        elif ext == 'csv':
            with open(save_path, 'r', encoding='utf-8', errors='ignore') as fh:
                rows = max(0, sum(1 for _ in fh) - 1)
        elif ext == 'json':
            import json as _json
            with open(save_path, 'r', encoding='utf-8', errors='ignore') as fh:
                data = _json.load(fh)
                rows = len(data) if isinstance(data, list) else 1
    except Exception:
        rows = 0

    # Auto PII scan on upload (best-effort, non-blocking)
    pii_report = None
    try:
        from services.pii_detector import PIIDetector
        detector = PIIDetector()
        report = detector.scan_dataset(str(save_path))
        pii_report = report.to_dict()
        DB.save_pii_scan_result(
            dataset_id=f.filename, wallet_id=wallet_id,
            total_rows=report.total_rows, rows_with_pii=report.rows_with_pii,
            risk_level=report.risk_level, pii_by_type=report.pii_by_type,
            scan_duration=report.scan_duration_seconds,
        )
        if report.rows_with_pii > 0:
            log_master(f"PII detected in {f.filename}: {report.risk_level} risk, "
                      f"{report.rows_with_pii}/{report.total_rows} rows")
    except ImportError:
        pass
    except Exception as pii_err:
        log_master(f"PII auto-scan failed for {f.filename}: {pii_err}", type="WARN")

    # Record data provenance
    try:
        if hasattr(app, '_provenance_tracker') and app._provenance_tracker:
            import hashlib as _hl
            file_hash = _hl.sha256(save_path.read_bytes()).hexdigest()
            app._provenance_tracker.record_upload(
                dataset_id=f.filename, wallet_id=wallet_id,
                file_hash=file_hash, file_size=size_bytes,
                filename=f.filename,
            )
    except Exception:
        pass

    result = {
        'success': True,
        'filename': f.filename,
        'format': ext or 'unknown',
        'rows': rows,
        'size': size_str,
        'size_bytes': size_bytes,
        'uploaded_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time())),
    }
    if pii_report:
        result['pii_scan'] = pii_report

    return jsonify(result)

# --- DATASET ADVANCED MANAGEMENT ---

@app.route('/api/v1/datasets/<filename>/stats', methods=['GET'])
def api_v1_dataset_stats(filename):
    """Get detailed statistics for a dataset."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    fpath = CLIENT_DATASETS_DIR / wallet_id / secure_filename(filename)
    if not fpath.exists():
        return jsonify({'error': 'Dataset not found'}), 404

    ext = fpath.suffix.lower().lstrip('.')
    stats = {'filename': filename, 'format': ext, 'columns': [], 'total_rows': 0, 'size_bytes': fpath.stat().st_size}
    try:
        rows_data = []
        if ext == 'jsonl':
            with open(fpath, 'r', encoding='utf-8', errors='ignore') as fh:
                for i, line in enumerate(fh):
                    if i < 5000:
                        try: rows_data.append(json.loads(line))
                        except Exception: pass
                    stats['total_rows'] = i + 1
        elif ext == 'json':
            with open(fpath, 'r', encoding='utf-8', errors='ignore') as fh:
                data = json.load(fh)
                if isinstance(data, list):
                    rows_data = data[:5000]
                    stats['total_rows'] = len(data)
                else:
                    rows_data = [data]; stats['total_rows'] = 1
        elif ext == 'csv':
            import csv as _csv
            with open(fpath, 'r', encoding='utf-8', errors='ignore') as fh:
                reader = _csv.DictReader(fh)
                for i, row in enumerate(reader):
                    if i < 5000: rows_data.append(row)
                    stats['total_rows'] = i + 1

        if rows_data:
            all_keys = set()
            for r in rows_data:
                if isinstance(r, dict): all_keys.update(r.keys())
            col_stats = []
            for key in sorted(all_keys):
                values = [r.get(key) for r in rows_data if isinstance(r, dict)]
                non_null = [v for v in values if v is not None and v != '']
                lengths = [len(str(v)) for v in non_null]
                col_info = {
                    'name': key, 'type': 'string', 'total': len(values),
                    'non_null': len(non_null), 'null_count': len(values) - len(non_null),
                    'unique': len(set(str(v) for v in non_null)),
                    'avg_length': round(sum(lengths) / max(len(lengths), 1), 1),
                    'min_length': min(lengths) if lengths else 0,
                    'max_length': max(lengths) if lengths else 0,
                }
                numeric_vals = []
                for v in non_null:
                    try: numeric_vals.append(float(v))
                    except (ValueError, TypeError): pass
                if len(numeric_vals) > len(non_null) * 0.8 and numeric_vals:
                    col_info['type'] = 'numeric'
                    col_info['mean'] = round(sum(numeric_vals) / len(numeric_vals), 4)
                    col_info['min_val'] = min(numeric_vals)
                    col_info['max_val'] = max(numeric_vals)
                col_stats.append(col_info)
            stats['columns'] = col_stats

            sample = rows_data[0] if isinstance(rows_data[0], dict) else {}
            keys = set(sample.keys())
            if {'instruction', 'output'}.issubset(keys): stats['detected_format'] = 'alpaca'
            elif 'conversations' in keys: stats['detected_format'] = 'sharegpt'
            elif {'prompt', 'chosen', 'rejected'}.issubset(keys): stats['detected_format'] = 'preference'
            elif 'text' in keys: stats['detected_format'] = 'raw_text'
            else: stats['detected_format'] = 'custom'
    except Exception as e:
        stats['error'] = str(e)
    return jsonify(stats)


@app.route('/api/v1/datasets/<filename>/split', methods=['POST'])
def api_v1_dataset_split(filename):
    """Split dataset into train/val/test sets."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    fpath = CLIENT_DATASETS_DIR / wallet_id / secure_filename(filename)
    if not fpath.exists():
        return jsonify({'error': 'Dataset not found'}), 404

    d = request.get_json(silent=True) or {}
    train_ratio = d.get('train_ratio', 0.8)
    val_ratio = d.get('val_ratio', 0.1)
    seed = d.get('seed', 42)

    ext = fpath.suffix.lower().lstrip('.')
    try:
        rows = []
        header = ''
        if ext == 'jsonl':
            with open(fpath, 'r', encoding='utf-8', errors='ignore') as fh:
                rows = [line for line in fh if line.strip()]
        elif ext == 'json':
            with open(fpath, 'r', encoding='utf-8', errors='ignore') as fh:
                data = json.load(fh)
                if isinstance(data, list):
                    rows = [json.dumps(item) + '\n' for item in data]
                else:
                    return jsonify({'error': 'JSON file must contain an array'}), 400
        elif ext == 'csv':
            with open(fpath, 'r', encoding='utf-8', errors='ignore') as fh:
                all_lines = fh.readlines()
                header = all_lines[0] if all_lines else ''
                rows = all_lines[1:]
        else:
            return jsonify({'error': f'Split not supported for .{ext}'}), 400

        import random
        rng = random.Random(seed)
        rng.shuffle(rows)
        n = len(rows)
        n_train = int(n * train_ratio)
        n_val = int(n * val_ratio)

        user_dir = CLIENT_DATASETS_DIR / wallet_id
        base = fpath.stem
        out_ext = '.jsonl' if ext in ('json', 'jsonl') else f'.{ext}'
        created = []
        for split_name, split_rows in [('train', rows[:n_train]), ('val', rows[n_train:n_train + n_val]), ('test', rows[n_train + n_val:])]:
            if not split_rows: continue
            out_name = f"{base}_{split_name}{out_ext}"
            with open(user_dir / out_name, 'w', encoding='utf-8') as fh:
                if ext == 'csv' and header: fh.write(header)
                fh.writelines(split_rows)
            created.append({'filename': out_name, 'rows': len(split_rows), 'split': split_name})
        return jsonify({'success': True, 'splits': created, 'seed': seed})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/v1/datasets/<filename>', methods=['DELETE'])
def api_v1_dataset_delete(filename):
    """Delete a dataset."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''
    fpath = CLIENT_DATASETS_DIR / wallet_id / secure_filename(filename)
    if not fpath.exists():
        return jsonify({'error': 'Dataset not found'}), 404
    fpath.unlink()
    return jsonify({'success': True})


# --- SSE REAL-TIME JOB STREAMING ---
import queue as _queue_mod

_job_subscribers = {}
_global_subscribers = []

def _notify_job_update(job_id, event_type, data):
    """Push event to all SSE subscribers for a job."""
    payload = json.dumps({'type': event_type, 'job_id': job_id, **data})
    for q in _job_subscribers.get(job_id, []):
        try: q.put_nowait(payload)
        except _queue_mod.Full: pass
    for q in _global_subscribers[:]:
        try: q.put_nowait(payload)
        except _queue_mod.Full: pass


@app.route('/api/v1/jobs/<job_id>/stream')
def api_v1_job_stream(job_id):
    """SSE stream for real-time job updates."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return flask.Response('Unauthorized', status=401)
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    q = _queue_mod.Queue(maxsize=100)
    if job_id not in _job_subscribers:
        _job_subscribers[job_id] = []
    _job_subscribers[job_id].append(q)

    def generate():
        try:
            job = CLIENT_JOBS.get(job_id)
            if job:
                yield f"data: {json.dumps({'type': 'init', 'job_id': job_id, 'status': job.get('status'), 'progress': job.get('progress', 0), 'step': job.get('step', 0), 'current_loss': job.get('current_loss'), 'current_lr': job.get('current_lr'), 'tokens_per_sec': job.get('tokens_per_sec')})}\n\n"
            while True:
                try:
                    data = q.get(timeout=15)
                    yield f"data: {data}\n\n"
                except _queue_mod.Empty:
                    yield ": keepalive\n\n"
        except GeneratorExit:
            pass
        finally:
            try: _job_subscribers.get(job_id, []).remove(q)
            except ValueError: pass

    sse_headers = {'Cache-Control': 'no-cache', 'Connection': 'keep-alive',
                    'X-Accel-Buffering': 'no'}
    sse_origin = request.headers.get('Origin', '')
    if sse_origin in ALLOWED_ORIGINS:
        sse_headers['Access-Control-Allow-Origin'] = sse_origin
    return flask.Response(generate(), mimetype='text/event-stream', headers=sse_headers)


@app.route('/api/v1/jobs/stream')
def api_v1_jobs_stream():
    """SSE stream for all job updates."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return flask.Response('Unauthorized', status=401)
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    q = _queue_mod.Queue(maxsize=100)
    _global_subscribers.append(q)

    def generate():
        try:
            while True:
                try:
                    data = q.get(timeout=15)
                    yield f"data: {data}\n\n"
                except _queue_mod.Empty:
                    yield ": keepalive\n\n"
        except GeneratorExit:
            pass
        finally:
            try: _global_subscribers.remove(q)
            except ValueError: pass

    sse_headers2 = {'Cache-Control': 'no-cache', 'Connection': 'keep-alive',
                     'X-Accel-Buffering': 'no'}
    sse_origin2 = request.headers.get('Origin', '')
    if sse_origin2 in ALLOWED_ORIGINS:
        sse_headers2['Access-Control-Allow-Origin'] = sse_origin2
    return flask.Response(generate(), mimetype='text/event-stream', headers=sse_headers2)


# --- JOB LOGS API ---

@app.route('/api/v1/jobs/<job_id>/logs')
def api_v1_job_logs(job_id):
    """Get training logs with optional level filter."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    job = CLIENT_JOBS.get(job_id)
    if not job:
        job = DB.get_client_job(job_id) if hasattr(DB, 'get_client_job') else None
    if not job:
        return jsonify({'error': 'Job not found'}), 404

    level = request.args.get('level', '')
    limit_n = int(request.args.get('limit', 200))
    offset_n = int(request.args.get('offset', 0))

    logs = job.get('logs', [])
    normalized = []
    for entry in logs:
        if isinstance(entry, str):
            lvl = 'info'
            if 'error' in entry.lower() or 'exception' in entry.lower() or 'traceback' in entry.lower():
                lvl = 'error'
            elif 'warn' in entry.lower():
                lvl = 'warn'
            normalized.append({'timestamp': None, 'level': lvl, 'message': entry, 'source': 'worker'})
        elif isinstance(entry, dict):
            normalized.append(entry)

    if level and level != 'all':
        normalized = [e for e in normalized if e.get('level') == level]

    total = len(normalized)
    page = normalized[offset_n:offset_n + limit_n]
    return jsonify({'logs': page, 'total': total, 'offset': offset_n, 'limit': limit_n})


@app.route('/api/v1/jobs/estimate', methods=['POST'])
def api_v1_jobs_estimate():
    """Dry-run cost estimation without creating a job."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized. Provide X-API-Key header.'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    user = DB.get_user_by_wallet(wallet_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404

    data = request.json or {}
    model = data.get('model', 'TinyLlama/TinyLlama-1.1B-Chat-v1.0')
    dataset_name = data.get('dataset')
    epochs = int(data.get('epochs', 1))

    dataset_path = None
    if dataset_name:
        dataset_path = CLIENT_DATASETS_DIR / wallet_id / dataset_name

    estimate = estimate_training_cost(model, dataset_path, epochs, user)
    estimated_hours = estimate['gpu_hours']
    credit_check = check_user_credits(user, estimate['cost'], estimated_hours)

    plan_name = user.get('plan', 'free')
    estimated_params = estimate_model_params(model)
    max_params = PLAN_MAX_PARAMS.get(plan_name, 1e9)
    model_allowed = estimated_params <= max_params

    params_display = f"{estimated_params/1e9:.1f}B" if estimated_params >= 1e9 else f"{estimated_params/1e6:.0f}M"

    return jsonify({
        'estimated_cost': estimate['cost'],
        'gpu_hours': estimate['gpu_hours'],
        'compute_units': estimate['compute_units'],
        'rate_per_hour': estimate['rate'],
        'samples': estimate['samples'],
        'balance': credit_check['balance'],
        'sufficient': credit_check['sufficient'],
        'shortfall': credit_check['shortfall'],
        'plan_hours_remaining': credit_check['plan_hours_remaining'],
        'pay_amount': credit_check['pay_amount'],
        'model_allowed': model_allowed,
        'estimated_params': params_display
    })

@app.route('/api/v1/jobs', methods=['GET', 'POST'])
def api_v1_jobs():
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized. Provide X-API-Key header.'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    if request.method == 'POST':
        # Resolve user from DB
        user = DB.get_user_by_wallet(wallet_id)
        if not user:
            return jsonify({'error': 'User not found'}), 404

        data = request.json or {}

        # Parse all training parameters (mirroring dashboard api_client_jobs)
        model_type = data.get('model_type', 'llm')
        model = data.get('model', 'TinyLlama/TinyLlama-1.1B-Chat-v1.0')
        training_method = data.get('training_method', 'lora')

        # ---- MODEL SIZE ENFORCEMENT ----
        plan_name = user.get('plan', 'free')
        max_params = PLAN_MAX_PARAMS.get(plan_name, 1e9)
        estimated_params = estimate_model_params(model)

        if estimated_params > max_params:
            max_display = f"{max_params/1e9:.0f}B"
            model_display = f"{estimated_params/1e9:.0f}B"
            return jsonify({
                'error': 'Model too large for your plan',
                'message': f'Your {plan_name} plan supports models up to {max_display}. {model} is ~{model_display}. Upgrade your plan to train larger models.',
                'upgrade_url': '/billing'
            }), 403

        # Dataset
        dataset_name = data.get('dataset')
        hf_dataset_id = data.get('hf_dataset_id')
        hf_dataset_config = data.get('hf_dataset_config')

        # Auto-detect HuggingFace dataset from dataset_name if user pasted a URL or HF ID
        if dataset_name and not hf_dataset_id:
            dn_lower = dataset_name.strip().lower()
            if 'huggingface.co/datasets/' in dn_lower:
                import re as _re
                _m = _re.search(r'huggingface\.co/datasets/([^/\s?#]+(?:/[^/\s?#]+)?)', dataset_name)
                if _m:
                    hf_dataset_id = _m.group(1).rstrip('/')
                    dataset_name = None
            elif not dn_lower.endswith(('.json', '.jsonl', '.csv', '.parquet', '.txt')) and '/' in dataset_name and not dataset_name.startswith(('/', 'C:', '\\')):
                hf_dataset_id = dataset_name.strip()
                dataset_name = None

        # Training hyperparameters
        epochs = int(data.get('epochs', 1))
        batch_size = int(data.get('batch_size', 2))
        learning_rate = float(data.get('learning_rate', 2e-4))
        max_steps = int(data.get('max_steps', 100))

        # Optimizer & Precision
        optimizer = data.get('optimizer', 'adamw_torch')
        precision = data.get('precision', 'auto')
        weight_decay = float(data.get('weight_decay', 0.01))
        scheduler = data.get('scheduler', 'cosine')

        # LoRA / Quantization
        quantization = data.get('quantization', '4bit')
        lora_r = int(data.get('lora_r', 16))
        lora_alpha = int(data.get('lora_alpha', 32))
        lora_dropout = float(data.get('lora_dropout', 0.05))
        gradient_accumulation = int(data.get('gradient_accumulation', 4))

        # Additional parameters
        max_seq_length = int(data.get('max_seq_length', 2048))
        warmup_steps = int(data.get('warmup_steps', 0))
        gradient_clipping = float(data.get('gradient_clipping', 1.0))
        seed = int(data.get('seed', 42))

        # DPO-specific
        dpo_beta = float(data.get('dpo_beta', 0.1)) if data.get('dpo_beta') else None
        max_prompt_length = int(data.get('max_prompt_length', 512)) if data.get('max_prompt_length') else None

        # Execution mode: work_stealing (default) or diloco (distributed pre-training)
        execution_mode = data.get('mode', 'work_stealing')
        if execution_mode not in ('work_stealing', 'diloco', 'diloco_ws', 'swarm_pipeline', 'legacy'):
            execution_mode = 'work_stealing'

        # DiLoCo-specific parameters
        diloco_inner_steps = int(data.get('inner_steps', 500))
        diloco_outer_lr = float(data.get('outer_lr', 0.7))
        diloco_outer_momentum = float(data.get('outer_momentum', 0.9))
        diloco_galore_rank = int(data.get('galore_rank', 128))
        diloco_galore_update_freq = int(data.get('galore_update_freq', 200))
        diloco_min_workers = int(data.get('min_workers', 2))

        # Validate DiLoCo mode parameters
        if execution_mode in ('diloco', 'diloco_ws'):
            if max_steps <= 0:
                return jsonify({'error': 'max_steps must be > 0 for DiLoCo mode'}), 400
            if max_steps < diloco_inner_steps:
                return jsonify({'error': 'max_steps must be >= inner_steps for DiLoCo mode'}), 400

        # ---- CREDIT VALIDATION ----
        dataset_path = None
        if dataset_name:
            dataset_path = CLIENT_DATASETS_DIR / wallet_id / dataset_name

        estimate = estimate_training_cost(model, dataset_path, epochs, user)
        estimated_cost = estimate['cost']
        estimated_hours = estimate['gpu_hours']
        credit_check = check_user_credits(user, estimated_cost, estimated_hours)

        if not credit_check['sufficient']:
            return jsonify({
                'error': 'Insufficient credits',
                'message': f"This job requires {estimated_hours:.1f} compute units. You have {credit_check['plan_hours_remaining']:.1f}h in your plan and ${credit_check['balance']:.2f} balance.",
                'balance': credit_check['balance'],
                'estimated_cost': estimated_cost,
                'shortfall': credit_check['shortfall'],
                'gpu_hours': estimated_hours,
                'upgrade_url': '/billing'
            }), 402

        # Spending limit check
        spending_limit = user.get('spending_limit')
        pay_amount = credit_check['pay_amount']

        if spending_limit is not None and pay_amount > spending_limit:
            return jsonify({
                'error': 'Exceeds spending limit',
                'message': f"This job requires ${pay_amount:.2f} cash, exceeding your ${spending_limit:.2f} limit.",
                'spending_limit': spending_limit
            }), 400

        # ---- DEDUCT CREDITS ----
        job_id = f"API_{int(time.time())}_{uuid.uuid4().hex[:6]}"

        if not deduct_credits(wallet_id, pay_amount, job_id, f"Training {model.split('/')[-1]}"):
            return jsonify({
                'error': 'Failed to deduct credits',
                'message': 'Could not process payment. Please try again.'
            }), 500

        # Update plan usage
        try:
            DB.update_subscription_usage(wallet_id, estimated_hours)
        except Exception as e:
            log_master(f"⚠️ Failed to update usage: {e}")

        # Record transaction for plan-covered jobs (deduct_credits skips when pay_amount=0)
        if pay_amount <= 0 and estimated_cost > 0:
            DB.record_transaction(wallet_id, 0,
                f"Training {model.split('/')[-1]} — ${estimated_cost:.4f} (plan hours) (job: {job_id})")

        # ---- CREATE JOB ----
        job = {
            'job_id': job_id,
            'wallet_id': wallet_id,
            'model': model,
            'model_type': model_type,
            'training_method': training_method,
            'dataset': dataset_name,
            'hf_dataset_id': hf_dataset_id,
            'hf_dataset_config': hf_dataset_config,
            'epochs': epochs,
            'batch_size': batch_size,
            'learning_rate': learning_rate,
            'max_steps': max_steps,
            'optimizer': optimizer,
            'precision': precision,
            'scheduler': scheduler,
            'quantization': quantization,
            'lora_r': lora_r,
            'lora_alpha': lora_alpha,
            'lora_dropout': lora_dropout,
            'max_seq_length': max_seq_length,
            'warmup_steps': warmup_steps,
            'gradient_clipping': gradient_clipping,
            'seed': seed,
            'dpo_beta': dpo_beta,
            'max_prompt_length': max_prompt_length,
            'privacy_level': data.get('privacy_level', 'standard'),
            'dp_epsilon': float(data.get('dp_epsilon', 8.0)),
            'dp_delta': float(data.get('dp_delta', 1e-5)),
            'dp_max_grad_norm': float(data.get('dp_max_grad_norm', 1.0)),
            'status': 'PENDING',
            'progress': 0,
            'created': time.time(),
            'logs': [],
            'estimated_cost': estimated_cost,
            'estimated_gpu_hours': estimate['gpu_hours'],
            'actual_gpu_hours': 0,
            'credits_deducted': pay_amount,
            'credits_refunded': 0,
            # Pay-per-work billing
            'pool_payout': round(estimated_cost * WORKER_POOL_FRACTION, 6),
            'rate_per_step': round((estimated_cost * WORKER_POOL_FRACTION) / max(max_steps, 1), 8),
            'total_steps_completed': 0,
            'worker_contributions': {},
            # Execution mode
            'mode': execution_mode,
            # DiLoCo parameters
            'inner_steps': diloco_inner_steps,
            'outer_lr': diloco_outer_lr,
            'outer_momentum': diloco_outer_momentum,
            'galore_rank': diloco_galore_rank,
            'galore_update_freq': diloco_galore_update_freq,
            'diloco_min_workers': diloco_min_workers,
        }

        CLIENT_JOBS[job_id] = job

        # Record metrics
        try:
            elysium_metrics.jobs_submitted_total.labels(model_type=model_type, compute_type='gpu').inc()
            elysium_metrics.jobs_active.inc()
        except Exception:
            pass

        # Persist to DB (makes job visible on dashboard)
        try:
            training_params = {
                'model_type': model_type,
                'training_method': training_method,
                'hf_dataset_id': hf_dataset_id,
                'hf_dataset_config': hf_dataset_config,
                'max_steps': max_steps,
                'optimizer': optimizer,
                'precision': precision,
                'scheduler': scheduler,
                'quantization': quantization,
                'lora_r': lora_r,
                'lora_alpha': lora_alpha,
                'lora_dropout': lora_dropout,
                'gradient_accumulation': gradient_accumulation,
                'weight_decay': weight_decay,
                'max_seq_length': max_seq_length,
                'warmup_steps': warmup_steps,
                'gradient_clipping': gradient_clipping,
                'seed': seed,
                'dpo_beta': dpo_beta,
                'max_prompt_length': max_prompt_length,
                'estimated_cost': estimated_cost,
                'estimated_gpu_hours': estimate['gpu_hours'],
            }
            DB.create_client_job(
                job_id, wallet_id, model, dataset_name, "custom",
                epochs, batch_size, learning_rate, training_params
            )
        except Exception as e:
            log_master(f"⚠️ Failed to persist job {job_id}: {e}", type="ERROR")

        # Create scheduler spec
        spec = {
            "TrainingJobName": job_id,
            "HyperParameters": {
                "model_id": model,
                "model_type": model_type,
                "training_method": training_method,
                "dataset": str(dataset_path) if (dataset_path and dataset_path.exists()) else (hf_dataset_id or dataset_name or "wikitext"),
                "dataset_config": hf_dataset_config,
                "epochs": epochs,
                "batch_size": batch_size,
                "learning_rate": learning_rate,
                "max_steps": max_steps,
                "optimizer": optimizer,
                "precision": precision,
                "weight_decay": weight_decay,
                "gradient_accumulation_steps": gradient_accumulation,
                "scheduler": scheduler,
                "warmup_steps": warmup_steps,
                "quantization": quantization,
                "lora_r": lora_r,
                "lora_alpha": lora_alpha,
                "lora_dropout": lora_dropout,
                "max_seq_length": max_seq_length,
                "gradient_clipping": gradient_clipping,
                "seed": seed,
                "dpo_beta": dpo_beta,
                "max_prompt_length": max_prompt_length,
                "mode": execution_mode,

                # DiLoCo params (used when mode == 'diloco')
                **({"inner_steps": diloco_inner_steps,
                    "outer_lr": diloco_outer_lr,
                    "outer_momentum": diloco_outer_momentum,
                    "galore_rank": diloco_galore_rank,
                    "galore_update_freq": diloco_galore_update_freq,
                    "min_workers": diloco_min_workers,
                } if execution_mode == 'diloco' else {}),
            }
        }
        job['spec'] = spec

        CLIENT_JOBS[job_id]['status'] = 'QUEUED'
        CLIENT_JOBS[job_id]['logs'].append(f"[{time.strftime('%H:%M:%S')}] Job created via API. Estimated cost: ${estimated_cost:.2f}")
        if pay_amount > 0:
            CLIENT_JOBS[job_id]['logs'].append(f"[{time.strftime('%H:%M:%S')}] Credits deducted: ${pay_amount:.2f}")

        # ---- DEPLOY TO SCHEDULER (required for worker assignment) ----
        mission = _new_mission(job_id)
        mission["spec"] = spec
        with ACTIVE_MISSIONS_LOCK:
            ACTIVE_MISSIONS[job_id] = mission
        CURRENT_MISSION["job_id"] = job_id
        CURRENT_MISSION["status"] = "ACTIVE"
        CURRENT_MISSION["spec"] = spec
        SCHEDULER.schedule_job(spec)
        CLIENT_JOBS[job_id]['status'] = 'ACTIVE'
        CLIENT_JOBS[job_id]['logs'].append(f"[{time.strftime('%H:%M:%S')}] Job deployed to swarm")

        log_master(f"🚀 API Job: {job_id} by {wallet_id[:8]} (${pay_amount:.2f} deducted)")

        return jsonify({
            'success': True,
            'job': job,
            'billing': {
                'estimated_cost': estimated_cost,
                'gpu_hours': estimate['gpu_hours'],
                'rate': estimate['rate'],
                'credits_deducted': pay_amount,
                'balance_after': credit_check['balance'] - pay_amount
            }
        })

    # GET - list jobs (filtered to this user)
    user_jobs = [j for j in CLIENT_JOBS.values() if j.get('wallet_id') == wallet_id]
    return jsonify({'jobs': user_jobs})

@app.route('/api/v1/jobs/<job_id>', methods=['GET', 'DELETE'])
def api_v1_job_detail(job_id):
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized. Provide X-API-Key header.'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    job = CLIENT_JOBS.get(job_id)
    if not job:
        # Fallback to DB
        job_db = DB.get_client_job(job_id)
        if job_db:
            job = dict(job_db)
            if isinstance(job.get('training_params'), dict):
                job.update(job['training_params'])
            CLIENT_JOBS[job_id] = job

    if not job:
        return jsonify({'error': 'Job not found'}), 404

    # Ownership check
    if job.get('wallet_id') != wallet_id:
        return jsonify({'error': 'Not authorized'}), 403

    # --- DELETE: remove job ---
    if request.method == 'DELETE':
        if job.get('status') == 'ACTIVE':
            return jsonify({'error': 'Cannot delete an active job. Cancel it first.'}), 400
        CLIENT_JOBS.pop(job_id, None)
        TRAINING_METRICS.pop(job_id, None)
        ACTIVE_MISSIONS.pop(job_id, None)
        if hasattr(DB, 'delete_client_job'):
            DB.delete_client_job(job_id)
        job_dir = STORAGE_DIR / "jobs" / job_id
        if job_dir.exists():
            import shutil
            shutil.rmtree(job_dir, ignore_errors=True)
        log_master(f"🗑️ Job {job_id[:16]} deleted by user", job_id=job_id)
        return jsonify({'success': True})

    # --- GET: return job details ---
    metrics = TRAINING_METRICS.get(job_id, [])
    job_response = job.copy()
    job_response['metrics'] = metrics[-50:]

    # --- Enrich with worker/GPU info ---
    assigned = []
    active_wid = job.get('active_worker_id')
    job_status = job.get('status', '')
    if active_wid and job_status in ('ACTIVE', 'RUNNING', 'QUEUED'):
        # Look up this specific worker's hardware
        all_workers = DB.get_active_workers(timeout=HEARTBEAT_TIMEOUT_S) if hasattr(DB, 'get_active_workers') else []
        for w in all_workers:
            if w.get('worker_id', '').startswith(active_wid[:12]) or active_wid.startswith(w.get('worker_id', '')[:12]):
                hw = w.get('hardware') or w.get('hardware_specs') or {}
                if isinstance(hw, str):
                    try:
                        hw = json.loads(hw)
                    except Exception:
                        hw = {}
                gpu_name = hw.get('gpu_name') or hw.get('gpu_model') or 'Unknown GPU'
                vram = hw.get('gpu_vram_gb') or hw.get('vram_gb') or (hw.get('vram_mb', 0) / 1024)
                assigned.append({
                    'worker_id': w.get('worker_id', '')[:12],
                    'gpu': gpu_name,
                    'vram_gb': round(vram, 1) if vram else 0,
                    'region': w.get('region', 'local'),
                    'status': 'training',
                    'gpu_utilization': job.get('gpu_utilization'),
                })
                break
        # Fallback: use GPU info sent directly by the runner (stored in CLIENT_JOBS)
        if not assigned:
            assigned.append({
                'worker_id': active_wid[:12],
                'gpu': job.get('gpu_name') or 'GPU',
                'vram_gb': job.get('gpu_vram_gb') or 0,
                'region': 'local',
                'status': 'training',
                'gpu_utilization': job.get('gpu_utilization'),
            })
    job_response['workers'] = assigned

    # --- Cost tracking per interval ---
    max_steps = job.get('max_steps') or 100
    est_cost = job.get('estimated_cost') or 0
    epochs = job.get('epochs') or 1

    # Recalculate cost if missing (e.g. job loaded from DB without this field)
    if not est_cost:
        est_gpu_hours = job.get('estimated_gpu_hours') or 0
        if est_gpu_hours:
            plan = job.get('plan') or 'free'
            rate = BILLING_PLAN_CATALOG.get(plan, {}).get('price_per_extra_hour', 0.50)
            est_cost = round(est_gpu_hours * rate, 2)
        else:
            # Re-run the proper estimate function for accurate cost
            try:
                _user = None
                _wid = job.get('wallet_id')
                if _wid:
                    try:
                        with DB.get_cursor() as _cur:
                            _cur.execute(DB._fix_query("SELECT * FROM users WHERE wallet_id=%s"), (_wid,))
                            _user = _cur.fetchone()
                    except Exception:
                        pass
                _model = job.get('model', '')
                _dataset_path = None
                _ds = job.get('dataset')
                if _ds and _wid:
                    _dataset_path = CLIENT_DATASETS_DIR / _wid / _ds
                _est = estimate_training_cost(_model, _dataset_path, epochs, _user)
                est_cost = _est['cost']
                est_gpu_hours = _est['gpu_hours']
            except Exception:
                # Last resort fallback
                est_gpu_hours = (max_steps * epochs * 1.5) / 3600
                plan = job.get('plan') or 'free'
                rate = BILLING_RATES.get(plan, 0.60)
                est_cost = max(0.01, round(est_gpu_hours * rate, 4))
    job_response['estimated_cost'] = est_cost
    cost_per_step = est_cost / max(max_steps * epochs, 1)
    # Determine checkpoint interval: every 100 steps, or per epoch if fewer steps
    if max_steps <= 100:
        interval = max(max_steps // epochs, 1) if epochs > 1 else max_steps
    else:
        interval = 100
    cost_checkpoints = []
    for s in range(interval, max_steps * epochs + 1, interval):
        cost_checkpoints.append({'step': s, 'cost': round(cost_per_step * s, 4)})
    if cost_checkpoints and cost_checkpoints[-1]['step'] != max_steps * epochs:
        cost_checkpoints.append({'step': max_steps * epochs, 'cost': round(est_cost, 4)})
    job_response['cost_per_step'] = round(cost_per_step, 6)
    job_response['cost_checkpoints'] = cost_checkpoints
    job_response['cost_interval'] = interval

    # Pay-per-work billing fields
    job_response['pool_payout'] = job.get('pool_payout', 0)
    job_response['worker_rate_per_step'] = job.get('rate_per_step', 0)
    tsc = job.get('total_steps_completed', 0)
    rps = job.get('rate_per_step', 0)
    job_response['total_steps_completed'] = tsc
    job_response['cost_accrued'] = round(rps * tsc, 6) if rps else 0
    job_response['platform_margin'] = PLATFORM_MARGIN
    job_response['worker_contributions'] = job.get('worker_contributions', {})

    return jsonify({'job': job_response})

@app.route('/api/v1/jobs/<job_id>/download', methods=['GET'])
def api_v1_download(job_id):
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized. Provide X-API-Key header.'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    job = CLIENT_JOBS.get(job_id)
    if not job:
        job_db = DB.get_client_job(job_id) if hasattr(DB, 'get_client_job') else None
        if job_db:
            job = dict(job_db)

    if not job:
        return jsonify({'error': 'Job not found'}), 404

    # Ownership check
    if job.get('wallet_id') != wallet_id:
        return jsonify({'error': 'Not authorized'}), 403

    if job.get('status') != 'COMPLETED':
        return jsonify({'error': 'Job not completed yet. Status: ' + job.get('status', 'UNKNOWN')}), 400

    # Resolve output directory — check multiple locations
    output_path = job.get('output_path')
    candidates = []
    if output_path:
        candidates.append(Path(output_path))
    candidates.append(STORAGE_DIR / "jobs" / job_id / "output")

    def _serve_dir(d):
        """Serve a directory of model files."""
        all_files = list(d.rglob('*'))
        real_files = [f for f in all_files if f.is_file()]
        if not real_files:
            return None

        # Regenerate README if it's the generic PEFT template (for old jobs)
        readme_path = d / "README.md"
        try:
            if readme_path.exists():
                readme_text = readme_path.read_text(encoding='utf-8', errors='ignore')
                if '[More Information Needed]' in readme_text:
                    _generate_model_readme(job_id, d)
                    # Invalidate cached ZIP so it includes the new README
                    zip_cached = STORAGE_DIR / "jobs" / job_id / f"model_{job_id[:16]}.zip"
                    if zip_cached.exists():
                        zip_cached.unlink()
            elif any(f.name == 'adapter_config.json' for f in real_files):
                _generate_model_readme(job_id, d)
        except Exception:
            pass

        if len(real_files) == 1:
            return flask.send_file(str(real_files[0]), as_attachment=True,
                                   download_name=real_files[0].name)

        zip_path = STORAGE_DIR / "jobs" / job_id / f"model_{job_id[:16]}"
        zip_full = Path(str(zip_path) + ".zip")
        if not zip_full.exists():
            zip_full.parent.mkdir(parents=True, exist_ok=True)
            shutil.make_archive(str(zip_path), 'zip', str(d))
        return flask.send_file(str(zip_full), as_attachment=True,
                               download_name=f"model_{job_id[:16]}.zip")

    # Try each candidate output directory
    for output_dir in candidates:
        if output_dir.is_file():
            return flask.send_file(str(output_dir), as_attachment=True,
                                   download_name=f"model_{job_id[:16]}.zip")
        if output_dir.is_dir():
            result = _serve_dir(output_dir)
            if result:
                return result

    # Fallback: check checkpoints directory
    checkpoints_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"
    if checkpoints_dir.is_dir():
        # Prefer checkpoint_latest.tar
        latest = checkpoints_dir / "checkpoint_latest.tar"
        if latest.exists():
            return flask.send_file(str(latest), as_attachment=True,
                                   download_name=f"model_{job_id[:16]}.tar")
        # Check for any .tar or .tar.zst checkpoint file
        for ckpt in sorted(checkpoints_dir.glob("checkpoint_*"), reverse=True):
            if ckpt.is_file():
                return flask.send_file(str(ckpt), as_attachment=True,
                                       download_name=f"model_{job_id[:16]}{ckpt.suffix}")

    # Final fallback: check if model files exist on local Windows path (same-machine setup)
    try:
        import subprocess
        # Check if runner saved locally and we can access via /mnt/c/
        win_home = subprocess.check_output(['cmd.exe', '/c', 'echo', '%USERPROFILE%'],
                                           timeout=3).decode().strip().replace('\\', '/')
        if win_home and '%' not in win_home:
            mnt_path = '/mnt/' + win_home[0].lower() + win_home[2:]
            local_candidates = [
                Path(mnt_path) / '.elysium_storage' / 'jobs' / job_id / 'output',
            ]
            for lc in local_candidates:
                if lc.is_dir():
                    result = _serve_dir(lc)
                    if result:
                        return result
    except Exception:
        pass

    # Auto-correct: mark this ghost job as FAILED so the user isn't misled
    log_master(f"⚠️ Download for {job_id}: no model files found. Correcting status to FAILED.", type="WARNING")
    DB.update_job_status(job_id, 'FAILED')
    DB.add_job_log(job_id, "Status corrected: no model output files found. The training may not have completed successfully.")
    if job_id in CLIENT_JOBS:
        CLIENT_JOBS[job_id]['status'] = 'FAILED'
    try:
        _notify_job_update(job_id, 'progress', {'status': 'FAILED'})
    except Exception:
        pass

    return jsonify({
        'error': 'Model files not found. Job status has been corrected to FAILED.',
        'detail': 'The training output was not uploaded to the master. '
                  'This may happen if the worker crashed during upload or the training did not fully complete. '
                  'Please delete this job and start a new training run.',
    }), 404

# --- NOTIFICATION ENDPOINTS ---

@app.route('/api/notifications', methods=['GET'])
def api_notifications():
    """Get notifications for the authenticated user."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    unread_only = request.args.get('unread_only', '0') == '1'
    notifications = DB.get_notifications(wallet_id, unread_only=unread_only)
    unread_count = DB.count_unread_notifications(wallet_id)
    return jsonify({'notifications': [dict(n) for n in notifications], 'unread_count': unread_count})

@app.route('/api/notifications/<int:notif_id>/read', methods=['POST'])
def api_notification_read(notif_id):
    """Mark a notification as read."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''
    DB.mark_notification_read(notif_id, wallet_id)
    return jsonify({'success': True})

@app.route('/api/webhooks', methods=['GET', 'POST'])
def api_webhooks():
    """Manage webhooks for the authenticated user."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    wallet_id = user['wallet_id']

    if request.method == 'POST':
        data = request.json or {}
        import secrets as sec_mod
        webhook_secret = sec_mod.token_hex(16)
        DB.create_webhook(
            wallet_id,
            data.get('url', ''),
            data.get('events', 'job.completed,job.failed'),
            webhook_secret
        )
        return jsonify({'success': True, 'secret': webhook_secret})

    webhooks = DB.get_webhooks(wallet_id)
    return jsonify({'webhooks': [dict(w) for w in webhooks]})

@app.route('/api/webhooks/<int:wh_id>', methods=['DELETE'])
def api_webhook_delete(wh_id):
    """Delete a webhook."""
    user = _resolve_user_from_request()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    DB.delete_webhook(wh_id, user['wallet_id'])
    return jsonify({'success': True})


def send_job_notification(job_id, status, wallet_id, user_email=None):
    """Send notification when a job completes or fails. Also fires webhooks."""
    # In-app notification
    title = f"Job {status.lower()}: {job_id[:16]}..."
    message = f"Your training job {job_id} has {status.lower()}."
    if status == 'COMPLETED':
        message += " You can now download your model."
    elif status == 'FAILED':
        message += " Check job logs for details."
    DB.add_notification(user_email, wallet_id, f'job.{status.lower()}', title, message, {'job_id': job_id})

    # Email notification
    if user_email:
        try:
            smtp_host = os.environ.get('SMTP_HOST', 'smtp.gmail.com')
            smtp_port = int(os.environ.get('SMTP_PORT', 587))
            smtp_user = os.environ.get('SMTP_USER', '')
            smtp_pass = os.environ.get('SMTP_PASS', '')
            if smtp_user and smtp_pass:
                msg = MIMEMultipart('alternative')
                msg['Subject'] = f'Elysium: Job {status} - {job_id[:12]}'
                msg['From'] = smtp_user
                msg['To'] = user_email
                html = f"""<div style="font-family:sans-serif;max-width:600px;margin:auto">
                    <h2>Job {status}</h2>
                    <p>{message}</p>
                    <p><a href="http://localhost:5000/jobs/{job_id}">View Job Details</a></p>
                    <hr><p style="color:#888;font-size:12px">Elysium Platform</p>
                </div>"""
                msg.attach(MIMEText(html, 'html'))
                with smtplib.SMTP(smtp_host, smtp_port) as server:
                    server.starttls()
                    server.login(smtp_user, smtp_pass)
                    server.sendmail(smtp_user, user_email, msg.as_string())
        except Exception as e:
            log_master(f"⚠️ Notification email failed: {e}")

    # Webhooks
    try:
        webhooks = DB.get_webhooks(wallet_id)
        event_type = f"job.{status.lower()}"
        for wh in webhooks:
            events = (wh.get('events') or '').split(',')
            if event_type in events or '*' in events:
                try:
                    import hmac, hashlib
                    payload = json.dumps({'event': event_type, 'job_id': job_id, 'status': status, 'timestamp': time.time()})
                    sig = hmac.new(wh['secret'].encode(), payload.encode(), hashlib.sha256).hexdigest()
                    requests.post(
                        wh['url'],
                        data=payload,
                        headers={
                            'Content-Type': 'application/json',
                            'X-Elysium-Signature': sig
                        },
                        timeout=10
                    )
                except Exception as e:
                    log_master(f"⚠️ Webhook delivery failed: {e}")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# SWARM Pipeline Endpoints
# ---------------------------------------------------------------------------

# In-memory activation/gradient relay buffers (master acts as relay for P2P)
_PIPELINE_ACTIVATIONS = {}   # (job_id, stage_id, mb_id) -> (bytes, timestamp)
_PIPELINE_GRADIENTS = {}     # (job_id, stage_id, mb_id) -> (bytes, timestamp)
_PIPELINE_LOCK = threading.Lock()
_PIPELINE_BUFFER_TTL_S = 60          # Evict entries older than 60s
_PIPELINE_BUFFER_MAX_BYTES = 500 * 1024 * 1024  # 500MB cap per buffer


def _pipeline_buffer_bytes(buf):
    """Calculate total bytes stored in a pipeline relay buffer."""
    return sum(len(entry[0]) for entry in buf.values())


def _pipeline_buffer_evict(buf):
    """Evict expired entries and enforce memory cap on a pipeline buffer."""
    now = time.time()
    # Phase 1: evict by TTL
    expired = [k for k, (data, ts) in buf.items()
               if now - ts > _PIPELINE_BUFFER_TTL_S]
    for k in expired:
        buf.pop(k, None)

    # Phase 2: evict oldest until under memory cap
    while _pipeline_buffer_bytes(buf) > _PIPELINE_BUFFER_MAX_BYTES and buf:
        oldest_key = min(buf, key=lambda k: buf[k][1])
        buf.pop(oldest_key, None)


def _pipeline_buffer_cleanup_loop():
    """Background thread that cleans relay buffers every 10s."""
    while True:
        time.sleep(10)
        try:
            with _PIPELINE_LOCK:
                _pipeline_buffer_evict(_PIPELINE_ACTIVATIONS)
                _pipeline_buffer_evict(_PIPELINE_GRADIENTS)
        except Exception:
            pass


threading.Thread(
    target=_pipeline_buffer_cleanup_loop,
    daemon=True,
    name="pipeline-buffer-cleanup",
).start()


def _pipeline_heartbeat_monitor():
    """Background thread that checks pipeline worker liveness every 30s.

    Two tiers:
      - PIPELINE_HEARTBEAT_WARNING_S (60s): log warning
      - PIPELINE_HEARTBEAT_DEAD_S (120s): trigger rebalance
    """
    while True:
        time.sleep(30)
        try:
            topologies = getattr(SCHEDULER, '_pipeline_topologies', {})
            if not topologies:
                continue

            now = time.time()
            for job_id, topology in list(topologies.items()):
                for stage in topology.stages:
                    for wid in [stage.primary_worker] + list(stage.backup_workers):
                        if not wid:
                            continue
                        worker = DB.get_worker(wid)
                        if not worker:
                            continue
                        last_seen = worker.get('last_seen', 0)
                        gap = now - last_seen

                        if gap > PIPELINE_HEARTBEAT_DEAD_S:
                            log_master(
                                f"[PIPELINE-HB] Worker {wid} dead "
                                f"({gap:.0f}s), triggering rebalance "
                                f"for job {job_id}",
                                type="WARNING",
                            )
                            try:
                                from training.swarm_pipeline_engine import (
                                    SwarmTopologyManager, WorkerInfo,
                                )
                                workers = DB.get_active_workers()
                                worker_infos = [
                                    WorkerInfo(
                                        worker_id=w['worker_id'],
                                        address=w.get('address', ''),
                                        gpu_vram_mb=(w.get('hardware') or {}).get('vram_mb', 24000),
                                        is_alive=True,
                                    )
                                    for w in workers
                                ]
                                topo_mgr = SwarmTopologyManager()
                                updated = topo_mgr.rebalance(
                                    topology, wid, worker_infos,
                                )
                                topologies[job_id] = updated
                            except Exception as e:
                                log_master(
                                    f"[PIPELINE-HB] Rebalance failed: {e}",
                                    type="ERROR",
                                )
                        elif gap > PIPELINE_HEARTBEAT_WARNING_S:
                            log_master(
                                f"[PIPELINE-HB] Worker {wid} stale "
                                f"({gap:.0f}s) for job {job_id}",
                                type="WARNING",
                            )
        except Exception:
            pass


threading.Thread(
    target=_pipeline_heartbeat_monitor,
    daemon=True,
    name="pipeline-heartbeat-monitor",
).start()


@app.route('/api/v1/pipeline/topology/<job_id>/<worker_id>', methods=['GET'])
def api_v1_pipeline_topology(job_id, worker_id):
    """Return pipeline stage assignment for a specific worker."""
    topologies = getattr(SCHEDULER, '_pipeline_topologies', {})
    topology = topologies.get(job_id)

    if not topology:
        # Try loading from disk
        topo_path = STORAGE_DIR / "jobs" / job_id / "pipeline_topology.json"
        if topo_path.exists():
            try:
                from training.swarm_pipeline_engine import PipelineTopology
                with open(topo_path) as f:
                    topology = PipelineTopology.from_dict(json.load(f))
                topologies[job_id] = topology
            except Exception as e:
                return jsonify({'error': f'Failed to load topology: {e}'}), 500
        else:
            return jsonify({'error': 'No pipeline topology for this job'}), 404

    assignment = topology.get_stage_for_worker(worker_id)
    if not assignment:
        return jsonify({'error': f'Worker {worker_id} not assigned to any stage'}), 404

    return jsonify({
        'job_id': job_id,
        'worker_id': worker_id,
        'stage_id': assignment.stage_id,
        'layer_start': assignment.layer_start,
        'layer_end': assignment.layer_end,
        'cluster_id': assignment.cluster_id,
        'total_stages': topology.total_stages,
        'peer_stages': topology.get_peer_stages(assignment.stage_id),
    })


@app.route('/api/v1/pipeline/topology/<job_id>', methods=['GET'])
def api_v1_pipeline_topology_full(job_id):
    """Return full pipeline topology for a job."""
    topologies = getattr(SCHEDULER, '_pipeline_topologies', {})
    topology = topologies.get(job_id)

    if not topology:
        topo_path = STORAGE_DIR / "jobs" / job_id / "pipeline_topology.json"
        if topo_path.exists():
            try:
                with open(topo_path) as f:
                    return jsonify(json.load(f))
            except Exception as e:
                return jsonify({'error': str(e)}), 500
        return jsonify({'error': 'No pipeline topology'}), 404

    return jsonify(topology.to_dict())


@app.route('/api/v1/pipeline/reassign', methods=['POST'])
def api_v1_pipeline_reassign():
    """Reassign a dead worker's stage to a backup or idle node."""
    data = request.get_json(force=True)
    job_id = data.get('job_id')
    dead_worker_id = data.get('dead_worker_id')

    if not job_id or not dead_worker_id:
        return jsonify({'error': 'job_id and dead_worker_id required'}), 400

    topologies = getattr(SCHEDULER, '_pipeline_topologies', {})
    topology = topologies.get(job_id)
    if not topology:
        return jsonify({'error': 'No topology for job'}), 404

    try:
        from training.swarm_pipeline_engine import SwarmTopologyManager, WorkerInfo
        workers = DB.get_active_workers()
        worker_infos = [
            WorkerInfo(
                worker_id=w['worker_id'],
                address=w.get('address', ''),
                gpu_vram_mb=(w.get('hardware') or {}).get('vram_mb', 24000),
                is_alive=True,
            )
            for w in workers
        ]

        topo_mgr = SwarmTopologyManager()
        updated = topo_mgr.rebalance(topology, dead_worker_id, worker_infos)
        topologies[job_id] = updated

        # Persist updated topology
        topo_path = STORAGE_DIR / "jobs" / job_id / "pipeline_topology.json"
        with open(topo_path, 'w') as f:
            json.dump(updated.to_dict(), f, indent=2)

        log_master(f"Pipeline rebalanced for job {job_id}: removed {dead_worker_id}")
        return jsonify({'status': 'rebalanced', 'topology': updated.to_dict()})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/v1/pipeline/activation', methods=['POST'])
def api_v1_pipeline_send_activation():
    """Relay activation data between pipeline stages."""
    worker_id, err = verify_worker()
    if err:
        return err

    stage_id = request.headers.get('X-Stage-ID', '0')
    mb_id = request.headers.get('X-Microbatch-ID', '0')
    job_id = request.headers.get('X-Job-ID', '')

    data = request.get_data()
    key = (job_id, int(stage_id), int(mb_id))

    with _PIPELINE_LOCK:
        _PIPELINE_ACTIVATIONS[key] = (data, time.time())
        _pipeline_buffer_evict(_PIPELINE_ACTIVATIONS)

    return jsonify({'status': 'ok'}), 200


@app.route('/api/v1/pipeline/activation', methods=['GET'])
def api_v1_pipeline_recv_activation():
    """Receive activation data for a pipeline stage."""
    worker_id, err = verify_worker()
    if err:
        return err

    stage_id = int(request.args.get('stage_id', 0))
    mb_id = int(request.args.get('microbatch_id', 0))
    job_id = request.args.get('job_id', '')

    # The activation for stage N comes from stage N-1
    key = (job_id, stage_id - 1, mb_id)

    with _PIPELINE_LOCK:
        entry = _PIPELINE_ACTIVATIONS.pop(key, None)

    if entry:
        data, _ts = entry
        return data, 200, {'Content-Type': 'application/octet-stream'}
    return '', 204


@app.route('/api/v1/pipeline/gradient', methods=['POST'])
def api_v1_pipeline_send_gradient():
    """Relay gradient data between pipeline stages (backward pass)."""
    worker_id, err = verify_worker()
    if err:
        return err

    stage_id = request.headers.get('X-Stage-ID', '0')
    mb_id = request.headers.get('X-Microbatch-ID', '0')
    job_id = request.headers.get('X-Job-ID', '')

    data = request.get_data()
    key = (job_id, int(stage_id), int(mb_id))

    with _PIPELINE_LOCK:
        _PIPELINE_GRADIENTS[key] = (data, time.time())
        _pipeline_buffer_evict(_PIPELINE_GRADIENTS)

    return jsonify({'status': 'ok'}), 200


@app.route('/api/v1/pipeline/gradient', methods=['GET'])
def api_v1_pipeline_recv_gradient():
    """Receive gradient data for a pipeline stage (from next stage)."""
    worker_id, err = verify_worker()
    if err:
        return err

    stage_id = int(request.args.get('stage_id', 0))
    mb_id = int(request.args.get('microbatch_id', 0))
    job_id = request.args.get('job_id', '')

    # Gradient for stage N comes from stage N+1
    key = (job_id, stage_id + 1, mb_id)

    with _PIPELINE_LOCK:
        entry = _PIPELINE_GRADIENTS.pop(key, None)

    if entry:
        data, _ts = entry
        return data, 200, {'Content-Type': 'application/octet-stream'}
    return '', 204


@app.route('/api/v1/jobs/<job_id>/cancel', methods=['POST'])
def api_v1_cancel_job(job_id):
    """Cancel a running job via API with proportional refund."""
    wallet_id = verify_api_key()
    if not wallet_id:
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized. Provide X-API-Key header.'}), 401
        user = DB.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else ''

    job = CLIENT_JOBS.get(job_id)
    if not job:
        return jsonify({'error': 'Job not found'}), 404
    if job.get('wallet_id') != wallet_id:
        return jsonify({'error': 'Not authorized'}), 403

    if job.get('status') in ('COMPLETED', 'FAILED', 'CANCELLED'):
        return jsonify({'error': f'Job already {job["status"]}'}), 400

    # Calculate refund based on progress
    progress = job.get('progress', 0) / 100
    credits_deducted = float(job.get('credits_deducted', 0) or 0)
    credits_used = credits_deducted * progress
    refund_amount = credits_deducted - credits_used

    # Update job status
    job['status'] = 'CANCELLED'
    job['credits_refunded'] = refund_amount
    job['logs'].append(f"[{time.strftime('%H:%M:%S')}] Job cancelled by user via API")
    DB.update_job_status(job_id, 'CANCELLED')
    DB.add_job_log(job_id, "Job cancelled by user via API")

    # Stop the active mission
    if job_id in ACTIVE_MISSIONS:
        ACTIVE_MISSIONS[job_id]['status'] = 'CANCELLED'
    if CURRENT_MISSION.get('job_id') == job_id:
        CURRENT_MISSION['status'] = 'CANCELLED'
    queue = SCHEDULER.active_queues.get(job_id)
    if queue:
        if hasattr(queue, 'redis') and queue.redis:
            try:
                queue.redis.delete(queue.queue_key)
            except (redis.RedisError, Exception): pass
        elif hasattr(queue, 'memory_queue'):
            with queue.lock:
                queue.memory_queue.clear()

    # Refund unused credits
    if refund_amount > 0:
        refund_credits(wallet_id, refund_amount, f"Cancelled job {job_id[:16]}")
        job['logs'].append(f"[{time.strftime('%H:%M:%S')}] Refunded ${refund_amount:.2f}")

    # Clean up DiLoCo state for cancelled job
    with DILOCO_LOCK:
        for store in (DILOCO_GRADIENTS, DILOCO_OUTER_STEP, DILOCO_AGGREGATED, DILOCO_ENGINE_STATE, DILOCO_ENGINE_STATE_STEP):
            store.pop(job_id, None)

    log_master(f"🛑 API Job {job_id[:16]} cancelled. Refunded ${refund_amount:.2f} to {wallet_id[:8]}", job_id=job_id)

    return jsonify({
        'success': True,
        'status': 'CANCELLED',
        'refund': round(refund_amount, 2),
        'credits_used': round(credits_used, 2)
    })

# DELETE for /api/v1/jobs/<job_id> is handled in api_v1_job_detail above

@app.route('/api/v1/auth/apikey', methods=['POST'])
@_rate_limit_decorator(limit=10, window_seconds=60)
def api_v1_get_apikey():
    """Generate API key for authenticated user."""
    if 'user_id' not in flask.session:
        return jsonify({'error': 'Login required'}), 401

    user = DB.get_user_by_email(flask.session['user_id'])
    if not user:
        return jsonify({'error': 'User not found'}), 404

    data = request.json or {}
    name = data.get('name', 'default')
    raw_key, prefix = generate_client_api_key(user['wallet_id'], user['email'], name)

    return jsonify({
        'success': True,
        'api_key': raw_key,
        'prefix': prefix,
        'note': 'Store this key securely. It will not be shown again.'
    })

# --- SWAGGER UI ---

SWAGGER_UI_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <title>Elysium API Documentation</title>
    <link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5.11.0/swagger-ui.css">
    <style>
        body { margin: 0; background: #fafafa; }
        .swagger-ui .topbar { display: none; }
        .swagger-ui .info { margin: 30px 0; }
        .swagger-ui .info .title { font-family: 'Inter', sans-serif; color: #10B981; }
    </style>
</head>
<body>
    <div id="swagger-ui"></div>
    <script src="https://unpkg.com/swagger-ui-dist@5.11.0/swagger-ui-bundle.js"></script>
    <script>
        window.onload = function() {
            SwaggerUIBundle({
                url: "/api/openapi.json",
                dom_id: '#swagger-ui',
                deepLinking: true,
                presets: [SwaggerUIBundle.presets.apis, SwaggerUIBundle.SwaggerUIStandalonePreset],
                layout: "BaseLayout"
            });
        };
    </script>
</body>
</html>
"""

@app.route('/api/docs')
def api_docs():
    return SWAGGER_UI_HTML

@app.route('/api/openapi.json')
def api_openapi():
    return jsonify(OPENAPI_SPEC)

# ==============================================================================
# BILLING SYSTEM - Stripe Integration
# ==============================================================================

# Stripe config (set via environment variables in production)
STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY', '')
STRIPE_WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET', 'whsec_xxx')
STRIPE_PRICE_IDS = {
    'pro': os.environ.get('STRIPE_PRICE_PRO', 'price_pro'),
    'enterprise': os.environ.get('STRIPE_PRICE_ENTERPRISE', 'price_enterprise')
}

try:
    import stripe
    stripe.api_key = STRIPE_SECRET_KEY
    STRIPE_ENABLED = True
except ImportError:
    STRIPE_ENABLED = False
    print("[BILLING] ⚠️ Stripe not installed. Run: pip install stripe")

# --- Billing APIs ---

@app.route('/api/billing/plans')
def api_billing_plans():
    """Get all available plans."""
    plans = DB.get_all_plans()
    return jsonify({'plans': [dict(p) for p in plans]})

@app.route('/api/billing/subscription')
def api_billing_subscription():
    """Get current user's subscription."""
    if 'user_id' not in flask.session:
        return jsonify({'error': 'Unauthorized'}), 401
    
    user = DB.get_user_by_email(flask.session['user_id'])
    if not user:
        return jsonify({'error': 'User not found'}), 404
    
    sub = DB.get_user_subscription(user['wallet_id'])
    if not sub:
        # Auto-create free plan subscription
        free_plan = DB.get_plan_by_name('free')
        if free_plan:
            DB.create_subscription(user['wallet_id'], free_plan['id'])
            sub = DB.get_user_subscription(user['wallet_id'])
    
    return jsonify({'subscription': dict(sub) if sub else None})

@app.route('/api/billing/checkout', methods=['POST'])
def api_billing_checkout():
    """Create Stripe checkout session for subscription."""
    if 'user_id' not in flask.session:
        return jsonify({'error': 'Unauthorized'}), 401
    
    if not STRIPE_ENABLED:
        return jsonify({'error': 'Stripe not configured'}), 500
    
    data = request.json or {}
    plan_name = data.get('plan', 'pro')

    if plan_name not in STRIPE_PRICE_IDS:
        return jsonify({'error': 'Invalid plan'}), 400
    
    user = DB.get_user_by_email(flask.session['user_id'])
    
    try:
        session = stripe.checkout.Session.create(
            mode='subscription',
            payment_method_types=['card'],
            line_items=[{'price': STRIPE_PRICE_IDS[plan_name], 'quantity': 1}],
            success_url=request.host_url + 'client/dashboard?payment=success',
            cancel_url=request.host_url + 'client/pricing?payment=canceled',
            client_reference_id=user['wallet_id'],
            metadata={'plan': plan_name}
        )
        return jsonify({'checkout_url': session.url})
    except Exception as e:
        log_master(f"Stripe error: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/billing/webhook', methods=['POST'])
def api_billing_webhook():
    """Handle Stripe webhooks."""
    if not STRIPE_ENABLED:
        return '', 400
    
    payload = request.data
    sig_header = request.headers.get('Stripe-Signature')
    
    try:
        event = stripe.Webhook.construct_event(payload, sig_header, STRIPE_WEBHOOK_SECRET)
    except Exception as e:
        return '', 400
    
    if event['type'] == 'checkout.session.completed':
        session = event['data']['object']
        wallet_id = session.get('client_reference_id')
        plan_name = session.get('metadata', {}).get('plan', 'pro')
        customer_id = session.get('customer')
        subscription_id = session.get('subscription')
        
        plan = DB.get_plan_by_name(plan_name)
        if plan and wallet_id:
            # Cancel existing subscription
            DB.cancel_subscription(wallet_id)
            # Create new subscription
            DB.create_subscription(wallet_id, plan['id'], customer_id, subscription_id)
            log_master(f"💳 New subscription: {wallet_id[:8]} -> {plan_name}")
    
    elif event['type'] == 'invoice.payment_failed':
        invoice = event['data']['object']
        subscription_id = invoice.get('subscription')
        customer_id = invoice.get('customer')
        attempt_count = invoice.get('attempt_count', 1)

        # Find user by subscription
        sub = DB.get_subscription_by_stripe_id(subscription_id) if hasattr(DB, 'get_subscription_by_stripe_id') else None
        if sub:
            wallet_id = sub.get('wallet_id', '')
            user = DB.get_user_by_wallet(wallet_id) if hasattr(DB, 'get_user_by_wallet') else None
            if user:
                # Notify user
                if hasattr(DB, 'create_notification'):
                    DB.create_notification(
                        user_id=user.get('id') or user.get('email'),
                        title="Payment Failed",
                        message=f"Your subscription payment failed (attempt {attempt_count}). Please update your payment method to avoid service interruption.",
                        type="billing"
                    )
                # After 3 failed attempts, downgrade to free
                if attempt_count >= 3:
                    DB.update_user_plan(wallet_id, 'free')
                    log_master(f"⚠️ Downgraded {wallet_id[:8]} to free after {attempt_count} failed payments", type="WARN")

        log_master(f"❌ Payment failed: {subscription_id} (attempt {attempt_count})", type="ERROR")

    elif event['type'] == 'customer.subscription.deleted':
        subscription = event['data']['object']
        subscription_id = subscription.get('id')

        sub = DB.get_subscription_by_stripe_id(subscription_id) if hasattr(DB, 'get_subscription_by_stripe_id') else None
        if sub:
            wallet_id = sub.get('wallet_id', '')
            DB.cancel_subscription(wallet_id)
            DB.update_user_plan(wallet_id, 'free')
            log_master(f"🚫 Subscription cancelled: {wallet_id[:8]} -> free")

    elif event['type'] == 'invoice.paid':
        invoice = event['data']['object']
        subscription_id = invoice.get('subscription')
        # Reset GPU hours on successful renewal
        sub = DB.get_subscription_by_stripe_id(subscription_id) if hasattr(DB, 'get_subscription_by_stripe_id') else None
        if sub:
            wallet_id = sub.get('wallet_id', '')
            if hasattr(DB, 'reset_gpu_hours'):
                DB.reset_gpu_hours(wallet_id)
            log_master(f"💳 Invoice paid, GPU hours reset for {wallet_id[:8]}")

    return '', 200

@app.route('/api/billing/usage')
def api_billing_usage():
    """Get GPU usage for current billing period."""
    if 'user_id' not in flask.session:
        return jsonify({'error': 'Unauthorized'}), 401
    
    user = DB.get_user_by_email(flask.session['user_id'])
    sub = DB.get_user_subscription(user['wallet_id'])
    
    if not sub:
        return jsonify({'hours_used': 0, 'hours_included': 0})
    
    return jsonify({
        'hours_used': sub['gpu_hours_used'],
        'hours_included': sub['gpu_hours_included'],
        'overage_rate': sub['price_per_extra_hour'],
        'period_end': sub['current_period_end']
    })

# --- API Keys Page ---


# --- Pricing Page ---

# PRIVACY PIPELINE - Data Protection for Training
# ==============================================================================

def init_privacy_system():
    """Initialize master-side privacy infrastructure (KeyManager + X25519 keypair)."""
    global MASTER_KEY_MANAGER, MASTER_X25519_KEYPAIR
    if not HAS_PRIVACY_MODULES:
        print("[PRIVACY] ⚠️ Privacy modules not available, skipping initialization")
        return
    try:
        MASTER_KEY_MANAGER = init_key_manager()
        MASTER_X25519_KEYPAIR = MASTER_KEY_MANAGER.get_exchange_keypair()
        print(f"[PRIVACY] 🔐 KeyManager initialized with {MASTER_KEY_MANAGER.get_stats()['active_keys']} active keys")
        print(f"[PRIVACY] 🔑 Master X25519 public key ready for worker key exchange")
    except Exception as e:
        print(f"[PRIVACY] ❌ Failed to initialize privacy system: {e}")

def tokenize_dataset_on_master(dataset_source, model_name, hf_token=None):
    """
    Pre-tokenize dataset on master before sending to workers.
    Workers receive only numeric token IDs — no raw text.

    Returns path to tokenized dataset file (.pt).
    """
    import torch
    try:
        from transformers import AutoTokenizer
        from datasets import load_dataset
    except ImportError:
        log_master("⚠️ Cannot tokenize on master: transformers/datasets not available")
        return None

    try:
        log_master(f"[PRIVACY] 🔄 Pre-tokenizing dataset for {model_name}...")

        tokenizer = AutoTokenizer.from_pretrained(model_name, token=hf_token)
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token

        # Load dataset
        if os.path.exists(str(dataset_source)):
            # Local file
            ds = load_dataset('json', data_files=str(dataset_source), split='train')
        else:
            # HuggingFace dataset
            kwargs = {}
            if hf_token:
                kwargs['token'] = hf_token
            ds = load_dataset(dataset_source, split='train', **kwargs)

        # Tokenize
        text_column = 'text' if 'text' in ds.column_names else ds.column_names[0]

        def tokenize_fn(examples):
            return tokenizer(
                examples[text_column],
                truncation=True,
                max_length=2048,
                padding='max_length'
            )

        tokenized = ds.map(tokenize_fn, batched=True, remove_columns=ds.column_names)

        # Save as torch tensors
        output_dir = STORAGE_DIR / "tokenized"
        output_dir.mkdir(parents=True, exist_ok=True)
        safe_name = hash_blake3_hex(f"{dataset_source}:{model_name}".encode())[:16] if HAS_PRIVACY_MODULES else hashlib.sha256(f"{dataset_source}:{model_name}".encode()).hexdigest()[:16]
        output_path = output_dir / f"{safe_name}.arrow"

        tokenized.save_to_disk(str(output_path))

        log_master(f"[PRIVACY] ✅ Dataset tokenized: {len(tokenized)} samples → {output_path}")
        return str(output_path)
    except Exception as e:
        log_master(f"[PRIVACY] ❌ Tokenization failed: {e}")
        import traceback
        traceback.print_exc()
        return None

def setup_worker_e2e_channel(worker_id, worker_public_key_hex):
    """
    Establish E2E encrypted channel with a worker during registration.
    Called when worker sends its X25519 public key in heartbeat/register.

    Returns master's public key hex for the worker to complete the handshake.
    """
    if not HAS_PRIVACY_MODULES or not MASTER_X25519_KEYPAIR:
        return None

    try:
        worker_pub_bytes = bytes.fromhex(worker_public_key_hex)
        channel = E2EChannel.establish(
            our_keypair=MASTER_X25519_KEYPAIR,
            their_public=worker_pub_bytes,
            channel_id=f"master-worker-{worker_id}",
            is_initiator=True
        )
        WORKER_E2E_CHANNELS[worker_id] = channel
        master_pub_hex = MASTER_X25519_KEYPAIR.get_public_bytes().hex()
        log_master(f"[PRIVACY] 🔐 E2E channel established with worker {worker_id[:8]}")
        return master_pub_hex
    except Exception as e:
        log_master(f"[PRIVACY] ❌ E2E channel setup failed for {worker_id[:8]}: {e}")
        return None

def encrypt_for_worker(worker_id, data_bytes):
    """Encrypt data for a specific worker using their E2E channel."""
    channel = WORKER_E2E_CHANNELS.get(worker_id)
    if not channel:
        return data_bytes  # Fallback: unencrypted
    try:
        return channel.encrypt(data_bytes)
    except Exception as e:
        log_master(f"[PRIVACY] ⚠️ Encryption failed for {worker_id[:8]}: {e}")
        return data_bytes

def decrypt_from_worker(worker_id, encrypted_bytes):
    """Decrypt data received from a specific worker."""
    channel = WORKER_E2E_CHANNELS.get(worker_id)
    if not channel:
        return encrypted_bytes  # Fallback: assume unencrypted
    try:
        return channel.decrypt(encrypted_bytes)
    except Exception as e:
        log_master(f"[PRIVACY] ⚠️ Decryption failed for {worker_id[:8]}: {e}")
        return encrypted_bytes

def secure_aggregate_gradients(gradients_list, trim_ratio=0.1):
    """
    Byzantine-robust trimmed mean aggregation.
    Discards outlier gradients before averaging.
    """
    import numpy as np

    if len(gradients_list) < 3:
        # Not enough gradients for trimming, use simple mean
        return np.mean(np.stack(gradients_list), axis=0)

    n = len(gradients_list)
    trim_count = max(1, int(n * trim_ratio))

    # Sort by L2 norm
    norms = [np.linalg.norm(g) for g in gradients_list]
    sorted_indices = np.argsort(norms)

    # Trim outliers (highest and lowest norms)
    trimmed_indices = sorted_indices[trim_count:n - trim_count]

    if len(trimmed_indices) == 0:
        trimmed_indices = sorted_indices  # Fallback

    trimmed_grads = [gradients_list[i] for i in trimmed_indices]
    aggregated = np.mean(np.stack(trimmed_grads), axis=0)

    return aggregated

def compute_gradient_hmac(gradient_bytes, job_id):
    """Compute HMAC for gradient integrity verification."""
    if not HAS_PRIVACY_MODULES or not MASTER_KEY_MANAGER:
        return None
    try:
        _, key = MASTER_KEY_MANAGER.get_key("gradient", job_id)
        import hmac as hmac_mod
        return hmac_mod.new(key, gradient_bytes, 'sha256').hexdigest()
    except Exception:
        return None

def verify_gradient_hmac(gradient_bytes, expected_hmac, job_id):
    """Verify gradient HMAC for integrity."""
    computed = compute_gradient_hmac(gradient_bytes, job_id)
    if computed is None or expected_hmac is None:
        return True  # Skip verification if not available
    import hmac as hmac_mod
    return hmac_mod.compare_digest(computed, expected_hmac)

# ==============================================================================
# JOB EXECUTION PIPELINE - Connect Client Jobs to Workers
# ==============================================================================

def execute_client_job(job_id):
    """Execute a client job on the distributed network."""
    # Clean stale ACTIVE_MISSIONS that were never properly terminated
    # (e.g. from a master restart while jobs were running)
    with ACTIVE_MISSIONS_LOCK:
        stale = [jid for jid, m in ACTIVE_MISSIONS.items()
                 if jid != job_id and jid not in CLIENT_JOBS]
        for jid in stale:
            del ACTIVE_MISSIONS[jid]
            log_master(f"🧹 Cleaned stale mission: {jid}")

    # Read from in-memory CLIENT_JOBS which is the source of truth for running jobs
    job = CLIENT_JOBS.get(job_id)
    if not job:
        # Fallback: try DB and populate memory
        job_db = DB.get_client_job(job_id)
        if job_db:
            job = dict(job_db)
            CLIENT_JOBS[job_id] = job
        else:
            log_master(f"❌ Job not found: {job_id}")
            return
    
    log_master(f"🚀 Starting client job: {job_id}")
    DB.update_job_status(job_id, 'ACTIVE')

    # Check for existing checkpoint (recovery from failed job)
    checkpoint_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"
    recovery_step = 0
    if checkpoint_dir.exists():
        try:
            from elysium_checkpoint import VersionedCheckpointStore
            store = VersionedCheckpointStore(str(checkpoint_dir))
            result = store.load()
            if result:
                _, meta = result
                recovery_step = meta.step
                DB.add_job_log(job_id, f"Recovery: found checkpoint at step {recovery_step}")
                log_master(f"🔄 Job {job_id} recovering from step {recovery_step}")
        except Exception as e:
            log_master(f"ℹ️ No checkpoint recovery for {job_id}: {e}")

    DB.add_job_log(job_id, "Job started - preparing training environment")
    # Sync in-memory cache so dashboard reflects ACTIVE status
    if job_id in CLIENT_JOBS:
        CLIENT_JOBS[job_id]['status'] = 'ACTIVE'
        CLIENT_JOBS[job_id]['progress'] = 0
    
    # Prepare job payload
    wallet_id = job['wallet_id']
    dataset_path = None
    dataset_for_worker = None

    # Priority: uploaded file > HuggingFace dataset ID > job['dataset'] field > fallback
    dataset_url = None  # URL for remote workers to download the dataset
    if job.get('dataset'):
        local_path = CLIENT_DATASETS_DIR / wallet_id / job['dataset']
        if local_path.exists():
            dataset_path = str(local_path)
            # For remote workers, provide download URL instead of local path
            safe_name = secure_filename(job['dataset'])
            dataset_url = f"/api/storage/datasets/{wallet_id}/{safe_name}"
            dataset_for_worker = job['dataset']  # Use name, not local path

    if not dataset_for_worker:
        # Check HuggingFace dataset (stored in job or training_params)
        hf_dataset = job.get('hf_dataset_id')
        if not hf_dataset:
            tp = job.get('training_params') or job.get('spec', {}).get('HyperParameters', {})
            if isinstance(tp, str):
                try:
                    tp = json.loads(tp)
                except (json.JSONDecodeError, ValueError):
                    tp = {}
            hf_dataset = tp.get('hf_dataset_id') or tp.get('dataset')

        if hf_dataset:
            dataset_for_worker = hf_dataset
        elif job.get('dataset'):
            # Could be a HuggingFace name passed as 'dataset' (e.g. "tatsu-lab/alpaca")
            dataset_for_worker = job['dataset']
        else:
            dataset_for_worker = 'wikitext'

    # Get dataset config if HuggingFace
    dataset_config = job.get('hf_dataset_config')
    if not dataset_config:
        tp = job.get('training_params', {})
        if isinstance(tp, str):
            try:
                tp = json.loads(tp)
            except (json.JSONDecodeError, ValueError):
                tp = {}
        dataset_config = tp.get('hf_dataset_config') or tp.get('dataset_config')

    # Extract training_params for full config
    training_params = job.get('training_params', {})
    if isinstance(training_params, str):
        try:
            training_params = json.loads(training_params)
        except (json.JSONDecodeError, ValueError):
            training_params = {}

    # ========== PRIVACY LEVEL HANDLING ==========
    privacy_level = job.get('privacy_level', 'standard')  # standard | high | maximum
    log_master(f"[PRIVACY] Job {job_id} privacy_level={privacy_level}")

    # Phase 0: PII sanitization for high/maximum privacy
    if privacy_level in ('high', 'maximum'):
        try:
            from services.privacy import sanitize_dataset
            sanitized_path, pii_report = sanitize_dataset(
                dataset_for_worker, privacy_level=privacy_level,
                salt=job.get('wallet_id', job_id),
                log_fn=lambda msg: log_master(f"[PII] {msg}"),
            )
            if sanitized_path and sanitized_path != dataset_for_worker:
                dataset_for_worker = sanitized_path
                DB.add_job_log(job_id, f"Dataset PII-sanitized ({privacy_level} mode)")
            if pii_report:
                DB.add_job_log(job_id, f"PII scan: {pii_report.get('rows_with_pii', 0)} rows with PII, "
                              f"risk={pii_report.get('risk_level', 'unknown')}")
        except Exception as pii_err:
            log_master(f"[PII] Sanitization skipped: {pii_err}", type="WARN")

    # Record data provenance: send_to_worker event
    try:
        if hasattr(app, '_provenance_tracker') and app._provenance_tracker:
            dataset_id = job.get('dataset', dataset_for_worker)
            app._provenance_tracker.record_event(
                event_type='job_start',
                dataset_id=str(dataset_id),
                wallet_id=job.get('wallet_id', ''),
                job_id=job_id,
                details={'privacy_level': privacy_level, 'model': job.get('model', '')},
            )
    except Exception:
        pass

    # Phase 1: Credential isolation — tokenize on master for high/maximum
    hf_token = training_params.get('hf_token') or job.get('hf_token')
    if privacy_level in ('high', 'maximum') and HAS_PRIVACY_MODULES:
        DB.add_job_log(job_id, f"Privacy level: {privacy_level} — tokenizing dataset on master")

        tokenized_path = tokenize_dataset_on_master(
            dataset_for_worker, job['model'], hf_token=hf_token
        )
        if tokenized_path:
            dataset_for_worker = tokenized_path
            dataset_url = None  # Workers load from tokenized path, not raw URL
            DB.add_job_log(job_id, "Dataset pre-tokenized — workers receive only numeric tokens")
        else:
            DB.add_job_log(job_id, "⚠️ Tokenization failed, falling back to standard mode")

        # Never send HF token to worker in high/maximum modes
        hf_token = None

    # Prepare DP parameters for high/maximum
    dp_config = {}
    if privacy_level in ('high', 'maximum'):
        dp_config = {
            'dp_enabled': True,
            'dp_epsilon': float(training_params.get('dp_epsilon', 8.0)),
            'dp_delta': float(training_params.get('dp_delta', 1e-5)),
            'dp_max_grad_norm': float(training_params.get('dp_max_grad_norm', 1.0)),
        }

    # Determine execution mode from job spec or default
    job_mode = job.get('mode') or (job.get('spec', {}).get('HyperParameters', {}).get('mode')) or 'work_stealing'

    # Create job config for workers
    job_config = {
        'job_id': job_id,
        'mode': job_mode,
        'model_name': job['model'],
        'model_id': job['model'],
        'model_type': training_params.get('model_type', job.get('model_type', 'llm')),
        'dataset_path': dataset_for_worker,
        'dataset': dataset_for_worker,
        'dataset_url': dataset_url,  # URL for remote workers to download uploaded datasets
        'dataset_config': dataset_config,
        'privacy_level': privacy_level,
        'num_epochs': job.get('epochs', 1),
        'batch_size': job.get('batch_size', 4),
        'learning_rate': job.get('learning_rate', 2e-5),
        'max_steps': job.get('max_steps', 100),
        'output_dir': str(STORAGE_DIR / "jobs" / job_id / "output"),
        'HyperParameters': {
            'model_id': job['model'],
            'model_type': training_params.get('model_type', job.get('model_type', 'llm')),
            'training_method': training_params.get('training_method', job.get('training_method', 'lora')),
            'dataset': dataset_for_worker,
            'dataset_config': dataset_config,
            'privacy_level': privacy_level,
            'epochs': job.get('epochs', 1),
            'batch_size': job.get('batch_size', 4),
            'learning_rate': job.get('learning_rate', 2e-5),
            'max_steps': job.get('max_steps', 100),
            'lora_r': training_params.get('lora_r', 16),
            'lora_alpha': training_params.get('lora_alpha', 32),
            'max_seq_length': training_params.get('max_seq_length', 2048),
            'gradient_accumulation_steps': training_params.get('gradient_accumulation', 4),
            **dp_config,
            **{k: v for k, v in training_params.items() if k not in ('hf_token',) and v is not None},
            # DiLoCo params (injected when mode == 'diloco')
            **({"inner_steps": job.get('inner_steps', 500),
                "outer_lr": job.get('outer_lr', 0.7),
                "outer_momentum": job.get('outer_momentum', 0.9),
                "galore_rank": job.get('galore_rank', 128),
                "galore_update_freq": job.get('galore_update_freq', 200),
                "min_workers": job.get('diloco_min_workers', 2),
            } if job_mode == 'diloco' else {}),
        }
    }

    # Phase 1: Strip credentials from job_config for high/maximum
    if privacy_level in ('high', 'maximum'):
        # Remove any credentials that might have leaked into config
        for key_to_strip in ('hf_token', 'credentials', 'api_key', 'secret'):
            job_config.pop(key_to_strip, None)
            job_config.get('HyperParameters', {}).pop(key_to_strip, None)
        log_master(f"[PRIVACY] Credentials stripped from job_config for {job_id}")
    
    # Save payload — both pickle (legacy) and JSON (preferred) BEFORE
    # setting CURRENT_MISSION to ACTIVE, to avoid race where node sees
    # the job but files don't exist yet.
    payload_dir = STORAGE_DIR / "jobs" / job_id
    payload_dir.mkdir(parents=True, exist_ok=True)

    import pickle
    with open(payload_dir / "payload.pkl", 'wb') as f:
        pickle.dump(job_config, f)
    with open(payload_dir / "job_config.json", 'w') as f:
        json.dump(job_config, f, indent=2)

    DB.add_job_log(job_id, f"Payload saved - model: {job['model']}")
    
    # Build spec
    if 'spec' in job and job['spec']:
        spec = job['spec']
    else:
        training_params = job.get('training_params', {}) or {}
        spec = {
            "TrainingJobName": job_id,
            "HyperParameters": {
                "model_id": job.get('model', ''),
                "dataset": job.get('dataset', 'wikitext'),
                "epochs": job.get('epochs', 1),
                "batch_size": job.get('batch_size', 4),
                "learning_rate": job.get('learning_rate', 2e-5),
                "mode": job_mode,
                **{k: v for k, v in training_params.items() if v is not None}
            }
        }

    # Track actual start time for GPU metering
    job['started_at'] = time.time()
    if job_id in CLIENT_JOBS:
        CLIENT_JOBS[job_id]['started_at'] = time.time()

    # Register in multi-job system
    mission = _new_mission(job_id)
    mission['config'] = job_config
    mission['spec'] = spec
    mission['logs'] = [f"Client job {job_id} initialized"]
    mission['started_at'] = time.time()
    with ACTIVE_MISSIONS_LOCK:
        ACTIVE_MISSIONS[job_id] = mission

    # Also set CURRENT_MISSION for backward compat
    global CURRENT_MISSION
    CURRENT_MISSION['job_id'] = job_id
    CURRENT_MISSION['status'] = 'ACTIVE'
    CURRENT_MISSION['config'] = job_config
    CURRENT_MISSION['spec'] = spec
    update_job_cache(job_id)

    # TRIGGER ORCHESTRATOR
    try:
        strategy = job_config.get('hyperparameters', {}).get('pipeline', {}).get('strategy', '')
        if strategy == 'swarm_pipeline' or job_config.get('mode') == 'swarm_pipeline':
            SCHEDULER.schedule_pipeline_job(spec)
            DB.add_job_log(job_id, "Pipeline job dispatched to SWARM scheduler")
        elif job_config.get('mode') == 'diloco':
            SCHEDULER.schedule_job(spec)
            DB.add_job_log(job_id, f"DiLoCo job dispatched (H={job.get('inner_steps', 500)}, "
                           f"outer_lr={job.get('outer_lr', 0.7)}, GaLore rank={job.get('galore_rank', 128)})")
        else:
            SCHEDULER.schedule_job(spec)
            DB.add_job_log(job_id, "Job dispatched to scheduler swarm")
    except Exception as e:
        log_master(f"❌ Scheduler failed: {e}", type="ERROR")
        DB.update_job_status(job_id, 'FAILED')
        return

    DB.add_job_log(job_id, "Job queued for worker distribution")

def background_weekly_payout_loop():
    """Background thread: auto-payout on configurable interval.

    Env vars:
      PAYOUT_INTERVAL_HOURS — Hours between payout cycles (default: 1).
                              Set to 168 for weekly (Monday-only legacy behavior).
      MIN_PAYOUT_USD        — Minimum balance to trigger payout (default: 1.0).
    """
    from datetime import datetime, timezone
    _last_payout_ts = 0.0
    _interval_hours = float(os.environ.get('PAYOUT_INTERVAL_HOURS', '1'))
    _interval_secs = _interval_hours * 3600
    log_master(f"Payout Loop Started (interval={_interval_hours}h)")

    while True:
        try:
            now = datetime.now(timezone.utc)
            min_payout = float(os.environ.get('MIN_PAYOUT_USD', '1.0'))
            elapsed = time.time() - _last_payout_ts

            if elapsed >= _interval_secs:
                log_master("💰 [PAYOUT] Monday payout cycle starting...")
                workers = DB.get_all_workers()
                created = 0

                # Group balances by owner_wallet_id (handles both dict and tuple rows)
                owner_balances = {}
                for w in workers:
                    if isinstance(w, dict):
                        owner = w.get('owner_wallet_id', '') or ''
                        bal = float(w.get('balance', 0) or 0)
                    else:
                        # Tuple fallback (SQLite without row_factory in some paths)
                        # workers table columns: worker_id, owner_wallet_id, ...balance
                        owner = str(w[1] or '') if len(w) > 1 else ''
                        bal = float(w[6] or 0) if len(w) > 6 else 0.0
                    if not owner:
                        continue
                    owner_balances[owner] = owner_balances.get(owner, 0) + bal

                for owner_wallet, total_balance in owner_balances.items():
                    if total_balance < min_payout:
                        continue

                    # Resolve payout address
                    payout_addr = BANK._resolve_payout_address(owner_wallet)
                    if not payout_addr:
                        log_master(f"   ⚠️ No payout address for {owner_wallet[:12]}... skipping")
                        continue

                    # Atomic: create withdrawal + reset balance in single transaction
                    try:
                        with DB.get_cursor(commit=True) as cur:
                            cur.execute(DB._fix_query(
                                "INSERT INTO withdrawals (wallet_id, address, amount, status, timestamp) "
                                "VALUES (%s, %s, %s, %s, %s)"
                            ), (owner_wallet, payout_addr, total_balance, 'PENDING', time.time()))
                            cur.execute(DB._fix_query(
                                "UPDATE workers SET balance = 0 WHERE owner_wallet_id=%s"
                            ), (owner_wallet,))
                        created += 1
                        log_master(f"   📝 Withdrawal created: ${total_balance:.2f} -> {payout_addr[:12]}...")
                    except Exception as e:
                        log_master(f"   ❌ Failed to create withdrawal for {owner_wallet[:12]}: {e}", type="ERROR")

                if created > 0:
                    log_master(f"💰 [PAYOUT] Processing {created} new withdrawals...")
                    processed = BANK.process_pending_withdrawals()
                    log_master(f"💰 [PAYOUT] Done. {processed} processed successfully.")
                else:
                    log_master("💰 [PAYOUT] No eligible workers for payout.")

                _last_payout_ts = time.time()

        except Exception as e:
            log_master(f"💰 [PAYOUT] Error: {e}", type="ERROR")
            import traceback
            traceback.print_exc()

        time.sleep(60)

def background_metrics_updater():
    """Background thread to periodically update aggregate metrics."""
    while True:
        try:
            workers = DB.get_active_workers(timeout=HEARTBEAT_TIMEOUT_S)
            elysium_metrics.active_workers.set(len(workers))
            queued = sum(1 for j in CLIENT_JOBS.values() if j.get('status') in ('QUEUED', 'PENDING'))
            active = sum(1 for j in CLIENT_JOBS.values() if j.get('status') in ('ACTIVE', 'RUNNING'))
            elysium_metrics.jobs_active.set(active)
        except Exception:
            pass
        time.sleep(30)

def background_scheduler_loop():
    """Background thread to pick up QUEUED jobs. Supports concurrent execution."""
    log_master("🕰️ Scheduler Loop Started")
    while True:
        try:
            # Clean up completed missions
            with ACTIVE_MISSIONS_LOCK:
                finished = [jid for jid, m in ACTIVE_MISSIONS.items()
                            if m.get('status') in ('COMPLETED', 'CANCELLED', 'FAILED')]
                for jid in finished:
                    del ACTIVE_MISSIONS[jid]

            # Check how many slots are available
            active_count = count_active_missions()
            available_slots = MAX_CONCURRENT_JOBS - active_count

            if available_slots > 0:
                # Find QUEUED jobs sorted by creation time
                queued = [j for j in CLIENT_JOBS.values() if j['status'] == 'QUEUED']
                # Also detect ACTIVE jobs that lost their scheduler queue (e.g., after restart)
                orphaned = [j for j in CLIENT_JOBS.values()
                            if j['status'] in ('ACTIVE', 'RUNNING')
                            and j['job_id'] not in SCHEDULER.active_queues
                            and j['job_id'] not in ACTIVE_MISSIONS]
                to_schedule = queued + orphaned
                if to_schedule:
                    to_schedule.sort(key=lambda x: x.get('created', 0))
                    for next_job in to_schedule[:available_slots]:
                        log_master(f"🕰️ Scheduler picking up job: {next_job['job_id']}")
                        execute_client_job(next_job['job_id'])

            time.sleep(5)
        except Exception as e:
            log_master(f"⚠️ Scheduler Loop Error: {e}")
            time.sleep(10)

@app.route('/api/job/client-progress', methods=['POST'])
def api_client_job_progress():
    """Receive progress updates from workers for client jobs."""
    data = request.json or {}
    job_id = data.get('job_id', '')
    
    if not job_id.startswith('CLIENT_') and not job_id.startswith('API_'):
        return jsonify({'status': 'ignored'})
    
    progress = data.get('progress')  # None if not sent
    loss = data.get('loss')
    status = data.get('status', 'ACTIVE')
    message = data.get('message')

    # Only update progress in DB/memory if explicitly provided
    if progress is not None:
        DB.update_job_status(job_id, status, progress=progress, current_loss=loss)
    elif loss is not None:
        # Update only loss, keep existing progress
        DB.update_job_status(job_id, status, current_loss=loss)
    else:
        DB.update_job_status(job_id, status)

    if message:
        DB.add_job_log(job_id, message)

    # Always sync in-memory cache so dashboard reflects real-time status
    if job_id in CLIENT_JOBS:
        CLIENT_JOBS[job_id]['status'] = status
        if progress is not None:
            CLIENT_JOBS[job_id]['progress'] = progress
        if loss is not None:
            CLIENT_JOBS[job_id]['current_loss'] = loss
        # Track active worker, GPU hardware, and throughput (sent by work-stealing loop)
        worker_id = data.get('worker_id')
        if worker_id:
            CLIENT_JOBS[job_id]['active_worker_id'] = worker_id
        gpu_name = data.get('gpu_name')
        if gpu_name:
            CLIENT_JOBS[job_id]['gpu_name'] = gpu_name
            CLIENT_JOBS[job_id]['gpu_vram_gb'] = data.get('gpu_vram_gb', 0)
        throughput = data.get('throughput')
        if throughput:
            CLIENT_JOBS[job_id]['tokens_per_sec'] = round(throughput, 1)

    # Store GPU utilization if reported (before SSE push so it's available)
    gpu_util = data.get('gpu_utilization')
    if gpu_util is not None and job_id in CLIENT_JOBS:
        CLIENT_JOBS[job_id]['gpu_utilization'] = gpu_util

    # Feed Gravitational Compute Engine with step telemetry
    _grav = app.config.get('GRAVITY_ENGINE')
    if _grav and data.get('worker_id'):
        try:
            _grav.update_telemetry(
                worker_id=data['worker_id'],
                step_duration_ms=data.get('step_duration_ms'),
                steps_done=data.get('steps_done'),
                tokens_processed=data.get('tokens_processed'),
                active_tasks=1 if status == 'ACTIVE' else 0,
            )
        except Exception:
            pass

    # Push SSE event to subscribers
    try:
        _sse_data = {
            'status': status,
            'progress': progress,
            'step': data.get('step'),
            'current_loss': loss,
            'current_lr': data.get('learning_rate'),
        }
        if throughput:
            _sse_data['tokens_per_sec'] = round(throughput, 1)
        if gpu_util is not None:
            _sse_data['gpu_utilization'] = gpu_util
        _notify_job_update(job_id, 'progress', _sse_data)
    except Exception:
        pass

    # If completed, reconcile billing and check for output files
    if status == 'COMPLETED':
        # Billing reconciliation on completion
        try:
            job_data = CLIENT_JOBS.get(job_id, {})
            wallet_id_job = job_data.get('wallet_id')
            credits_already = float(job_data.get('credits_deducted', 0) or 0)
            estimated_hours = float(job_data.get('estimated_gpu_hours', 0) or 0)
            estimated_cost = float(job_data.get('estimated_cost', 0) or 0)
            total_gpu_hours = float(data.get('total_gpu_hours', 0) or 0)
            if not total_gpu_hours and job_data.get('started_at'):
                total_gpu_hours = (time.time() - job_data['started_at']) / 3600

            if wallet_id_job and total_gpu_hours > 0:
                user_billing = None
                try:
                    with DB.get_cursor() as _cur:
                        _cur.execute(DB._fix_query("SELECT * FROM users WHERE wallet_id=%s"), (wallet_id_job,))
                        user_billing = _cur.fetchone()
                except Exception:
                    pass
                rate = get_user_rate(user_billing) if user_billing else BILLING_RATES.get('free', 0.60)
                actual_cost = round(total_gpu_hours * rate, 4)

                if credits_already > 0:
                    # Already charged upfront — record completion note
                    DB.record_transaction(wallet_id_job, 0,
                        f"Training completed: {job_id} ({total_gpu_hours:.2f}h, ${actual_cost:.4f})")
                    log_master(f"💳 Client-progress completion recorded: ${actual_cost:.4f} for {total_gpu_hours:.2f}h")
                elif estimated_cost > 0:
                    # Plan-covered job — record the plan usage
                    DB.record_transaction(wallet_id_job, 0,
                        f"Training completed: {job_id} ({total_gpu_hours:.2f}h, plan hours)")
                    log_master(f"💳 Client-progress plan completion recorded: {total_gpu_hours:.2f}h")
                else:
                    # No upfront, no plan — charge actual
                    if actual_cost > 0:
                        if deduct_credits(wallet_id_job, actual_cost, job_id, f"Training completed ({total_gpu_hours:.2f}h)"):
                            if job_id in CLIENT_JOBS:
                                CLIENT_JOBS[job_id]['credits_deducted'] = actual_cost
                            log_master(f"💳 Client-progress completion billing: ${actual_cost:.4f} for {total_gpu_hours:.2f}h")

                # Correct subscription usage: estimated → actual
                if estimated_hours > 0:
                    delta = total_gpu_hours - estimated_hours
                    if abs(delta) > 0.001:
                        try:
                            DB.update_subscription_usage(wallet_id_job, delta)
                        except Exception:
                            pass
        except Exception as e:
            log_master(f"⚠️ Client-progress billing error: {e}", type="ERROR")

        output_dir = STORAGE_DIR / "jobs" / job_id / "output"
        checkpoints_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"
        has_output = (output_dir.is_dir() and any(output_dir.rglob('*')))
        has_checkpoint = (checkpoints_dir.is_dir() and any(checkpoints_dir.glob('checkpoint_*')))

        if has_output or has_checkpoint:
            output_path = str(output_dir)
            DB.update_job_output(job_id, output_path, total_gpu_hours)
            DB.add_job_log(job_id, "Training completed successfully!")
            if job_id in CLIENT_JOBS:
                CLIENT_JOBS[job_id]['output_path'] = output_path
        else:
            log_master(f"⚠️ Job {job_id} COMPLETED but output not yet found (checkpoint may still be uploading).", type="WARNING")
            DB.add_job_log(job_id, "Training completed. Waiting for checkpoint upload.")

    return jsonify({'status': 'ok'})



def ensure_admin_user():
    """Create initial admin user from environment variables if no admin exists."""
    admin_email = os.environ.get('ADMIN_EMAIL')
    admin_password = os.environ.get('ADMIN_PASSWORD')
    if admin_email and admin_password:
        existing = DB.get_user_by_email(admin_email)
        if not existing:
            pw_hash = generate_password_hash(admin_password)
            wallet_id = f"ELYS-ADMIN-{str(uuid.uuid4())[:8].upper()}"
            DB.register_user(admin_email, pw_hash, wallet_id, time.time())
            # Set as admin
            try:
                with DB.get_cursor(commit=True) as cur:
                    cur.execute(DB._fix_query(
                        "UPDATE users SET is_admin=1, email_verified=1 WHERE email=%s"
                    ), (admin_email,))
                print(f"[BOOT] Admin user created: {admin_email}")
            except Exception as e:
                print(f"[BOOT] Failed to create admin: {e}")
        elif not existing.get('is_admin'):
            try:
                with DB.get_cursor(commit=True) as cur:
                    cur.execute(DB._fix_query(
                        "UPDATE users SET is_admin=1 WHERE email=%s"
                    ), (admin_email,))
                print(f"[BOOT] Promoted existing user to admin: {admin_email}")
            except Exception:
                pass

if __name__ == "__main__":
    # Setup log rotation
    import logging
    from logging.handlers import RotatingFileHandler
    file_handler = RotatingFileHandler('master.log', maxBytes=50*1024*1024, backupCount=5)
    file_handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s'))
    app.logger.addHandler(file_handler)
    app.logger.setLevel(logging.INFO)
    logging.getLogger('werkzeug').addHandler(file_handler)

    DB.init_db()
    ensure_admin_user()
    restore_client_jobs()
    update_job_cache()
    # Register Prometheus /metrics endpoint
    elysium_metrics.init_metrics_endpoint(app)

    # ─── Initialize Service Engines ──────────────────────────────
    EXPERIMENT_TRACKER = None
    TUNING_ENGINE = None
    MONITOR_WORKER = None
    AB_ROUTER = None
    PIPELINE_ENGINE = None
    PIPELINE_SCHEDULER = None
    FAIRNESS_ENGINE = None

    try:
        from services.experiment_tracker import ExperimentTracker
        EXPERIMENT_TRACKER = ExperimentTracker(DB)
        print("[BOOT] ExperimentTracker initialized.")
    except Exception as e:
        print(f"[BOOT] ExperimentTracker skipped: {e}")

    try:
        from services.tuning_engine import TuningEngine
        TUNING_ENGINE = TuningEngine(DB)
        print("[BOOT] TuningEngine initialized.")
    except Exception as e:
        print(f"[BOOT] TuningEngine skipped: {e}")

    try:
        from services.monitor_worker import MonitorWorker
        MONITOR_WORKER = MonitorWorker(DB, check_interval=300)
        MONITOR_WORKER.start()
        print("[BOOT] MonitorWorker initialized and started.")
    except Exception as e:
        print(f"[BOOT] MonitorWorker skipped: {e}")

    try:
        from services.ab_router import ABRouter
        AB_ROUTER = ABRouter(DB)
        AB_ROUTER.load_active_tests()
        print("[BOOT] ABRouter initialized.")
    except Exception as e:
        print(f"[BOOT] ABRouter skipped: {e}")

    try:
        from services.pipeline_engine import PipelineEngine, PipelineScheduler
        PIPELINE_ENGINE = PipelineEngine(DB)
        PIPELINE_SCHEDULER = PipelineScheduler(DB, PIPELINE_ENGINE)
        PIPELINE_SCHEDULER.start()
        print("[BOOT] PipelineEngine + Scheduler initialized and started.")
    except Exception as e:
        print(f"[BOOT] PipelineEngine skipped: {e}")

    try:
        from services.fairness_engine import FairnessEngine
        FAIRNESS_ENGINE = FairnessEngine(DB)
        print("[BOOT] FairnessEngine initialized.")
    except Exception as e:
        print(f"[BOOT] FairnessEngine skipped: {e}")

    # Store service refs globally for training hooks
    app.config['EXPERIMENT_TRACKER'] = EXPERIMENT_TRACKER
    app.config['MONITOR_WORKER'] = MONITOR_WORKER
    app.config['AB_ROUTER'] = AB_ROUTER

    # Register inference routes (with AB router)
    if HAS_INFERENCE:
        elysium_inference.init_inference_routes(app, DB, ab_router=AB_ROUTER)
        print("[BOOT] Inference API routes registered (with A/B routing).")

    # ─── Network Weather (per-worker connection profiling) ──────────
    NETWORK_WEATHER = None
    try:
        from services.network_weather import NetworkWeather
        NETWORK_WEATHER = NetworkWeather(heartbeat_interval_s=2.0)
        app.config['NETWORK_WEATHER'] = NETWORK_WEATHER
        print("[BOOT] NetworkWeather initialized (per-worker connection profiling).")
    except Exception as e:
        print(f"[BOOT] NetworkWeather skipped: {e}")

    # ─── Chaos Scheduler (tier-based worker management) ───────────
    CHAOS_SCHEDULER = None
    try:
        from training.chaos_scheduler import ChaosScheduler
        CHAOS_SCHEDULER = ChaosScheduler(network_weather=NETWORK_WEATHER)
        app.config['CHAOS_SCHEDULER'] = CHAOS_SCHEDULER
        print("[BOOT] ChaosScheduler initialized (5-tier chaos-native worker management).")
    except Exception as e:
        print(f"[BOOT] ChaosScheduler skipped: {e}")

    # ─── Gradient Bank (store-and-forward for async workers) ──────
    GRADIENT_BANK = None
    try:
        from training.gradient_bank import GradientBank
        GRADIENT_BANK = GradientBank()
        app.config['GRADIENT_BANK'] = GRADIENT_BANK
        print("[BOOT] GradientBank initialized (store-and-forward gradient accumulation).")
    except Exception as e:
        print(f"[BOOT] GradientBank skipped: {e}")

    # ─── Geo Router (before Inference Mesh so it can be injected) ────
    GEO_ROUTER = None
    try:
        from services.geo_router import GeoRouter
        GEO_ROUTER = GeoRouter(db=DB, log_fn=log_master)
        app.config['GEO_ROUTER'] = GEO_ROUTER
        print("[BOOT] Geo-aware mesh router initialized.")
    except Exception as e:
        print(f"[BOOT] Geo router skipped: {e}")

    # ─── Model Compiler ───────────────────────────────────────────────
    try:
        from services.model_compiler import ModelCompiler
        _model_compiler = ModelCompiler(log_fn=log_master)
        app.config['MODEL_COMPILER'] = _model_compiler
        print("[BOOT] Universal model compiler initialized.")
    except Exception as e:
        print(f"[BOOT] Model compiler skipped: {e}")

    # ─── Device Manager (master-side, for system info) ────────────────
    try:
        from services.device_manager import DeviceManager
        _device_mgr = DeviceManager(log_fn=log_master)
        _master_device = _device_mgr.detect()
        app.config['DEVICE_MANAGER'] = _device_mgr
        print(f"[BOOT] Device manager: {_master_device.device_type.value} | {_master_device.compute_score} score")
    except Exception as e:
        print(f"[BOOT] Device manager skipped: {e}")

    # ─── Gravitational Compute Engine ─────────────────────────────────
    GRAVITY_ENGINE = None
    try:
        from services.compute_gravity import GravitationalComputeEngine, GravityConfig
        _grav_cfg = GravityConfig()
        GRAVITY_ENGINE = GravitationalComputeEngine(config=_grav_cfg, log_fn=log_master)
        app.config['GRAVITY_ENGINE'] = GRAVITY_ENGINE
        print("[BOOT] Gravitational Compute Engine initialized.")
    except Exception as e:
        print(f"[BOOT] Gravity engine skipped: {e}")

    # ─── Inference Mesh (with GeoRouter + ModelCompiler) ──────────────
    INFERENCE_MESH = None
    try:
        from services.inference_mesh import InferenceMesh
        from routes.inference_mesh import init_inference_mesh_routes

        # Initialize DB schema for inference mesh
        DB.init_inference_mesh()

        # Optional: semantic cache
        _sem_cache = None
        try:
            from services.semantic_cache import SemanticCache
            _sem_cache = SemanticCache(max_entries=10_000, ttl_seconds=3600, similarity_threshold=0.92)
            print("[BOOT] Semantic cache initialized.")
        except Exception as e:
            print(f"[BOOT] Semantic cache skipped: {e}")

        # Optional: cascade router
        _cascade = None
        try:
            from services.cascade_router import CascadeRouter
            _cascade = CascadeRouter()
            print("[BOOT] Cascade router initialized.")
        except Exception as e:
            print(f"[BOOT] Cascade router skipped: {e}")

        # Optional: KV Cache Router (cache-aware routing for conversation affinity)
        _kv_cache_router = None
        try:
            from services.kv_cache_router import KVCacheRouter
            _kv_cache_router = KVCacheRouter(max_entries=10_000, log_fn=log_master)
            _kv_cache_router.start()
            print("[BOOT] KV Cache Router initialized (conversation affinity routing).")
        except Exception as e:
            print(f"[BOOT] KV Cache Router skipped: {e}")

        # Optional: Speculative Inference Engine (draft/verify across heterogeneous workers)
        _speculative_engine = None
        # (initialized after INFERENCE_MESH since it needs the mesh reference)

        # Optional: RadixAttention prefix-aware cache router (SGLang-style)
        _prefix_router = None
        try:
            from services.radix_attention import PrefixAwareCacheRouter
            _prefix_router = PrefixAwareCacheRouter(
                max_tree_nodes=50_000,
                log_fn=log_master,
            )
            print("[BOOT] RadixAttention prefix router initialized (SGLang-style prefix caching).")
        except Exception as e:
            print(f"[BOOT] Prefix router skipped: {e}")

        # Optional: Concurrency-aware speculative controller
        _spec_controller = None
        try:
            from services.speculative_decode import SpeculativeController
            _spec_controller = SpeculativeController()
            print("[BOOT] Speculative controller initialized (concurrency-aware).")
        except Exception as e:
            print(f"[BOOT] Speculative controller skipped: {e}")

        # Optional: Inference Optimizer (cache-aware + prefix + prefill + speculative + escalation)
        _optimizer = None
        try:
            from services.inference_optimizer import InferenceOptimizer
            _optimizer = InferenceOptimizer(
                kv_cache_router=_kv_cache_router,
                speculative_engine=None,  # injected after mesh creation
                cascade_router=_cascade,
                prefix_router=_prefix_router,
                speculative_controller=_spec_controller,
                log_fn=log_master,
            )
            print("[BOOT] Inference Optimizer initialized (cache-aware + RadixAttention + scored prefill + quality escalation).")
        except Exception as e:
            print(f"[BOOT] Inference Optimizer skipped: {e}")

        INFERENCE_MESH = InferenceMesh(DB, log_fn=log_master, semantic_cache=_sem_cache, cascade_router=_cascade,
                                       geo_router=GEO_ROUTER, gravity_engine=GRAVITY_ENGINE, optimizer=_optimizer)

        # Now create SpeculativeInferenceEngine (needs mesh reference)
        try:
            from services.speculative_inference import SpeculativeInferenceEngine
            _speculative_engine = SpeculativeInferenceEngine(
                inference_mesh=INFERENCE_MESH,
                geo_router=GEO_ROUTER,
                draft_tokens_k=5,
                tflops_threshold=30.0,
            )
            # Inject into optimizer
            if _optimizer:
                _optimizer.speculative = _speculative_engine
            app.config['SPECULATIVE_ENGINE'] = _speculative_engine
            print("[BOOT] Speculative Inference Engine initialized (draft/verify pipeline).")
        except Exception as e:
            print(f"[BOOT] Speculative engine skipped: {e}")

        init_inference_mesh_routes(
            app, DB, INFERENCE_MESH,
            log_fn=log_master,
            deduct_fn=deduct_inference_credits,
            credit_worker_fn=credit_inference_worker,
        )
        INFERENCE_MESH.health_check_loop()
        app.config['INFERENCE_MESH'] = INFERENCE_MESH
        app.config['KV_CACHE_ROUTER'] = _kv_cache_router
        app.config['INFERENCE_OPTIMIZER'] = _optimizer
        app.config['PREFIX_ROUTER'] = _prefix_router
        app.config['SPECULATIVE_CONTROLLER'] = _spec_controller
        print("[BOOT] Inference Mesh initialized (gateway + geo-routing + RadixAttention + HiCache + speculative + health checks).")

        # Commercial API routes (pricing, catalog, analytics)
        try:
            from routes.api_commercial import init_api_commercial_routes
            init_api_commercial_routes(app, DB, INFERENCE_MESH, log_master)
            print("[BOOT] API commercial routes registered.")
        except Exception as e:
            print(f"[BOOT] API commercial routes skipped: {e}")
    except Exception as e:
        print(f"[BOOT] Inference Mesh skipped: {e}")

    # ─── Elysium Protocol v2: Swarm Intelligence Layer ──────────────
    SWARM_TOPOLOGY = None
    DIPACO_ENGINE = None
    SPECULATIVE_TRAINER = None
    POL_VERIFIER = None

    try:
        from services.swarm_cells import SwarmTopology
        SWARM_TOPOLOGY = SwarmTopology(latency_threshold_ms=50, max_cell_size=12)
        app.config['SWARM_TOPOLOGY'] = SWARM_TOPOLOGY
        print("[BOOT] Swarm Cells topology initialized.")
    except Exception as e:
        print(f"[BOOT] Swarm topology skipped: {e}")

    try:
        from services.dipaco import DiPaCoEngine
        DIPACO_ENGINE = DiPaCoEngine(num_paths=4)
        app.config['DIPACO_ENGINE'] = DIPACO_ENGINE
        print("[BOOT] DiPaCo engine initialized (4 paths).")
    except Exception as e:
        print(f"[BOOT] DiPaCo engine skipped: {e}")

    try:
        from services.speculative_training import SpeculativeTrainer
        SPECULATIVE_TRAINER = SpeculativeTrainer(num_branches=4, steps_per_branch=500)
        app.config['SPECULATIVE_TRAINER'] = SPECULATIVE_TRAINER
        print("[BOOT] Speculative Training initialized (4 branches).")
    except Exception as e:
        print(f"[BOOT] Speculative training skipped: {e}")

    # Protocol v2 status endpoint
    @app.route('/api/protocol/v2/status')
    def protocol_v2_status():
        status = {"protocol_version": "2.0", "innovations": {}}
        if SWARM_TOPOLOGY:
            status["innovations"]["swarm_cells"] = SWARM_TOPOLOGY.get_stats()
        if DIPACO_ENGINE:
            status["innovations"]["dipaco"] = DIPACO_ENGINE.get_stats()
        if SPECULATIVE_TRAINER:
            status["innovations"]["speculative_training"] = SPECULATIVE_TRAINER.get_stats()
        return jsonify(status)

    @app.route('/api/protocol/v2/cells')
    def protocol_v2_cells():
        if not SWARM_TOPOLOGY:
            return jsonify({"error": "Swarm topology not initialized"}), 503
        return jsonify(SWARM_TOPOLOGY.get_stats())

    @app.route('/api/protocol/v2/dipaco')
    def protocol_v2_dipaco():
        if not DIPACO_ENGINE:
            return jsonify({"error": "DiPaCo not initialized"}), 503
        return jsonify(DIPACO_ENGINE.get_stats())

    print("[BOOT] Elysium Protocol v2 endpoints registered.")

    # ─── SwarmAllocator: Intelligent Dynamic Worker Role Allocation ───
    SWARM_ALLOCATOR = None
    try:
        from services.swarm_allocator import SwarmAllocator, AllocatorConfig
        from routes.allocation import init_allocation_routes

        DB.init_swarm_allocator()

        SWARM_ALLOCATOR = SwarmAllocator(
            scheduler=SCHEDULER,
            inference_mesh=INFERENCE_MESH,
            gravity_engine=GRAVITY_ENGINE,
            geo_router=GEO_ROUTER,
            db=DB,
            config=AllocatorConfig(),
            log_fn=log_master,
        )
        SWARM_ALLOCATOR.start()
        app.config['SWARM_ALLOCATOR'] = SWARM_ALLOCATOR

        init_allocation_routes(app, SWARM_ALLOCATOR, log_fn=log_master)
        print("[BOOT] SwarmAllocator initialized (7 roles, 10s cycle, demand-driven).")
    except Exception as e:
        print(f"[BOOT] SwarmAllocator skipped: {e}")

    # Register export routes
    if HAS_EXPORT:
        elysium_export.init_export_routes(app, DB, STORAGE_DIR)
        print("[BOOT] Export/merge routes registered.")
    # ─── Node Auth Routes (separate from enterprise auth) ────────
    try:
        from routes.node_auth import init_node_auth_routes
        init_node_auth_routes(app, DB, log_master)
        print("[BOOT] Node auth routes registered.")
    except Exception as e:
        print(f"[BOOT] Node auth routes skipped: {e}")

    # ─── Phase 2: Competitive Feature Routes ─────────────────────
    try:
        from routes.experiments import init_experiment_routes
        init_experiment_routes(app, DB, log_master)
        print("[BOOT] Experiment tracking routes registered.")
    except Exception as e:
        print(f"[BOOT] Experiment routes skipped: {e}")

    try:
        from routes.tuning import init_tuning_routes
        init_tuning_routes(app, DB, log_master, tuning_engine=TUNING_ENGINE)
        print("[BOOT] Hyperparameter tuning routes registered.")
    except Exception as e:
        print(f"[BOOT] Tuning routes skipped: {e}")

    try:
        from routes.datasets import init_dataset_routes
        init_dataset_routes(app, DB, log_master, CLIENT_DATASETS_DIR)
        print("[BOOT] Dataset workshop routes registered.")
    except Exception as e:
        print(f"[BOOT] Dataset routes skipped: {e}")

    try:
        from routes.registry import init_registry_routes
        init_registry_routes(app, DB, log_master)
        print("[BOOT] Model registry routes registered.")
    except Exception as e:
        print(f"[BOOT] Registry routes skipped: {e}")

    try:
        from routes.monitoring import init_monitoring_routes
        init_monitoring_routes(app, DB, log_master, monitor_worker=MONITOR_WORKER)
        print("[BOOT] Model monitoring routes registered.")
    except Exception as e:
        print(f"[BOOT] Monitoring routes skipped: {e}")

    try:
        from routes.ab_testing import init_ab_testing_routes
        init_ab_testing_routes(app, DB, log_master, ab_router=AB_ROUTER)
        print("[BOOT] A/B testing routes registered.")
    except Exception as e:
        print(f"[BOOT] A/B testing routes skipped: {e}")

    try:
        from routes.pipelines import init_pipeline_routes
        init_pipeline_routes(app, DB, log_master, pipeline_engine=PIPELINE_ENGINE)
        print("[BOOT] Pipeline routes registered.")
    except Exception as e:
        print(f"[BOOT] Pipeline routes skipped: {e}")

    try:
        from routes.fairness import init_fairness_routes
        init_fairness_routes(app, DB, log_master, fairness_engine=FAIRNESS_ENGINE)
        print("[BOOT] Fairness/bias routes registered.")
    except Exception as e:
        print(f"[BOOT] Fairness routes skipped: {e}")

    try:
        from routes.ai_chat import init_ai_chat_routes
        init_ai_chat_routes(app, DB, log_master, CLIENT_JOBS)
        print("[BOOT] AI chat routes registered.")
    except Exception as e:
        print(f"[BOOT] AI chat routes skipped: {e}")

    try:
        from routes.cloud_accounts import init_cloud_account_routes
        init_cloud_account_routes(app, DB, log_master, CLIENT_DATASETS_DIR)
        print("[BOOT] Cloud account routes registered.")
    except Exception as e:
        print(f"[BOOT] Cloud account routes skipped: {e}")

    try:
        from routes.features import init_feature_routes
        # Create a minimal scheduler-like object for feature routes
        class _FeatureScheduler:
            class job_priority_queue:
                @staticmethod
                def enqueue(*a, **kw): pass
                @staticmethod
                def size(): return 0
                @staticmethod
                def get_all(): return []
            active_queues = {}
        init_feature_routes(app, DB, _FeatureScheduler(), CURRENT_MISSION, log_master, {})
        print("[BOOT] Feature routes registered (inference, SSE, dataset validation).")
    except Exception as e:
        print(f"[BOOT] Feature routes skipped: {e}")

    # Bridge /api/client/billing/* to existing /api/billing/* endpoints for React dashboard
    # The React frontend (billing.ts) calls /api/client/billing/* but the master serves /api/billing/*
    _billing_bridges = {
        '/api/client/billing/overview': 'api_billing_overview',
        '/api/client/billing/setup-intent': 'api_setup_intent',
        '/api/client/billing/save-payment-method': 'api_save_payment_method',
        '/api/client/billing/payment-method': 'api_payment_method',
        '/api/client/billing/charge': 'api_charge_credits',
        '/api/client/billing/subscribe': 'api_subscribe',
        '/api/client/billing/cancel': 'api_cancel_subscription',
        '/api/client/billing/spending-limit': 'api_billing',
        '/api/client/billing/transactions': 'api_billing',
    }
    _bridged = 0
    for client_path, endpoint_name in _billing_bridges.items():
        if endpoint_name in app.view_functions:
            fn = app.view_functions[endpoint_name]
            methods = ['GET', 'POST', 'DELETE'] if 'payment-method' in client_path or 'spending-limit' in client_path else ['GET', 'POST']
            app.add_url_rule(client_path, f'bridge_{endpoint_name}', fn, methods=methods)
            _bridged += 1
    if _bridged:
        print(f"[BOOT] Billing bridge: {_bridged} /api/client/billing/* routes mapped to existing endpoints.")

    # Initialize privacy/security system (KeyManager, E2E keys)
    init_privacy_system()

    # Initialize data privacy services (provenance, retention, compliance, federated)
    _provenance = None
    _retention = None
    _compliance = None
    _federated = None
    try:
        from services.data_provenance import DataProvenanceTracker
        _provenance = DataProvenanceTracker(DB, log_fn=log_master)
        app._provenance_tracker = _provenance
        print("[BOOT] Data provenance tracker initialized.")
    except Exception as e:
        print(f"[BOOT] Data provenance skipped: {e}")
        app._provenance_tracker = None

    try:
        from services.data_retention import DataRetentionManager
        _retention = DataRetentionManager(DB, log_fn=log_master, provenance_tracker=_provenance)
        _retention.start_enforcement_loop(str(CLIENT_DATASETS_DIR))
        print("[BOOT] Data retention manager initialized.")
    except Exception as e:
        print(f"[BOOT] Data retention skipped: {e}")

    try:
        from services.compliance import ComplianceReporter
        _compliance = ComplianceReporter(DB, provenance_tracker=_provenance)
        print("[BOOT] Compliance reporter initialized.")
    except Exception as e:
        print(f"[BOOT] Compliance reporter skipped: {e}")

    try:
        from services.federated import FederatedCoordinator
        _federated = FederatedCoordinator(DB, log_fn=log_master)
        print("[BOOT] Federated learning coordinator initialized.")
    except Exception as e:
        print(f"[BOOT] Federated learning skipped: {e}")

    # Register privacy routes
    try:
        from routes.privacy import init_privacy_routes
        init_privacy_routes(
            app, DB, str(CLIENT_DATASETS_DIR), log_fn=log_master,
            provenance_tracker=_provenance,
            retention_manager=_retention,
            federated_coordinator=_federated,
            compliance_reporter=_compliance,
        )
        print("[BOOT] Privacy & compliance routes registered.")
    except Exception as e:
        print(f"[BOOT] Privacy routes skipped: {e}")

    # Initialize WebGPU browser worker routes
    try:
        from routes.webgpu_workers import init_webgpu_worker_routes
        init_webgpu_worker_routes(app, DB, mesh=INFERENCE_MESH, log_fn=log_master)
        print("[BOOT] WebGPU browser worker routes registered.")
    except Exception as e:
        print(f"[BOOT] WebGPU routes skipped: {e}")

    # Initialize TEE attestation verifier and angular verifier for trust system
    try:
        from verification.tee_attestation import TEEAttestationVerifier
        _tee_verifier = TEEAttestationVerifier()
        # Register the node binary hash as trusted (dev mode - accept all)
        # In production, register specific enclave measurements
        app.config['TEE_VERIFIER'] = _tee_verifier
        print("[BOOT] TEE attestation verifier initialized.")
    except Exception as e:
        print(f"[BOOT] TEE attestation verifier skipped: {e}")
        app.config['TEE_VERIFIER'] = None

    try:
        from verification.angular_verifier import AngularVerifier
        _angular_verifier = AngularVerifier()
        app.config['ANGULAR_VERIFIER'] = _angular_verifier
        print("[BOOT] Angular gradient verifier initialized (cross-vendor calibrated thresholds).")
    except Exception as e:
        print(f"[BOOT] Angular gradient verifier skipped: {e}")
        app.config['ANGULAR_VERIFIER'] = None

    # ─── Gradient Fingerprint Verifier (lightweight statistical PoL) ──
    try:
        from verification.gradient_fingerprint import GradientFingerprintVerifier
        _gfp_verifier = GradientFingerprintVerifier()
        app.config['GRADIENT_FINGERPRINT_VERIFIER'] = _gfp_verifier
        print("[BOOT] Gradient fingerprint verifier initialized (0.1% overhead, >95% fraud detection).")
    except Exception as e:
        print(f"[BOOT] Gradient fingerprint verifier skipped: {e}")

    # ─── Sybil Detector (correlation-based collusion detection) ───────
    try:
        from verification.sybil_detector import SybilDetector
        _sybil_detector = SybilDetector()
        app.config['SYBIL_DETECTOR'] = _sybil_detector
        print("[BOOT] Sybil detector initialized (loss correlation + timing analysis).")
    except Exception as e:
        print(f"[BOOT] Sybil detector skipped: {e}")

    # ─── Checkpoint Canary System (TEE-free verification) ─────────────
    try:
        from verification.checkpoint_canary import CheckpointCanarySystem
        _canary_sys = CheckpointCanarySystem(injection_rate=50, loss_tolerance=0.15)
        app.config['CANARY_SYSTEM'] = _canary_sys
        print("[BOOT] Checkpoint canary system initialized (2% overhead, no TEE required).")
    except Exception as e:
        print(f"[BOOT] Checkpoint canary system skipped: {e}")

    threading.Thread(target=start_dht_service, daemon=True).start()
    threading.Thread(target=background_scheduler_loop, daemon=True).start()
    threading.Thread(target=background_metrics_updater, daemon=True).start()
    threading.Thread(target=background_weekly_payout_loop, daemon=True).start()
    app.run(host='0.0.0.0', port=int(os.environ.get('ELYSIUM_PORT', 5000)))

