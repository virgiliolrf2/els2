"""
Elysium DHT / Hivemind Integration Service
Extracted from elysium_master.py.

Provides:
- MockDHT fallback for Windows/non-hivemind environments
- start_dht_service() — bootstrap Hivemind DHT
- monitor_swarm_metrics() — poll DHT for signed worker metrics
"""

import json
import logging
import threading
import time

logger = logging.getLogger(__name__)

# Try importing hivemind; fall back to MockDHT
try:
    import hivemind
    HAS_HIVEMIND = True
except ImportError:
    hivemind = None
    HAS_HIVEMIND = False
    logger.info("Hivemind not found. Running in reduced mode without P2P DHT.")


class MockDHT:
    """Minimal DHT stub used when hivemind is unavailable (e.g. Windows)."""

    def __init__(self, start=False, initial_peers=None, host_maddrs=None):
        pass

    def get_visible_maddrs(self):
        return []

    def get(self, key, latest=True):
        return None


# Module-level DHT instance (set by start_dht_service)
DHT = None


def start_dht_service(current_mission, active_missions=None,
                      update_cache_fn=None, log_fn=None):
    """
    Bootstrap a Hivemind DHT node and optionally start the swarm-metrics
    monitor thread.

    Parameters
    ----------
    current_mission : dict
        The CURRENT_MISSION state dict — peers list will be written here.
    active_missions : dict | None
        The ACTIVE_MISSIONS dict (peers propagated to all missions).
    update_cache_fn : callable | None
        Callback to flush hot-path cache after peer list changes.
    log_fn : callable | None
        Structured log function.
    """
    global DHT
    log = log_fn or (lambda msg, **kw: print(f"[DHT] {msg}", flush=True))

    if not HAS_HIVEMIND:
        log("Hivemind not available — using MockDHT fallback")
        DHT = MockDHT()
        return DHT

    try:
        log("DHT Bootstrap Online.")
        DHT = hivemind.DHT(start=True, host_maddrs=["/ip4/0.0.0.0/tcp/8001"])
        visible = DHT.get_visible_maddrs()
        current_mission["initial_peers"] = [str(a) for a in visible]

        # Propagate to all active missions
        if active_missions:
            for m in active_missions.values():
                m["initial_peers"] = current_mission["initial_peers"]

        if update_cache_fn:
            update_cache_fn()

        log(f"DHT started with {len(visible)} visible addresses")
    except Exception as e:
        log(f"DHT Error: {e}")
        DHT = MockDHT()

    return DHT


def monitor_swarm_metrics(db, dht=None, get_active_job_id_fn=None,
                          log_fn=None, interval=5):
    """
    Long-running loop that polls the DHT for signed worker metrics.

    Designed to be run in a daemon thread:
        threading.Thread(target=monitor_swarm_metrics,
                         args=(db,), kwargs={...}, daemon=True).start()

    Parameters
    ----------
    db : ElysiumDB
        Database handle for worker lookups.
    dht : DHT | None
        DHT instance; defaults to module-level DHT.
    get_active_job_id_fn : callable | None
        Returns current active job_id (or None).
    log_fn : callable | None
        Structured log function.
    interval : int
        Seconds between poll cycles.
    """
    log = log_fn or (lambda msg, **kw: logger.info(msg))
    _dht = dht

    try:
        import elysium_crypto
    except ImportError:
        log("elysium_crypto not available — swarm metrics monitor disabled")
        return

    # Deduplication: track (worker_id, timestamp) to prevent double-credit
    _seen_metrics = {}  # {(worker_id, timestamp): True}
    _SEEN_MAX = 10000

    while True:
        try:
            active_dht = _dht or DHT
            active_jid = get_active_job_id_fn() if get_active_job_id_fn else None

            if active_jid and active_dht and not isinstance(active_dht, MockDHT):
                workers = db.get_all_workers()
                for w in workers:
                    wid = w['worker_id']
                    pub_key = w['public_key']
                    key = f"job_{active_jid}_metrics_{wid}"
                    entry = active_dht.get(key, latest=True)
                    if entry and entry.value:
                        try:
                            data = json.loads(entry.value)
                            sig = data['signature']
                            payload = data['payload']
                            payload_str = json.dumps(payload, sort_keys=True)
                            ts = payload.get('timestamp', 0)

                            # Deduplication check
                            dedup_key = (wid, ts)
                            if dedup_key in _seen_metrics:
                                continue
                            _seen_metrics[dedup_key] = True
                            if len(_seen_metrics) > _SEEN_MAX:
                                _seen_metrics.clear()

                            key_to_use = pub_key if pub_key else payload.get('public_key')
                            if elysium_crypto.verify_signature(key_to_use, payload_str, sig):
                                if time.time() - ts < 30:
                                    steps = payload.get('steps', 1)
                                    earnings = payload.get('earnings', 0.001)
                                    db.update_worker_credit(wid, steps, earnings, pub_key)
                        except Exception:
                            pass
        except Exception as e:
            logger.warning("Swarm metrics poll error: %s", e)

        time.sleep(interval)
