import sys, os, subprocess, time, threading, json, math, uuid
import redis
from pathlib import Path

# --- WINDOWS ENCODING FIX ---
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')

from flask import Flask, jsonify, request, render_template_string
import flask
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
import elysium_crypto
import elysium_bank
import elysium_security
import elysium_db

# --- 1. BOOTLOADER HÍBRIDO (WINDOWS -> WSL) ---
if os.name == 'nt':
    print("[BOOT] 🖥️ Detectado Windows. Preparando ambiente WSL Linux...", flush=True)
    current_script = os.path.abspath(__file__)
    drive, path = os.path.splitdrive(current_script)
    wsl_path = f"/mnt/{drive.lower().replace(':', '')}{path.replace(os.sep, '/')}"
    venv_path = "~/.elysium_master_env"
    
    print("[BOOT] 🛠️ Configurando Ambiente Virtual no WSL (Evita conflitos PEP 668)...")
    try:
        subprocess.check_call(["wsl", "bash", "-c", "sudo apt update && sudo apt install -y python3 python3-venv python3-pip golang-go"])
        setup_cmd = (
            f"if [ ! -d {venv_path} ]; then python3 -m venv {venv_path}; fi && "
            f"{venv_path}/bin/pip install --quiet hivemind cryptography torch flask transformers datasets psycopg2-binary redis"
        )
        subprocess.check_call(["wsl", "bash", "-c", setup_cmd])
    except subprocess.CalledProcessError as e:
        print(f"[BOOT] ⚠️ Erro na instalação de dependências: {e}")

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

check_and_fix_hivemind()
import hivemind
import transformers
import datasets

app = Flask(__name__)
app.secret_key = os.urandom(24)
app.jinja_env.filters['from_json'] = json.loads

# --- DESIGN ASSETS ---
LOGO_SVG = """
<svg width="24" height="24" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
<path d="M12 2L2 12L12 22L22 12L12 2Z" fill="#10B981" stroke="#059669" stroke-width="2" stroke-linejoin="round"/>
<path d="M12 6L6 12L12 18L18 12L12 6Z" fill="#D1FAE5" stroke="#10B981" stroke-width="1.5" stroke-linejoin="round"/>
</svg>
"""

# --- CONFIG ---
STORAGE_DIR = Path("./elysium_storage")
for p in [STORAGE_DIR]: p.mkdir(parents=True, exist_ok=True)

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

DHT = None

# --- REDIS CACHE ---
REDIS_CLIENT = None
try:
    redis_url = os.environ.get("REDIS_URL", "redis://redis:6379/0")
    if "redis" in redis_url:
        import socket
        try:
            socket.gethostbyname("redis")
        except:
             print("[CACHE] ⚠️ Host 'redis' not found. Falling back to 'localhost'.")
             redis_url = redis_url.replace("//redis:", "//localhost:")
             
    REDIS_CLIENT = redis.from_url(redis_url)
    REDIS_CLIENT.ping()
    print("[CACHE] 🚀 Redis Online.")
except Exception as e:
    print(f"[CACHE] ⚠️ Redis connection failed: {e}. Fallback to memory.")
    REDIS_CLIENT = None

def update_job_cache():
    """Updates the hot-path cache for job status."""
    if REDIS_CLIENT:
        try:
            REDIS_CLIENT.set("current_mission", json.dumps(CURRENT_MISSION), ex=300)
        except: pass

def get_job_cache():
    """Reads hot-path cache."""
    if REDIS_CLIENT:
        try:
            val = REDIS_CLIENT.get("current_mission")
            if val: return json.loads(val)
        except: pass
    return CURRENT_MISSION

def log_master(msg):
    ts = time.strftime('%H:%M:%S')
    print(f"[MASTER] {msg}", flush=True)
    CURRENT_MISSION["logs"].append(f"{ts} - {msg}")
    if len(CURRENT_MISSION["logs"]) > 100: CURRENT_MISSION["logs"].pop(0)
    update_job_cache()

# --- DB ---
DB = elysium_db.ElysiumDB()

# --- REGION HELPER ---
def detect_region(ip):
    """Detects region from IP. Mock implementation for now."""
    # In prod, query a GeoIP DB or cache.
    # We will trust the node's heartbeat for simplicity if provided, 
    # otherwise default based on subnet or return GLOBAL.
    return "GLOBAL" 

# --- DATA SHARDING HELPER (VIRTUAL) ---
def get_dataset_info(dataset_name):
    """Queries HF to get dataset size (rows)."""
    try:
        # Mocking metadata fetch for speed - in prod use `datasets.get_dataset_infos(dataset_name)`
        # Assuming IMDB for testing
        if "imdb" in dataset_name: return 25000 # Train split size
        return 10000 # Default mock
    except: return 10000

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

@app.route('/api/storage/jobs/<job_id>/payload.pkl')
def serve_payload(job_id):
    path = STORAGE_DIR / "jobs" / job_id / "payload.pkl"
    if path.exists(): return flask.send_file(path)
    return "Not Found", 404

# --- WORK STEALING QUEUE ---
class TaskQueue:
    def __init__(self, job_id, total_items, batch_size=1000):
        self.job_id = job_id
        self.queue_key = f"job:{job_id}:tasks"
        self.total_items = total_items
        self.batch_size = batch_size
        self.redis = REDIS_CLIENT
        self.memory_queue = []
        
        # Populate
        self._populate()

    def _populate(self):
        # Create batches
        num_batches = math.ceil(self.total_items / self.batch_size)
        log_master(f"📋 Creating {num_batches} tasks (Batch Size: {self.batch_size}) for {self.total_items} items.")
        
        tasks = []
        for i in range(num_batches):
            start = i * self.batch_size
            end = min((i + 1) * self.batch_size, self.total_items)
            # Count is what we need for 'take(count)'
            task = json.dumps({"start": start, "count": end - start, "id": i})
            tasks.append(task)
            
        if self.redis:
            try:
                # Clear old if exists
                self.redis.delete(self.queue_key)
                self.redis.lpush(self.queue_key, *tasks)
            except Exception as e:
                log_master(f"⚠️ Redis Error during populate: {e}. Switching to Memory.")
                self.memory_queue = tasks
                self.redis = None # Force fallback
        else:
            self.memory_queue = tasks

    def get_task(self):
        if self.redis:
            try:
                # RPOP: Removes and returns last element (Tail)
                task_json = self.redis.rpop(self.queue_key)
                if task_json: return json.loads(task_json)
                return None
            except:
                return None
        else:
             if self.memory_queue:
                 return json.loads(self.memory_queue.pop(0))
             return None

    def return_task(self, task):
        # If a worker fails, we might want to push it back.
        # Simple MVP: Ignore for now or push back to head (LPOP to steal from others, LPUSH to return?)
        # For Queue: RPOP is take. LPUSH is return to 'front' (so it's taken next)? 
        # Actually standard Redis Queue is LPUSH to add, RPOP to take.
        # So to return, we LPUSH again.
        if not task: return
        t_str = json.dumps(task)
        if self.redis:
            try: self.redis.rpush(self.queue_key, t_str) # Push to tail (back of line) or head? Head to retry immediately.
            # Let's push to list head (Left) so it's popped next (Right) ??? 
            # Wait, if I pop from Right, Left is the "Back".
            # Logic: LPUSH [A, B, C] -> RPOP gets A.
            # So LPUSH puts it at the "end" of the consumption line? No.
            # RPOP takes from Right. LPUSH adds to Left.
            # [C, B, A] -> RPOP -> A.
            # If I want A processed again ASAP, I should put it at Right. RPUSH.
            # If I want it processed last, LPUSH.
            # Let's just RPUSH (priority retry).
            except: pass
        else:
            self.memory_queue.append(json.dumps(task))

    def remaining(self):
        if self.redis:
            try: return self.redis.llen(self.queue_key)
            except: return 0
        return len(self.memory_queue)

# --- ORCHESTRATOR ---
class Orchestrator:
    def __init__(self):
        self.topology_map = {}
        self.lock = threading.Lock()
        self.active_queues = {} # {job_id: TaskQueue}
    
    def schedule_job(self, job_spec):
        log_master("🧠 Orchestrator: Initializing Work Stealing Swarm...")
        
        job_id = CURRENT_MISSION["job_id"]
        dataset_name = job_spec.get("HyperParameters", {}).get("dataset")
        total_rows = 10000 
        if dataset_name: total_rows = get_dataset_info(dataset_name)
        
        # Initialize Queue
        # Default batch size 500 rows
        queue = TaskQueue(job_id, total_rows, batch_size=500)
        self.active_queues[job_id] = queue
        
        # Region Filtering
        target_region = job_spec.get("HyperParameters", {}).get("region", "GLOBAL")
        workers = DB.get_active_workers()
        filtered_workers = []
        for w in workers:
            w_region = w.get('region', 'GLOBAL').upper()
            if target_region.upper() == "GLOBAL" or w_region == target_region.upper():
                filtered_workers.append(w)

        if not filtered_workers:
            log_master("⚠️ No active workers found to notify, but Job is Active and Queue is ready.")
            # We don't return, we let the job sit in ACTIVE state. Workers might join later.
        
        # Assignment (Just config, no static shards)
        with self.lock:
            for w in filtered_workers:
                worker_spec = job_spec.copy()
                worker_spec['CodeUrl'] = f"/api/storage/jobs/{job_id}/payload.pkl"
                worker_spec['HyperParameters']['mode'] = 'work_stealing' # Signal to worker
                self.topology_map[w['worker_id']] = worker_spec
        
        log_master(f"✅ Job {job_id} ready. {queue.remaining()} tasks queued. Waiting for workers...")
        update_job_cache()

SCHEDULER = Orchestrator()
BANK = elysium_bank.ElysiumBank(DB, real_money=False)

# --- WORK STEALING API ---
@app.route('/api/job/get_task/<worker_id>')
def api_get_task(worker_id):
    job_id = CURRENT_MISSION.get("job_id")
    if not job_id or CURRENT_MISSION["status"] != "ACTIVE":
        return jsonify({"task": "EMPTY", "reason": "No active job"})
    
    queue = SCHEDULER.active_queues.get(job_id)
    if not queue:
        return jsonify({"task": "EMPTY", "reason": "Queue not found"})
    
    task = queue.get_task()
    if task:
        # Log assignment (noisy, maybe debug only)
        # log_master(f"Task {task['id']} -> {worker_id}") 
        return jsonify(task)
    else:
        # Check if all done
        if queue.remaining() == 0:
             return jsonify({"task": "EMPTY", "reason": "Finished"})
        return jsonify({"task": "WAIT"}) # Contention?

@app.route('/api/job/checkpoint', methods=['POST'])
def api_post_checkpoint():
    if 'checkpoint' not in request.files: return "No file", 400
    job_id = request.form.get('job_id', CURRENT_MISSION.get('job_id'))
    step = request.form.get('step', 'latest')
    
    f = request.files['checkpoint']
    save_dir = STORAGE_DIR / "jobs" / job_id / "checkpoints"
    save_dir.mkdir(parents=True, exist_ok=True)
    
    # Save as latest and specific step
    latest_path = save_dir / "checkpoint_latest.pt"
    step_path = save_dir / f"checkpoint_{step}.pt"
    
    f.save(latest_path)
    # shutil.copy(latest_path, step_path) # Optional: Don't fill disk
    
    log_master(f"💾 Checkpoint received from worker. Step: {step}")
    return "OK"

@app.route('/api/job/checkpoint/latest')
def api_get_checkpoint():
    job_id = request.args.get('job_id', CURRENT_MISSION.get('job_id'))
    path = STORAGE_DIR / "jobs" / job_id / "checkpoints" / "checkpoint_latest.pt"
    if path.exists(): return flask.send_file(path)
    return "Not Found", 404

# --- HIVEMIND ---
def start_dht_service():
    global DHT
    log_master("🚀 DHT Bootstrap Online.")
    try:
        DHT = hivemind.DHT(start=True, host_maddrs=["/ip4/0.0.0.0/tcp/8001"])
        visible = DHT.get_visible_maddrs()
        CURRENT_MISSION["initial_peers"] = [str(a) for a in visible]
        update_job_cache()
        threading.Thread(target=monitor_swarm_metrics, daemon=True).start()
    except Exception as e: log_master(f"❌ DHT Error: {e}")

def monitor_swarm_metrics():
    while True:
        if CURRENT_MISSION["status"] == "ACTIVE" and DHT:
            workers = DB.get_all_workers() 
            for w in workers:
                wid = w['worker_id']
                pub_key = w['public_key']
                key = f"job_{CURRENT_MISSION['job_id']}_metrics_{wid}"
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
                                DB.update_worker_credit(wid, 0, 0.0001, pub_key)
                    except: pass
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
    if 'user_id' not in flask.session: return jsonify({}), 401
    user = DB.get_user_by_email(flask.session['user_id'])
    all_workers = DB.get_all_workers()
    
    active_nodes = len([w for w in all_workers if time.time() - w['last_seen'] < 60])
    hashrate = sum([json.loads(w['hardware_specs']).get('compute_score', 0) for w in all_workers if time.time() - w['last_seen'] < 120])
    
    return jsonify({
        "current_mission": get_job_cache(),
        "active_nodes": active_nodes,
        "total_nodes": len(all_workers),
        "hashrate": hashrate,
        "user_balance": user['balance'],
        "workers": all_workers
    })

@app.route('/api/job/heartbeat', methods=['POST'])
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
            0.0001, 
            d.get('public_key'), 
            json.dumps(hardware),
            region,
            d.get('wallet_id')
        )
    return jsonify({"status": "ack", "peers": CURRENT_MISSION["initial_peers"]})

@app.route('/api/job/config/<worker_id>')
def api_secure_config(worker_id):
    with SCHEDULER.lock:
        cfg = SCHEDULER.topology_map.get(worker_id)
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

@app.route('/api/wallet/withdraw', methods=['POST'])
def api_withdraw():
    addr = request.form.get("address")
    wallet_id = request.form.get("wallet_id")
    
    if 'user_id' in flask.session:
        user = DB.get_user_by_email(flask.session['user_id'])
        if user and user['balance'] >= 10.0:
            DB.update_user_balance(user['email'], -user['balance'])
            DB.create_withdrawal(user['wallet_id'], addr, user['balance'])
            return jsonify({"status": "ok", "message": "Withdrawal Pending"})
    
    elif wallet_id:
        if wallet_id.startswith("ELYS-SECure-"):
            try:
                elysium_security.decrypt_payment_info(wallet_id, "master_payment_private.pem")
            except Exception as e:
                return jsonify({"status": "error", "message": "Invalid Secure Wallet ID"}), 400

        total = DB.get_worker_balance_sum(wallet_id)
        if total >= 10.0:
            DB.reset_worker_balance(wallet_id)
            DB.create_withdrawal(wallet_id, addr, total)
            return jsonify({"status": "ok", "message": "Withdrawal Pending"})

    return jsonify({"status": "error", "message": "Insufficient Funds or Invalid Auth"}), 400

@app.route('/api/admin/payout', methods=['POST'])
def api_admin_payout():
    count = BANK.process_pending_withdrawals()
    return jsonify({"status": "ok", "processed": count})

# --- AUTH & JOB START ---
@app.route('/api/auth/login', methods=['POST'])
def api_login():
    user = DB.get_user_by_email(request.form.get('email'))
    if user and check_password_hash(user['password_hash'], request.form.get('password')):
        flask.session['user_id'] = user['email']
        flask.session['wallet_id'] = user['wallet_id']
        return jsonify({"status": "ok", "redirect": "/dashboard"})
    return jsonify({"status": "error"}), 401

@app.route('/api/auth/signup', methods=['POST'])
def api_signup():
    email = request.form.get('email')
    password = request.form.get('password')
    wallet_id = request.form.get('wallet_id')
    if not wallet_id:
        wallet_id = f"ELYS-{str(uuid.uuid4())[:8].upper()}"
        
    pw_hash = generate_password_hash(password)
    res_wid = DB.register_user(email, pw_hash, wallet_id, time.time())
    
    if res_wid:
        flask.session['user_id'] = email
        flask.session['wallet_id'] = res_wid
        return jsonify({"status": "ok", "redirect": "/dashboard"})
    return jsonify({"status": "error"}), 400

@app.route('/api/auth/logout')
def api_logout():
    flask.session.clear(); return flask.redirect('/')

@app.route('/api/storage/jobs/<job_id>/source.zip')
def serve_source(job_id):
    path = STORAGE_DIR / "jobs" / job_id / "source.zip"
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
    
    if CURRENT_MISSION["job_id"] == job_id:
        CURRENT_MISSION["status"] = "COMPLETED"
        log_master(f"✅ Job {job_id} Completed successfully.")
        update_job_cache()
        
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

    CURRENT_MISSION["job_id"] = job_name
    CURRENT_MISSION["status"] = "ACTIVE"
    CURRENT_MISSION["spec"] = spec
    
    log_master(f"🚀 Job Launched: {job_name}")
    SCHEDULER.schedule_job(spec)
    update_job_cache()
    
    if request.is_json or 'spec' in request.form: 
        return jsonify({"status": "ok", "job_id": job_name})
    return flask.redirect('/dashboard')

# --- UI ---
@app.route('/', methods=['GET', 'POST'])
def index():
    if 'user_id' not in flask.session:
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
                if(d.status=='ok') location.href = d.redirect;
                else alert(d.message || "Authentication Failed");
            });
        }
    </script>
</body>
</html>""", logo=LOGO_SVG)
    return flask.redirect('/dashboard')

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in flask.session: return flask.redirect('/')
    user = DB.get_user_by_email(flask.session['user_id'])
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
            workers: []
         },
         init() {
            this.fetchStats();
            setInterval(() => this.fetchStats(), 2000);
         },
         fetchStats() {
            fetch('/api/dashboard/stats')
                .then(r => r.json())
                .then(data => {
                    this.stats = data;
                });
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
            <a @click="page='payouts'" class="flex items-center px-3 py-2.5 rounded-lg text-sm font-medium cursor-pointer transition" :class="page==='payouts' ? 'bg-emerald-50 text-emerald-700' : 'text-slate-600 hover:bg-slate-50'">💳 Billing</a>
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
                    <div><p class="text-xs font-bold text-slate-400 uppercase">Swarm Peers</p><p class="text-sm font-bold text-slate-900" x-text="stats.current_mission.initial_peers.length"></p></div>
                </div>
            </div>
            <div class="grid grid-cols-4 gap-6 mb-8">
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm"><p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Active Nodes</p><p class="text-3xl font-bold text-slate-900"><span x-text="stats.active_nodes"></span> <span class="text-sm font-normal text-slate-400" x-text="'/ ' + stats.total_nodes"></span></p></div>
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm"><p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Total Hashrate</p><p class="text-3xl font-bold text-slate-900"><span x-text="stats.hashrate.toFixed(0)"></span> <span class="text-lg text-slate-400 font-normal">Score</span></p></div>
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm"><p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Operating Balance</p><p class="text-3xl font-bold text-emerald-600">$<span x-text="stats.user_balance.toFixed(2)"></span></p></div>
                <div class="bg-white p-6 rounded-xl border border-slate-200 shadow-sm"><p class="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Total Payouts</p><p class="text-3xl font-bold text-slate-900">${{ "%.2f"|format(payouts) }}</p></div>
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

         <!-- PAYOUTS TAB -->
        <div class="flex-1 overflow-y-auto p-8 bg-slate-50" x-show="page==='payouts'"><h1 class="text-2xl font-bold text-slate-900 mb-4">Billing & Payouts</h1><div class="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden"><table class="w-full text-left"><thead class="bg-slate-50 text-slate-500 text-xs uppercase font-semibold"><tr><th class="px-6 py-3">ID</th><th class="px-6 py-3">Date</th><th class="px-6 py-3">Destination</th><th class="px-6 py-3">Amount</th><th class="px-6 py-3">Status</th></tr></thead><tbody class="divide-y divide-slate-100">{% for t in txs %}<tr><td class="px-6 py-4 text-sm text-slate-500">#{{ t.id }}</td><td class="px-6 py-4 text-sm text-slate-700">{{ time.ctime(t.timestamp) }}</td><td class="px-6 py-4 text-sm font-mono text-slate-500">{{ t.address }}</td><td class="px-6 py-4 text-sm font-bold text-slate-900">${{ "%.2f"|format(t.amount) }}</td><td class="px-6 py-4"><span class="text-xs font-bold px-2 py-1 rounded {{ 'bg-green-100 text-green-700' if t.status=='PAID' else 'bg-yellow-100 text-yellow-700' }}">{{ t.status }}</span></td></tr>{% endfor %}</tbody></table></div></div>
    </main>

    <dialog id="modal" class="rounded-xl shadow-2xl p-0 w-[600px] backdrop:bg-slate-900/50">
        <div class="bg-white p-6"><h3 class="text-xl font-bold text-slate-900 mb-1">Launch Training Job</h3><p class="text-sm text-slate-500 mb-6">Configure your distributed training mission.</p><form action="/api/job/start" method="POST" class="space-y-4"><div class="grid grid-cols-2 gap-4"><div><label class="block text-xs font-bold text-slate-500 uppercase mb-1">Source Type</label><select name="source_type" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm"><option value="hf">HuggingFace Hub</option><option value="s3">S3 / MinIO</option></select></div><div><label class="block text-xs font-bold text-slate-500 uppercase mb-1">Training Mode</label><select name="mode" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm"><option value="data_parallel">Data Parallel</option><option value="model_parallel">Model Parallel</option></select></div></div><div><label class="block text-xs font-bold text-slate-500 uppercase mb-1">Model Path / ID</label><input name="model" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm font-mono" placeholder="meta-llama/Llama-2-7b" required></div><div><label class="block text-xs font-bold text-slate-500 uppercase mb-1">Region</label><select name="region" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm"><option value="GLOBAL">Global</option><option value="US-EAST">US-East</option><option value="SA-EAST">SA-East</option></select></div><div><label class="block text-xs font-bold text-slate-500 uppercase mb-1">JSON Configuration</label><textarea name="config_json" rows="3" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm font-mono text-slate-600" placeholder='{"lr": 2e-5, "optimizer": "adamw"}'></textarea></div><div class="flex justify-end gap-3 mt-6 pt-4 border-t border-slate-100"><button type="button" class="px-4 py-2 text-sm font-semibold text-slate-500 hover:text-slate-700" onclick="document.getElementById('modal').close()">Cancel</button><button type="submit" class="px-4 py-2 text-sm font-bold text-white bg-emerald-500 hover:bg-emerald-600 rounded-lg shadow-sm">Launch Mission</button></div></form></div>
    </dialog>
</body>
</html>
""", user=user, payouts=payouts, from_json=json.loads, logo=LOGO_SVG, txs=txs, time=time)

if __name__ == "__main__":
    DB.init_db()
    update_job_cache()
    threading.Thread(target=start_dht_service, daemon=True).start()
    app.run(host='0.0.0.0', port=5000)
