"""
Elysium Shared State
Global state objects shared across routes (previously globals in master.py).
"""

import json
import threading
import time

# --- SHARED MUTABLE STATE ---

# Lock protecting CURRENT_MISSION, CLIENT_JOBS, TRAINING_METRICS
STATE_LOCK = threading.Lock()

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

CLIENT_JOBS = {}

TRAINING_METRICS = {}

# Redis client (set by master on init)
REDIS_CLIENT = None

# Bank instance (set by master on init)
BANK = None

# FP16 Tensor Core TFlops (dense, without sparsity). Source: WareDB / NVIDIA specs.
GPU_TFLOPS = {
    "NVIDIA H200": 989, "NVIDIA H100": 989, "NVIDIA H100 SXM": 989,
    "NVIDIA H100 PCIe": 756, "NVIDIA A100": 312, "NVIDIA A100 80GB": 312,
    "NVIDIA A10G": 125, "NVIDIA L40S": 183, "NVIDIA L40": 181, "NVIDIA L4": 121,
    "NVIDIA GeForce RTX 5090": 210, "NVIDIA GeForce RTX 5080": 113,
    "NVIDIA GeForce RTX 5070 Ti": 88, "NVIDIA GeForce RTX 5070": 62,
    "NVIDIA GeForce RTX 5060 Ti": 45, "NVIDIA GeForce RTX 5060": 35,
    "NVIDIA GeForce RTX 4090": 165, "NVIDIA GeForce RTX 4080 SUPER": 104,
    "NVIDIA GeForce RTX 4080": 97, "NVIDIA GeForce RTX 4070 Ti SUPER": 88,
    "NVIDIA GeForce RTX 4070 Ti": 80, "NVIDIA GeForce RTX 4070 SUPER": 71,
    "NVIDIA GeForce RTX 4070": 58, "NVIDIA GeForce RTX 4060 Ti": 44,
    "NVIDIA GeForce RTX 4060": 30,
    "NVIDIA GeForce RTX 3090 Ti": 80, "NVIDIA GeForce RTX 3090": 71,
    "NVIDIA GeForce RTX 3080 Ti": 68, "NVIDIA GeForce RTX 3080": 60,
    "NVIDIA GeForce RTX 3070 Ti": 44, "NVIDIA GeForce RTX 3070": 41,
    "NVIDIA GeForce RTX 3060 Ti": 32, "NVIDIA GeForce RTX 3060": 25,
    "NVIDIA GeForce RTX 2080 Ti": 54, "NVIDIA GeForce RTX 2080 SUPER": 45,
    "NVIDIA GeForce RTX 2080": 40, "NVIDIA GeForce RTX 2070 SUPER": 36,
    "NVIDIA GeForce RTX 2070": 30, "NVIDIA GeForce RTX 2060 SUPER": 29,
    "NVIDIA GeForce RTX 2060": 26,
    "Tesla T4": 65, "Tesla V100": 125,
    "Quadro RTX 8000": 130, "Quadro RTX 6000": 130,
    "CPU": 0.5
}

# GPU hourly rates in $/hr. Must stay in sync with elysium_master.GPU_HOURLY_RATE.
GPU_HOURLY_RATE = {
    # RTX 50 series - Blackwell
    "NVIDIA GeForce RTX 5090": 1.20, "NVIDIA GeForce RTX 5080": 0.55,
    "NVIDIA GeForce RTX 5070 Ti": 0.40, "NVIDIA GeForce RTX 5070": 0.35,
    "NVIDIA GeForce RTX 5060 Ti": 0.22, "NVIDIA GeForce RTX 5060": 0.18,
    # RTX 40 series - Ada Lovelace
    "NVIDIA GeForce RTX 4090": 0.80, "NVIDIA GeForce RTX 4080 SUPER": 0.45,
    "NVIDIA GeForce RTX 4080": 0.42, "NVIDIA GeForce RTX 4070 Ti SUPER": 0.35,
    "NVIDIA GeForce RTX 4070 Ti": 0.32, "NVIDIA GeForce RTX 4070 SUPER": 0.28,
    "NVIDIA GeForce RTX 4070": 0.25, "NVIDIA GeForce RTX 4060 Ti": 0.18,
    "NVIDIA GeForce RTX 4060": 0.14, "NVIDIA GeForce RTX 4050": 0.10,
    # RTX 30 series - Ampere
    "NVIDIA GeForce RTX 3090 Ti": 0.40, "NVIDIA GeForce RTX 3090": 0.35,
    "NVIDIA GeForce RTX 3080 Ti": 0.30, "NVIDIA GeForce RTX 3080": 0.25,
    "NVIDIA GeForce RTX 3070 Ti": 0.18, "NVIDIA GeForce RTX 3070": 0.15,
    "NVIDIA GeForce RTX 3060 Ti": 0.12, "NVIDIA GeForce RTX 3060": 0.09,
    "NVIDIA GeForce RTX 3050": 0.05,
    # RTX 20 series - Turing
    "NVIDIA GeForce RTX 2080 Ti": 0.15, "NVIDIA GeForce RTX 2080 SUPER": 0.12,
    "NVIDIA GeForce RTX 2080": 0.10, "NVIDIA GeForce RTX 2070 SUPER": 0.09,
    "NVIDIA GeForce RTX 2070": 0.07, "NVIDIA GeForce RTX 2060 SUPER": 0.06,
    "NVIDIA GeForce RTX 2060": 0.05,
    # GTX 16 series - Turing (no RT cores)
    "NVIDIA GeForce GTX 1660 Ti": 0.04, "NVIDIA GeForce GTX 1660 SUPER": 0.04,
    "NVIDIA GeForce GTX 1660": 0.03, "NVIDIA GeForce GTX 1650 Ti": 0.02,
    "NVIDIA GeForce GTX 1650 SUPER": 0.03, "NVIDIA GeForce GTX 1650": 0.02,
    # GTX 10 series - Pascal
    "NVIDIA GeForce GTX 1080 Ti": 0.07, "NVIDIA GeForce GTX 1080": 0.05,
    "NVIDIA GeForce GTX 1070 Ti": 0.04, "NVIDIA GeForce GTX 1070": 0.03,
    "NVIDIA GeForce GTX 1060": 0.02, "NVIDIA GeForce GTX 1050 Ti": 0.01,
    # TITAN
    "NVIDIA TITAN RTX": 0.20, "NVIDIA TITAN V": 0.18,
    "NVIDIA TITAN Xp": 0.10, "NVIDIA TITAN X": 0.08,
    # Quadro / RTX Professional
    "Quadro RTX 8000": 0.30, "Quadro RTX 6000": 0.25,
    "Quadro RTX 5000": 0.18, "Quadro RTX 4000": 0.10,
    "NVIDIA RTX A6000": 0.60, "NVIDIA RTX A5500": 0.45,
    "NVIDIA RTX A5000": 0.40, "NVIDIA RTX A4500": 0.30,
    "NVIDIA RTX A4000": 0.22, "NVIDIA RTX A2000": 0.08,
    "NVIDIA RTX 6000 Ada": 0.65, "NVIDIA RTX 5000 Ada": 0.45,
    "NVIDIA RTX 4000 Ada": 0.25,
    # Data Center
    "NVIDIA H200": 4.00, "NVIDIA H100": 3.50, "NVIDIA H100 SXM": 3.80,
    "NVIDIA H100 PCIe": 3.20, "NVIDIA A100": 2.80, "NVIDIA A100 80GB": 3.00,
    "NVIDIA A100 40GB": 2.60, "NVIDIA A40": 1.20, "NVIDIA A30": 0.90,
    "NVIDIA A10G": 1.00, "NVIDIA A10": 0.80, "NVIDIA L40S": 1.40,
    "NVIDIA L40": 1.20, "NVIDIA L4": 0.80,
    "Tesla T4": 0.45, "Tesla V100": 0.75, "Tesla V100S": 0.80,
    "Tesla P100": 0.35, "Tesla P40": 0.30, "Tesla K80": 0.08,
    "CPU": 0.01,
}

LOGO_SVG = """
<svg width="24" height="24" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
<path d="M12 2L2 12L12 22L22 12L12 2Z" fill="#10B981" stroke="#059669" stroke-width="2" stroke-linejoin="round"/>
<path d="M12 6L6 12L12 18L18 12L12 6Z" fill="#D1FAE5" stroke="#10B981" stroke-width="1.5" stroke-linejoin="round"/>
</svg>
"""


def update_job_cache(current_mission=None, redis_client=None, job_id=None):
    """Updates the hot-path cache for job status."""
    mission = current_mission or CURRENT_MISSION
    rc = redis_client or REDIS_CLIENT
    if rc:
        try:
            rc.set("current_mission", json.dumps(mission), ex=300)
            if job_id:
                try:
                    from services.missions import ACTIVE_MISSIONS
                    if job_id in ACTIVE_MISSIONS:
                        rc.set(f"mission:{job_id}", json.dumps(ACTIVE_MISSIONS[job_id]), ex=300)
                except ImportError:
                    pass
        except Exception:
            pass


def get_job_cache(current_mission=None, redis_client=None):
    """Reads hot-path cache."""
    mission = current_mission or CURRENT_MISSION
    rc = redis_client or REDIS_CLIENT
    if rc:
        try:
            val = rc.get("current_mission")
            if val:
                return json.loads(val)
        except Exception:
            pass
    return mission


def log_master(msg, type="INFO", extra={}, job_id=None):
    """Structured logging for the master, with optional per-job log routing."""
    ts = time.time()
    ts_str = time.strftime('%H:%M:%S', time.localtime(ts))

    print(f"[MASTER] {msg}", flush=True)

    entry = f"{ts_str} [{type}] {msg}"

    # Log to specific mission if job_id provided
    if job_id:
        try:
            from services.missions import ACTIVE_MISSIONS
            if job_id in ACTIVE_MISSIONS:
                ACTIVE_MISSIONS[job_id]["logs"].append(entry)
                if len(ACTIVE_MISSIONS[job_id]["logs"]) > 200:
                    ACTIVE_MISSIONS[job_id]["logs"].pop(0)
        except ImportError:
            pass

    # Always log to CURRENT_MISSION for backward compat
    CURRENT_MISSION["logs"].append(entry)
    if len(CURRENT_MISSION["logs"]) > 200:
        CURRENT_MISSION["logs"].pop(0)
    update_job_cache(job_id=job_id)


def get_client_jobs():
    return CLIENT_JOBS


def get_bank():
    return BANK


def get_gpu_rate(gpu_name):
    """Get hourly rate for a GPU, with best-match fuzzy matching.

    Uses longest-match-wins strategy to avoid 'RTX 4060' matching before
    'RTX 4060 Ti' when the GPU name contains both substrings.
    """
    if not gpu_name:
        return 0.01  # CPU fallback
    if gpu_name in GPU_HOURLY_RATE:
        return GPU_HOURLY_RATE[gpu_name]
    # Fuzzy match: find ALL matches, pick the longest key (most specific)
    gpu_lower = gpu_name.lower()
    best_key = None
    best_len = 0
    for key in GPU_HOURLY_RATE:
        key_lower = key.lower()
        if key_lower in gpu_lower or gpu_lower in key_lower:
            if len(key) > best_len:
                best_key = key
                best_len = len(key)
    if best_key:
        return GPU_HOURLY_RATE[best_key]
    return 0.05
