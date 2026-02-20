"""
Elysium Shared State
Global state objects shared across routes (previously globals in master.py).
"""

import json
import time

# --- SHARED MUTABLE STATE ---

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

# GPU Lookup Tables
GPU_TFLOPS = {
    "NVIDIA H100": 3958, "NVIDIA A100": 312, "NVIDIA A100 80GB": 312,
    "NVIDIA A10G": 125, "NVIDIA L4": 121,
    "NVIDIA GeForce RTX 5090": 500, "NVIDIA GeForce RTX 5080": 380,
    "NVIDIA GeForce RTX 5070 Ti": 340, "NVIDIA GeForce RTX 5070": 290,
    "NVIDIA GeForce RTX 5060 Ti": 200, "NVIDIA GeForce RTX 5060": 150,
    "NVIDIA GeForce RTX 4090": 330, "NVIDIA GeForce RTX 4080 SUPER": 248,
    "NVIDIA GeForce RTX 4080": 248, "NVIDIA GeForce RTX 4070 Ti SUPER": 200,
    "NVIDIA GeForce RTX 4070 Ti": 200, "NVIDIA GeForce RTX 4070 SUPER": 178,
    "NVIDIA GeForce RTX 4070": 178, "NVIDIA GeForce RTX 4060 Ti": 110,
    "NVIDIA GeForce RTX 4060": 85,
    "NVIDIA GeForce RTX 3090 Ti": 160, "NVIDIA GeForce RTX 3090": 142,
    "NVIDIA GeForce RTX 3080 Ti": 136, "NVIDIA GeForce RTX 3080": 119,
    "NVIDIA GeForce RTX 3070 Ti": 95, "NVIDIA GeForce RTX 3070": 81,
    "NVIDIA GeForce RTX 3060 Ti": 65, "NVIDIA GeForce RTX 3060": 51,
    "NVIDIA GeForce RTX 2080 Ti": 54, "NVIDIA GeForce RTX 2080 SUPER": 45,
    "NVIDIA GeForce RTX 2080": 40, "NVIDIA GeForce RTX 2070 SUPER": 36,
    "NVIDIA GeForce RTX 2070": 30, "NVIDIA GeForce RTX 2060 SUPER": 29,
    "NVIDIA GeForce RTX 2060": 26,
    "Tesla T4": 65, "Tesla V100": 125,
    "Quadro RTX 8000": 130, "Quadro RTX 6000": 130,
    "CPU": 0.5
}

GPU_HOURLY_RATE = {
    "NVIDIA H100": 2.50, "NVIDIA A100": 1.50, "NVIDIA A100 80GB": 1.50,
    "NVIDIA A10G": 0.80, "NVIDIA L4": 0.80,
    "NVIDIA GeForce RTX 5090": 1.20, "NVIDIA GeForce RTX 5080": 0.90,
    "NVIDIA GeForce RTX 5070 Ti": 0.75, "NVIDIA GeForce RTX 5070": 0.60,
    "NVIDIA GeForce RTX 4090": 1.00, "NVIDIA GeForce RTX 4080": 0.70,
    "NVIDIA GeForce RTX 4070 Ti": 0.50, "NVIDIA GeForce RTX 4070": 0.40,
    "NVIDIA GeForce RTX 4060 Ti": 0.25, "NVIDIA GeForce RTX 4060": 0.20,
    "NVIDIA GeForce RTX 3090": 0.50, "NVIDIA GeForce RTX 3080": 0.40,
    "NVIDIA GeForce RTX 3070": 0.25, "NVIDIA GeForce RTX 3060": 0.15,
    "Tesla T4": 0.30, "Tesla V100": 0.60,
    "CPU": 0.01
}

LOGO_SVG = """
<svg width="24" height="24" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
<path d="M12 2L2 12L12 22L22 12L12 2Z" fill="#10B981" stroke="#059669" stroke-width="2" stroke-linejoin="round"/>
<path d="M12 6L6 12L12 18L18 12L12 6Z" fill="#D1FAE5" stroke="#10B981" stroke-width="1.5" stroke-linejoin="round"/>
</svg>
"""


def update_job_cache(current_mission=None, redis_client=None):
    """Updates the hot-path cache for job status."""
    mission = current_mission or CURRENT_MISSION
    rc = redis_client or REDIS_CLIENT
    if rc:
        try:
            rc.set("current_mission", json.dumps(mission), ex=300)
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


def log_master(msg, type="INFO", extra={}):
    """Structured logging for the master."""
    ts = time.time()
    ts_str = time.strftime('%H:%M:%S', time.localtime(ts))

    print(f"[MASTER] {msg}", flush=True)

    CURRENT_MISSION["logs"].append(f"{ts_str} [{type}] {msg}")
    if len(CURRENT_MISSION["logs"]) > 200:
        CURRENT_MISSION["logs"].pop(0)
    update_job_cache()


def get_client_jobs():
    return CLIENT_JOBS


def get_bank():
    return BANK


def get_gpu_rate(gpu_name):
    """Get hourly rate for a GPU, with fuzzy matching."""
    if not gpu_name:
        return 0.01
    if gpu_name in GPU_HOURLY_RATE:
        return GPU_HOURLY_RATE[gpu_name]
    for key, rate in GPU_HOURLY_RATE.items():
        if key in gpu_name or gpu_name in key:
            return rate
    return 0.05
