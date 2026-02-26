"""
Elysium Mission Management Service
Multi-job mission tracking extracted from elysium_master.py.

Provides ACTIVE_MISSIONS dict, mission lifecycle helpers,
and Redis-backed hot-path cache for the dashboard.
"""

import json
import os
import threading
import time

from services.state import CURRENT_MISSION, update_job_cache as _state_update_cache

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
        "region": "GLOBAL",
    }


def get_mission(job_id):
    """Get mission for a specific job, falling back to CURRENT_MISSION for compat."""
    with ACTIVE_MISSIONS_LOCK:
        if job_id and job_id in ACTIVE_MISSIONS:
            return ACTIVE_MISSIONS[job_id]
    return CURRENT_MISSION


def get_any_active_job_id():
    """Return any active job_id (for legacy endpoints that don't specify one)."""
    with ACTIVE_MISSIONS_LOCK:
        for jid, m in ACTIVE_MISSIONS.items():
            if m.get('status') in ('ACTIVE', 'RUNNING'):
                return jid
    # Only return CURRENT_MISSION job_id if it's actually active
    if CURRENT_MISSION.get('status') in ('ACTIVE', 'RUNNING'):
        return CURRENT_MISSION.get('job_id')
    return None


def count_active_missions():
    """Count currently active/running missions."""
    with ACTIVE_MISSIONS_LOCK:
        return sum(1 for m in ACTIVE_MISSIONS.values()
                   if m.get('status') in ('ACTIVE', 'RUNNING'))



def register_mission(job_id, config=None, spec=None):
    """Register a new mission in the multi-job system and update CURRENT_MISSION.
    Returns mission dict, or None if MAX_CONCURRENT_JOBS reached.
    """
    if count_active_missions() >= MAX_CONCURRENT_JOBS:
        return None
    mission = _new_mission(job_id)
    if config:
        mission['config'] = config
    if spec:
        mission['spec'] = spec
    mission['logs'] = [f"Client job {job_id} initialized"]
    mission['started_at'] = time.time()

    with ACTIVE_MISSIONS_LOCK:
        ACTIVE_MISSIONS[job_id] = mission
        # Backward compat: also set CURRENT_MISSION (under same lock)
        CURRENT_MISSION['job_id'] = job_id
        CURRENT_MISSION['status'] = 'ACTIVE'
        if config:
            CURRENT_MISSION['config'] = config
        if spec:
            CURRENT_MISSION['spec'] = spec

    update_mission_cache(job_id)
    return mission


def complete_mission(job_id, status='COMPLETED'):
    """Mark a mission as complete."""
    with ACTIVE_MISSIONS_LOCK:
        if job_id in ACTIVE_MISSIONS:
            ACTIVE_MISSIONS[job_id]['status'] = status
    if CURRENT_MISSION.get('job_id') == job_id:
        CURRENT_MISSION['status'] = status
    update_mission_cache(job_id)


def update_mission_cache(job_id=None, redis_client=None):
    """Updates the hot-path cache for job status (delegates to state module)."""
    _state_update_cache(current_mission=CURRENT_MISSION, redis_client=redis_client)
    if redis_client and job_id and job_id in ACTIVE_MISSIONS:
        try:
            redis_client.set(
                f"mission:{job_id}",
                json.dumps(ACTIVE_MISSIONS[job_id]),
                ex=300,
            )
        except Exception:
            pass
