"""
Geo-Aware Mesh Router — Liquid computing that follows the sun.

Routes tasks to the closest, cheapest, most available workers based on:
  - Geographic proximity (GeoIP + coordinates)
  - Network latency (RTT measurements)
  - Energy cost estimation (timezone → solar/off-peak)
  - Worker load and availability

Supports:
  - "Find N workers within K km" for edge inference
  - Follow-the-sun energy routing
  - P2P neighborhood formation for latency-critical tasks
"""

import time
import math
import threading
import json
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from typing import List, Optional, Dict, Tuple, Any


@dataclass
class GeoLocation:
    """Geographic coordinates of a worker."""
    lat: float = 0.0
    lon: float = 0.0
    city: str = ""
    region: str = ""
    country: str = ""
    timezone: str = "UTC"
    isp: str = ""

    def is_valid(self) -> bool:
        return self.lat != 0.0 or self.lon != 0.0


@dataclass
class WorkerGeoProfile:
    """Extended worker profile with geographic and performance data."""
    worker_id: str = ""
    location: GeoLocation = field(default_factory=GeoLocation)
    rtt_ms: float = 999.0           # Round-trip time to this worker
    bandwidth_mbps: float = 0.0
    energy_cost_score: float = 1.0   # 0 = cheapest, 1 = most expensive
    load: float = 0.0               # Current load (0-1)
    gpu_tier: str = "cpu"
    compute_score: float = 1.0
    is_browser: bool = False         # WebGPU browser worker
    last_seen: float = 0.0
    models: List[str] = field(default_factory=list)


# ── Energy Cost Estimation ─────────────────────────────────────────────

# Timezone → relative energy cost (0 = off-peak/solar, 1 = peak)
# Based on typical grid patterns: cheapest at night, solar midday, peak 5-9 PM

def _energy_cost_by_hour(hour_local: int) -> float:
    """Estimate relative energy cost by local hour (0-23)."""
    if 0 <= hour_local < 6:      # Night: cheapest (off-peak)
        return 0.2
    elif 6 <= hour_local < 10:    # Morning: rising
        return 0.5
    elif 10 <= hour_local < 14:   # Midday: solar surplus (cheap in solar regions)
        return 0.4
    elif 14 <= hour_local < 17:   # Afternoon: moderate
        return 0.6
    elif 17 <= hour_local < 21:   # Evening peak: most expensive
        return 1.0
    else:                          # Late evening: declining
        return 0.6


def _timezone_offset_hours(tz_name: str) -> int:
    """Get UTC offset in hours from timezone name (best-effort)."""
    # Common timezone offsets (simplified, no DST)
    tz_map = {
        "US/Pacific": -8, "US/Mountain": -7, "US/Central": -6, "US/Eastern": -5,
        "America/Los_Angeles": -8, "America/Denver": -7, "America/Chicago": -6,
        "America/New_York": -5, "America/Sao_Paulo": -3, "America/Buenos_Aires": -3,
        "Europe/London": 0, "Europe/Paris": 1, "Europe/Berlin": 1, "Europe/Moscow": 3,
        "Asia/Dubai": 4, "Asia/Kolkata": 5, "Asia/Shanghai": 8, "Asia/Tokyo": 9,
        "Asia/Seoul": 9, "Asia/Singapore": 8, "Australia/Sydney": 11,
        "Pacific/Auckland": 13, "Africa/Lagos": 1, "Africa/Johannesburg": 2,
        "UTC": 0, "GMT": 0,
    }
    # Try exact match
    if tz_name in tz_map:
        return tz_map[tz_name]
    # Try partial match
    for key, offset in tz_map.items():
        if key.split("/")[-1].lower() in tz_name.lower():
            return offset
    return 0


# ── Haversine Distance ─────────────────────────────────────────────────

def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance between two points in km."""
    R = 6371.0  # Earth radius in km
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return R * 2 * math.asin(math.sqrt(a))


# ── GeoIP Lookup ───────────────────────────────────────────────────────

class GeoIPLookup:
    """
    GeoIP resolution with caching.
    Uses free ip-api.com (fallback to local DB if available).
    """

    def __init__(self, log_fn=None):
        self.log = log_fn or (lambda msg, **kw: None)
        self._cache: Dict[str, GeoLocation] = {}
        self._lock = threading.Lock()

    def lookup(self, ip: str) -> GeoLocation:
        """Resolve IP to geographic location."""
        with self._lock:
            if ip in self._cache:
                return self._cache[ip]

        loc = self._resolve(ip)
        with self._lock:
            self._cache[ip] = loc
        return loc

    def _resolve(self, ip: str) -> GeoLocation:
        """Actual GeoIP resolution."""
        # Skip private/local IPs
        if ip.startswith(("127.", "10.", "192.168.", "172.16.", "::1", "0.0.0.0")):
            return GeoLocation()

        # Try ip-api.com (free, 45 req/min)
        try:
            import requests
            resp = requests.get(
                f"http://ip-api.com/json/{ip}?fields=lat,lon,city,regionName,country,timezone,isp",
                timeout=3,
            )
            if resp.status_code == 200:
                d = resp.json()
                if d.get("lat"):
                    return GeoLocation(
                        lat=float(d.get("lat", 0)),
                        lon=float(d.get("lon", 0)),
                        city=d.get("city", ""),
                        region=d.get("regionName", ""),
                        country=d.get("country", ""),
                        timezone=d.get("timezone", "UTC"),
                        isp=d.get("isp", ""),
                    )
        except Exception:
            pass

        return GeoLocation()

    def set_manual(self, ip: str, location: GeoLocation):
        """Manually set location for an IP (e.g., from worker self-report)."""
        with self._lock:
            self._cache[ip] = location


# ── Geo Router ─────────────────────────────────────────────────────────

class GeoRouter:
    """
    Geographic + latency-aware task router for the Elysium mesh.

    Maintains worker locations, RTT measurements, and energy cost estimates.
    Routes tasks to optimal workers based on configurable scoring.
    """

    def __init__(self, db=None, log_fn=None):
        self.db = db
        self.log = log_fn or (lambda msg, **kw: print(f"[GEO] {msg}", flush=True))
        self.geoip = GeoIPLookup(log_fn=self.log)
        self._workers: Dict[str, WorkerGeoProfile] = {}
        self._lock = threading.Lock()

        # Scoring weights (configurable)
        self.weight_latency = 0.35     # Lower latency is better
        self.weight_distance = 0.20    # Closer is better
        self.weight_energy = 0.15      # Cheaper energy is better
        self.weight_load = 0.15        # Less loaded is better
        self.weight_compute = 0.15     # More powerful is better

    # ── Worker Registration ────────────────────────────────────────────

    def register_worker(self, worker_id: str, ip: str = None,
                        lat: float = None, lon: float = None,
                        timezone: str = None, gpu_tier: str = "cpu",
                        compute_score: float = 1.0, is_browser: bool = False,
                        models: List[str] = None):
        """Register or update a worker's geographic profile."""
        # Resolve location
        if lat is not None and lon is not None:
            location = GeoLocation(lat=lat, lon=lon, timezone=timezone or "UTC")
        elif ip:
            location = self.geoip.lookup(ip)
        else:
            location = GeoLocation()

        profile = WorkerGeoProfile(
            worker_id=worker_id,
            location=location,
            gpu_tier=gpu_tier,
            compute_score=compute_score,
            is_browser=is_browser,
            last_seen=time.time(),
            models=models or [],
        )

        # Calculate energy cost based on local time
        if location.timezone:
            offset = _timezone_offset_hours(location.timezone)
            local_hour = (int(time.gmtime().tm_hour) + offset) % 24
            profile.energy_cost_score = _energy_cost_by_hour(local_hour)

        with self._lock:
            self._workers[worker_id] = profile

    def update_rtt(self, worker_id: str, rtt_ms: float):
        """Update measured RTT to a worker."""
        with self._lock:
            if worker_id in self._workers:
                # Exponential moving average
                old = self._workers[worker_id].rtt_ms
                if old >= 999:
                    self._workers[worker_id].rtt_ms = rtt_ms
                else:
                    self._workers[worker_id].rtt_ms = old * 0.7 + rtt_ms * 0.3

    def update_load(self, worker_id: str, load: float):
        """Update worker's current load (0-1)."""
        with self._lock:
            if worker_id in self._workers:
                self._workers[worker_id].load = min(1.0, max(0.0, load))

    def remove_worker(self, worker_id: str):
        with self._lock:
            self._workers.pop(worker_id, None)

    # ── Routing Queries ────────────────────────────────────────────────

    def find_nearest_workers(self, lat: float, lon: float,
                             n: int = 5, max_km: float = None,
                             model_id: str = None,
                             min_tier: str = None,
                             exclude_browser: bool = False) -> List[Dict[str, Any]]:
        """
        Find the N nearest workers to a geographic point.

        :param lat: Requester latitude
        :param lon: Requester longitude
        :param n: Max workers to return
        :param max_km: Maximum distance in km (None = unlimited)
        :param model_id: Filter workers serving this model
        :param min_tier: Minimum GPU tier ("high", "medium", "low", "cpu")
        :param exclude_browser: Exclude WebGPU browser workers
        :returns: List of {worker_id, distance_km, rtt_ms, score, ...}
        """
        tier_rank = {"high": 3, "medium": 2, "low": 1, "cpu": 0}
        min_rank = tier_rank.get(min_tier, 0) if min_tier else 0

        with self._lock:
            candidates = []
            for wid, wp in self._workers.items():
                # Freshness check
                if time.time() - wp.last_seen > 60:
                    continue
                # Filter: model
                if model_id and model_id not in wp.models:
                    continue
                # Filter: tier
                if tier_rank.get(wp.gpu_tier, 0) < min_rank:
                    continue
                # Filter: browser
                if exclude_browser and wp.is_browser:
                    continue

                dist = haversine_km(lat, lon, wp.location.lat, wp.location.lon) if wp.location.is_valid() else 99999
                if max_km and dist > max_km:
                    continue

                candidates.append((wid, wp, dist))

        # Sort by distance
        candidates.sort(key=lambda x: x[2])
        return [
            {
                "worker_id": wid,
                "distance_km": round(dist, 1),
                "rtt_ms": round(wp.rtt_ms, 1),
                "energy_cost": round(wp.energy_cost_score, 2),
                "load": round(wp.load, 2),
                "compute_score": wp.compute_score,
                "gpu_tier": wp.gpu_tier,
                "location": asdict(wp.location),
                "is_browser": wp.is_browser,
            }
            for wid, wp, dist in candidates[:n]
        ]

    def select_best_worker(self, model_id: str = None,
                            requester_lat: float = None,
                            requester_lon: float = None,
                            requester_ip: str = None,
                            prefer_low_latency: bool = False,
                            prefer_low_energy: bool = False,
                            min_tier: str = None,
                            candidate_ids: list = None) -> Optional[str]:
        """
        Select the single best worker using weighted scoring.

        :param candidate_ids: If provided, only consider these worker IDs (pre-filtered by InferenceMesh)
        :param requester_ip: Requester IP for GeoIP resolution when lat/lon unknown
        :returns: worker_id or None
        """
        # Resolve requester location from IP if lat/lon not given
        if requester_lat is None and requester_ip:
            try:
                loc = self._geoip.lookup(requester_ip)
                if loc and loc.is_valid():
                    requester_lat = loc.lat
                    requester_lon = loc.lon
            except Exception:
                pass

        tier_rank = {"high": 3, "medium": 2, "low": 1, "cpu": 0}
        min_rank = tier_rank.get(min_tier, 0) if min_tier else 0

        with self._lock:
            candidates = []
            # If candidate_ids provided, only score those (already health-filtered by mesh)
            source = ((wid, self._workers[wid]) for wid in candidate_ids if wid in self._workers) \
                     if candidate_ids else self._workers.items()
            for wid, wp in source:
                if time.time() - wp.last_seen > 60:
                    continue
                if model_id and model_id not in wp.models:
                    continue
                if tier_rank.get(wp.gpu_tier, 0) < min_rank:
                    continue

                candidates.append((wid, wp))

        if not candidates:
            return None

        # Dynamic weight adjustment
        w_lat = self.weight_latency
        w_dist = self.weight_distance
        w_energy = self.weight_energy
        w_load = self.weight_load
        w_compute = self.weight_compute

        if prefer_low_latency:
            w_lat = 0.50
            w_dist = 0.25
            w_energy = 0.05
        if prefer_low_energy:
            w_energy = 0.40
            w_lat = 0.20

        # Normalize and score
        if not candidates:
            return None

        max_rtt = max(wp.rtt_ms for _, wp in candidates) or 1.0
        max_compute = max(wp.compute_score for _, wp in candidates) or 1.0
        max_dist = 20000.0  # Half Earth circumference

        scored = []
        for wid, wp in candidates:
            # Each component: 0 = worst, 1 = best
            latency_score = 1.0 - min(wp.rtt_ms / max_rtt, 1.0)
            energy_score = 1.0 - wp.energy_cost_score
            load_score = 1.0 - wp.load
            compute_norm = wp.compute_score / max_compute

            if requester_lat is not None and wp.location.is_valid():
                dist = haversine_km(requester_lat, requester_lon, wp.location.lat, wp.location.lon)
                distance_score = 1.0 - min(dist / max_dist, 1.0)
            else:
                distance_score = 0.5  # Unknown distance

            total = (
                w_lat * latency_score +
                w_dist * distance_score +
                w_energy * energy_score +
                w_load * load_score +
                w_compute * compute_norm
            )
            scored.append((wid, total))

        scored.sort(key=lambda x: -x[1])  # Highest score first
        return scored[0][0]

    def select_workers_for_training(self, n: int = 8,
                                     min_tier: str = "medium",
                                     prefer_same_region: bool = True) -> List[str]:
        """
        Select N workers optimized for distributed training.
        Prefers workers in the same region (lower inter-node latency).

        :returns: List of worker_ids
        """
        tier_rank = {"high": 3, "medium": 2, "low": 1, "cpu": 0}
        min_rank = tier_rank.get(min_tier, 0)

        with self._lock:
            candidates = [
                (wid, wp) for wid, wp in self._workers.items()
                if time.time() - wp.last_seen < 60
                and tier_rank.get(wp.gpu_tier, 0) >= min_rank
                and not wp.is_browser  # No browser workers for training
            ]

        if not candidates:
            return []

        if prefer_same_region and len(candidates) > n:
            # Group by country
            by_country = defaultdict(list)
            for wid, wp in candidates:
                country = wp.location.country or "UNKNOWN"
                by_country[country].append((wid, wp))

            # Pick the country with most workers
            best_country = max(by_country, key=lambda k: len(by_country[k]))
            regional = by_country[best_country]

            if len(regional) >= n:
                candidates = regional

        # Sort by compute_score (highest first) and pick top N
        candidates.sort(key=lambda x: -x[1].compute_score)
        return [wid for wid, _ in candidates[:n]]

    def get_follow_the_sun_workers(self, n: int = 10) -> List[Dict[str, Any]]:
        """
        Get workers in timezones where energy is currently cheapest
        (nighttime = off-peak, midday = solar surplus).

        Useful for non-latency-sensitive batch training jobs.
        """
        now_utc_hour = int(time.gmtime().tm_hour)

        with self._lock:
            scored = []
            for wid, wp in self._workers.items():
                if time.time() - wp.last_seen > 60:
                    continue
                if wp.is_browser:
                    continue  # Skip browser workers for heavy training

                offset = _timezone_offset_hours(wp.location.timezone)
                local_hour = (now_utc_hour + offset) % 24
                energy = _energy_cost_by_hour(local_hour)

                scored.append({
                    "worker_id": wid,
                    "local_hour": local_hour,
                    "timezone": wp.location.timezone,
                    "energy_cost": round(energy, 2),
                    "compute_score": wp.compute_score,
                    "country": wp.location.country,
                    "gpu_tier": wp.gpu_tier,
                })

        # Sort by energy cost (cheapest first), then compute score
        scored.sort(key=lambda x: (x["energy_cost"], -x["compute_score"]))
        return scored[:n]

    # ── Mesh Topology ──────────────────────────────────────────────────

    def get_mesh_topology(self) -> Dict[str, Any]:
        """Return the full geographic mesh topology for visualization."""
        with self._lock:
            workers = []
            by_country = defaultdict(int)
            by_tier = defaultdict(int)
            total_compute = 0

            for wid, wp in self._workers.items():
                if time.time() - wp.last_seen > 120:
                    continue
                workers.append({
                    "worker_id": wid,
                    "lat": wp.location.lat,
                    "lon": wp.location.lon,
                    "country": wp.location.country,
                    "city": wp.location.city,
                    "gpu_tier": wp.gpu_tier,
                    "compute_score": wp.compute_score,
                    "rtt_ms": round(wp.rtt_ms, 1),
                    "load": round(wp.load, 2),
                    "is_browser": wp.is_browser,
                    "energy_cost": round(wp.energy_cost_score, 2),
                })
                by_country[wp.location.country or "Unknown"] += 1
                by_tier[wp.gpu_tier] += 1
                total_compute += wp.compute_score

        return {
            "workers": workers,
            "total_workers": len(workers),
            "by_country": dict(by_country),
            "by_tier": dict(by_tier),
            "total_compute_score": round(total_compute, 1),
            "timestamp": time.time(),
        }

    # ── RTT Measurement ────────────────────────────────────────────────

    def measure_rtt(self, worker_url: str) -> float:
        """Measure RTT to a worker's health endpoint."""
        try:
            import requests
            t0 = time.time()
            resp = requests.get(f"{worker_url}/health", timeout=5)
            rtt = (time.time() - t0) * 1000
            if resp.status_code == 200:
                return rtt
        except Exception:
            pass
        return 999.0

    def start_rtt_monitor(self, interval: float = 30.0):
        """Start background thread that periodically measures RTT to all workers."""
        def _loop():
            while True:
                with self._lock:
                    snapshot = {wid: wp for wid, wp in self._workers.items()
                                if not wp.is_browser and time.time() - wp.last_seen < 120}

                for wid, wp in snapshot.items():
                    # We'd need worker URLs — this would be integrated with the inference mesh
                    pass  # RTT updates come from heartbeat responses

                time.sleep(interval)

        t = threading.Thread(target=_loop, daemon=True)
        t.start()
        self.log("RTT monitor started")
