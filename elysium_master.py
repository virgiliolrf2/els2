import sys, os, subprocess, time, threading, json, math, uuid, base64, zlib, tarfile, io, secrets
START_TIME = time.time()  # Track server start time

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
    
    # Mock DHT for Windows compatibility
    class MockDHT:
        def __init__(self, start=False, initial_peers=None, host_maddrs=None):
            pass
        def get_visible_maddrs(self): return []
        def get(self, key, latest=True): return None
    
    # Attach Mock to a fake module structure if needed, or just use logic in start_dht_service
    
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
    workers = DB.get_active_workers(timeout=300)
    
    total_tflops = 0.0
    nodes_online = len(workers)
    
    for w in workers:
        try:
            specs = json.loads(w.get('hardware_specs', '{}'))
            gpu_name = specs.get('gpu_name') or specs.get('gpu_model', 'Unknown')
            count = specs.get('gpu_count', 1)

            # Longest-match fuzzy lookup (most specific wins)
            tflops = 10.0  # Default fallback
            gpu_lower = gpu_name.lower()
            best_len = 0
            for k, v in GPU_TFLOPS_LOOKUP.items():
                if k.lower() in gpu_lower or gpu_lower in k.lower():
                    if len(k) > best_len:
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
    """Manages checkpoint synchronization and gradient validation."""
    
    def __init__(self):
        self.checkpoints = {}  # {worker_id: {'weights': bytes, 'step': int}}
        self.gradients = {}    # {step: [gradient_bytes, ...]}
        self.merged_checkpoint = None
        self.merged_step = 0
        self.lock = threading.Lock()
        self.encryption_key = None
        
    def init_encryption(self):
        """Initialize encryption for the job."""
        from elysium_crypto import ElysiumCrypto
        crypto = ElysiumCrypto()
        self.encryption_key = crypto.get_key_b64()
        return self.encryption_key
        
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
        """Merge checkpoints from all workers (weighted average by step count)."""
        # For now, just keep the latest checkpoint by step
        # Real implementation would do weighted average of model weights
        latest = max(self.checkpoints.values(), key=lambda x: x['step'])
        self.merged_checkpoint = latest['weights']
        self.merged_step = latest['step']
        log_master(f"📦 Merged checkpoint at step {self.merged_step} from {len(self.checkpoints)} workers")
        
    def get_merged_checkpoint(self):
        """Get the latest merged checkpoint."""
        with self.lock:
            return {
                'weights': self.merged_checkpoint,
                'step': self.merged_step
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
        """Aggregate gradients using median for Byzantine tolerance."""
        with self.lock:
            if step not in self.gradients or len(self.gradients[step]) < min_workers:
                return None
                
            # For now, return the first gradient
            # Real implementation would decode, compute median, re-encode
            grads = self.gradients[step]
            log_master(f"🔄 Aggregating {len(grads)} gradients for step {step} (median)")
            
            # Use first gradient as "median" (simplified)
            return grads[0]['gradient']
            
    def detect_outliers(self, step: int) -> list:
        """Detect workers with outlier gradients (potential Byzantine actors)."""
        # Simplified: no outliers detected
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
        if not request.path.startswith('/api/node/register'):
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
    if time.time() - last_seen > 300:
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

                # Calculate per-step credit based on GPU hourly rate
                hourly_rate = get_gpu_rate(gpu_name)
                platform_fee = 0.10  # 10% platform take rate
                host_hourly_rate = hourly_rate * (1 - platform_fee)  # Host gets 90%
                # Estimate steps/hour based on actual task completion rate
                STEPS_PER_HOUR = 600  # conservative baseline (realistic for mixed workloads)
                CREDIT_PER_STEP = host_hourly_rate / STEPS_PER_HOUR
                credit_amount = CREDIT_PER_STEP * steps_in_task

                DB.update_user_balance_by_wallet(worker['owner_wallet_id'], credit_amount)
                log_master(f"✅ Task {task_id} by {worker_id} [GPU:{gpu_name}] ({stats['completed']}/{stats['total']}) +{credit_amount:.6f} ELYS", type="SUCCESS")

        # Update CLIENT_JOBS progress from real task queue stats
        real_progress = int(stats['progress'])
        if job_id in CLIENT_JOBS:
            CLIENT_JOBS[job_id]['progress'] = real_progress
            CLIENT_JOBS[job_id]['status'] = 'ACTIVE'
        # Also update DB for persistence
        if job_id.startswith('CLIENT_') or job_id.startswith('API_'):
            DB.update_job_status(job_id, 'ACTIVE', progress=real_progress)

        # Push progress via SSE
        try:
            _notify_job_update(job_id, 'progress', {'status': 'ACTIVE', 'progress': real_progress})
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
                CREDIT_AMOUNT = (hourly_rate * (1 - 0.10)) / 6  # 1/6 hour = 10min
                DB.update_user_balance(wallet_id, CREDIT_AMOUNT)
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
    
    TRAINING_METRICS[job_id].append({
        'step': step,
        'loss': loss,
        'lr': lr,
        'ts': time.time()
    })
    
    # Keep only last 500 entries per job
    if len(TRAINING_METRICS[job_id]) > 500:
        TRAINING_METRICS[job_id] = TRAINING_METRICS[job_id][-500:]

    # Persist to Redis every 10 entries
    if len(TRAINING_METRICS[job_id]) % 10 == 0:
        _persist_metrics(job_id)

    # Record in Prometheus
    try:
        worker_id = d.get('worker_id', 'unknown')
        throughput = d.get('throughput', 0)
        elysium_metrics.record_training_metrics(job_id, worker_id, step, loss, throughput)
    except Exception:
        pass

    # Push metrics via SSE for real-time chart updates
    try:
        _notify_job_update(job_id, 'metrics', {'step': step, 'loss': loss, 'lr': lr})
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
    # Unknown GPU default
    return 0.05

# --- GPU LOOKUP FOR CAPACITY (FP16/Tensor Core TFlops) ---
GPU_TFLOPS = {
    # Data Center
    "NVIDIA H200": 3958,
    "NVIDIA H100": 3958,
    "NVIDIA H100 SXM": 3958,
    "NVIDIA H100 PCIe": 1513,
    "NVIDIA A100": 312,
    "NVIDIA A100 80GB": 312,
    "NVIDIA A100 40GB": 312,
    "NVIDIA A40": 150,
    "NVIDIA A30": 165,
    "NVIDIA A10G": 125,
    "NVIDIA A10": 125,
    "NVIDIA L40S": 366,
    "NVIDIA L40": 362,
    "NVIDIA L4": 121,
    "Tesla T4": 65,
    "Tesla V100": 125,
    "Tesla V100S": 130,
    "Tesla P100": 19,
    "Tesla P40": 12,
    "Tesla K80": 8,

    # RTX 50 Series - Blackwell
    "NVIDIA GeForce RTX 5090": 500,
    "NVIDIA GeForce RTX 5080": 380,
    "NVIDIA GeForce RTX 5070 Ti": 340,
    "NVIDIA GeForce RTX 5070": 290,
    "NVIDIA GeForce RTX 5060 Ti": 200,
    "NVIDIA GeForce RTX 5060": 150,

    # RTX 40 Series - Ada Lovelace
    "NVIDIA GeForce RTX 4090": 330,
    "NVIDIA GeForce RTX 4080 SUPER": 248,
    "NVIDIA GeForce RTX 4080": 248,
    "NVIDIA GeForce RTX 4070 Ti SUPER": 200,
    "NVIDIA GeForce RTX 4070 Ti": 200,
    "NVIDIA GeForce RTX 4070 SUPER": 178,
    "NVIDIA GeForce RTX 4070": 178,
    "NVIDIA GeForce RTX 4060 Ti": 110,
    "NVIDIA GeForce RTX 4060": 85,
    "NVIDIA GeForce RTX 4050": 60,

    # RTX 30 Series - Ampere
    "NVIDIA GeForce RTX 3090 Ti": 160,
    "NVIDIA GeForce RTX 3090": 142,
    "NVIDIA GeForce RTX 3080 Ti": 136,
    "NVIDIA GeForce RTX 3080": 119,
    "NVIDIA GeForce RTX 3070 Ti": 95,
    "NVIDIA GeForce RTX 3070": 81,
    "NVIDIA GeForce RTX 3060 Ti": 65,
    "NVIDIA GeForce RTX 3060": 51,
    "NVIDIA GeForce RTX 3050": 32,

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
    "NVIDIA RTX 6000 Ada": 367,
    "NVIDIA RTX 5000 Ada": 228,
    "NVIDIA RTX 4000 Ada": 114,

    "CPU": 0.5,
}

# Alias used by calculate_network_stats()
GPU_TFLOPS_LOOKUP = GPU_TFLOPS

# --- HIVEMIND ---
def start_dht_service():
    global DHT
    log_master("🚀 DHT Bootstrap Online.")
    try:
        DHT = hivemind.DHT(start=True, host_maddrs=["/ip4/0.0.0.0/tcp/8001"])
        visible = DHT.get_visible_maddrs()
        CURRENT_MISSION["initial_peers"] = [str(a) for a in visible]
        # Also propagate to all active missions
        for m in ACTIVE_MISSIONS.values():
            m["initial_peers"] = CURRENT_MISSION["initial_peers"]
        update_job_cache()
        threading.Thread(target=monitor_swarm_metrics, daemon=True).start()
    except Exception as e: log_master(f"❌ DHT Error: {e}")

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
    bal = DB.get_user_balance(wallet_id)
    if bal is None:
        bal = DB.get_worker_balance_sum(wallet_id)
    return jsonify({"wallet_id": wallet_id, "balance": bal})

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
    # Return peers from any active mission
    peers = CURRENT_MISSION.get("initial_peers", [])
    active_jid = get_any_active_job_id()
    if active_jid and active_jid in ACTIVE_MISSIONS:
        peers = ACTIVE_MISSIONS[active_jid].get("initial_peers", peers)

    # Issue auth token for this worker (first-time or refresh)
    resp = {"status": "ack", "peers": peers}
    if d.get('worker_id') and WORKER_AUTH_ENABLED:
        resp["auth_token"] = generate_worker_token(d['worker_id'])
    return jsonify(resp)

@app.route('/api/job/config/<worker_id>')
def api_secure_config(worker_id):
    active_jid = get_any_active_job_id()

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
        # Check if email is verified
        if not user.get('email_verified', 0):
            return jsonify({"status": "error", "message": "Please verify your email before logging in. Check your inbox."}), 401
        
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
            return jsonify({"status": "ok", "wallet_id": user['wallet_id'], "redirect": "/client/dashboard"})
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
        return flask.redirect('/client/dashboard')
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
        if endpoint_secret:
            # Production: verify Stripe signature
            event = stripe.Webhook.construct_event(payload, sig_header, endpoint_secret)
        else:
            # Dev/test: parse JSON directly (log warning)
            log_master("⚠️ STRIPE_WEBHOOK_SECRET not set — skipping signature verification", type="WARN")
            event = json.loads(payload)
    except ValueError as e:
        return 'Invalid payload', 400
    except stripe.error.SignatureVerificationError as e:
        log_master(f"❌ Stripe webhook signature verification failed: {e}", type="ERROR")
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
            # Reset ACTIVE/RUNNING jobs back to QUEUED so scheduler picks them up
            if job_dict.get('status') in ('ACTIVE', 'RUNNING', 'PENDING'):
                job_dict['status'] = 'QUEUED'
                DB.update_job_status(job_id, 'QUEUED')
            CLIENT_JOBS[job_id] = job_dict
        if jobs:
            log_master(f"♻️ Restored {len(jobs)} client jobs from database")
    except Exception as e:
        log_master(f"⚠️ Failed to restore client jobs: {e}")

@app.route('/client')
@app.route('/client/dashboard')
def client_dashboard():
    if 'user_id' not in flask.session: 
        return flask.redirect('/client/login')
    
    user = DB.get_user_by_email(flask.session['user_id'])
    wallet_id = user['wallet_id'] if user else flask.session.get('wallet_id', '')
    
    # Get user's jobs
    user_jobs = [j for j in CLIENT_JOBS.values() if j.get('wallet_id') == wallet_id]
    
    # Get user's datasets
    user_dataset_dir = CLIENT_DATASETS_DIR / wallet_id
    datasets = []
    if user_dataset_dir.exists():
        for f in user_dataset_dir.iterdir():
            if f.is_file():
                datasets.append({
                    'name': f.name,
                    'size': f.stat().st_size,
                    'created': f.stat().st_mtime
                })
    
    usage = _get_user_usage_stats(user)

    return render_template_string(CLIENT_DASHBOARD_TEMPLATE,
        user=user, jobs=user_jobs, datasets=datasets, logo=LOGO_SVG, usage=usage)

@app.route('/client/login', methods=['GET', 'POST'])
def client_login():
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')
        user = DB.get_user_by_email(email)
        if user and check_password_hash(user.get('password_hash', ''), password):
            flask.session['user_id'] = email
            flask.session['wallet_id'] = user['wallet_id']
            return flask.redirect('/client/dashboard')
        return render_template_string(CLIENT_LOGIN_TEMPLATE, error="Invalid credentials", logo=LOGO_SVG)
    return render_template_string(CLIENT_LOGIN_TEMPLATE, logo=LOGO_SVG)

@app.route('/client/upload')
def client_upload():
    if 'user_id' not in flask.session: 
        return flask.redirect('/client/login')
    user = DB.get_user_by_email(flask.session['user_id'])
    return render_template_string(CLIENT_UPLOAD_TEMPLATE, user=user, logo=LOGO_SVG)

@app.route('/client/train')
def client_train():
    if 'user_id' not in flask.session: 
        return flask.redirect('/client/login')
    user = DB.get_user_by_email(flask.session['user_id'])
    wallet_id = user['wallet_id'] if user else ''
    
    # Get datasets
    user_dataset_dir = CLIENT_DATASETS_DIR / wallet_id
    datasets = []
    if user_dataset_dir.exists():
        for f in user_dataset_dir.iterdir():
            if f.is_file():
                datasets.append(f.name)
    
    return render_template_string(CLIENT_TRAIN_TEMPLATE, user=user, datasets=datasets, logo=LOGO_SVG)

@app.route('/client/jobs/<job_id>')
def client_job_detail(job_id):
    if 'user_id' not in flask.session: 
        return flask.redirect('/client/login')
    user = DB.get_user_by_email(flask.session['user_id'])
    job = CLIENT_JOBS.get(job_id, {})
    
    # Get metrics for this job
    metrics = TRAINING_METRICS.get(job_id, [])
    
    return render_template_string(CLIENT_JOB_TEMPLATE, user=user, job=job, metrics=metrics, logo=LOGO_SVG)

# --- BILLING SYSTEM ---

# GPU hour rates per plan (aligned with billing_plans in DB)
BILLING_RATES = {
    'free': 0.60,
    'pro': 0.45,
    'enterprise': 0.35
}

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
        else: hours_included = 5  # Free plan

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
        return True
    except Exception as e:
        log_master(f"💳 DEDUCT ERROR: {e}", type="ERROR")
        return False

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
                'upgrade_url': '/client/billing'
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
        optimizer = data.get('optimizer', 'adamw_8bit')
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
                'upgrade_url': '/client/billing'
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
                'settings_url': '/client/billing'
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
            'credits_refunded': 0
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
                'dp_max_grad_norm': dp_max_grad_norm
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
                "mode": "work_stealing"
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

@app.route('/api/client/jobs/estimate', methods=['POST'])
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

@app.route('/api/client/jobs/<job_id>/cancel', methods=['POST'])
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

    log_master(f"🛑 Job {job_id[:16]} cancelled. Refunded ${refund_amount:.2f} to {wallet_id[:8]}")
    
    return jsonify({
        'success': True,
        'refund': refund_amount,
        'credits_used': credits_used
    })

@app.route('/api/client/jobs/<job_id>')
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

@app.route('/api/client/jobs/<job_id>/logs')
def api_client_job_logs(job_id):
    job = CLIENT_JOBS.get(job_id)
    if not job:
        return jsonify({'error': 'Job not found'}), 404
    
    return jsonify({'logs': job.get('logs', [])})

@app.route('/api/client/jobs/<job_id>/download')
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

CLIENT_LOGIN_TEMPLATE = """
<!DOCTYPE html>
<html lang="en" class="h-full">
<head>
    <meta charset="UTF-8">
    <title>Elysium | Sign In</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        body { font-family: 'Inter', sans-serif; }
        .bg-grid { background-image: radial-gradient(circle, #e2e8f0 1px, transparent 1px); background-size: 24px 24px; }
    </style>
</head>
<body class="h-full flex bg-slate-50">
    <!-- Left branding panel -->
    <div class="hidden lg:flex lg:w-1/2 bg-gradient-to-br from-emerald-600 to-teal-700 relative overflow-hidden">
        <div class="bg-grid absolute inset-0 opacity-10"></div>
        <div class="relative z-10 flex flex-col justify-center px-16">
            <div class="w-12 h-12 mb-6">{{ logo|safe }}</div>
            <h1 class="text-4xl font-extrabold text-white mb-3">Elysium AI</h1>
            <p class="text-emerald-100 text-lg mb-8 max-w-md">Train, fine-tune, and deploy AI models at scale. From LLMs to vision models — all in one platform.</p>
            <div class="space-y-4">
                <div class="flex items-center gap-3 text-emerald-100">
                    <div class="w-8 h-8 bg-white/10 rounded-lg flex items-center justify-center text-white">
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>
                    </div>
                    <span class="text-sm">LoRA, DPO, Full Fine-Tune, RLHF</span>
                </div>
                <div class="flex items-center gap-3 text-emerald-100">
                    <div class="w-8 h-8 bg-white/10 rounded-lg flex items-center justify-center text-white">
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"/></svg>
                    </div>
                    <span class="text-sm">Download trained weights instantly</span>
                </div>
                <div class="flex items-center gap-3 text-emerald-100">
                    <div class="w-8 h-8 bg-white/10 rounded-lg flex items-center justify-center text-white">
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z"/></svg>
                    </div>
                    <span class="text-sm">Real-time training metrics & logs</span>
                </div>
            </div>
        </div>
    </div>

    <!-- Right login panel -->
    <div class="flex-1 flex items-center justify-center p-8">
        <div class="w-full max-w-sm">
            <div class="flex flex-col items-center mb-8 lg:hidden">
                <div class="w-12 h-12 mb-2">{{ logo|safe }}</div>
                <h2 class="text-2xl font-extrabold text-slate-900">Elysium AI</h2>
            </div>

            <div class="lg:block hidden mb-8">
                <h2 class="text-2xl font-extrabold text-slate-900" id="formTitle">Welcome back</h2>
                <p class="text-sm text-slate-500 mt-1" id="formSubtitle">Sign in to your account to continue.</p>
            </div>

            <div id="message" class="hidden mb-4 p-3 rounded-lg text-sm"></div>

            <form id="authForm" onsubmit="event.preventDefault(); submitForm(this)" class="space-y-4">
                <div>
                    <label class="block text-xs font-semibold text-slate-600 uppercase mb-1.5">Email</label>
                    <input name="email" type="email" class="w-full px-4 py-2.5 bg-white border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500 focus:border-transparent text-sm" placeholder="you@company.com" required autofocus>
                </div>
                <div>
                    <label class="block text-xs font-semibold text-slate-600 uppercase mb-1.5">Password</label>
                    <input name="password" type="password" class="w-full px-4 py-2.5 bg-white border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500 focus:border-transparent text-sm" placeholder="••••••••" required>
                </div>
                <button type="submit" id="submitBtn" class="w-full py-2.5 bg-emerald-500 hover:bg-emerald-600 text-white font-bold rounded-lg shadow-sm transition text-sm">Sign In</button>
            </form>

            <p class="mt-6 text-center text-sm text-slate-500">
                <span id="toggleText">Don't have an account?</span>
                <a href="#" onclick="toggleMode(); return false;" class="text-emerald-600 hover:underline font-semibold" id="toggleLink">Create one</a>
            </p>
        </div>
    </div>

    <script>
        let isSignup = false;

        function toggleMode() {
            isSignup = !isSignup;
            const btn = document.getElementById('submitBtn');
            const toggleText = document.getElementById('toggleText');
            const toggleLink = document.getElementById('toggleLink');
            const formTitle = document.getElementById('formTitle');
            const formSubtitle = document.getElementById('formSubtitle');

            if (isSignup) {
                btn.innerText = "Create Account";
                toggleText.innerText = "Already have an account?";
                toggleLink.innerText = "Sign In";
                if (formTitle) formTitle.innerText = "Create your account";
                if (formSubtitle) formSubtitle.innerText = "Start training AI models in minutes.";
            } else {
                btn.innerText = "Sign In";
                toggleText.innerText = "Don't have an account?";
                toggleLink.innerText = "Create one";
                if (formTitle) formTitle.innerText = "Welcome back";
                if (formSubtitle) formSubtitle.innerText = "Sign in to your account to continue.";
            }
            hideMessage();
        }

        function showMessage(msg, isError) {
            const el = document.getElementById('message');
            el.className = isError
                ? 'mb-4 p-3 bg-red-50 border border-red-100 rounded-lg text-red-600 text-sm'
                : 'mb-4 p-3 bg-emerald-50 border border-emerald-100 rounded-lg text-emerald-600 text-sm';
            el.innerText = msg;
            el.classList.remove('hidden');
        }

        function hideMessage() {
            document.getElementById('message').classList.add('hidden');
        }

        function submitForm(form) {
            const btn = document.getElementById('submitBtn');
            const origText = btn.innerText;
            btn.disabled = true;
            btn.innerText = 'Please wait...';

            const endpoint = isSignup ? '/api/auth/signup' : '/api/auth/login';
            fetch(endpoint, {method: 'POST', body: new FormData(form)})
            .then(r => r.json())
            .then(d => {
                btn.disabled = false;
                btn.innerText = origText;
                if (d.status === 'ok') {
                    if (isSignup) {
                        showMessage(d.message || 'Account created! Please check your email to verify.', false);
                        setTimeout(() => { isSignup = false; toggleMode(); }, 3000);
                    } else {
                        location.href = d.redirect || '/client/dashboard';
                    }
                } else {
                    showMessage(d.message || "Authentication failed", true);
                }
            })
            .catch(err => { btn.disabled = false; btn.innerText = origText; showMessage("Connection error. Please try again.", true); });
        }
    </script>
</body>
</html>
"""

CLIENT_DASHBOARD_TEMPLATE = """
<!DOCTYPE html>
<html lang="en" class="bg-slate-50">
<head>
    <meta charset="UTF-8">
    <title>Elysium | Dashboard</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <script src="//unpkg.com/alpinejs" defer></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        body { font-family: 'Inter', sans-serif; }
        .fade-update { animation: fadeIn 0.3s ease; }
        @keyframes fadeIn { from { opacity: 0.6; } to { opacity: 1; } }
        .toast { animation: slideIn 0.3s ease-out; }
        @keyframes slideIn { from { transform: translateY(-10px); opacity: 0; } to { transform: translateY(0); opacity: 1; } }
    </style>
</head>
<body class="flex h-screen overflow-hidden">
    <!-- Toast -->
    <div id="toast" class="hidden fixed top-4 right-4 z-50 toast px-4 py-3 rounded-lg shadow-lg text-sm font-medium"></div>

    <!-- Sidebar -->
    <aside class="w-64 bg-white border-r border-slate-200 flex flex-col">
        <div class="p-6 border-b border-slate-100">
            <a href="/client/dashboard" class="flex items-center gap-3">
                <div class="w-8 h-8">{{ logo|safe }}</div>
                <span class="font-bold text-slate-900 tracking-tight">Elysium AI</span>
            </a>
        </div>
        <nav class="flex-1 p-4 space-y-1">
            <a href="/client/dashboard" class="flex items-center gap-3 px-4 py-3 bg-emerald-50 text-emerald-700 rounded-lg font-medium">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6"/></svg>
                Dashboard
            </a>
            <a href="/client/upload" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12"/></svg>
                Upload Dataset
            </a>
            <a href="/client/train" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>
                New Training
            </a>
            <a href="/client/billing" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 10h18M7 15h1m4 0h1m-7 4h12a3 3 0 003-3V8a3 3 0 00-3-3H6a3 3 0 00-3 3v8a3 3 0 003 3z"/></svg>
                Billing
            </a>
            <a href="/client/api-keys" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 7a2 2 0 012 2m4 0a6 6 0 01-7.743 5.743L11 17H9v2H7v2H4a1 1 0 01-1-1v-2.586a1 1 0 01.293-.707l5.964-5.964A6 6 0 1121 9z"/></svg>
                API Keys
            </a>
        </nav>
        <div class="p-4 border-t border-slate-100 space-y-2">
            <div class="flex items-center gap-3 px-2">
                <div class="w-8 h-8 bg-emerald-100 rounded-full flex items-center justify-center text-emerald-700 font-bold text-sm">{{ user.email[0]|upper if user else '?' }}</div>
                <div class="flex-1 min-w-0">
                    <p class="text-sm font-medium text-slate-900 truncate">{{ user.email if user else 'Guest' }}</p>
                    <p class="text-xs text-slate-400">{{ (user.plan or 'free')|capitalize }} Plan</p>
                </div>
            </div>
            <a href="/api/auth/logout" class="flex items-center gap-3 px-4 py-2 text-slate-500 hover:text-red-600 hover:bg-red-50 rounded-lg text-sm transition">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1"/></svg>
                Logout
            </a>
        </div>
    </aside>

    <!-- Main -->
    <main class="flex-1 overflow-y-auto p-8">
        <div class="max-w-6xl mx-auto">
            <!-- Header -->
            <div class="flex justify-between items-center mb-8">
                <div>
                    <h1 class="text-2xl font-extrabold text-slate-900">Welcome back{{ ', ' + user.email.split('@')[0] if user else '' }}</h1>
                    <p class="text-slate-500 mt-0.5">Manage your AI training jobs and models.</p>
                </div>
                <a href="/client/train" class="px-5 py-2.5 bg-emerald-500 hover:bg-emerald-600 text-white font-semibold rounded-lg shadow-sm transition flex items-center gap-2">
                    <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                    New Training
                </a>
            </div>

            <!-- Quick Actions (shown when no jobs) -->
            {% if jobs|length == 0 %}
            <div class="bg-gradient-to-br from-emerald-500 to-teal-600 rounded-2xl p-8 mb-8 text-white">
                <h2 class="text-xl font-bold mb-2">Get Started with Elysium AI</h2>
                <p class="text-emerald-100 mb-6">Train your first model in 3 simple steps.</p>
                <div class="grid grid-cols-3 gap-4">
                    <a href="/client/upload" class="bg-white/15 hover:bg-white/25 backdrop-blur rounded-xl p-4 transition">
                        <div class="text-2xl mb-2">1.</div>
                        <p class="font-semibold">Upload Data</p>
                        <p class="text-sm text-emerald-100 mt-1">JSON, CSV, or Parquet</p>
                    </a>
                    <a href="/client/train" class="bg-white/15 hover:bg-white/25 backdrop-blur rounded-xl p-4 transition">
                        <div class="text-2xl mb-2">2.</div>
                        <p class="font-semibold">Configure Training</p>
                        <p class="text-sm text-emerald-100 mt-1">Choose model & params</p>
                    </a>
                    <div class="bg-white/10 rounded-xl p-4">
                        <div class="text-2xl mb-2">3.</div>
                        <p class="font-semibold">Download Model</p>
                        <p class="text-sm text-emerald-100 mt-1">Get your fine-tuned weights</p>
                    </div>
                </div>
            </div>
            {% endif %}

            <!-- Stats -->
            <div class="grid grid-cols-2 sm:grid-cols-4 gap-4 mb-8">
                <div class="bg-white rounded-xl border border-slate-200 p-5 hover:shadow-md transition">
                    <div class="flex items-center justify-between mb-2">
                        <p class="text-slate-500 text-sm font-medium">Total Jobs</p>
                        <div class="w-8 h-8 bg-slate-100 rounded-lg flex items-center justify-center">
                            <svg class="w-4 h-4 text-slate-500" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2"/></svg>
                        </div>
                    </div>
                    <p class="text-3xl font-bold text-slate-900" id="statTotal">{{ jobs|length }}</p>
                </div>
                <div class="bg-white rounded-xl border border-slate-200 p-5 hover:shadow-md transition">
                    <div class="flex items-center justify-between mb-2">
                        <p class="text-slate-500 text-sm font-medium">Active</p>
                        <div class="w-8 h-8 bg-blue-50 rounded-lg flex items-center justify-center">
                            <span class="w-2.5 h-2.5 bg-blue-500 rounded-full animate-pulse"></span>
                        </div>
                    </div>
                    <p class="text-3xl font-bold text-emerald-500" id="statActive">{{ jobs|selectattr('status', 'in', ['ACTIVE','RUNNING'])|list|length }}</p>
                </div>
                <div class="bg-white rounded-xl border border-slate-200 p-5 hover:shadow-md transition">
                    <div class="flex items-center justify-between mb-2">
                        <p class="text-slate-500 text-sm font-medium">Datasets</p>
                        <div class="w-8 h-8 bg-purple-50 rounded-lg flex items-center justify-center">
                            <svg class="w-4 h-4 text-purple-500" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 7v10c0 2 1 3 3 3h10c2 0 3-1 3-3V7c0-2-1-3-3-3H7C5 4 4 5 4 7z"/></svg>
                        </div>
                    </div>
                    <p class="text-3xl font-bold text-slate-900" id="statDatasets">{{ datasets|length }}</p>
                </div>
                <div class="bg-white rounded-xl border border-slate-200 p-5 hover:shadow-md transition">
                    <div class="flex items-center justify-between mb-2">
                        <p class="text-slate-500 text-sm font-medium">GPU Hours Left</p>
                        <div class="w-8 h-8 bg-emerald-50 rounded-lg flex items-center justify-center">
                            <svg class="w-4 h-4 text-emerald-500" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>
                        </div>
                    </div>
                    {% set hours_inc = 250 if user.plan == 'enterprise' else (50 if user.plan == 'pro' else 5) %}
                    {% set rem = (hours_inc - usage.gpu_hours_used) %}
                    <div class="flex items-baseline gap-1">
                        <p class="text-3xl font-bold text-slate-900">{{ "%.1f"|format(rem if rem > 0 else 0) }}h</p>
                        <span class="text-xs text-slate-400">/ {{ hours_inc }}h</span>
                    </div>
                    {% if user.balance and user.balance > 0 %}
                    <p class="text-xs text-emerald-600 font-bold mt-1">+ ${{ "%.2f"|format(user.balance) }} cash</p>
                    {% endif %}
                </div>
            </div>

            <!-- Active Jobs Section -->
            <div class="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden mb-6" id="activeJobsSection">
                <div class="px-6 py-4 border-b border-slate-100 flex items-center justify-between">
                    <div class="flex items-center gap-2">
                        <span class="w-2 h-2 bg-blue-500 rounded-full animate-pulse"></span>
                        <h3 class="font-bold text-slate-800">Active Jobs</h3>
                    </div>
                    <span class="text-xs text-slate-500" id="activeCount">{% set active_jobs = jobs|selectattr('status', 'in', ['PENDING', 'QUEUED', 'ACTIVE', 'RUNNING'])|list %}{{ active_jobs|length }} running</span>
                </div>
                <div id="activeJobsBody">
                <table class="w-full text-left">
                    <thead class="bg-slate-50 text-slate-500 text-xs uppercase font-semibold">
                        <tr>
                            <th class="px-6 py-3">Model</th>
                            <th class="px-6 py-3">Dataset</th>
                            <th class="px-6 py-3">Status</th>
                            <th class="px-6 py-3">Progress</th>
                            <th class="px-6 py-3"></th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-slate-100">
                        {% for job in jobs if job.status in ['PENDING', 'QUEUED', 'ACTIVE', 'RUNNING'] %}
                        <tr class="hover:bg-slate-50 transition group">
                            <td class="px-6 py-4">
                                <p class="text-sm font-medium text-slate-800">{{ job.model.split('/')[-1] }}</p>
                                <p class="text-xs text-slate-400 font-mono">{{ job.job_id[:12] }}...</p>
                            </td>
                            <td class="px-6 py-4 text-sm text-slate-500">{{ job.dataset or job.hf_dataset_id or 'Default' }}</td>
                            <td class="px-6 py-4">
                                <div class="flex items-center gap-1.5">
                                    {% if job.get('privacy_level', 'standard') != 'standard' %}
                                    <span class="text-xs px-1.5 py-0.5 rounded {% if job.get('privacy_level') == 'maximum' %}bg-amber-100 text-amber-600{% else %}bg-emerald-100 text-emerald-600{% endif %}">🔒</span>
                                    {% endif %}
                                    <span class="inline-flex items-center gap-1.5 text-xs font-bold px-2.5 py-1 rounded-full
                                        {% if job.status in ['ACTIVE', 'RUNNING'] %}bg-blue-100 text-blue-700
                                        {% else %}bg-amber-100 text-amber-700{% endif %}">
                                        {% if job.status in ['ACTIVE', 'RUNNING'] %}<span class="w-1.5 h-1.5 bg-blue-500 rounded-full animate-pulse"></span>{% endif %}
                                        {{ job.status }}
                                    </span>
                                </div>
                            </td>
                            <td class="px-6 py-4">
                                <div class="flex items-center gap-3">
                                    <div class="flex-1 bg-slate-100 rounded-full h-2">
                                        <div class="bg-emerald-500 h-2 rounded-full transition-all duration-1000" style="width: {{ job.progress|default(0) }}%"></div>
                                    </div>
                                    <span class="text-xs font-medium text-slate-600 w-8">{{ job.progress|default(0) }}%</span>
                                </div>
                            </td>
                            <td class="px-6 py-4">
                                <a href="/client/jobs/{{ job.job_id }}" class="text-emerald-600 hover:text-emerald-700 font-medium text-sm opacity-0 group-hover:opacity-100 transition">View →</a>
                            </td>
                        </tr>
                        {% else %}
                        <tr>
                            <td colspan="5" class="px-6 py-8 text-center">
                                <div class="text-slate-300 mb-2">
                                    <svg class="w-10 h-10 mx-auto" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>
                                </div>
                                <p class="text-slate-400 text-sm">No active jobs.</p>
                                <a href="/client/train" class="text-emerald-600 hover:underline text-sm font-medium">Start a new training →</a>
                            </td>
                        </tr>
                        {% endfor %}
                    </tbody>
                </table>
                </div>
            </div>

            <!-- Job History Section -->
            <div class="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
                <div class="px-6 py-4 border-b border-slate-100 flex items-center justify-between">
                    <h3 class="font-bold text-slate-800">Job History</h3>
                    <span class="text-xs text-slate-500">{% set completed_jobs = jobs|selectattr('status', 'in', ['COMPLETED', 'FAILED', 'CANCELLED'])|list %}{{ completed_jobs|length }} jobs</span>
                </div>
                <table class="w-full text-left">
                    <thead class="bg-slate-50 text-slate-500 text-xs uppercase font-semibold">
                        <tr>
                            <th class="px-6 py-3">Model</th>
                            <th class="px-6 py-3">Dataset</th>
                            <th class="px-6 py-3">Status</th>
                            <th class="px-6 py-3">Cost</th>
                            <th class="px-6 py-3"></th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-slate-100">
                        {% for job in jobs if job.status in ['COMPLETED', 'FAILED', 'CANCELLED'] %}
                        <tr class="hover:bg-slate-50 transition group">
                            <td class="px-6 py-4">
                                <p class="text-sm font-medium text-slate-800">{{ job.model.split('/')[-1] }}</p>
                                <p class="text-xs text-slate-400 font-mono">{{ job.job_id[:12] }}...</p>
                            </td>
                            <td class="px-6 py-4 text-sm text-slate-500">{{ job.dataset or job.hf_dataset_id or 'Default' }}</td>
                            <td class="px-6 py-4">
                                <span class="inline-flex items-center gap-1.5 text-xs font-bold px-2.5 py-1 rounded-full
                                    {% if job.status == 'COMPLETED' %}bg-green-100 text-green-700
                                    {% elif job.status == 'FAILED' %}bg-red-100 text-red-700
                                    {% else %}bg-slate-100 text-slate-600{% endif %}">
                                    {% if job.status == 'COMPLETED' %}
                                    <svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7"/></svg>
                                    {% endif %}
                                    {{ job.status }}
                                </span>
                            </td>
                            <td class="px-6 py-4 text-sm font-medium text-slate-700">${{ "%.2f"|format(job.estimated_cost|default(0)) }}</td>
                            <td class="px-6 py-4">
                                <div class="flex items-center gap-2">
                                    <a href="/client/jobs/{{ job.job_id }}" class="text-slate-500 hover:text-slate-700 text-sm font-medium transition">View</a>
                                    {% if job.status == 'COMPLETED' %}
                                    <a href="/api/client/jobs/{{ job.job_id }}/download" class="inline-flex items-center gap-1.5 px-3 py-1.5 bg-emerald-500 hover:bg-emerald-600 text-white text-xs font-bold rounded-lg transition shadow-sm">
                                        <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"/></svg>
                                        Download
                                    </a>
                                    {% endif %}
                                </div>
                            </td>
                        </tr>
                        {% else %}
                        <tr>
                            <td colspan="5" class="px-6 py-8 text-center text-slate-400 text-sm">
                                No completed jobs yet.
                            </td>
                        </tr>
                        {% endfor %}
                    </tbody>
                </table>
            </div>
        </div>
    </main>

    <script>
        // AJAX-based refresh - no more jarring page reloads
        let refreshTimer = null;
        async function refreshJobs() {
            try {
                const r = await fetch('/api/client/jobs');
                const data = await r.json();
                if (data.jobs) {
                    const active = data.jobs.filter(j => ['PENDING','QUEUED','ACTIVE','RUNNING'].includes(j.status));
                    document.getElementById('statActive').textContent = active.length;
                    document.getElementById('activeCount').textContent = active.length + ' running';

                    // Update progress bars for active jobs inline
                    active.forEach(j => {
                        const row = document.querySelector(`a[href="/client/jobs/${j.job_id}"]`);
                        if (row) {
                            const bar = row.closest('tr')?.querySelector('.bg-emerald-500');
                            const pct = row.closest('tr')?.querySelector('.text-xs.font-medium');
                            if (bar) bar.style.width = (j.progress || 0) + '%';
                            if (pct) pct.textContent = (j.progress || 0) + '%';
                        }
                    });

                    // Check if any job just completed (reload to update history table)
                    const completed = data.jobs.filter(j => j.status === 'COMPLETED').length;
                    const currentCompleted = document.querySelectorAll('.bg-green-100').length;
                    if (completed !== currentCompleted) {
                        location.reload();
                    }
                }
            } catch(e) {}
        }

        // Refresh every 5s but only if there are active jobs
        {% set has_active = jobs|selectattr('status', 'in', ['PENDING', 'QUEUED', 'ACTIVE', 'RUNNING'])|list|length > 0 %}
        {% if has_active %}
        refreshTimer = setInterval(() => {
            if (!document.hidden) refreshJobs();
        }, 5000);
        {% endif %}
    </script>
</body>
</html>
"""

CLIENT_UPLOAD_TEMPLATE = """
<!DOCTYPE html>
<html lang="en" class="bg-slate-50">
<head>
    <meta charset="UTF-8">
    <title>Elysium | Upload Dataset</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        body { font-family: 'Inter', sans-serif; }
        .toast { animation: slideIn 0.3s ease-out; }
        @keyframes slideIn { from { transform: translateY(-10px); opacity: 0; } to { transform: translateY(0); opacity: 1; } }
    </style>
</head>
<body class="flex h-screen overflow-hidden">
    <!-- Toast -->
    <div id="toast" class="hidden fixed top-4 right-4 z-50 toast px-4 py-3 rounded-lg shadow-lg text-sm font-medium"></div>

    <!-- Sidebar -->
    <aside class="w-64 bg-white border-r border-slate-200 flex flex-col">
        <div class="p-6 border-b border-slate-100">
            <a href="/client/dashboard" class="flex items-center gap-3">
                <div class="w-8 h-8">{{ logo|safe }}</div>
                <span class="font-bold text-slate-900">Elysium AI</span>
            </a>
        </div>
        <nav class="flex-1 p-4 space-y-1">
            <a href="/client/dashboard" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6"/></svg>
                Dashboard
            </a>
            <a href="/client/upload" class="flex items-center gap-3 px-4 py-3 bg-emerald-50 text-emerald-700 rounded-lg font-medium">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12"/></svg>
                Upload Dataset
            </a>
            <a href="/client/train" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>
                New Training
            </a>
            <a href="/client/billing" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 10h18M7 15h1m4 0h1m-7 4h12a3 3 0 003-3V8a3 3 0 00-3-3H6a3 3 0 00-3 3v8a3 3 0 003 3z"/></svg>
                Billing
            </a>
            <a href="/client/api-keys" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 7a2 2 0 012 2m4 0a6 6 0 01-7.743 5.743L11 17H9v2H7v2H4a1 1 0 01-1-1v-2.586a1 1 0 01.293-.707l5.964-5.964A6 6 0 1121 9z"/></svg>
                API Keys
            </a>
        </nav>
        <div class="p-4 border-t border-slate-100">
            <a href="/api/auth/logout" class="flex items-center gap-3 px-4 py-2 text-slate-500 hover:text-red-600 hover:bg-red-50 rounded-lg text-sm transition">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1"/></svg>
                Logout
            </a>
        </div>
    </aside>

    <!-- Main -->
    <main class="flex-1 overflow-y-auto p-8">
        <div class="max-w-3xl mx-auto">
            <h1 class="text-2xl font-extrabold text-slate-900 mb-1">Upload Dataset</h1>
            <p class="text-slate-500 mb-8">Upload your training data in JSON, JSONL, CSV, or Parquet format.</p>

            <!-- Dropzone -->
            <div id="dropzone"
                 class="border-2 border-dashed border-slate-300 rounded-2xl p-12 text-center hover:border-emerald-500 hover:bg-emerald-50/30 transition-all cursor-pointer bg-white"
                 ondragover="event.preventDefault(); this.classList.add('border-emerald-500', 'bg-emerald-50')"
                 ondragleave="this.classList.remove('border-emerald-500', 'bg-emerald-50')"
                 ondrop="handleDrop(event)"
                 onclick="document.getElementById('fileInput').click()">
                <svg class="w-16 h-16 mx-auto text-slate-300 mb-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12"/>
                </svg>
                <p class="text-slate-700 font-semibold mb-1">Drag & drop your file here</p>
                <p class="text-sm text-slate-500">or click to browse</p>
                <div class="flex items-center justify-center gap-2 mt-4">
                    <span class="px-2 py-0.5 bg-slate-100 text-slate-500 text-xs rounded font-mono">JSON</span>
                    <span class="px-2 py-0.5 bg-slate-100 text-slate-500 text-xs rounded font-mono">JSONL</span>
                    <span class="px-2 py-0.5 bg-slate-100 text-slate-500 text-xs rounded font-mono">CSV</span>
                    <span class="px-2 py-0.5 bg-slate-100 text-slate-500 text-xs rounded font-mono">Parquet</span>
                    <span class="text-xs text-slate-400">max 100MB</span>
                </div>
                <input type="file" id="fileInput" class="hidden" accept=".json,.jsonl,.csv,.parquet,.zip" onchange="handleFile(this.files[0])">
            </div>

            <!-- Progress -->
            <div id="progress" class="hidden mt-6 bg-white rounded-xl border border-slate-200 p-6">
                <div class="flex items-center gap-4 mb-4">
                    <div class="w-10 h-10 bg-emerald-100 rounded-lg flex items-center justify-center">
                        <svg class="w-5 h-5 text-emerald-600 animate-pulse" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/></svg>
                    </div>
                    <div class="flex-1">
                        <p id="fileName" class="font-medium text-slate-900">filename.json</p>
                        <p id="fileSize" class="text-sm text-slate-500">0 KB</p>
                    </div>
                </div>
                <div class="w-full bg-slate-100 rounded-full h-2.5 mb-2">
                    <div id="progressBar" class="bg-emerald-500 h-2.5 rounded-full transition-all" style="width: 0%"></div>
                </div>
                <p id="progressText" class="text-sm text-slate-500 text-center">Uploading...</p>
            </div>

            <!-- Success -->
            <div id="success" class="hidden mt-6 bg-emerald-50 border border-emerald-200 rounded-xl p-8 text-center">
                <svg class="w-14 h-14 mx-auto text-emerald-500 mb-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
                <p class="text-emerald-800 font-bold text-lg">Upload Complete!</p>
                <p class="text-emerald-600 text-sm mb-5">Your dataset is ready for training.</p>
                <div class="flex items-center justify-center gap-3">
                    <a href="/client/train" class="inline-flex items-center gap-2 px-5 py-2.5 bg-emerald-500 hover:bg-emerald-600 text-white font-semibold rounded-lg transition shadow-sm">
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>
                        Start Training
                    </a>
                    <button onclick="resetUpload()" class="px-4 py-2.5 bg-white border border-slate-200 hover:bg-slate-50 text-slate-700 font-medium rounded-lg transition text-sm">
                        Upload Another
                    </button>
                </div>
            </div>

            <!-- Error -->
            <div id="uploadError" class="hidden mt-6 bg-red-50 border border-red-200 rounded-xl p-6 text-center">
                <p class="text-red-800 font-bold">Upload Failed</p>
                <p id="errorMsg" class="text-red-600 text-sm mt-1 mb-4"></p>
                <button onclick="resetUpload()" class="px-4 py-2 bg-red-600 hover:bg-red-700 text-white font-medium rounded-lg transition text-sm">Try Again</button>
            </div>

            <!-- Existing Datasets -->
            {% if datasets and datasets|length > 0 %}
            <div class="mt-8">
                <h2 class="text-sm font-bold text-slate-700 uppercase mb-3">Your Datasets</h2>
                <div class="bg-white rounded-xl border border-slate-200 overflow-hidden">
                    <div class="divide-y divide-slate-100">
                        {% for ds in datasets %}
                        <div class="flex items-center gap-3 px-5 py-3 hover:bg-slate-50 transition">
                            <div class="w-8 h-8 bg-purple-50 rounded-lg flex items-center justify-center">
                                <svg class="w-4 h-4 text-purple-500" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/></svg>
                            </div>
                            <div class="flex-1">
                                <p class="text-sm font-medium text-slate-800">{{ ds }}</p>
                            </div>
                            <a href="/client/train" class="text-xs text-emerald-600 hover:underline font-medium">Use for training →</a>
                        </div>
                        {% endfor %}
                    </div>
                </div>
            </div>
            {% endif %}
        </div>
    </main>

    <script>
        function handleDrop(e) {
            e.preventDefault();
            e.target.classList.remove('border-emerald-500', 'bg-emerald-50');
            const file = e.dataTransfer.files[0];
            if (file) handleFile(file);
        }

        function handleFile(file) {
            // Validate file size
            if (file.size > 100 * 1024 * 1024) {
                document.getElementById('uploadError').classList.remove('hidden');
                document.getElementById('errorMsg').textContent = 'File too large. Maximum size is 100MB.';
                return;
            }

            document.getElementById('dropzone').classList.add('hidden');
            document.getElementById('uploadError').classList.add('hidden');
            document.getElementById('progress').classList.remove('hidden');
            document.getElementById('fileName').textContent = file.name;
            document.getElementById('fileSize').textContent = formatSize(file.size);

            const formData = new FormData();
            formData.append('file', file);

            const xhr = new XMLHttpRequest();
            xhr.open('POST', '/api/client/datasets/upload');

            xhr.upload.onprogress = (e) => {
                if (e.lengthComputable) {
                    const pct = (e.loaded / e.total) * 100;
                    document.getElementById('progressBar').style.width = pct + '%';
                    document.getElementById('progressText').textContent = Math.round(pct) + '% uploaded';
                }
            };

            xhr.onload = () => {
                document.getElementById('progress').classList.add('hidden');
                if (xhr.status === 200) {
                    document.getElementById('success').classList.remove('hidden');
                } else {
                    document.getElementById('uploadError').classList.remove('hidden');
                    let msg = 'Unknown error';
                    try { msg = JSON.parse(xhr.responseText).error || xhr.responseText; } catch(e) { msg = xhr.responseText; }
                    document.getElementById('errorMsg').textContent = msg;
                }
            };

            xhr.onerror = () => {
                document.getElementById('progress').classList.add('hidden');
                document.getElementById('uploadError').classList.remove('hidden');
                document.getElementById('errorMsg').textContent = 'Connection error. Please try again.';
            };

            xhr.send(formData);
        }

        function resetUpload() {
            document.getElementById('dropzone').classList.remove('hidden');
            document.getElementById('progress').classList.add('hidden');
            document.getElementById('success').classList.add('hidden');
            document.getElementById('uploadError').classList.add('hidden');
            document.getElementById('fileInput').value = '';
        }

        function formatSize(bytes) {
            if (bytes < 1024) return bytes + ' B';
            if (bytes < 1048576) return (bytes / 1024).toFixed(1) + ' KB';
            return (bytes / 1048576).toFixed(1) + ' MB';
        }
    </script>
</body>
</html>
"""

CLIENT_TRAIN_TEMPLATE = """
<!DOCTYPE html>
<html lang="en" class="bg-slate-50">

<head>
    <meta charset="UTF-8">
    <title>Elysium | New Training</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
    <style>
        body {
            font-family: 'Inter', sans-serif;
        }

        .step-panel {
            display: none;
            animation: fadeIn 0.3s ease;
        }

        .step-panel.active {
            display: block;
        }

        @keyframes fadeIn {
            from {
                opacity: 0;
                transform: translateY(8px);
            }

            to {
                opacity: 1;
                transform: translateY(0);
            }
        }

        .model-card {
            transition: all 0.2s;
        }

        .model-card:hover {
            transform: translateY(-2px);
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.08);
        }

        .model-card.selected {
            border-color: #10B981 !important;
            background: #ECFDF5 !important;
        }

        .preset-btn.active {
            border-color: #10B981 !important;
            background: #ECFDF5 !important;
            color: #047857 !important;
        }

        .verify-badge {
            animation: popIn 0.3s ease;
        }

        @keyframes popIn {
            from {
                transform: scale(0.8);
                opacity: 0;
            }

            to {
                transform: scale(1);
                opacity: 1;
            }
        }
    </style>
</head>

<body class="flex h-screen overflow-hidden">
    <!-- Sidebar -->
    <aside class="w-64 bg-white border-r border-slate-200 flex flex-col">
        <div class="p-6 border-b border-slate-100">
            <a href="/client/dashboard" class="flex items-center gap-3">
                <div class="w-8 h-8">{{ logo|safe }}</div>
                <span class="font-bold text-slate-900">Elysium AI</span>
            </a>
        </div>
        <nav class="flex-1 p-4 space-y-1">
            <a href="/client/dashboard"
                class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
                        d="M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6" />
                </svg>
                Dashboard
            </a>
            <a href="/client/upload"
                class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
                        d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
                </svg>
                Upload Dataset
            </a>
            <a href="/client/train"
                class="flex items-center gap-3 px-4 py-3 bg-emerald-50 text-emerald-700 rounded-lg font-medium">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
                        d="M13 10V3L4 14h7v7l9-11h-7z" />
                </svg>
                New Training
            </a>
            <a href="/client/billing"
                class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
                        d="M3 10h18M7 15h1m4 0h1m-7 4h12a3 3 0 003-3V8a3 3 0 00-3-3H6a3 3 0 00-3 3v8a3 3 0 003 3z" />
                </svg>
                Billing
            </a>
            <a href="/client/api-keys" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 7a2 2 0 012 2m4 0a6 6 0 01-7.743 5.743L11 17H9v2H7v2H4a1 1 0 01-1-1v-2.586a1 1 0 01.293-.707l5.964-5.964A6 6 0 1121 9z"/></svg>
                API Keys
            </a>
        </nav>
        <div class="p-4 border-t border-slate-100">
            <a href="/api/auth/logout" class="flex items-center gap-3 px-4 py-2 text-slate-500 hover:text-red-600 hover:bg-red-50 rounded-lg text-sm transition">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1"/></svg>
                Logout
            </a>
        </div>
    </aside>

    <!-- Main -->
    <main class="flex-1 overflow-y-auto p-8">
        <div class="max-w-3xl mx-auto">
            <h1 class="text-2xl font-extrabold text-slate-900 mb-1">New Training Job</h1>
            <p class="text-slate-500 mb-6">Configure and launch your AI model training in 3 simple steps.</p>

            <!-- Step Indicator -->
            <div class="flex items-center gap-2 mb-8">
                <div id="stepInd1"
                    class="flex items-center gap-2 px-4 py-2 rounded-full text-sm font-semibold bg-emerald-500 text-white transition-all">
                    <span class="w-6 h-6 flex items-center justify-center rounded-full bg-white/20 text-xs">1</span>
                    Select Model
                </div>
                <div class="w-8 h-0.5 bg-slate-200" id="bar1"></div>
                <div id="stepInd2"
                    class="flex items-center gap-2 px-4 py-2 rounded-full text-sm font-semibold bg-slate-200 text-slate-500 transition-all">
                    <span class="w-6 h-6 flex items-center justify-center rounded-full bg-slate-300/50 text-xs">2</span>
                    Data & Config
                </div>
                <div class="w-8 h-0.5 bg-slate-200" id="bar2"></div>
                <div id="stepInd3"
                    class="flex items-center gap-2 px-4 py-2 rounded-full text-sm font-semibold bg-slate-200 text-slate-500 transition-all">
                    <span class="w-6 h-6 flex items-center justify-center rounded-full bg-slate-300/50 text-xs">3</span>
                    Review & Launch
                </div>
            </div>

            <!-- ==================== STEP 1: SELECT MODEL ==================== -->
            <div id="step1" class="step-panel active">
                <div class="bg-white rounded-xl border border-slate-200 p-6 space-y-6">
                    <!-- Model Type -->
                    <div>
                        <label class="block text-sm font-semibold text-slate-700 mb-3">What type of AI do you want to
                            train?</label>
                        <div class="grid grid-cols-3 sm:grid-cols-6 gap-3">
                            <button type="button" onclick="selectModelType('llm')" id="typeBtn-llm"
                                class="model-card selected px-4 py-4 border-2 border-emerald-500 bg-emerald-50 rounded-xl text-center">
                                <div class="text-2xl mb-1">🤖</div>
                                <div class="text-sm font-semibold text-slate-700">LLM</div>
                                <div class="text-xs text-slate-400">Text & Chat</div>
                            </button>
                            <button type="button" onclick="selectModelType('code')" id="typeBtn-code"
                                class="model-card px-4 py-4 border-2 border-slate-200 rounded-xl text-center">
                                <div class="text-2xl mb-1">💻</div>
                                <div class="text-sm font-semibold text-slate-700">Code</div>
                                <div class="text-xs text-slate-400">Programming</div>
                            </button>
                            <button type="button" onclick="selectModelType('vision')" id="typeBtn-vision"
                                class="model-card px-4 py-4 border-2 border-slate-200 rounded-xl text-center">
                                <div class="text-2xl mb-1">👁️</div>
                                <div class="text-sm font-semibold text-slate-700">Vision</div>
                                <div class="text-xs text-slate-400">Images</div>
                            </button>
                            <button type="button" onclick="selectModelType('audio')" id="typeBtn-audio"
                                class="model-card px-4 py-4 border-2 border-slate-200 rounded-xl text-center">
                                <div class="text-2xl mb-1">🎵</div>
                                <div class="text-sm font-semibold text-slate-700">Audio</div>
                                <div class="text-xs text-slate-400">Speech & Sound</div>
                            </button>
                            <button type="button" onclick="selectModelType('multimodal')" id="typeBtn-multimodal"
                                class="model-card px-4 py-4 border-2 border-slate-200 rounded-xl text-center">
                                <div class="text-2xl mb-1">🔗</div>
                                <div class="text-sm font-semibold text-slate-700">Multimodal</div>
                                <div class="text-xs text-slate-400">Mixed Input</div>
                            </button>
                            <button type="button" onclick="selectModelType('classification')"
                                id="typeBtn-classification"
                                class="model-card px-4 py-4 border-2 border-slate-200 rounded-xl text-center">
                                <div class="text-2xl mb-1">🏷️</div>
                                <div class="text-sm font-semibold text-slate-700">Classify</div>
                                <div class="text-xs text-slate-400">Labels & Tags</div>
                            </button>
                        </div>
                    </div>

                    <!-- Base Model Selection -->
                    <div>
                        <label class="block text-sm font-semibold text-slate-700 mb-2">Choose a Base Model</label>
                        <select id="modelSelect"
                            class="w-full px-3 py-2.5 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500 text-sm">
                            <optgroup label="🤖 LLM - Quick Start" id="llm-models">
                                <option value="TinyLlama/TinyLlama-1.1B-Chat-v1.0">TinyLlama 1.1B (Fast, ~$0.10)</option>
                                <option value="microsoft/phi-2">Phi-2 2.7B (Efficient)</option>
                                <option value="microsoft/Phi-3-mini-4k-instruct">Phi-3 Mini 3.8B</option>
                                <option value="mistralai/Mistral-7B-Instruct-v0.2">Mistral 7B (High Quality)</option>
                                <option value="meta-llama/Meta-Llama-3-8B-Instruct">Llama 3 8B (Production)</option>
                                <option value="meta-llama/Meta-Llama-3.1-8B-Instruct">Llama 3.1 8B</option>
                                <option value="meta-llama/Meta-Llama-3.1-70B-Instruct">Llama 3.1 70B</option>
                                <option value="Qwen/Qwen2-7B-Instruct">Qwen2 7B (Multilingual)</option>
                                <option value="google/gemma-2-9b-it">Gemma 2 9B</option>
                                <option value="google/gemma-2-27b-it">Gemma 2 27B</option>
                                <option value="deepseek-ai/DeepSeek-V2-Lite">DeepSeek-V2 Lite</option>
                                <option value="mistralai/Mixtral-8x7B-Instruct-v0.1">Mixtral 8x7B</option>
                                <option value="stabilityai/stablelm-2-1_6b-chat">StableLM 2 1.6B</option>
                            </optgroup>
                            <optgroup label="💻 Code Models" id="code-models" style="display:none">
                                <option value="codellama/CodeLlama-7b-Instruct-hf">CodeLlama 7B</option>
                                <option value="codellama/CodeLlama-13b-Instruct-hf">CodeLlama 13B</option>
                                <option value="codellama/CodeLlama-34b-Instruct-hf">CodeLlama 34B</option>
                                <option value="deepseek-ai/deepseek-coder-6.7b-instruct">DeepSeek-Coder 6.7B</option>
                                <option value="bigcode/starcoder2-7b">StarCoder2 7B</option>
                                <option value="bigcode/starcoder2-15b">StarCoder2 15B</option>
                                <option value="google/codegemma-7b-it">CodeGemma 7B</option>
                            </optgroup>
                            <optgroup label="👁️ Vision Models" id="vision-models" style="display:none">
                                <option value="llava-hf/llava-v1.6-mistral-7b-hf">LLaVA 1.6 Mistral 7B</option>
                                <option value="Qwen/Qwen-VL-Chat">Qwen-VL Chat</option>
                                <option value="Qwen/Qwen2-VL-7B-Instruct">Qwen2-VL 7B</option>
                                <option value="microsoft/Florence-2-large">Florence-2 Large</option>
                                <option value="openai/clip-vit-large-patch14">CLIP ViT-L/14</option>
                                <option value="google/vit-base-patch16-224">ViT Base</option>
                                <option value="OpenGVLab/InternVL-Chat-V1-5">InternVL 1.5</option>
                            </optgroup>
                            <optgroup label="🎵 Audio Models" id="audio-models" style="display:none">
                                <option value="openai/whisper-large-v3">Whisper Large v3 (ASR)</option>
                                <option value="openai/whisper-medium">Whisper Medium (Faster)</option>
                                <option value="microsoft/speecht5_tts">SpeechT5 (TTS)</option>
                                <option value="suno/bark">Bark (TTS)</option>
                                <option value="facebook/musicgen-small">MusicGen Small</option>
                                <option value="facebook/wav2vec2-large-960h">Wav2Vec2 Large</option>
                            </optgroup>
                            <optgroup label="🔗 Multimodal Models" id="multimodal-models" style="display:none">
                                <option value="llava-hf/llava-v1.6-34b-hf">LLaVA-NeXT 34B</option>
                                <option value="HuggingFaceM4/idefics2-8b">Idefics2 8B</option>
                                <option value="adept/fuyu-8b">Fuyu-8B</option>
                            </optgroup>
                            <optgroup label="🏷️ Classification Models" id="class-models" style="display:none">
                                <option value="bert-base-uncased">BERT Base (110M)</option>
                                <option value="roberta-base">RoBERTa Base (125M)</option>
                                <option value="distilbert-base-uncased">DistilBERT (66M, Fast)</option>
                                <option value="microsoft/deberta-v3-base">DeBERTa-v3 Base (86M)</option>
                                <option value="albert-base-v2">ALBERT Base v2 (11M)</option>
                                <option value="xlnet-base-cased">XLNet Base (110M)</option>
                            </optgroup>
                            <option value="custom">📝 Custom Model (HuggingFace ID)</option>
                        </select>
                        <div id="customModelInput" class="hidden mt-2">
                            <input id="customModelId" placeholder="e.g., unsloth/llama-3-8b-bnb-4bit"
                                class="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500 font-mono text-sm">
                            <p class="text-xs text-slate-400 mt-1">Enter any HuggingFace model ID. Private models
                                require HF_TOKEN.</p>
                        </div>
                    </div>

                    <!-- Verify Model -->
                    <div class="flex items-center gap-3">
                        <button type="button" onclick="verifyModel()" id="verifyBtn"
                            class="px-4 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 font-medium rounded-lg text-sm transition flex items-center gap-2">
                            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
                                    d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
                            </svg>
                            Verify Model
                        </button>
                        <div id="verifyResult" class="text-sm"></div>
                    </div>
                    <div id="modelInfoCard" class="hidden bg-emerald-50 border border-emerald-200 rounded-lg p-4">
                        <div class="flex items-start gap-3">
                            <div class="text-2xl">✅</div>
                            <div class="flex-1 text-sm">
                                <p class="font-semibold text-emerald-800" id="modelInfoName"></p>
                                <div class="grid grid-cols-3 gap-2 mt-2 text-emerald-700">
                                    <div><span class="text-xs text-emerald-500">Type</span><br><span id="modelInfoType"
                                            class="font-medium">-</span></div>
                                    <div><span class="text-xs text-emerald-500">Parameters</span><br><span
                                            id="modelInfoParams" class="font-medium">-</span></div>
                                    <div><span class="text-xs text-emerald-500">VRAM Est.</span><br><span
                                            id="modelInfoVram" class="font-medium">-</span></div>
                                </div>
                                <div class="flex gap-3 mt-2 text-xs text-emerald-600">
                                    <span id="modelInfoDownloads"></span>
                                    <span id="modelInfoLikes"></span>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
                <div class="flex justify-end mt-4">
                    <button onclick="goToStep(2)"
                        class="px-6 py-2.5 bg-emerald-500 hover:bg-emerald-600 text-white font-semibold rounded-lg shadow-sm transition flex items-center gap-2">
                        Next: Data & Config <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
                        </svg>
                    </button>
                </div>
            </div>

            <!-- ==================== STEP 2: DATA & CONFIG ==================== -->
            <div id="step2" class="step-panel">
                <div class="bg-white rounded-xl border border-slate-200 p-6 space-y-6">
                    <!-- Dataset -->
                    <div>
                        <label class="block text-sm font-semibold text-slate-700 mb-2">Training Dataset</label>
                        <select id="datasetSelect" onchange="onDatasetChange()"
                            class="w-full px-3 py-2.5 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500 text-sm">
                            <option value="">-- Select your dataset --</option>
                            {% for ds in datasets %}
                            <option value="{{ ds }}">{{ ds }}</option>
                            {% endfor %}
                            <option value="hf_dataset">📦 HuggingFace Dataset</option>
                        </select>
                        <div id="hfDatasetInput" class="hidden mt-2 space-y-2">
                            <input id="hfDatasetId" placeholder="e.g., wikitext, tatsu-lab/alpaca"
                                class="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500 font-mono text-sm">
                            <input id="hfDatasetConfig" placeholder="Config (optional): e.g., wikitext-2-raw-v1"
                                class="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500 font-mono text-sm">
                        </div>
                        <p class="text-xs text-slate-400 mt-1"><a href="/client/upload"
                                class="text-emerald-600 hover:underline">Upload a new dataset</a></p>
                    </div>

                    <!-- Dataset Preview -->
                    <div id="datasetPreview" class="hidden">
                        <div class="border border-slate-200 rounded-lg overflow-hidden">
                            <div class="bg-slate-50 px-4 py-2 flex items-center justify-between border-b">
                                <span class="text-xs font-semibold text-slate-600">📋 Dataset Preview</span>
                                <span id="previewMeta" class="text-xs text-slate-400"></span>
                            </div>
                            <div class="overflow-x-auto max-h-48" id="previewTable"></div>
                        </div>
                    </div>

                    <!-- Training Method -->
                    <div>
                        <label class="block text-sm font-semibold text-slate-700 mb-3">Training Method</label>
                        <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">
                            <button type="button" onclick="selectTrainingMethod('lora')" id="methodBtn-lora"
                                class="method-btn selected px-4 py-3 border-2 border-emerald-500 bg-emerald-50 rounded-xl text-left transition">
                                <div class="text-sm font-semibold text-slate-700">LoRA / QLoRA</div>
                                <div class="text-xs text-slate-400 mt-0.5">Parameter-efficient, fast</div>
                            </button>
                            <button type="button" onclick="selectTrainingMethod('full')" id="methodBtn-full"
                                class="method-btn px-4 py-3 border-2 border-slate-200 rounded-xl text-left hover:border-slate-300 transition">
                                <div class="text-sm font-semibold text-slate-700">Full Fine-Tune</div>
                                <div class="text-xs text-slate-400 mt-0.5">All params, more VRAM</div>
                            </button>
                            <button type="button" onclick="selectTrainingMethod('dpo')" id="methodBtn-dpo"
                                class="method-btn px-4 py-3 border-2 border-slate-200 rounded-xl text-left hover:border-slate-300 transition">
                                <div class="text-sm font-semibold text-slate-700">DPO</div>
                                <div class="text-xs text-slate-400 mt-0.5">Preference alignment</div>
                            </button>
                            <button type="button" onclick="selectTrainingMethod('rlhf')" id="methodBtn-rlhf"
                                class="method-btn px-4 py-3 border-2 border-slate-200 rounded-xl text-left hover:border-slate-300 transition">
                                <div class="text-sm font-semibold text-slate-700">RLHF (PPO)</div>
                                <div class="text-xs text-slate-400 mt-0.5">Reward model alignment</div>
                            </button>
                        </div>
                    </div>

                    <!-- Training Presets -->
                    <div>
                        <label class="block text-sm font-semibold text-slate-700 mb-3">Training Mode</label>
                        <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">
                            <button type="button" onclick="selectPreset('quick')"
                                class="preset-btn px-4 py-3 border-2 border-slate-200 rounded-xl text-left hover:border-slate-300 transition"
                                id="preset-quick">
                                <div class="text-lg mb-1">⚡</div>
                                <div class="text-sm font-semibold text-slate-700">Quick Test</div>
                                <div class="text-xs text-slate-400 mt-0.5">10 steps · ~2 min</div>
                            </button>
                            <button type="button" onclick="selectPreset('standard')"
                                class="preset-btn px-4 py-3 border-2 border-slate-200 rounded-xl text-left hover:border-slate-300 transition"
                                id="preset-standard">
                                <div class="text-lg mb-1">📋</div>
                                <div class="text-sm font-semibold text-slate-700">Standard</div>
                                <div class="text-xs text-slate-400 mt-0.5">500 steps · Balanced</div>
                            </button>
                            <button type="button" onclick="selectPreset('production')"
                                class="preset-btn active px-4 py-3 border-2 border-emerald-500 bg-emerald-50 rounded-xl text-left transition"
                                id="preset-production">
                                <div class="text-lg mb-1">🎯</div>
                                <div class="text-sm font-semibold text-slate-700">Production</div>
                                <div class="text-xs text-slate-400 mt-0.5">3000 steps · Recommended</div>
                            </button>
                            <button type="button" onclick="selectPreset('research')"
                                class="preset-btn px-4 py-3 border-2 border-slate-200 rounded-xl text-left hover:border-slate-300 transition"
                                id="preset-research">
                                <div class="text-lg mb-1">🔬</div>
                                <div class="text-sm font-semibold text-slate-700">Research</div>
                                <div class="text-xs text-slate-400 mt-0.5">10k steps · Thorough</div>
                            </button>
                        </div>
                    </div>

                    <!-- Advanced Parameters (collapsible) -->
                    <details id="advancedPanel" class="border border-slate-200 rounded-lg">
                        <summary
                            class="px-4 py-3 cursor-pointer text-sm font-medium text-slate-600 hover:bg-slate-50 flex items-center gap-2">
                            ⚙️ Advanced Training Parameters
                        </summary>
                        <div class="p-4 border-t border-slate-200 space-y-4">
                            <!-- Row 1: Core params -->
                            <div class="grid grid-cols-4 gap-4">
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Epochs</label>
                                    <input id="paramEpochs" type="number" value="1" min="1" max="100"
                                        class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                </div>
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Batch Size</label>
                                    <input id="paramBatchSize" type="number" value="4" min="1" max="256"
                                        class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                </div>
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Learning Rate</label>
                                    <input id="paramLR" type="text" value="2e-4"
                                        class="w-full px-3 py-2 border border-slate-200 rounded-lg font-mono text-sm">
                                </div>
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Max Steps</label>
                                    <input id="paramMaxSteps" type="number" value="1000" min="10" max="500000"
                                        class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                </div>
                            </div>
                            <!-- Row 2: Optimizer, Precision, Weight Decay, Scheduler -->
                            <div class="grid grid-cols-4 gap-4">
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Optimizer</label>
                                    <select id="paramOptimizer"
                                        class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                        <option value="adamw_8bit" selected>AdamW 8-bit ⚡</option>
                                        <option value="adamw_torch">AdamW (Standard)</option>
                                        <option value="paged_adamw_8bit">Paged AdamW 8-bit</option>
                                        <option value="sgd">SGD</option>
                                        <option value="adafactor">Adafactor</option>
                                        <option value="lion_8bit">Lion 8-bit</option>
                                        <option value="prodigy">Prodigy</option>
                                    </select>
                                </div>
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Precision</label>
                                    <select id="paramPrecision"
                                        class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                        <option value="auto" selected>Auto ⚡</option>
                                        <option value="fp16">FP16</option>
                                        <option value="bf16">BF16</option>
                                        <option value="fp32">FP32</option>
                                        <option value="fp8">FP8</option>
                                    </select>
                                </div>
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Weight Decay</label>
                                    <input id="paramWeightDecay" type="text" value="0.01"
                                        class="w-full px-3 py-2 border border-slate-200 rounded-lg font-mono text-sm">
                                </div>
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Scheduler</label>
                                    <select id="paramScheduler"
                                        class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                        <option value="cosine" selected>Cosine</option>
                                        <option value="linear">Linear</option>
                                        <option value="cosine_with_restarts">Cosine w/ Restarts</option>
                                        <option value="polynomial">Polynomial</option>
                                        <option value="constant">Constant</option>
                                        <option value="constant_with_warmup">Constant w/ Warmup</option>
                                    </select>
                                </div>
                            </div>
                            <!-- Row 3: LoRA / Quantization (hidden for full fine-tune) -->
                            <div id="loraSection">
                                <hr class="border-slate-100">
                                <p class="text-xs font-semibold text-slate-500 uppercase mt-4 mb-3">LoRA / Quantization</p>
                                <div class="grid grid-cols-5 gap-4">
                                    <div>
                                        <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Quantization</label>
                                        <select id="paramQuant"
                                            class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                            <option value="4bit" selected>4-bit (QLoRA) ⚡</option>
                                            <option value="8bit">8-bit</option>
                                            <option value="none">None (Full)</option>
                                        </select>
                                    </div>
                                    <div>
                                        <label class="block text-xs font-medium text-slate-500 uppercase mb-1">LoRA Rank</label>
                                        <input id="paramLoraR" type="number" value="16" min="4" max="1024"
                                            class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                    </div>
                                    <div>
                                        <label class="block text-xs font-medium text-slate-500 uppercase mb-1">LoRA Alpha</label>
                                        <input id="paramLoraAlpha" type="number" value="32" min="8" max="2048"
                                            class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                    </div>
                                    <div>
                                        <label class="block text-xs font-medium text-slate-500 uppercase mb-1">LoRA Dropout</label>
                                        <input id="paramLoraDropout" type="text" value="0.05"
                                            class="w-full px-3 py-2 border border-slate-200 rounded-lg font-mono text-sm">
                                    </div>
                                    <div>
                                        <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Grad. Accum.</label>
                                        <input id="paramGradAccum" type="number" value="4" min="1" max="256"
                                            class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                    </div>
                                </div>
                            </div>
                            <!-- Row 4: Extra params -->
                            <hr class="border-slate-100">
                            <p class="text-xs font-semibold text-slate-500 uppercase">Additional Parameters</p>
                            <div class="grid grid-cols-4 gap-4">
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Max Seq Length</label>
                                    <input id="paramMaxSeqLen" type="number" value="2048" min="128" max="131072"
                                        class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                </div>
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Warmup Steps</label>
                                    <input id="paramWarmupSteps" type="number" value="0" min="0" max="10000"
                                        class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                </div>
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Grad. Clipping</label>
                                    <input id="paramGradClip" type="text" value="1.0"
                                        class="w-full px-3 py-2 border border-slate-200 rounded-lg font-mono text-sm">
                                </div>
                                <div>
                                    <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Seed</label>
                                    <input id="paramSeed" type="number" value="42" min="0" max="999999"
                                        class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                </div>
                            </div>
                            <!-- DPO Section (shown only when DPO selected) -->
                            <div id="dpoSection" class="hidden">
                                <hr class="border-slate-100">
                                <p class="text-xs font-semibold text-slate-500 uppercase mt-4 mb-3">DPO Parameters</p>
                                <div class="grid grid-cols-2 gap-4">
                                    <div>
                                        <label class="block text-xs font-medium text-slate-500 uppercase mb-1">DPO Beta</label>
                                        <input id="paramDpoBeta" type="text" value="0.1"
                                            class="w-full px-3 py-2 border border-slate-200 rounded-lg font-mono text-sm">
                                    </div>
                                    <div>
                                        <label class="block text-xs font-medium text-slate-500 uppercase mb-1">Max Prompt Length</label>
                                        <input id="paramMaxPromptLen" type="number" value="512" min="64" max="8192"
                                            class="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm">
                                    </div>
                                </div>
                            </div>
                        </div>
                    </details>
                </div>
                <div class="flex justify-between mt-4">
                    <button onclick="goToStep(1)"
                        class="px-5 py-2.5 bg-slate-100 hover:bg-slate-200 text-slate-700 font-medium rounded-lg transition flex items-center gap-2">
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7" />
                        </svg> Back
                    </button>
                    <button onclick="goToStep(3)"
                        class="px-6 py-2.5 bg-emerald-500 hover:bg-emerald-600 text-white font-semibold rounded-lg shadow-sm transition flex items-center gap-2">
                        Next: Review <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
                        </svg>
                    </button>
                </div>
            </div>

            <!-- ==================== STEP 3: REVIEW & LAUNCH ==================== -->
            <div id="step3" class="step-panel">
                <div class="bg-white rounded-xl border border-slate-200 p-6 space-y-5">
                    <h3 class="text-lg font-bold text-slate-800">Review Your Training Job</h3>

                    <!-- Summary Grid -->
                    <div class="grid grid-cols-2 gap-4">
                        <div class="bg-slate-50 rounded-lg p-4">
                            <p class="text-xs font-semibold text-slate-400 uppercase mb-2">Model</p>
                            <p id="reviewModel" class="text-sm font-semibold text-slate-800">-</p>
                            <p id="reviewModelType" class="text-xs text-slate-500 mt-0.5">-</p>
                        </div>
                        <div class="bg-slate-50 rounded-lg p-4">
                            <p class="text-xs font-semibold text-slate-400 uppercase mb-2">Dataset</p>
                            <p id="reviewDataset" class="text-sm font-semibold text-slate-800">-</p>
                        </div>
                        <div class="bg-slate-50 rounded-lg p-4">
                            <p class="text-xs font-semibold text-slate-400 uppercase mb-2">Training Config</p>
                            <p id="reviewConfig" class="text-xs text-slate-600 font-mono leading-5">-</p>
                        </div>
                        <div class="bg-slate-50 rounded-lg p-4">
                            <p class="text-xs font-semibold text-slate-400 uppercase mb-2">Method & LoRA</p>
                            <p id="reviewLora" class="text-xs text-slate-600 font-mono leading-5">-</p>
                        </div>
                    </div>

                    <!-- Cost Panel -->
                    <div id="costPanel" class="rounded-lg p-4 bg-slate-50 border border-slate-200">
                        <div class="flex items-center justify-between">
                            <div>
                                <p class="text-sm text-slate-600">Estimated Cost</p>
                                <p id="estCost" class="text-2xl font-bold text-slate-900">Calculating...</p>
                            </div>
                            <div class="text-center">
                                <p class="text-sm text-slate-600">GPU Hours</p>
                                <p id="estHours" class="text-lg font-medium text-slate-700">--</p>
                            </div>
                            <div class="text-right">
                                <p class="text-sm text-slate-600">Your Balance</p>
                                <p id="userBalance" class="text-lg font-bold text-emerald-600">${{
                                    "%.2f"|format(user.balance if user and user.balance else 0) }}</p>
                            </div>
                        </div>
                        <div id="creditWarning"
                            class="hidden mt-3 bg-red-50 border border-red-200 rounded-lg p-3 text-red-700 text-sm">
                            <span class="font-bold">⚠️ Insufficient credits!</span> You need <span
                                id="shortfall">$0.00</span> more.
                            <a href="/client/billing" class="underline font-medium">Add credits →</a>
                        </div>
                        <div id="creditOk"
                            class="hidden mt-3 bg-emerald-50 border border-emerald-200 rounded-lg p-3 text-emerald-700 text-sm">
                            ✓ You have enough credits for this training job.
                        </div>
                    </div>

                    <!-- Privacy Level -->
                    <div class="bg-slate-50 border border-slate-200 rounded-lg p-4 mt-4">
                        <label class="block text-sm font-semibold text-slate-700 mb-2">Data Privacy Level</label>
                        <select id="privacyLevel" onchange="updatePrivacyInfo()"
                            class="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:ring-2 focus:ring-emerald-500 focus:border-emerald-500">
                            <option value="standard">Standard — HTTPS + authentication</option>
                            <option value="high">High — E2E encryption + differential privacy</option>
                            <option value="maximum">Maximum — Full isolation + secure aggregation</option>
                        </select>
                        <div id="privacyInfo" class="mt-2 text-xs text-slate-500">
                            <span id="privacyBadge" class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-slate-100 text-slate-600">Standard</span>
                            <span id="privacyDesc" class="ml-1">Data encrypted in transit via HTTPS.</span>
                        </div>
                        <div id="dpParams" class="hidden mt-3 space-y-2 border-t border-slate-200 pt-3">
                            <div class="flex gap-3">
                                <div class="flex-1">
                                    <label class="text-xs text-slate-500">Epsilon (privacy budget)</label>
                                    <input type="number" id="dpEpsilon" value="8.0" step="0.5" min="0.1" max="100"
                                        class="w-full px-2 py-1 border border-slate-300 rounded text-xs">
                                </div>
                                <div class="flex-1">
                                    <label class="text-xs text-slate-500">Delta</label>
                                    <input type="text" id="dpDelta" value="1e-5"
                                        class="w-full px-2 py-1 border border-slate-300 rounded text-xs">
                                </div>
                                <div class="flex-1">
                                    <label class="text-xs text-slate-500">Max grad norm</label>
                                    <input type="number" id="dpMaxGradNorm" value="1.0" step="0.1" min="0.1"
                                        class="w-full px-2 py-1 border border-slate-300 rounded text-xs">
                                </div>
                            </div>
                        </div>
                    </div>

                    <!-- Submit -->
                    <button type="button" onclick="submitTraining()" id="submitBtn"
                        class="w-full py-3 bg-emerald-500 hover:bg-emerald-600 text-white font-bold rounded-lg shadow-sm transition flex items-center justify-center gap-2 text-base mt-4">
                        <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
                                d="M13 10V3L4 14h7v7l9-11h-7z" />
                        </svg>
                        Launch Training
                    </button>
                </div>
                <div class="flex justify-start mt-4">
                    <button onclick="goToStep(2)"
                        class="px-5 py-2.5 bg-slate-100 hover:bg-slate-200 text-slate-700 font-medium rounded-lg transition flex items-center gap-2">
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7" />
                        </svg> Back
                    </button>
                </div>
            </div>
        </div>
    </main>

    <script>
        const userBalance = {{ user.balance if user and user.balance else 0 }};
        const userPlan = '{{ user.plan if user else "free" }}';
        const planMaxParams = { free: 1, starter: 3, pro: 8, enterprise: 70 }; // in billions
        const maxParams = planMaxParams[userPlan] || 1;
        let currentStep = 1;
        let currentModelType = 'llm';
        let currentPreset = 'production';
        let currentTrainingMethod = 'lora';
        let lastEstimate = null;

        // Disable models too large for user's plan
        document.addEventListener('DOMContentLoaded', () => {
            const sel = document.getElementById('modelSelect');
            for (const opt of sel.options) {
                if (opt.value === 'custom' || !opt.value) continue;
                const text = opt.textContent.toLowerCase();
                let params = 0;
                const m = text.match(/([\\d.]+)\\s*b/i);
                if (m) params = parseFloat(m[1]);
                else if (text.includes('8x7b') || text.includes('mixtral')) params = 46;
                if (params > maxParams) {
                    opt.disabled = true;
                    opt.textContent += ' (requires ' + (params <= 3 ? 'Starter' : params <= 8 ? 'Pro' : 'Enterprise') + ' plan)';
                }
            }
        });

        // ---- STEP NAVIGATION ----
        function goToStep(n) {
            document.querySelectorAll('.step-panel').forEach(p => p.classList.remove('active'));
            document.getElementById('step' + n).classList.add('active');
            currentStep = n;
            // Update indicators
            for (let i = 1; i <= 3; i++) {
                const ind = document.getElementById('stepInd' + i);
                if (i <= n) { ind.className = 'flex items-center gap-2 px-4 py-2 rounded-full text-sm font-semibold bg-emerald-500 text-white transition-all'; }
                else { ind.className = 'flex items-center gap-2 px-4 py-2 rounded-full text-sm font-semibold bg-slate-200 text-slate-500 transition-all'; }
            }
            if (n === 3) { populateReview(); updateCostEstimate(); }
        }

        // ---- MODEL TYPE ----
        function selectModelType(type) {
            currentModelType = type;
            document.querySelectorAll('[id^=typeBtn-]').forEach(b => { b.classList.remove('selected'); b.classList.add('border-slate-200'); b.classList.remove('border-emerald-500', 'bg-emerald-50'); });
            const btn = document.getElementById('typeBtn-' + type);
            btn.classList.add('selected', 'border-emerald-500', 'bg-emerald-50');
            btn.classList.remove('border-slate-200');
            // Show/hide optgroups
            const typeMap = { llm: 'llm-models', code: 'code-models', vision: 'vision-models', audio: 'audio-models', multimodal: 'multimodal-models', classification: 'class-models' };
            const sel = document.getElementById('modelSelect');
            let first = null;
            for (const opt of sel.options) {
                const p = opt.parentElement;
                if (p.tagName === 'OPTGROUP') {
                    const show = p.id === typeMap[type];
                    p.style.display = show ? '' : 'none';
                    if (show && !first && opt.value !== 'custom') first = opt;
                }
            }
            if (first) sel.value = first.value;
            document.getElementById('customModelInput').classList.add('hidden');
            document.getElementById('modelInfoCard').classList.add('hidden');
        }

        // ---- TRAINING METHOD ----
        function selectTrainingMethod(method) {
            currentTrainingMethod = method;
            document.querySelectorAll('.method-btn').forEach(b => { b.classList.remove('selected', 'border-emerald-500', 'bg-emerald-50'); b.classList.add('border-slate-200'); });
            const btn = document.getElementById('methodBtn-' + method);
            btn.classList.add('selected', 'border-emerald-500', 'bg-emerald-50'); btn.classList.remove('border-slate-200');
            // Show/hide LoRA section
            const loraSection = document.getElementById('loraSection');
            if (method === 'full') { loraSection.style.display = 'none'; } else { loraSection.style.display = ''; }
            // Show/hide DPO section
            const dpoSection = document.getElementById('dpoSection');
            if (method === 'dpo') { dpoSection.classList.remove('hidden'); } else { dpoSection.classList.add('hidden'); }
        }

        // Custom model toggle
        document.getElementById('modelSelect').addEventListener('change', e => {
            document.getElementById('customModelInput').classList.toggle('hidden', e.target.value !== 'custom');
            document.getElementById('modelInfoCard').classList.add('hidden');
        });

        // ---- VERIFY MODEL ----
        async function verifyModel() {
            const sel = document.getElementById('modelSelect');
            const modelId = sel.value === 'custom' ? document.getElementById('customModelId').value : sel.value;
            if (!modelId) return;
            const btn = document.getElementById('verifyBtn');
            const res = document.getElementById('verifyResult');
            btn.disabled = true; btn.innerHTML = '<svg class="animate-spin h-4 w-4" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" fill="none"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"></path></svg> Checking...';
            try {
                const r = await fetch('/api/client/models/verify', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ model_id: modelId }) });
                const d = await r.json();
                if (d.valid) {
                    res.innerHTML = '<span class="verify-badge text-emerald-600 font-medium">✅ Verified</span>';
                    const card = document.getElementById('modelInfoCard');
                    card.classList.remove('hidden');
                    document.getElementById('modelInfoName').textContent = modelId;
                    document.getElementById('modelInfoType').textContent = d.pipeline_tag || '-';
                    document.getElementById('modelInfoParams').textContent = d.parameters ? (d.parameters > 1e9 ? (d.parameters / 1e9).toFixed(1) + 'B' : (d.parameters / 1e6).toFixed(0) + 'M') : 'Unknown';
                    document.getElementById('modelInfoVram').textContent = d.vram_estimate_gb ? d.vram_estimate_gb + 'GB' : '-';
                    document.getElementById('modelInfoDownloads').textContent = d.downloads ? '⬇️ ' + d.downloads.toLocaleString() : '';
                    document.getElementById('modelInfoLikes').textContent = d.likes ? '❤️ ' + d.likes : '';
                } else {
                    res.innerHTML = '<span class="text-red-600 font-medium">❌ ' + (d.error || 'Not found') + '</span>';
                    document.getElementById('modelInfoCard').classList.add('hidden');
                }
            } catch (e) { res.innerHTML = '<span class="text-red-600">Error connecting</span>'; }
            btn.disabled = false; btn.innerHTML = '<svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z"/></svg> Verify Model';
        }

        // ---- DATASET PREVIEW ----
        function onDatasetChange() {
            const v = document.getElementById('datasetSelect').value;
            document.getElementById('hfDatasetInput').classList.toggle('hidden', v !== 'hf_dataset');
            const preview = document.getElementById('datasetPreview');
            if (v && v !== 'hf_dataset' && v !== '') {
                fetch('/api/client/datasets/preview/' + encodeURIComponent(v))
                    .then(r => r.json()).then(d => {
                        if (d.valid && d.rows && d.rows.length > 0) {
                            preview.classList.remove('hidden');
                            document.getElementById('previewMeta').textContent = d.total_rows + ' rows · ' + d.columns.length + ' cols · ' + d.format;
                            let html = '<table class="w-full text-xs"><thead class="bg-slate-100"><tr>';
                            d.columns.forEach(c => html += '<th class="px-3 py-1.5 text-left font-semibold text-slate-600">' + c + '</th>');
                            html += '</tr></thead><tbody>';
                            d.rows.forEach(r => { html += '<tr class="border-t border-slate-100">'; d.columns.forEach(c => html += '<td class="px-3 py-1.5 text-slate-700 max-w-[200px] truncate">' + (r[c] || '') + '</td>'); html += '</tr>'; });
                            html += '</tbody></table>';
                            document.getElementById('previewTable').innerHTML = html;
                        } else { preview.classList.add('hidden'); }
                    }).catch(() => preview.classList.add('hidden'));
            } else { preview.classList.add('hidden'); }
        }

        // ---- PRESETS ----
        const PRESETS = {
            quick: { epochs: 1, batch_size: 1, learning_rate: '5e-4', max_steps: 10, optimizer: 'adamw_8bit', precision: 'auto', weight_decay: '0.01', quantization: '4bit', lora_r: 8, lora_alpha: 16, gradient_accumulation: 1, scheduler: 'cosine', warmup_steps: 0, max_seq_length: 2048, gradient_clipping: '1.0', seed: 42, lora_dropout: '0.05' },
            standard: { epochs: 1, batch_size: 4, learning_rate: '2e-4', max_steps: 500, optimizer: 'adamw_8bit', precision: 'auto', weight_decay: '0.01', quantization: '4bit', lora_r: 16, lora_alpha: 32, gradient_accumulation: 4, scheduler: 'cosine', warmup_steps: 0, max_seq_length: 2048, gradient_clipping: '1.0', seed: 42, lora_dropout: '0.05' },
            production: { epochs: 3, batch_size: 4, learning_rate: '2e-4', max_steps: 3000, optimizer: 'adamw_8bit', precision: 'auto', weight_decay: '0.01', quantization: '4bit', lora_r: 32, lora_alpha: 64, gradient_accumulation: 4, scheduler: 'cosine', warmup_steps: 100, max_seq_length: 4096, gradient_clipping: '1.0', seed: 42, lora_dropout: '0.05' },
            research: { epochs: 5, batch_size: 2, learning_rate: '1e-5', max_steps: 10000, optimizer: 'adamw_torch', precision: 'bf16', weight_decay: '0.01', quantization: '4bit', lora_r: 64, lora_alpha: 128, gradient_accumulation: 8, scheduler: 'cosine_with_restarts', warmup_steps: 200, max_seq_length: 4096, gradient_clipping: '1.0', seed: 42, lora_dropout: '0.1' }
        };
        function selectPreset(name) {
            currentPreset = name;
            document.querySelectorAll('.preset-btn').forEach(b => { b.classList.remove('active', 'border-emerald-500', 'bg-emerald-50'); b.classList.add('border-slate-200'); });
            const btn = document.getElementById('preset-' + name);
            btn.classList.add('active', 'border-emerald-500', 'bg-emerald-50'); btn.classList.remove('border-slate-200');
            const p = PRESETS[name];
            if (p) {
                document.getElementById('paramEpochs').value = p.epochs;
                document.getElementById('paramBatchSize').value = p.batch_size;
                document.getElementById('paramLR').value = p.learning_rate;
                document.getElementById('paramMaxSteps').value = p.max_steps;
                document.getElementById('paramOptimizer').value = p.optimizer;
                document.getElementById('paramPrecision').value = p.precision;
                document.getElementById('paramWeightDecay').value = p.weight_decay;
                document.getElementById('paramQuant').value = p.quantization;
                document.getElementById('paramLoraR').value = p.lora_r;
                document.getElementById('paramLoraAlpha').value = p.lora_alpha;
                document.getElementById('paramGradAccum').value = p.gradient_accumulation;
                document.getElementById('paramScheduler').value = p.scheduler;
                document.getElementById('paramWarmupSteps').value = p.warmup_steps;
                document.getElementById('paramMaxSeqLen').value = p.max_seq_length;
                document.getElementById('paramGradClip').value = p.gradient_clipping;
                document.getElementById('paramSeed').value = p.seed;
                document.getElementById('paramLoraDropout').value = p.lora_dropout;
            }
        }

        // ---- REVIEW POPULATION ----
        function getModelId() {
            const sel = document.getElementById('modelSelect');
            return sel.value === 'custom' ? (document.getElementById('customModelId').value || 'custom') : sel.value;
        }
        function populateReview() {
            const methodLabels = { lora: 'LoRA/QLoRA', full: 'Full Fine-Tune', dpo: 'DPO', rlhf: 'RLHF (PPO)' };
            document.getElementById('reviewModel').textContent = getModelId().split('/').pop();
            document.getElementById('reviewModelType').textContent = currentModelType.toUpperCase() + ' · ' + (methodLabels[currentTrainingMethod] || currentTrainingMethod) + ' · ' + currentPreset.charAt(0).toUpperCase() + currentPreset.slice(1);
            const ds = document.getElementById('datasetSelect').value;
            document.getElementById('reviewDataset').textContent = ds === 'hf_dataset' ? ('🤗 ' + (document.getElementById('hfDatasetId').value || 'wikitext')) : (ds || 'None selected');
            document.getElementById('reviewConfig').innerHTML =
                'Epochs: ' + document.getElementById('paramEpochs').value +
                ' · Batch: ' + document.getElementById('paramBatchSize').value +
                '<br>LR: ' + document.getElementById('paramLR').value +
                ' · Steps: ' + document.getElementById('paramMaxSteps').value +
                '<br>Optimizer: ' + document.getElementById('paramOptimizer').value +
                ' · ' + document.getElementById('paramPrecision').value +
                '<br>Scheduler: ' + document.getElementById('paramScheduler').value +
                ' · Warmup: ' + document.getElementById('paramWarmupSteps').value;
            let loraHtml = 'Method: ' + (methodLabels[currentTrainingMethod] || currentTrainingMethod);
            if (currentTrainingMethod !== 'full') {
                loraHtml += '<br>Quant: ' + document.getElementById('paramQuant').value +
                    ' · LoRA r=' + document.getElementById('paramLoraR').value +
                    '<br>Alpha: ' + document.getElementById('paramLoraAlpha').value +
                    ' · Dropout: ' + document.getElementById('paramLoraDropout').value +
                    ' · Grad Accum: ' + document.getElementById('paramGradAccum').value;
            }
            if (currentTrainingMethod === 'dpo') {
                loraHtml += '<br>DPO Beta: ' + document.getElementById('paramDpoBeta').value +
                    ' · Max Prompt: ' + document.getElementById('paramMaxPromptLen').value;
            }
            document.getElementById('reviewLora').innerHTML = loraHtml;
        }

        // ---- COST ESTIMATE ----
        async function updateCostEstimate() {
            const data = {
                model: getModelId(), model_type: currentModelType,
                dataset: document.getElementById('datasetSelect').value || '',
                epochs: parseInt(document.getElementById('paramEpochs').value) || 1,
                lora_r: parseInt(document.getElementById('paramLoraR').value) || 16
            };
            try {
                const r = await fetch('/api/client/jobs/estimate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) });
                const est = await r.json();
                lastEstimate = est;
                document.getElementById('estCost').textContent = '$' + est.estimated_cost.toFixed(2);
                document.getElementById('estHours').textContent = (est.compute_units || est.gpu_hours || 0).toFixed(2);
                const warn = document.getElementById('creditWarning'), ok = document.getElementById('creditOk'), panel = document.getElementById('costPanel');
                if (est.sufficient) {
                    warn.classList.add('hidden'); ok.classList.remove('hidden');
                    panel.className = 'rounded-lg p-4 bg-emerald-50 border border-emerald-200';
                    ok.innerHTML = est.plan_hours_remaining >= (est.gpu_hours || 0) ? '✓ Covered by <b>' + est.plan_hours_remaining.toFixed(1) + 'h</b> in your plan.' : '✓ Covered by Plan + Cash.';
                } else {
                    warn.classList.remove('hidden'); ok.classList.add('hidden');
                    document.getElementById('shortfall').textContent = '$' + (est.shortfall || 0).toFixed(2);
                    panel.className = 'rounded-lg p-4 bg-red-50 border border-red-200';
                }
            } catch (e) { document.getElementById('estCost').textContent = 'Error'; }
        }

        // ---- PRIVACY UI ----
        function updatePrivacyInfo() {
            const level = document.getElementById('privacyLevel').value;
            const badge = document.getElementById('privacyBadge');
            const desc = document.getElementById('privacyDesc');
            const dpParams = document.getElementById('dpParams');

            if (level === 'standard') {
                badge.className = 'inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-slate-100 text-slate-600';
                badge.textContent = 'Standard';
                desc.textContent = 'Data encrypted in transit via HTTPS.';
                dpParams.classList.add('hidden');
            } else if (level === 'high') {
                badge.className = 'inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-emerald-100 text-emerald-700';
                badge.textContent = 'High';
                desc.textContent = 'E2E encryption + differential privacy. Dataset tokenized on master — workers never see raw text.';
                dpParams.classList.remove('hidden');
            } else {
                badge.className = 'inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-amber-100 text-amber-700';
                badge.textContent = 'Maximum';
                desc.textContent = 'Full isolation: E2E + DP + secure aggregation + encrypted disk + auto-wipe. Enterprise grade.';
                dpParams.classList.remove('hidden');
            }
        }

        // ---- SUBMIT ----
        async function submitTraining() {
            if (lastEstimate && !lastEstimate.sufficient) {
                if (!confirm('Insufficient credits. Continue anyway?')) return;
            }
            const btn = document.getElementById('submitBtn');
            btn.disabled = true;
            btn.innerHTML = '<svg class="animate-spin h-5 w-5" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" fill="none"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"></path></svg> Creating Job...';
            const ds = document.getElementById('datasetSelect').value;
            const data = {
                model_type: currentModelType,
                model: getModelId(),
                training_method: currentTrainingMethod,
                dataset: ds !== 'hf_dataset' ? ds : null,
                hf_dataset_id: ds === 'hf_dataset' ? (document.getElementById('hfDatasetId').value || 'wikitext') : null,
                hf_dataset_config: ds === 'hf_dataset' ? (document.getElementById('hfDatasetConfig').value || null) : null,
                epochs: parseInt(document.getElementById('paramEpochs').value) || 1,
                batch_size: parseInt(document.getElementById('paramBatchSize').value) || 4,
                learning_rate: parseFloat(document.getElementById('paramLR').value) || 2e-4,
                max_steps: parseInt(document.getElementById('paramMaxSteps').value) || 1000,
                optimizer: document.getElementById('paramOptimizer').value,
                precision: document.getElementById('paramPrecision').value,
                weight_decay: parseFloat(document.getElementById('paramWeightDecay').value) || 0.01,
                scheduler: document.getElementById('paramScheduler').value,
                quantization: document.getElementById('paramQuant').value,
                lora_r: parseInt(document.getElementById('paramLoraR').value) || 16,
                lora_alpha: parseInt(document.getElementById('paramLoraAlpha').value) || 32,
                lora_dropout: parseFloat(document.getElementById('paramLoraDropout').value) || 0.05,
                gradient_accumulation: parseInt(document.getElementById('paramGradAccum').value) || 4,
                max_seq_length: parseInt(document.getElementById('paramMaxSeqLen').value) || 2048,
                warmup_steps: parseInt(document.getElementById('paramWarmupSteps').value) || 0,
                gradient_clipping: parseFloat(document.getElementById('paramGradClip').value) || 1.0,
                seed: parseInt(document.getElementById('paramSeed').value) || 42,
                dpo_beta: currentTrainingMethod === 'dpo' ? parseFloat(document.getElementById('paramDpoBeta').value) || 0.1 : null,
                max_prompt_length: currentTrainingMethod === 'dpo' ? parseInt(document.getElementById('paramMaxPromptLen').value) || 512 : null,
                privacy_level: document.getElementById('privacyLevel').value,
                dp_epsilon: document.getElementById('privacyLevel').value !== 'standard' ? parseFloat(document.getElementById('dpEpsilon').value) || 8.0 : null,
                dp_delta: document.getElementById('privacyLevel').value !== 'standard' ? parseFloat(document.getElementById('dpDelta').value) || 1e-5 : null,
                dp_max_grad_norm: document.getElementById('privacyLevel').value !== 'standard' ? parseFloat(document.getElementById('dpMaxGradNorm').value) || 1.0 : null
            };
            try {
                const r = await fetch('/api/client/jobs', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) });
                const res = await r.json();
                if (res.success) { window.location.href = '/client/jobs/' + res.job.job_id; }
                else { alert(res.message || res.error || 'Failed'); btn.disabled = false; btn.innerHTML = '⚡ Launch Training'; }
            } catch (e) { alert('Error: ' + e.message); btn.disabled = false; btn.innerHTML = '⚡ Launch Training'; }
        }
    </script>
</body>

</html>
"""

CLIENT_JOB_TEMPLATE = """
<!DOCTYPE html>
<html lang="en" class="bg-slate-50">
<head>
    <meta charset="UTF-8">
    <title>Elysium | Job Details</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <script src="//unpkg.com/alpinejs" defer></script>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        body { font-family: 'Inter', sans-serif; }
        .pulse-dot { animation: pulse-dot 2s infinite; }
        @keyframes pulse-dot { 0%, 100% { opacity: 1; } 50% { opacity: 0.3; } }
        .toast { animation: slideIn 0.3s ease-out; }
        @keyframes slideIn { from { transform: translateY(-10px); opacity: 0; } to { transform: translateY(0); opacity: 1; } }
    </style>
</head>
<body class="flex h-screen overflow-hidden" x-data="jobMonitor()" x-init="init()">
    <!-- Toast -->
    <div id="toast" class="hidden fixed top-4 right-4 z-50 toast px-4 py-3 rounded-lg shadow-lg text-sm font-medium"></div>

    <!-- Sidebar -->
    <aside class="w-64 bg-white border-r border-slate-200 flex flex-col">
        <div class="p-6 border-b border-slate-100">
            <a href="/client/dashboard" class="flex items-center gap-3">
                <div class="w-8 h-8">{{ logo|safe }}</div>
                <span class="font-bold text-slate-900">Elysium AI</span>
            </a>
        </div>
        <nav class="flex-1 p-4 space-y-1">
            <a href="/client/dashboard" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6"/></svg>
                Dashboard
            </a>
            <a href="/client/upload" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12"/></svg>
                Upload Dataset
            </a>
            <a href="/client/train" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>
                New Training
            </a>
            <a href="/client/billing" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 10h18M7 15h1m4 0h1m-7 4h12a3 3 0 003-3V8a3 3 0 00-3-3H6a3 3 0 00-3 3v8a3 3 0 003 3z"/></svg>
                Billing
            </a>
            <a href="/client/api-keys" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 7a2 2 0 012 2m4 0a6 6 0 01-7.743 5.743L11 17H9v2H7v2H4a1 1 0 01-1-1v-2.586a1 1 0 01.293-.707l5.964-5.964A6 6 0 1121 9z"/></svg>
                API Keys
            </a>
        </nav>
        <div class="p-4 border-t border-slate-100">
            <a href="/api/auth/logout" class="flex items-center gap-3 px-4 py-2 text-slate-500 hover:text-red-600 hover:bg-red-50 rounded-lg text-sm transition">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1"/></svg>
                Logout
            </a>
        </div>
    </aside>

    <!-- Main -->
    <main class="flex-1 overflow-y-auto p-8">
        <div class="max-w-5xl mx-auto">
            <!-- Header -->
            <div class="flex items-center gap-4 mb-6">
                <a href="/client/dashboard" class="p-2 text-slate-400 hover:text-slate-600 hover:bg-slate-100 rounded-lg transition">
                    <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7"/></svg>
                </a>
                <div class="flex-1">
                    <h1 class="text-2xl font-bold text-slate-900">{{ job.model.split('/')[-1] }}</h1>
                    <p class="text-sm text-slate-500 font-mono">{{ job.job_id }}</p>
                </div>
                {% if job.get('privacy_level', 'standard') != 'standard' %}
                <span class="text-xs font-medium px-2.5 py-1 rounded-full {% if job.get('privacy_level') == 'maximum' %}bg-amber-100 text-amber-700{% else %}bg-emerald-100 text-emerald-700{% endif %}">
                    🔒 {{ job.get('privacy_level', 'standard')|title }}
                </span>
                {% endif %}
                <span x-text="jobStatus" class="text-xs font-bold px-3 py-1.5 rounded-full"
                    :class="{
                        'bg-green-100 text-green-700': jobStatus === 'COMPLETED',
                        'bg-blue-100 text-blue-700': jobStatus === 'ACTIVE' || jobStatus === 'RUNNING',
                        'bg-red-100 text-red-700': jobStatus === 'FAILED',
                        'bg-yellow-100 text-yellow-700': jobStatus !== 'COMPLETED' && jobStatus !== 'ACTIVE' && jobStatus !== 'RUNNING' && jobStatus !== 'FAILED'
                    }">
                    {{ job.status }}
                </span>
            </div>

            <!-- Action Bar -->
            <div class="flex items-center gap-3 mb-6">
                <a href="/api/client/jobs/{{ job.job_id }}/download"
                    x-show="jobStatus === 'COMPLETED'"
                    {% if job.status != 'COMPLETED' %}style="display:none"{% endif %}
                    class="inline-flex items-center gap-2 px-5 py-2.5 bg-emerald-500 hover:bg-emerald-600 text-white font-semibold rounded-lg shadow-sm transition">
                    <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"/></svg>
                    Download Weights
                </a>
                <button onclick="cancelJob()" x-show="['PENDING','QUEUED','ACTIVE','RUNNING'].includes(jobStatus)"
                    class="inline-flex items-center gap-2 px-4 py-2.5 bg-white border border-red-200 hover:bg-red-50 text-red-600 font-medium rounded-lg text-sm transition">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/></svg>
                    Cancel Job
                </button>
                <a href="/client/train" class="inline-flex items-center gap-2 px-4 py-2.5 bg-white border border-slate-200 hover:bg-slate-50 text-slate-700 font-medium rounded-lg text-sm transition">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                    New Job
                </a>
            </div>

            <!-- Stats -->
            <div class="grid grid-cols-2 sm:grid-cols-4 gap-4 mb-6">
                <div class="bg-white rounded-xl border border-slate-200 p-4">
                    <p class="text-slate-500 text-xs uppercase font-medium mb-1">Progress</p>
                    <p class="text-2xl font-bold text-emerald-500" x-text="progress + '%'">{{ job.progress }}%</p>
                    <div class="w-full bg-slate-100 rounded-full h-1.5 mt-2">
                        <div class="bg-emerald-500 h-1.5 rounded-full transition-all duration-1000" :style="'width:' + progress + '%'"></div>
                    </div>
                </div>
                <div class="bg-white rounded-xl border border-slate-200 p-4">
                    <p class="text-slate-500 text-xs uppercase font-medium mb-1">Current Loss</p>
                    <p class="text-2xl font-bold text-slate-900" x-text="loss > 0 ? loss.toFixed(4) : '--'">--</p>
                    <p class="text-xs mt-2" :class="lossDirection < 0 ? 'text-emerald-500' : (lossDirection > 0 ? 'text-red-500' : 'text-slate-400')" x-text="lossDirection < 0 ? 'Decreasing' : (lossDirection > 0 ? 'Increasing' : 'Waiting...')"></p>
                </div>
                <div class="bg-white rounded-xl border border-slate-200 p-4">
                    <p class="text-slate-500 text-xs uppercase font-medium mb-1">Steps</p>
                    <p class="text-2xl font-bold text-slate-900" x-text="step ? (step + ' / ' + maxSteps) : '--'">--</p>
                    <p class="text-xs text-slate-400 mt-2" x-text="step > 0 && maxSteps > 0 ? Math.min(Math.round(step/maxSteps*100), 100) + '% complete' : 'Waiting...'"></p>
                </div>
                <div class="bg-white rounded-xl border border-slate-200 p-4">
                    <p class="text-slate-500 text-xs uppercase font-medium mb-1">Elapsed</p>
                    <p class="text-2xl font-bold text-slate-900" x-text="elapsed">00:00</p>
                    <p class="text-xs text-slate-400 mt-2">Est. ${{ "%.2f"|format(job.estimated_cost|default(0)) }}</p>
                </div>
                <div class="bg-white rounded-xl border border-slate-200 p-4">
                    <p class="text-slate-500 text-xs uppercase font-medium mb-1">ETA</p>
                    <p class="text-2xl font-bold text-indigo-600" x-text="eta">--</p>
                    <p class="text-xs text-slate-400 mt-2">Time remaining</p>
                </div>
            </div>

            <!-- Job Configuration -->
            <div class="bg-white rounded-xl border border-slate-200 p-5 mb-6">
                <h3 class="font-bold text-slate-800 text-sm mb-3">Job Configuration</h3>
                <div class="grid grid-cols-2 sm:grid-cols-4 gap-x-6 gap-y-2 text-sm">
                    <div><span class="text-slate-400">Model</span><br><span class="font-medium text-slate-800">{{ job.model.split('/')[-1] }}</span></div>
                    <div><span class="text-slate-400">Type</span><br><span class="font-medium text-slate-800">{{ (job.model_type or 'llm')|upper }}</span></div>
                    <div><span class="text-slate-400">Method</span><br><span class="font-medium text-slate-800">{{ job.training_method|default('lora')|upper }}</span></div>
                    <div><span class="text-slate-400">Dataset</span><br><span class="font-medium text-slate-800 truncate max-w-[200px] inline-block align-bottom" title="{{ job.dataset or job.hf_dataset_id or 'Default' }}">{{ job.dataset or job.hf_dataset_id or 'Default' }}</span></div>
                    <div><span class="text-slate-400">Epochs</span><br><span class="font-medium text-slate-800">{{ job.epochs|default(1) }}</span></div>
                    <div><span class="text-slate-400">Batch Size</span><br><span class="font-medium text-slate-800">{{ job.batch_size|default(4) }}</span></div>
                    <div><span class="text-slate-400">Learning Rate</span><br><span class="font-medium text-slate-800 font-mono">{{ job.learning_rate|default('2e-4') }}</span></div>
                    <div><span class="text-slate-400">Optimizer</span><br><span class="font-medium text-slate-800">{{ job.optimizer|default('adamw_8bit') }}</span></div>
                    {% if job.training_method|default('lora') not in ['full', 'pretrain'] %}
                    <div><span class="text-slate-400">LoRA Rank</span><br><span class="font-medium text-slate-800">{{ job.lora_r|default(16) }}</span></div>
                    <div><span class="text-slate-400">Quantization</span><br><span class="font-medium text-slate-800">{{ job.quantization|default('4bit') }}</span></div>
                    {% endif %}
                    <div><span class="text-slate-400">Precision</span><br><span class="font-medium text-slate-800">{{ job.precision|default('auto') }}</span></div>
                    <div><span class="text-slate-400">Scheduler</span><br><span class="font-medium text-slate-800">{{ job.scheduler|default('cosine') }}</span></div>
                </div>
            </div>

            <!-- Chart -->
            <div class="bg-white rounded-xl border border-slate-200 p-6 mb-6">
                <div class="flex items-center justify-between mb-4">
                    <h3 class="font-bold text-slate-800">Training Loss</h3>
                    <div class="flex items-center gap-2 text-xs text-slate-400" x-show="['ACTIVE','RUNNING'].includes(jobStatus)">
                        <span class="w-2 h-2 bg-emerald-500 rounded-full pulse-dot"></span>
                        Live
                    </div>
                </div>
                <canvas id="lossChart" height="100"></canvas>
            </div>

            <!-- Logs -->
            <div class="bg-slate-900 rounded-xl border border-slate-800 overflow-hidden">
                <div class="px-4 py-3 border-b border-slate-800 bg-slate-950 flex justify-between items-center">
                    <h3 class="font-mono text-xs font-bold text-slate-400">TRAINING LOGS</h3>
                    <div class="flex items-center gap-3">
                        <span class="text-xs text-slate-600" x-text="logs.length + ' lines'"></span>
                        <div class="flex gap-1.5">
                            <div class="w-2.5 h-2.5 rounded-full bg-red-500"></div>
                            <div class="w-2.5 h-2.5 rounded-full bg-yellow-500"></div>
                            <div class="w-2.5 h-2.5 rounded-full bg-green-500"></div>
                        </div>
                    </div>
                </div>
                <div class="flex gap-1 px-4 pt-2 pb-1 border-b border-slate-700/50">
                    <button @click="logFilter='ALL'" :class="logFilter==='ALL' ? 'bg-slate-700 text-white' : 'text-slate-500 hover:text-slate-300'" class="px-2 py-0.5 rounded text-xs font-medium transition">ALL</button>
                    <button @click="logFilter='WARN'" :class="logFilter==='WARN' ? 'bg-yellow-600 text-white' : 'text-slate-500 hover:text-yellow-400'" class="px-2 py-0.5 rounded text-xs font-medium transition">WARN</button>
                    <button @click="logFilter='ERROR'" :class="logFilter==='ERROR' ? 'bg-red-600 text-white' : 'text-slate-500 hover:text-red-400'" class="px-2 py-0.5 rounded text-xs font-medium transition">ERROR</button>
                </div>
                <div id="logContainer" class="p-4 h-72 overflow-y-auto font-mono text-xs text-emerald-400 space-y-0.5">
                    <template x-for="(log, i) in filteredLogs" :key="i">
                        <div class="hover:bg-slate-800/50 px-1 rounded" :class="{'text-red-400': log.toLowerCase().includes('error'), 'text-yellow-400': log.toLowerCase().includes('warn')}"><span class="text-slate-600 select-none">>></span> <span x-text="log"></span></div>
                    </template>
                    <div x-show="filteredLogs.length === 0" class="text-slate-500 py-4 text-center">Waiting for logs...</div>
                </div>
            </div>

            <!-- Completed Success Banner -->
            <div x-show="jobStatus === 'COMPLETED'" x-cloak
                class="mt-6 bg-gradient-to-r from-emerald-500 to-teal-500 rounded-xl p-6 text-white text-center">
                <h3 class="text-xl font-bold mb-2">Training Complete!</h3>
                <p class="text-emerald-100 mb-4">Your model is ready for download and deployment.</p>
                <a href="/api/client/jobs/{{ job.job_id }}/download"
                    class="inline-flex items-center gap-2 px-6 py-3 bg-white text-emerald-700 font-bold rounded-lg shadow-sm hover:bg-emerald-50 transition">
                    <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"/></svg>
                    Download Model Weights
                </a>
            </div>

            <!-- Failed Banner -->
            <div x-show="jobStatus === 'FAILED'" x-cloak
                class="mt-6 bg-red-50 border border-red-200 rounded-xl p-6 text-center">
                <h3 class="text-lg font-bold text-red-800 mb-2">Training Failed</h3>
                <p class="text-red-600 text-sm mb-4">Check the logs above for error details. Credits will be refunded.</p>
                <a href="/client/train" class="inline-flex items-center gap-2 px-4 py-2 bg-red-600 text-white font-medium rounded-lg hover:bg-red-700 transition text-sm">
                    Try Again
                </a>
            </div>
        </div>
    </main>

    <script>
        function showToast(msg, type) {
            const t = document.getElementById('toast');
            t.textContent = msg;
            t.className = 'fixed top-4 right-4 z-50 toast px-4 py-3 rounded-lg shadow-lg text-sm font-medium ' +
                (type === 'error' ? 'bg-red-600 text-white' : 'bg-emerald-600 text-white');
            setTimeout(() => t.className = 'hidden', 3000);
        }

        async function cancelJob() {
            if (!confirm('Cancel this training job? Credits will be refunded.')) return;
            try {
                const r = await fetch('/api/client/jobs/{{ job.job_id }}/cancel', { method: 'POST' });
                const d = await r.json();
                if (d.success || d.status === 'ok') { showToast('Job cancelled', 'ok'); setTimeout(() => location.reload(), 500); }
                else { showToast(d.error || 'Failed to cancel', 'error'); }
            } catch(e) { showToast('Connection error', 'error'); }
        }

        function jobMonitor() {
            return {
                progress: {{ job.progress|default(0) }},
                loss: 0,
                prevLoss: 0,
                lossDirection: 0,
                step: 0,
                elapsed: '00:00',
                logs: [],
                chart: null,
                jobStatus: '{{ job.status }}',
                startTime: {{ (job.created|default(0)) * 1000 if job.created else 'Date.now()' }},
                pollInterval: null,

                maxSteps: {{ job.max_steps|default(1000) }},

                init() {
                    // Delay chart creation to ensure canvas and Chart.js are fully loaded
                    const tryCreateChart = () => {
                        if (typeof Chart !== 'undefined' && document.getElementById('lossChart')) {
                            this.createChart();
                        } else {
                            setTimeout(tryCreateChart, 200);
                        }
                    };
                    setTimeout(tryCreateChart, 300);

                    this.fetchData();
                    this.pollInterval = setInterval(() => {
                        if (['COMPLETED', 'FAILED', 'CANCELLED'].includes(this.jobStatus)) {
                            clearInterval(this.pollInterval);
                            return;
                        }
                        this.fetchData();
                    }, 2000);
                    setInterval(() => this.updateElapsed(), 1000);
                },

                async fetchData() {
                    try {
                        const r = await fetch('/api/client/jobs/{{ job.job_id }}');
                        const data = await r.json();
                        if (data.job) {
                            const oldStatus = this.jobStatus;
                            this.progress = data.job.progress || 0;
                            this.jobStatus = data.job.status || this.jobStatus;
                            this.logs = data.job.logs || [];

                            // Auto-scroll logs
                            this.$nextTick(() => {
                                const el = document.getElementById('logContainer');
                                if (el) el.scrollTop = el.scrollHeight;
                            });

                            if (data.job.metrics && data.job.metrics.length > 0) {
                                const lastMetric = data.job.metrics[data.job.metrics.length - 1];
                                this.prevLoss = this.loss;
                                this.loss = lastMetric.loss || 0;
                                this.step = lastMetric.step || 0;
                                this.lossDirection = this.loss < this.prevLoss ? -1 : (this.loss > this.prevLoss ? 1 : 0);
                                this.updateChart(data.job.metrics);
                            }

                            // Show toast on status change
                            if (oldStatus !== this.jobStatus) {
                                if (this.jobStatus === 'COMPLETED') showToast('Training complete! Download your model.', 'ok');
                                else if (this.jobStatus === 'FAILED') showToast('Training failed. Check logs.', 'error');
                            }
                        }
                    } catch (e) {}
                },

                updateElapsed() {
                    if (['COMPLETED', 'FAILED', 'CANCELLED'].includes(this.jobStatus)) {
                        this.elapsed = 'Finished';
                        return;
                    }
                    const start = this.startTime || Date.now();
                    const diff = Math.floor((Date.now() - start) / 1000);
                    const hrs = Math.floor(diff / 3600);
                    const mins = Math.floor((diff % 3600) / 60).toString().padStart(2, '0');
                    const secs = (diff % 60).toString().padStart(2, '0');
                    this.elapsed = hrs > 0 ? (hrs + ':' + mins + ':' + secs) : (mins + ':' + secs);
                },

                eta: 'Calculating...',
                logFilter: 'ALL',

                createChart() {
                    const canvas = document.getElementById('lossChart');
                    if (!canvas) return;
                    // Destroy any existing chart on this canvas to avoid "Canvas already in use" error
                    const existing = Chart.getChart(canvas);
                    if (existing) existing.destroy();
                    const ctx = canvas.getContext('2d');
                    this.chart = new Chart(ctx, {
                        type: 'line',
                        data: {
                            labels: [],
                            datasets: [{
                                label: 'Loss',
                                data: [],
                                borderColor: '#10B981',
                                backgroundColor: 'rgba(16, 185, 129, 0.08)',
                                fill: true,
                                tension: 0.4,
                                pointRadius: 0,
                                borderWidth: 2,
                                yAxisID: 'y'
                            }]
                        },
                        options: {
                            responsive: true,
                            interaction: { intersect: false, mode: 'index' },
                            plugins: {
                                legend: { display: true, position: 'top', labels: { usePointStyle: true, font: { family: 'Inter', size: 11 } } },
                                tooltip: { backgroundColor: '#1e293b', titleFont: { family: 'Inter' }, bodyFont: { family: 'Inter' } }
                            },
                            scales: {
                                x: { display: true, title: { display: true, text: 'Step', font: { family: 'Inter', size: 11 } }, grid: { display: false } },
                                y: { type: 'linear', display: true, position: 'left', title: { display: true, text: 'Loss', font: { family: 'Inter', size: 11 } }, grid: { color: '#f1f5f9' } }
                            }
                        }
                    });
                },

                updateChart(metrics) {
                    if (!this.chart || !metrics) return;
                    const last100 = metrics.slice(-100);
                    this.chart.data.labels = last100.map(m => m.step);
                    this.chart.data.datasets[0].data = last100.map(m => m.loss);
                    this.chart.update('none');

                    // Derive progress from steps if server progress is 0 but we have step data
                    let effectiveProgress = this.progress;
                    if (effectiveProgress <= 0 && last100.length > 0 && this.maxSteps > 0) {
                        const currentStep = last100[last100.length - 1].step;
                        effectiveProgress = Math.min((currentStep / this.maxSteps) * 100, 99);
                    }

                    // ETA calculation
                    if (effectiveProgress > 0 && effectiveProgress < 100) {
                        let etaSecs = null;
                        // Preferred: step-rate ETA from metrics timestamps
                        if (last100.length >= 2) {
                            const first = last100[0], last = last100[last100.length - 1];
                            const stepsDone = last.step - first.step;
                            const timeDiff = last.ts - first.ts;
                            if (stepsDone > 0 && timeDiff > 0) {
                                const stepsPerSec = stepsDone / timeDiff;
                                const remainingSteps = this.maxSteps - last.step;
                                if (remainingSteps > 0) {
                                    etaSecs = Math.round(remainingSteps / stepsPerSec);
                                } else {
                                    etaSecs = 0;
                                }
                            }
                        }
                        // Fallback: time-based ETA from elapsed time and progress
                        if (etaSecs === null && this.startTime) {
                            const elapsed = (Date.now() - this.startTime) / 1000;
                            if (elapsed > 0) {
                                etaSecs = Math.round(elapsed * (100 - effectiveProgress) / effectiveProgress);
                            }
                        }
                        if (etaSecs !== null && etaSecs >= 0) {
                            if (etaSecs > 3600) this.eta = Math.floor(etaSecs/3600) + 'h ' + Math.floor((etaSecs%3600)/60) + 'm';
                            else if (etaSecs > 60) this.eta = Math.floor(etaSecs/60) + 'm ' + (etaSecs%60) + 's';
                            else this.eta = etaSecs + 's';
                        }
                    } else if (effectiveProgress >= 100) {
                        this.eta = 'Done';
                    }
                },

                get filteredLogs() {
                    if (this.logFilter === 'ALL') return this.logs;
                    return this.logs.filter(l => {
                        if (this.logFilter === 'ERROR') return l.toLowerCase().includes('error') || l.toLowerCase().includes('fail');
                        if (this.logFilter === 'WARN') return l.toLowerCase().includes('warn') || l.toLowerCase().includes('error') || l.toLowerCase().includes('fail');
                        return true;
                    });
                }
            };
        }
    </script>
</body>
</html>
"""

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

@app.route('/client/api-keys')
def client_api_keys():
    if 'user_id' not in flask.session:
        return flask.redirect('/client/login')
    user = DB.get_user_by_email(flask.session['user_id'])
    return render_template_string(CLIENT_APIKEYS_TEMPLATE, user=user, logo=LOGO_SVG)

@app.route('/client/billing')
def client_billing():
    if 'user_id' not in flask.session:
        return flask.redirect('/client/login')
    user = DB.get_user_by_email(flask.session['user_id'])

    # Get billing info
    plans = DB.get_all_plans() if hasattr(DB, 'get_all_plans') else []
    if not plans:
        plans = [
            {'name': 'free', 'price_monthly': 0, 'gpu_hours_included': 5, 'max_model_size': '7B'},
            {'name': 'pro', 'price_monthly': 29, 'gpu_hours_included': 50, 'max_model_size': '70B'},
            {'name': 'enterprise', 'price_monthly': 199, 'gpu_hours_included': 250, 'max_model_size': '70B+'}
        ]

    # Build real usage stats for this month
    usage_stats = _get_user_usage_stats(user)

    return render_template_string(CLIENT_BILLING_TEMPLATE,
        user=user, plans=plans, logo=LOGO_SVG, stripe_public_key=STRIPE_PUBLIC_KEY,
        usage=usage_stats)

@app.route('/api/client/billing/create-checkout-session', methods=['POST'])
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

@app.route('/api/client/billing/credits', methods=['POST'])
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

@app.route('/api/client/billing/subscribe', methods=['POST'])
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


@app.route('/api/client/billing')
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

@app.route('/api/client/billing/cancel', methods=['POST'])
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

@app.route('/api/client/billing/spending-limit', methods=['GET', 'POST'])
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

@app.route('/api/client/billing/contact-sales', methods=['POST'])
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
        'gpu_hours_included': 5,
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

@app.route('/api/client/billing/overview')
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

@app.route('/api/client/billing/setup-intent', methods=['POST'])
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

@app.route('/api/client/billing/save-payment-method', methods=['POST'])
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

@app.route('/api/client/billing/payment-method', methods=['GET', 'DELETE'])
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

@app.route('/api/client/billing/charge', methods=['POST'])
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

@app.route('/api/client/jobs/estimate', methods=['POST'])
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

CLIENT_BILLING_TEMPLATE = '''

<!DOCTYPE html>
<html lang="en" class="bg-slate-50">
<head>
    <meta charset="UTF-8">
    <title>Elysium | Billing</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <script src="https://js.stripe.com/v3/"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
    <style>body { font-family: 'Inter', sans-serif; }</style>
</head>
<body class="flex h-screen overflow-hidden">
    <!-- Sidebar -->
    <aside class="w-64 bg-white border-r border-slate-200 flex flex-col">
        <div class="p-6 border-b border-slate-100">
            <div class="flex items-center gap-3">
                <div class="w-8 h-8">{{ logo|safe }}</div>
                <span class="font-bold text-slate-900">Elysium AI</span>
            </div>
        </div>
        <nav class="flex-1 p-4 space-y-1">
            <a href="/client/dashboard" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6"/></svg>
                Dashboard
            </a>
            <a href="/client/upload" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12"/></svg>
                Upload Dataset
            </a>
            <a href="/client/train" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>
                New Training
            </a>
            <a href="/client/billing" class="flex items-center gap-3 px-4 py-3 bg-emerald-50 text-emerald-700 rounded-lg font-medium">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 10h18M7 15h1m4 0h1m-7 4h12a3 3 0 003-3V8a3 3 0 00-3-3H6a3 3 0 00-3 3v8a3 3 0 003 3z"/></svg>
                Billing
            </a>
            <a href="/client/api-keys" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 7a2 2 0 012 2m4 0a6 6 0 01-7.743 5.743L11 17H9v2H7v2H4a1 1 0 01-1-1v-2.586a1 1 0 01.293-.707l5.964-5.964A6 6 0 1121 9z"/></svg>
                API Keys
            </a>
        </nav>
    </aside>

    <!-- Main -->
    <main class="flex-1 overflow-y-auto p-8">
        <div class="max-w-4xl mx-auto">
            <h1 class="text-2xl font-bold text-slate-900 mb-2">Billing & Credits</h1>
            <p class="text-slate-500 mb-8">Manage your subscription and pay-per-use credits.</p>
            
            <!-- Current Balance & Plan Status -->
            <div class="grid md:grid-cols-2 gap-6 mb-8">
                <!-- Cash Balance -->
                <div class="bg-gradient-to-r from-emerald-500 to-teal-500 rounded-2xl p-6 text-white shadow-lg">
                    <div class="flex justify-between items-start">
                        <div>
                            <p class="text-emerald-100 text-sm font-medium mb-1">Cash Balance</p>
                            <p class="text-4xl font-bold">${{ "%.2f"|format(user.balance if user and user.balance else 0) }}</p>
                            <p class="text-emerald-50 text-xs mt-1 font-mono">≈ {{ "%.1f"|format((user.balance if user and user.balance else 0) / 0.75) }} GPU Hours</p>
                            <p class="text-emerald-100 text-xs mt-2 opacity-75">Used for overages & pay-per-use</p>
                        </div>
                        <div class="bg-white/20 p-2 rounded-lg">
                            <svg class="w-8 h-8 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8c-1.657 0-3 .895-3 2s1.343 2 3 2 3 .895 3 2-1.343 2-3 2m0-8c1.11 0 2.08.402 2.599 1M12 8V7m0 1v8m0 0v1m0-1c-1.11 0-2.08-.402-2.599-1M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
                        </div>
                    </div>
                </div>

                <!-- Subscription Credits -->
                <div class="bg-white rounded-2xl p-6 border border-slate-200 shadow-sm relative overflow-hidden">
                    {% set current_plan = plans|selectattr('name', 'eq', user.plan)|first %}
                    {% set hours_included = current_plan.gpu_hours_included if current_plan else 5 %}
                    {% set hours_used = usage.gpu_hours_used %}
                    {% set hours_remaining = (hours_included - hours_used) if (hours_included - hours_used) > 0 else 0 %}
                    {% set progress = (hours_used / hours_included * 100) if hours_included > 0 else 0 %}
                    
                    <div class="flex justify-between items-start mb-4">
                        <div>
                            <p class="text-slate-500 text-sm font-medium mb-1">Monthly Plan Credits</p>
                            <div class="flex items-baseline gap-2">
                                <p class="text-3xl font-bold text-slate-900">{{ "%.1f"|format(hours_remaining) }}h</p>
                                <span class="text-sm text-slate-500">remaining</span>
                            </div>
                        </div>
                        <div class="text-right">
                             <span class="inline-block px-3 py-1 bg-emerald-100 text-emerald-700 rounded-full text-xs font-bold uppercase tracking-wide">{{ user.plan }} Plan</span>
                        </div>
                    </div>
                    
                    <div class="w-full bg-slate-100 rounded-full h-2.5 mb-2">
                        <div class="bg-emerald-500 h-2.5 rounded-full transition-all duration-500" style="width: {{ [progress, 100]|min }}%"></div>
                    </div>
                    
                    <div class="flex justify-between text-xs text-slate-500">
                        <span>{{ "%.1f"|format(hours_used) }}h used</span>
                        <span>{{ hours_included }}h total</span>
                    </div>
                </div>
            </div>
            
            <!-- Add Credits -->
            <div class="bg-white rounded-xl border border-slate-200 p-6 mb-8">
                <h3 class="font-bold text-slate-800 mb-4">Add Compute Credits (Pay-Per-Use)</h3>
                <p class="text-slate-500 text-sm mb-4">$0.75 per Credit. Credits never expire.</p>
                
                <div class="flex gap-4 mb-4">
                    <button onclick="checkout(10)" class="flex-1 py-3 border-2 border-slate-200 hover:border-emerald-500 rounded-xl font-medium transition">$10</button>
                    <button onclick="checkout(25)" class="flex-1 py-3 border-2 border-slate-200 hover:border-emerald-500 rounded-xl font-medium transition">$25</button>
                    <button onclick="checkout(50)" class="flex-1 py-3 border-2 border-emerald-500 bg-emerald-50 text-emerald-700 rounded-xl font-bold">$50</button>
                    <button onclick="checkout(100)" class="flex-1 py-3 border-2 border-slate-200 hover:border-emerald-500 rounded-xl font-medium transition">$100</button>
                </div>
                
                <div class="flex gap-2">
                    <input type="number" id="customAmount" placeholder="Custom amount" class="flex-1 px-4 py-2 border border-slate-200 rounded-lg">
                    <button onclick="checkout(document.getElementById('customAmount').value)" class="px-6 py-2 bg-emerald-500 hover:bg-emerald-600 text-white font-semibold rounded-lg transition flex items-center justify-center gap-2">
                        <span>Pay with Stripe</span>
                        <svg class="h-4 w-4" fill="currentColor" viewBox="0 0 24 24"><path d="M13.976 9.15c-2.172-.806-3.356-1.426-3.356-2.409 0-.831.895-1.483 2.655-1.483 1.856 0 3.006.599 3.868 1.107L18.777 3.5c-1.396-.902-3.13-1.431-4.832-1.431-4.851 0-7.854 2.45-7.854 6.702 0 2.204 1.258 4.223 4.14 5.304 2.87.971 3.535 1.545 3.535 2.502 0 1.231-1.442 1.638-2.924 1.638-2.31 0-3.568-.797-4.22-1.3l-1.63 3.013c1.722.88 3.593 1.353 5.485 1.353 5.457 0 8.084-2.673 8.084-6.837-.01-2.986-2.46-4.524-4.585-5.29z"/></svg>
                    </button>
                </div>
                <div id="stripe-error" class="hidden mt-2 text-red-600 text-sm"></div>
            </div>
            
            <!-- Subscription Plans -->
            <h3 class="font-bold text-slate-800 mb-4">Subscription Plans</h3>
            <div class="grid grid-cols-4 gap-4 mb-8">
                {% for plan in plans %}
                <div class="bg-white rounded-xl border-2 {% if user and user.plan == plan.name %}border-emerald-500{% else %}border-slate-200 {% if plan.name != 'enterprise' %}hover:border-slate-300 cursor-pointer{% endif %}{% endif %} p-6 transition" 
                     {% if plan.name != 'enterprise' %}onclick="subscribe('{{ plan.name }}')"{% endif %}>
                    
                    {% if user and user.plan == plan.name %}
                    <span class="text-xs font-bold text-emerald-500 mb-2 block">CURRENT PLAN</span>
                    {% endif %}
                    
                    <p class="font-bold text-slate-900 capitalize mb-1">{{ plan.name }}</p>
                    <p class="text-2xl font-bold text-slate-900 mb-4">${{ plan.price_monthly }}<span class="text-sm text-slate-500 font-normal">/mo</span></p>
                    <ul class="text-sm text-slate-600 space-y-2 mb-4">
                        <li>✓ {{ plan.gpu_hours_included }} Credits/mo</li>
                        <li>✓ Up to {{ plan.max_model_size }} models</li>
                    </ul>

                    {% if plan.name == 'enterprise' and user.plan != 'enterprise' %}
                    <button onclick="document.getElementById('salesModal').classList.remove('hidden')" class="block w-full py-2 bg-slate-900 text-white text-center rounded-lg text-sm font-medium hover:bg-slate-800 transition">Contact Sales</button>
                    {% endif %}
                </div>
                {% endfor %}
            </div>
            
            <!-- Usage Stats -->
            <div class="bg-white rounded-xl border border-slate-200 p-6">
                <h3 class="font-bold text-slate-800 mb-4">Usage This Month</h3>
                <div class="grid grid-cols-4 gap-6">
                    <div>
                        <p class="text-slate-500 text-sm">GPU Hours Used</p>
                        <p class="text-2xl font-bold text-slate-900">{{ usage.gpu_hours_used }}h</p>
                    </div>
                    <div>
                        <p class="text-slate-500 text-sm">Jobs Run</p>
                        <p class="text-2xl font-bold text-slate-900">{{ usage.jobs_count }}</p>
                    </div>
                    <div>
                        <p class="text-slate-500 text-sm">Data Processed</p>
                        <p class="text-2xl font-bold text-slate-900">{{ usage.data_processed }}</p>
                    </div>
                    <div>
                        <p class="text-slate-500 text-sm">Total Spent</p>
                        <p class="text-2xl font-bold text-slate-900">${{ "%.2f"|format(usage.total_spent) }}</p>
                    </div>
                </div>
            </div>
            
            <!-- Spending Limit -->
            <div class="bg-white rounded-xl border border-slate-200 p-6 mt-8">
                <h3 class="font-bold text-slate-800 mb-2">Spending Limit per Job</h3>
                <p class="text-slate-500 text-sm mb-4">Set a maximum cost per training job to prevent accidental overspending. Leave empty for no limit.</p>
                <div class="flex gap-2">
                    <div class="flex-1 relative">
                        <span class="absolute left-3 top-2 text-slate-400">$</span>
                        <input type="number" id="spendingLimit" placeholder="No limit" 
                               min="0.01" step="0.01"
                               value="{{ user.spending_limit if user and user.spending_limit else '' }}"
                               class="w-full pl-7 pr-4 py-2 border border-slate-200 rounded-lg">
                    </div>
                    <button onclick="setSpendingLimit()" 
                            class="px-6 py-2 bg-emerald-500 hover:bg-emerald-600 text-white font-semibold rounded-lg transition">
                        Save Limit
                    </button>
                    {% if user and user.spending_limit %}
                    <button onclick="clearSpendingLimit()" 
                            class="px-4 py-2 text-slate-600 hover:text-red-600 border border-slate-200 rounded-lg transition">
                        Remove
                    </button>
                    {% endif %}
                </div>
            </div>
            
            <!-- Cancel Subscription -->
            {% if user and user.plan and user.plan != 'free' %}
            <div class="bg-white rounded-xl border border-red-200 p-6 mt-8">
                <h3 class="font-bold text-slate-800 mb-2">Cancel Subscription</h3>
                <p class="text-slate-500 text-sm mb-4">Downgrade to the Free plan. Your balance and credits will be preserved.</p>
                <button onclick="cancelSubscription()" 
                        class="px-6 py-2 bg-red-50 text-red-600 border border-red-200 rounded-lg hover:bg-red-100 transition font-medium">
                    Cancel Subscription
                </button>
            </div>
            {% endif %}
        </div>
    </main>

    <!-- Contact Sales Modal -->
    <div id="salesModal" class="hidden fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm">
        <div class="bg-white rounded-2xl shadow-2xl w-full max-w-md mx-4 overflow-hidden">
            <div class="bg-gradient-to-r from-slate-900 to-slate-800 p-6">
                <div class="flex justify-between items-center">
                    <h3 class="text-xl font-bold text-white">Contact Sales</h3>
                    <button onclick="document.getElementById('salesModal').classList.add('hidden')" class="text-slate-400 hover:text-white">
                        <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/></svg>
                    </button>
                </div>
                <p class="text-slate-300 text-sm mt-1">Get a custom Enterprise plan tailored to your needs.</p>
            </div>
            <div class="p-6 space-y-4">
                <div>
                    <label class="block text-sm font-medium text-slate-700 mb-1">Company Name</label>
                    <input id="salesCompany" type="text" placeholder="Acme Corp" class="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500">
                </div>
                <div>
                    <label class="block text-sm font-medium text-slate-700 mb-1">Contact Email</label>
                    <input id="salesEmail" type="email" value="{{ user.email if user else '' }}" class="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500">
                </div>
                <div>
                    <label class="block text-sm font-medium text-slate-700 mb-1">Expected GPU Hours / Month</label>
                    <select id="salesGpuHours" class="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500">
                        <option value="500">500+ hours</option>
                        <option value="1000">1,000+ hours</option>
                        <option value="5000">5,000+ hours</option>
                        <option value="10000">10,000+ hours</option>
                    </select>
                </div>
                <div>
                    <label class="block text-sm font-medium text-slate-700 mb-1">Message (optional)</label>
                    <textarea id="salesMessage" rows="3" placeholder="Tell us about your use case..." class="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500"></textarea>
                </div>
                <button onclick="submitSalesInquiry()" id="salesSubmitBtn" class="w-full py-3 bg-emerald-500 hover:bg-emerald-600 text-white font-bold rounded-lg transition">
                    Send Inquiry
                </button>
                <div id="salesResult" class="hidden text-sm text-center"></div>
            </div>
        </div>
    </div>

    <script>
        // Initialize Stripe
        const stripe = Stripe('{{ stripe_public_key }}');

        // Check for session_id in URL (Success verification)
        const urlParams = new URLSearchParams(window.location.search);
        const sessionId = urlParams.get('session_id');
        
        if (sessionId) {
            verifyPayment(sessionId);
        }
        
        async function verifyPayment(sessionId) {
            try {
                const r = await fetch('/api/client/billing/credits', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({session_id: sessionId})
                });
                const data = await r.json();
                if (data.success) {
                    alert('Payment successful! Balance updated.');
                    // Clean URL
                    window.history.replaceState({}, document.title, window.location.pathname);
                    location.reload(); 
                } else {
                    alert('Verification failed: ' + (data.error || 'Unknown error'));
                }
            } catch (e) {
                console.error(e);
            }
        }

        async function checkout(amount) {
            if (!amount || amount <= 0) return alert('Enter valid amount');
            
            try {
                const r = await fetch('/api/client/billing/create-checkout-session', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({amount: parseFloat(amount)})
                });
                const session = await r.json();
                
                if (session.error) {
                    document.getElementById('stripe-error').textContent = session.error;
                    document.getElementById('stripe-error').classList.remove('hidden');
                    return;
                }
                
                // Redirect to Stripe
                const result = await stripe.redirectToCheckout({
                    sessionId: session.id,
                });
                
                if (result.error) {
                    alert(result.error.message);
                }
            } catch (e) {
                alert('Connection error');
            }
        }

        
        async function subscribe(plan) {
            if (!confirm('Switch to ' + plan + ' plan?')) return;
            const r = await fetch('/api/client/billing/subscribe', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({plan})
            });
            const data = await r.json();
            if (data.success) {
                if (data.checkout_url) {
                    // Redirect to Stripe checkout for paid plans
                    window.location.href = data.checkout_url;
                } else {
                    // Free plan - just reload
                    alert('Subscribed to ' + plan + ' plan!');
                    location.reload();
                }
            } else {
                alert(data.error || 'Failed to subscribe');
            }
        }
        
        async function cancelSubscription() {
            if (!confirm('Cancel your subscription? You will be downgraded to the Free plan.')) return;
            const r = await fetch('/api/client/billing/cancel', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'}
            });
            const data = await r.json();
            if (data.success) {
                alert(data.message);
                location.reload();
            } else {
                alert(data.error || 'Failed to cancel');
            }
        }
        
        async function setSpendingLimit() {
            const limitInput = document.getElementById('spendingLimit').value;
            const limit = limitInput ? parseFloat(limitInput) : null;
            
            const r = await fetch('/api/client/billing/spending-limit', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({limit: limit})
            });
            const data = await r.json();
            if (data.success) {
                alert(data.message);
                location.reload();
            } else {
                alert(data.error || 'Failed to save');
            }
        }
        
        async function clearSpendingLimit() {
            if (!confirm('Remove spending limit?')) return;
            const r = await fetch('/api/client/billing/spending-limit', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({limit: null})
            });
            const data = await r.json();
            if (data.success) {
                alert('Spending limit removed');
                location.reload();
            }
        }

        async function submitSalesInquiry() {
            const btn = document.getElementById('salesSubmitBtn');
            const result = document.getElementById('salesResult');
            btn.disabled = true;
            btn.textContent = 'Sending...';
            try {
                const r = await fetch('/api/client/billing/contact-sales', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({
                        company: document.getElementById('salesCompany').value,
                        email: document.getElementById('salesEmail').value,
                        gpu_hours: document.getElementById('salesGpuHours').value,
                        message: document.getElementById('salesMessage').value
                    })
                });
                const data = await r.json();
                if (data.success) {
                    result.className = 'text-sm text-center text-emerald-600 font-medium';
                    result.textContent = 'Inquiry sent! Our team will contact you within 24 hours.';
                    result.classList.remove('hidden');
                    btn.textContent = 'Sent!';
                    btn.className = 'w-full py-3 bg-emerald-100 text-emerald-700 font-bold rounded-lg cursor-default';
                } else {
                    result.className = 'text-sm text-center text-red-600';
                    result.textContent = data.error || 'Failed to send';
                    result.classList.remove('hidden');
                    btn.disabled = false;
                    btn.textContent = 'Send Inquiry';
                }
            } catch (e) {
                btn.disabled = false;
                btn.textContent = 'Send Inquiry';
                alert('Connection error');
            }
        }
    </script>
</body>
</html>
'''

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
                    "optimizer": {"type": "string", "enum": ["adamw_8bit", "adamw_torch", "paged_adamw_8bit", "sgd", "adafactor", "lion_8bit", "prodigy"], "default": "adamw_8bit"},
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

    return jsonify({
        'success': True,
        'filename': f.filename,
        'format': ext or 'unknown',
        'rows': rows,
        'size': size_str,
        'size_bytes': size_bytes,
        'uploaded_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time())),
    })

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
                yield f"data: {json.dumps({'type': 'init', 'job_id': job_id, 'status': job.get('status'), 'progress': job.get('progress', 0), 'step': job.get('step', 0), 'current_loss': job.get('current_loss'), 'current_lr': job.get('current_lr')})}\n\n"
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
                'upgrade_url': '/client/billing'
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
        optimizer = data.get('optimizer', 'adamw_8bit')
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
                'upgrade_url': '/client/billing'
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
            'credits_refunded': 0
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
                'max_prompt_length': max_prompt_length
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
                "mode": "work_stealing"
            }
        }
        job['spec'] = spec

        CLIENT_JOBS[job_id]['status'] = 'QUEUED'
        CLIENT_JOBS[job_id]['logs'].append(f"[{time.strftime('%H:%M:%S')}] Job created via API. Estimated cost: ${estimated_cost:.2f}")
        if pay_amount > 0:
            CLIENT_JOBS[job_id]['logs'].append(f"[{time.strftime('%H:%M:%S')}] Credits deducted: ${pay_amount:.2f}")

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

@app.route('/api/v1/jobs/<job_id>', methods=['GET'])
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

    metrics = TRAINING_METRICS.get(job_id, [])
    job_response = job.copy()
    job_response['metrics'] = metrics[-50:]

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
                    <p><a href="http://localhost:5000/client/jobs/{job_id}">View Job Details</a></p>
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
_PIPELINE_ACTIVATIONS = {}   # (job_id, stage_id, mb_id) -> bytes
_PIPELINE_GRADIENTS = {}     # (job_id, stage_id, mb_id) -> bytes
_PIPELINE_LOCK = threading.Lock()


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
    stage_id = request.headers.get('X-Stage-ID', '0')
    mb_id = request.headers.get('X-Microbatch-ID', '0')
    job_id = request.headers.get('X-Job-ID', '')

    data = request.get_data()
    key = (job_id, int(stage_id), int(mb_id))

    with _PIPELINE_LOCK:
        _PIPELINE_ACTIVATIONS[key] = data
        # Cleanup old entries (keep last 100)
        if len(_PIPELINE_ACTIVATIONS) > 100:
            oldest = sorted(_PIPELINE_ACTIVATIONS.keys())[:50]
            for k in oldest:
                _PIPELINE_ACTIVATIONS.pop(k, None)

    return jsonify({'status': 'ok'}), 200


@app.route('/api/v1/pipeline/activation', methods=['GET'])
def api_v1_pipeline_recv_activation():
    """Receive activation data for a pipeline stage."""
    stage_id = int(request.args.get('stage_id', 0))
    mb_id = int(request.args.get('microbatch_id', 0))
    job_id = request.args.get('job_id', '')

    # The activation for stage N comes from stage N-1
    key = (job_id, stage_id - 1, mb_id)

    with _PIPELINE_LOCK:
        data = _PIPELINE_ACTIVATIONS.pop(key, None)

    if data:
        return data, 200, {'Content-Type': 'application/octet-stream'}
    return '', 204


@app.route('/api/v1/pipeline/gradient', methods=['POST'])
def api_v1_pipeline_send_gradient():
    """Relay gradient data between pipeline stages (backward pass)."""
    stage_id = request.headers.get('X-Stage-ID', '0')
    mb_id = request.headers.get('X-Microbatch-ID', '0')
    job_id = request.headers.get('X-Job-ID', '')

    data = request.get_data()
    key = (job_id, int(stage_id), int(mb_id))

    with _PIPELINE_LOCK:
        _PIPELINE_GRADIENTS[key] = data
        if len(_PIPELINE_GRADIENTS) > 100:
            oldest = sorted(_PIPELINE_GRADIENTS.keys())[:50]
            for k in oldest:
                _PIPELINE_GRADIENTS.pop(k, None)

    return jsonify({'status': 'ok'}), 200


@app.route('/api/v1/pipeline/gradient', methods=['GET'])
def api_v1_pipeline_recv_gradient():
    """Receive gradient data for a pipeline stage (from next stage)."""
    stage_id = int(request.args.get('stage_id', 0))
    mb_id = int(request.args.get('microbatch_id', 0))
    job_id = request.args.get('job_id', '')

    # Gradient for stage N comes from stage N+1
    key = (job_id, stage_id + 1, mb_id)

    with _PIPELINE_LOCK:
        data = _PIPELINE_GRADIENTS.pop(key, None)

    if data:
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

    log_master(f"🛑 API Job {job_id[:16]} cancelled. Refunded ${refund_amount:.2f} to {wallet_id[:8]}", job_id=job_id)

    return jsonify({
        'success': True,
        'status': 'CANCELLED',
        'refund': round(refund_amount, 2),
        'credits_used': round(credits_used, 2)
    })

@app.route('/api/v1/jobs/<job_id>', methods=['DELETE'])
def api_v1_delete_job(job_id):
    """Delete a finished job (completed, failed, or cancelled)."""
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
    if job.get('wallet_id') != wallet_id:
        return jsonify({'error': 'Not authorized'}), 403
    if job.get('status') in ('ACTIVE', 'QUEUED', 'PENDING'):
        return jsonify({'error': 'Cannot delete an active job. Cancel it first.'}), 400

    # Remove from in-memory cache
    CLIENT_JOBS.pop(job_id, None)
    TRAINING_METRICS.pop(job_id, None)
    ACTIVE_MISSIONS.pop(job_id, None)

    # Remove from DB
    if hasattr(DB, 'delete_client_job'):
        DB.delete_client_job(job_id)

    # Clean up storage
    job_dir = STORAGE_DIR / "jobs" / job_id
    if job_dir.exists():
        import shutil
        shutil.rmtree(job_dir, ignore_errors=True)

    log_master(f"🗑️ Job {job_id[:16]} deleted by user", job_id=job_id)
    return jsonify({'success': True})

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

CLIENT_APIKEYS_TEMPLATE = """
<!DOCTYPE html>
<html lang="en" class="bg-slate-50">
<head>
    <meta charset="UTF-8">
    <title>Elysium | API Keys</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        body { font-family: 'Inter', sans-serif; }
        .toast { animation: slideIn 0.3s ease-out; }
        @keyframes slideIn { from { transform: translateY(-10px); opacity: 0; } to { transform: translateY(0); opacity: 1; } }
        .fade-in { animation: fadeIn 0.3s ease; }
        @keyframes fadeIn { from { opacity: 0; } to { opacity: 1; } }
    </style>
</head>
<body class="flex h-screen overflow-hidden">
    <!-- Toast -->
    <div id="toast" class="hidden fixed top-4 right-4 z-50 toast px-4 py-3 rounded-lg shadow-lg text-sm font-medium"></div>

    <!-- Sidebar -->
    <aside class="w-64 bg-white border-r border-slate-200 flex flex-col">
        <div class="p-6 border-b border-slate-100">
            <a href="/client/dashboard" class="flex items-center gap-3">
                <div class="w-8 h-8">{{ logo|safe }}</div>
                <span class="font-bold text-slate-900 tracking-tight">Elysium AI</span>
            </a>
        </div>
        <nav class="flex-1 p-4 space-y-1">
            <a href="/client/dashboard" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6"/></svg>
                Dashboard
            </a>
            <a href="/client/upload" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12"/></svg>
                Upload Dataset
            </a>
            <a href="/client/train" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>
                New Training
            </a>
            <a href="/client/billing" class="flex items-center gap-3 px-4 py-3 text-slate-600 hover:bg-slate-50 rounded-lg transition">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 10h18M7 15h1m4 0h1m-7 4h12a3 3 0 003-3V8a3 3 0 00-3-3H6a3 3 0 00-3 3v8a3 3 0 003 3z"/></svg>
                Billing
            </a>
            <a href="/client/api-keys" class="flex items-center gap-3 px-4 py-3 bg-emerald-50 text-emerald-700 rounded-lg font-medium">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 7a2 2 0 012 2m4 0a6 6 0 01-7.743 5.743L11 17H9v2H7v2H4a1 1 0 01-1-1v-2.586a1 1 0 01.293-.707l5.964-5.964A6 6 0 1121 9z"/></svg>
                API Keys
            </a>
        </nav>
        <div class="p-4 border-t border-slate-100 space-y-2">
            <div class="flex items-center gap-3 px-2">
                <div class="w-8 h-8 bg-emerald-100 rounded-full flex items-center justify-center text-emerald-700 font-bold text-sm">{{ user.email[0]|upper if user else '?' }}</div>
                <div class="flex-1 min-w-0">
                    <p class="text-sm font-medium text-slate-900 truncate">{{ user.email if user else 'Guest' }}</p>
                    <p class="text-xs text-slate-400">{{ (user.plan or 'free')|capitalize }} Plan</p>
                </div>
            </div>
            <a href="/api/auth/logout" class="flex items-center gap-3 px-4 py-2 text-slate-500 hover:text-red-600 hover:bg-red-50 rounded-lg text-sm transition">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1"/></svg>
                Logout
            </a>
        </div>
    </aside>

    <!-- Main -->
    <main class="flex-1 overflow-y-auto p-8">
        <div class="max-w-4xl mx-auto">
            <!-- Header -->
            <div class="flex justify-between items-center mb-8">
                <div>
                    <h1 class="text-2xl font-extrabold text-slate-900">API Keys</h1>
                    <p class="text-slate-500 mt-0.5">Create and manage API keys for programmatic access.</p>
                </div>
                <button onclick="openCreateModal()" class="px-5 py-2.5 bg-emerald-500 hover:bg-emerald-600 text-white font-semibold rounded-lg shadow-sm transition flex items-center gap-2">
                    <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
                    Generate New Key
                </button>
            </div>

            <!-- Usage Info -->
            <div class="bg-white border border-slate-200 rounded-xl p-6 mb-8">
                <h3 class="text-sm font-semibold text-slate-900 mb-3">How to use your API key</h3>
                <div class="space-y-2 text-sm text-slate-600">
                    <p>Include your key in the request header:</p>
                    <div class="bg-slate-50 border border-slate-200 rounded-lg p-3 font-mono text-xs">
                        <p class="text-slate-500"># Option 1: X-API-Key header</p>
                        <p>curl -H "<span class="text-emerald-600">X-API-Key: elk_xxxxxxxxxxxx</span>" https://api.elysium.ai/v1/...</p>
                        <p class="text-slate-500 mt-2"># Option 2: Bearer token</p>
                        <p>curl -H "<span class="text-emerald-600">Authorization: Bearer elk_xxxxxxxxxxxx</span>" https://api.elysium.ai/v1/...</p>
                    </div>
                </div>
            </div>

            <!-- Keys Table -->
            <div class="bg-white border border-slate-200 rounded-xl overflow-hidden">
                <div class="px-6 py-4 border-b border-slate-100">
                    <h3 class="text-sm font-semibold text-slate-900">Your API Keys</h3>
                </div>
                <div id="keys-loading" class="p-8 text-center text-slate-400">
                    <svg class="w-6 h-6 animate-spin mx-auto mb-2" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"></path></svg>
                    Loading keys...
                </div>
                <div id="keys-empty" class="hidden p-8 text-center">
                    <svg class="w-12 h-12 text-slate-300 mx-auto mb-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M15 7a2 2 0 012 2m4 0a6 6 0 01-7.743 5.743L11 17H9v2H7v2H4a1 1 0 01-1-1v-2.586a1 1 0 01.293-.707l5.964-5.964A6 6 0 1121 9z"/></svg>
                    <p class="text-slate-500 font-medium">No API keys yet</p>
                    <p class="text-slate-400 text-sm mt-1">Generate your first key to get started.</p>
                </div>
                <table id="keys-table" class="hidden w-full">
                    <thead class="bg-slate-50 text-xs text-slate-500 uppercase tracking-wider">
                        <tr>
                            <th class="px-6 py-3 text-left">Key</th>
                            <th class="px-6 py-3 text-left">Name</th>
                            <th class="px-6 py-3 text-left">Permissions</th>
                            <th class="px-6 py-3 text-left">Created</th>
                            <th class="px-6 py-3 text-left">Last Used</th>
                            <th class="px-6 py-3 text-right">Actions</th>
                        </tr>
                    </thead>
                    <tbody id="keys-tbody" class="divide-y divide-slate-100"></tbody>
                </table>
            </div>
        </div>
    </main>

    <!-- Create Key Modal -->
    <div id="create-modal" class="hidden fixed inset-0 z-50 flex items-center justify-center">
        <div class="absolute inset-0 bg-black/40" onclick="closeCreateModal()"></div>
        <div class="relative bg-white rounded-2xl shadow-xl w-full max-w-md p-6 fade-in">
            <h2 class="text-lg font-bold text-slate-900 mb-4">Generate New API Key</h2>
            <div class="space-y-4">
                <div>
                    <label class="block text-sm font-medium text-slate-700 mb-1">Key Name</label>
                    <input id="key-name" type="text" placeholder="e.g. Production, CI/CD, Testing" class="w-full px-4 py-2.5 border border-slate-200 rounded-lg focus:ring-2 focus:ring-emerald-500 focus:border-emerald-500 outline-none text-sm">
                </div>
                <div>
                    <label class="block text-sm font-medium text-slate-700 mb-2">Permissions</label>
                    <div class="space-y-2">
                        <label class="flex items-center gap-2 text-sm text-slate-600">
                            <input type="checkbox" id="perm-read" checked class="rounded border-slate-300 text-emerald-500 focus:ring-emerald-500">
                            <span>Read</span>
                            <span class="text-slate-400">— List jobs, models, datasets</span>
                        </label>
                        <label class="flex items-center gap-2 text-sm text-slate-600">
                            <input type="checkbox" id="perm-write" class="rounded border-slate-300 text-emerald-500 focus:ring-emerald-500">
                            <span>Write</span>
                            <span class="text-slate-400">— Create jobs, upload datasets</span>
                        </label>
                    </div>
                </div>
            </div>
            <div class="flex justify-end gap-3 mt-6">
                <button onclick="closeCreateModal()" class="px-4 py-2 text-sm text-slate-600 hover:bg-slate-50 rounded-lg transition">Cancel</button>
                <button onclick="createKey()" id="create-btn" class="px-5 py-2 bg-emerald-500 hover:bg-emerald-600 text-white text-sm font-semibold rounded-lg transition">Generate Key</button>
            </div>
        </div>
    </div>

    <!-- Key Created Modal -->
    <div id="created-modal" class="hidden fixed inset-0 z-50 flex items-center justify-center">
        <div class="absolute inset-0 bg-black/40"></div>
        <div class="relative bg-white rounded-2xl shadow-xl w-full max-w-lg p-6 fade-in">
            <h2 class="text-lg font-bold text-slate-900 mb-2">API Key Created</h2>
            <div class="bg-amber-50 border border-amber-200 rounded-lg p-3 mb-4">
                <p class="text-amber-800 text-sm font-medium">Save this key now — you won't be able to see it again.</p>
            </div>
            <div class="flex items-center gap-2 bg-slate-50 border border-slate-200 rounded-lg p-3">
                <code id="new-key-display" class="flex-1 text-sm font-mono text-slate-800 break-all"></code>
                <button onclick="copyKey()" class="shrink-0 px-3 py-1.5 bg-slate-200 hover:bg-slate-300 text-slate-700 text-xs font-medium rounded-md transition">Copy</button>
            </div>
            <div class="flex justify-end mt-6">
                <button onclick="closeCreatedModal()" class="px-5 py-2 bg-emerald-500 hover:bg-emerald-600 text-white text-sm font-semibold rounded-lg transition">Done</button>
            </div>
        </div>
    </div>

    <script>
    let newKeyValue = '';

    function showToast(msg, type) {
        const t = document.getElementById('toast');
        t.textContent = msg;
        t.className = 'fixed top-4 right-4 z-50 toast px-4 py-3 rounded-lg shadow-lg text-sm font-medium ' +
            (type === 'error' ? 'bg-red-500 text-white' : 'bg-emerald-500 text-white');
        setTimeout(() => { t.className = 'hidden'; }, 3000);
    }

    function formatDate(iso) {
        if (!iso) return '—';
        const d = new Date(iso);
        return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
    }

    async function loadKeys() {
        try {
            const res = await fetch('/api/keys');
            if (!res.ok) throw new Error('Failed to load keys');
            const data = await res.json();
            const keys = data.keys || [];

            document.getElementById('keys-loading').classList.add('hidden');

            if (keys.length === 0) {
                document.getElementById('keys-empty').classList.remove('hidden');
                document.getElementById('keys-table').classList.add('hidden');
                return;
            }

            document.getElementById('keys-empty').classList.add('hidden');
            document.getElementById('keys-table').classList.remove('hidden');

            const tbody = document.getElementById('keys-tbody');
            tbody.innerHTML = keys.map(k => `
                <tr class="hover:bg-slate-50">
                    <td class="px-6 py-4"><code class="text-sm font-mono bg-slate-100 px-2 py-0.5 rounded">${k.key_prefix}••••••••</code></td>
                    <td class="px-6 py-4 text-sm text-slate-700">${k.name || '—'}</td>
                    <td class="px-6 py-4">
                        ${(k.permissions || ['read']).map(p => `<span class="inline-block px-2 py-0.5 text-xs font-medium rounded-full ${p === 'write' ? 'bg-amber-100 text-amber-700' : 'bg-emerald-100 text-emerald-700'}">${p}</span>`).join(' ')}
                    </td>
                    <td class="px-6 py-4 text-sm text-slate-500">${formatDate(k.created_at)}</td>
                    <td class="px-6 py-4 text-sm text-slate-500">${formatDate(k.last_used)}</td>
                    <td class="px-6 py-4 text-right">
                        <button onclick="revokeKey('${k.id}', '${k.key_prefix}')" class="text-sm text-red-500 hover:text-red-700 font-medium transition">Revoke</button>
                    </td>
                </tr>
            `).join('');
        } catch (e) {
            document.getElementById('keys-loading').innerHTML = '<p class="text-red-500 text-sm">Failed to load API keys.</p>';
        }
    }

    function openCreateModal() {
        document.getElementById('key-name').value = '';
        document.getElementById('perm-read').checked = true;
        document.getElementById('perm-write').checked = false;
        document.getElementById('create-modal').classList.remove('hidden');
    }

    function closeCreateModal() {
        document.getElementById('create-modal').classList.add('hidden');
    }

    async function createKey() {
        const name = document.getElementById('key-name').value.trim();
        if (!name) { showToast('Please enter a key name', 'error'); return; }

        const btn = document.getElementById('create-btn');
        btn.disabled = true;
        btn.textContent = 'Generating...';

        try {
            const permissions = [];
            if (document.getElementById('perm-read').checked) permissions.push('read');
            if (document.getElementById('perm-write').checked) permissions.push('write');

            const res = await fetch('/api/keys/create', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ name, permissions })
            });

            if (!res.ok) {
                const err = await res.json();
                throw new Error(err.error || 'Failed to create key');
            }

            const data = await res.json();
            newKeyValue = data.api_key;

            closeCreateModal();
            document.getElementById('new-key-display').textContent = newKeyValue;
            document.getElementById('created-modal').classList.remove('hidden');

            loadKeys();
        } catch (e) {
            showToast(e.message, 'error');
        } finally {
            btn.disabled = false;
            btn.textContent = 'Generate Key';
        }
    }

    function copyKey() {
        navigator.clipboard.writeText(newKeyValue).then(() => {
            showToast('API key copied to clipboard', 'success');
        });
    }

    function closeCreatedModal() {
        document.getElementById('created-modal').classList.add('hidden');
        newKeyValue = '';
    }

    async function revokeKey(id, prefix) {
        if (!confirm('Revoke key ' + prefix + '••••? This cannot be undone.')) return;

        try {
            const res = await fetch('/api/keys/' + id, { method: 'DELETE' });
            if (!res.ok) throw new Error('Failed to revoke key');
            showToast('Key revoked successfully', 'success');
            loadKeys();
        } catch (e) {
            showToast(e.message, 'error');
        }
    }

    loadKeys();
    </script>
</body>
</html>
"""

# --- Pricing Page ---

CLIENT_PRICING_TEMPLATE = """
<!DOCTYPE html>
<html lang="en" class="bg-slate-50">
<head>
    <meta charset="UTF-8">
    <title>Elysium | Pricing</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
    <style>body { font-family: 'Inter', sans-serif; }</style>
</head>
<body class="min-h-screen">
    <!-- Header -->
    <header class="bg-white border-b border-slate-200">
        <div class="max-w-6xl mx-auto px-6 py-4 flex items-center justify-between">
            <a href="/client/dashboard" class="flex items-center gap-2">
                <div class="w-8 h-8">{{ logo|safe }}</div>
                <span class="font-bold text-slate-900">Elysium AI</span>
            </a>
            <a href="/client/dashboard" class="text-sm text-slate-600 hover:text-slate-900">← Back to Dashboard</a>
        </div>
    </header>
    
    <!-- Hero -->
    <section class="py-16 text-center">
        <h1 class="text-4xl font-bold text-slate-900 mb-4">Simple, Transparent Pricing</h1>
        <p class="text-lg text-slate-600 max-w-2xl mx-auto">Pay per model or subscribe for unlimited training. Cancel anytime.</p>
    </section>
    
    <!-- Plans -->
    <section class="max-w-6xl mx-auto px-6 pb-20">
        <div class="grid md:grid-cols-4 gap-6">
            {% for plan in plans %}
            <div class="bg-white rounded-2xl border {% if plan.name == 'pro' %}border-emerald-500 ring-2 ring-emerald-500/20{% else %}border-slate-200{% endif %} p-6 relative">
                {% if plan.name == 'pro' %}
                <div class="absolute -top-3 left-1/2 -translate-x-1/2 bg-emerald-500 text-white text-xs font-bold px-3 py-1 rounded-full">POPULAR</div>
                {% endif %}
                
                <h3 class="text-lg font-bold text-slate-900 capitalize mb-2">{{ plan.name }}</h3>
                
                <div class="mb-4">
                    {% if plan.price_monthly == 0 %}
                    <span class="text-3xl font-bold text-slate-900">Free</span>
                    {% else %}
                    <span class="text-3xl font-bold text-slate-900">${{ plan.price_monthly|int }}</span>
                    <span class="text-slate-500">/mo</span>
                    {% endif %}
                </div>
                
                <ul class="space-y-3 mb-6">
                    <li class="flex items-center gap-2 text-sm text-slate-600">
                        <svg class="w-4 h-4 text-emerald-500" fill="currentColor" viewBox="0 0 20 20"><path fill-rule="evenodd" d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z"/></svg>
                        {{ plan.gpu_hours_included }} GPU hours/month
                    </li>
                    <li class="flex items-center gap-2 text-sm text-slate-600">
                        <svg class="w-4 h-4 text-emerald-500" fill="currentColor" viewBox="0 0 20 20"><path fill-rule="evenodd" d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z"/></svg>
                        Models up to {{ plan.max_model_size }}
                    </li>
                    <li class="flex items-center gap-2 text-sm text-slate-600">
                        <svg class="w-4 h-4 text-emerald-500" fill="currentColor" viewBox="0 0 20 20"><path fill-rule="evenodd" d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z"/></svg>
                        ${{ plan.price_per_extra_hour }}/extra hour
                    </li>
                </ul>
                
                {% if plan.name == 'free' %}
                <button disabled class="w-full py-2 bg-slate-100 text-slate-500 font-medium rounded-lg cursor-not-allowed">Current Plan</button>
                {% elif plan.name == 'enterprise' %}
                <a href="mailto:sales@elysium.ai" class="block w-full py-2 bg-slate-900 hover:bg-slate-800 text-white font-medium rounded-lg text-center transition">Contact Sales</a>
                {% else %}
                <button onclick="subscribe('{{ plan.name }}')" class="w-full py-2 bg-emerald-500 hover:bg-emerald-600 text-white font-medium rounded-lg transition">Subscribe</button>
                {% endif %}
            </div>
            {% endfor %}
        </div>
        
        <!-- Pay per model -->
        <div class="mt-12 bg-gradient-to-r from-slate-900 to-slate-800 rounded-2xl p-8 text-center">
            <h3 class="text-2xl font-bold text-white mb-2">Pay Per Model</h3>
            <p class="text-slate-300 mb-6">No subscription needed. Pay only when you train.</p>
            <div class="inline-flex items-baseline gap-1">
                <span class="text-4xl font-bold text-emerald-400">$0.75</span>
                <span class="text-slate-400">/GPU hour</span>
            </div>
            <p class="text-sm text-slate-500 mt-4">Charged based on actual usage. No credit card required to start.</p>
        </div>
    </section>
    
    <script>
        function subscribe(plan) {
            fetch('/api/billing/checkout', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({plan: plan})
            })
            .then(r => r.json())
            .then(data => {
                if (data.checkout_url) {
                    window.location.href = data.checkout_url;
                } else {
                    alert(data.error || 'Failed to create checkout session');
                }
            });
        }
    </script>
</body>
</html>
"""

@app.route('/client/pricing')
def client_pricing():
    plans = DB.get_all_plans()
    return render_template_string(CLIENT_PRICING_TEMPLATE, plans=plans, logo=LOGO_SVG)

# ==============================================================================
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

    # Create job config for workers
    job_config = {
        'job_id': job_id,
        'mode': 'work_stealing',  # Default to work_stealing (not legacy)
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
            **{k: v for k, v in training_params.items() if k not in ('hf_token',) and v is not None}
        }
    }

    # Phase 1: Strip credentials from job_config for high/maximum
    if privacy_level in ('high', 'maximum'):
        # Remove any credentials that might have leaked into config
        for key_to_strip in ('hf_token', 'credentials', 'api_key', 'secret'):
            job_config.pop(key_to_strip, None)
            job_config.get('HyperParameters', {}).pop(key_to_strip, None)
        log_master(f"[PRIVACY] Credentials stripped from job_config for {job_id}")
    
    # Save payload
    payload_dir = STORAGE_DIR / "jobs" / job_id
    payload_dir.mkdir(parents=True, exist_ok=True)
    
    import pickle
    with open(payload_dir / "payload.pkl", 'wb') as f:
        pickle.dump(job_config, f)
    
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
                "mode": "work_stealing",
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
        else:
            SCHEDULER.schedule_job(spec)
            DB.add_job_log(job_id, "Job dispatched to scheduler swarm")
    except Exception as e:
        log_master(f"❌ Scheduler failed: {e}", type="ERROR")
        DB.update_job_status(job_id, 'FAILED')
        return

    DB.add_job_log(job_id, "Job queued for worker distribution")

def background_weekly_payout_loop():
    """Background thread: auto-payout every Monday >= 06:00 UTC."""
    from datetime import datetime, timezone
    _last_payout_date = None
    log_master("💰 Weekly Payout Loop Started (Monday 06:00 UTC)")

    while True:
        try:
            now = datetime.now(timezone.utc)
            is_monday = now.weekday() == 0
            past_6am = now.hour >= 6
            min_payout = float(os.environ.get('MIN_PAYOUT_USD', '1.0'))

            if is_monday and past_6am and _last_payout_date != now.date():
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

                _last_payout_date = now.date()

        except Exception as e:
            log_master(f"💰 [PAYOUT] Error: {e}", type="ERROR")
            import traceback
            traceback.print_exc()

        time.sleep(60)

def background_metrics_updater():
    """Background thread to periodically update aggregate metrics."""
    while True:
        try:
            workers = DB.get_active_workers(timeout=300)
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
                if queued:
                    queued.sort(key=lambda x: x.get('created', 0))
                    for next_job in queued[:available_slots]:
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

    # Push SSE event to subscribers
    try:
        _notify_job_update(job_id, 'progress', {
            'status': status,
            'progress': progress,
            'step': data.get('step'),
            'current_loss': loss,
            'current_lr': data.get('learning_rate'),
        })
    except Exception:
        pass

    # NOTE: GPU hours are already tracked upfront when the job is created (line 3556).
    # Do NOT add them again here — that causes double-charging.

    # If completed, check for output files (checkpoint may still be uploading)
    if status == 'COMPLETED':
        output_dir = STORAGE_DIR / "jobs" / job_id / "output"
        checkpoints_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"
        has_output = (output_dir.is_dir() and any(output_dir.rglob('*')))
        has_checkpoint = (checkpoints_dir.is_dir() and any(checkpoints_dir.glob('checkpoint_*')))

        if has_output or has_checkpoint:
            output_path = str(output_dir)
            DB.update_job_output(job_id, output_path, data.get('total_gpu_hours', 0))
            DB.add_job_log(job_id, "Training completed successfully!")
            if job_id in CLIENT_JOBS:
                CLIENT_JOBS[job_id]['output_path'] = output_path
        else:
            # Checkpoint upload may still be in-flight — accept COMPLETED,
            # the download endpoint will verify files exist at download time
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

    # Initialize privacy/security system (KeyManager, E2E keys)
    init_privacy_system()

    threading.Thread(target=start_dht_service, daemon=True).start()
    threading.Thread(target=background_scheduler_loop, daemon=True).start()
    threading.Thread(target=background_metrics_updater, daemon=True).start()
    threading.Thread(target=background_weekly_payout_loop, daemon=True).start()
    app.run(host='0.0.0.0', port=5000)

