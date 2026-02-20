"""
Elysium Geo - Geographic Detection & Region Routing
Provides location detection for workers to enable hierarchical aggregation.
"""

import requests
import json
import time
from functools import lru_cache
from typing import Optional, Dict, List, Tuple

# --- CONFIGURATION ---
GEOIP_API_URL = "http://ip-api.com/json/{ip}?fields=status,country,countryCode,region,regionName,city"
CACHE_TTL = 3600  # 1 hour cache for IP lookups

# In-memory cache with TTL
_geo_cache: Dict[str, Tuple[dict, float]] = {}


def detect_location(ip_address: str) -> Dict[str, str]:
    """
    Detect geographic location from IP address.
    
    Returns:
        dict with keys: country, country_code, state, state_code, city
        Returns default GLOBAL location on error.
    """
    # Check cache first
    if ip_address in _geo_cache:
        cached, timestamp = _geo_cache[ip_address]
        if time.time() - timestamp < CACHE_TTL:
            return cached
    
    # Local/private IPs
    if ip_address.startswith(("127.", "192.168.", "10.", "172.")):
        result = {
            "country": "Local",
            "country_code": "LOCAL",
            "state": "Local",
            "state_code": "LOCAL",
            "city": "Localhost"
        }
        _geo_cache[ip_address] = (result, time.time())
        return result
    
    try:
        response = requests.get(
            GEOIP_API_URL.format(ip=ip_address),
            timeout=3
        )
        data = response.json()
        
        if data.get("status") == "success":
            result = {
                "country": data.get("country", "Unknown"),
                "country_code": data.get("countryCode", "XX"),
                "state": data.get("regionName", "Unknown"),
                "state_code": data.get("region", "XX"),
                "city": data.get("city", "Unknown")
            }
            _geo_cache[ip_address] = (result, time.time())
            return result
    except Exception:
        pass
    
    # Default fallback
    return {
        "country": "Global",
        "country_code": "GLOBAL",
        "state": "Unknown",
        "state_code": "XX",
        "city": "Unknown"
    }


def get_region_hierarchy(location: Dict[str, str]) -> List[str]:
    """
    Get hierarchical region keys from location.
    
    Returns list from most specific to most general:
    ["BR-SP-Campinas", "BR-SP", "BR", "GLOBAL"]
    """
    country_code = location.get("country_code", "GLOBAL")
    state_code = location.get("state_code", "XX")
    city = location.get("city", "Unknown").replace(" ", "_")
    
    if country_code in ("LOCAL", "GLOBAL"):
        return ["GLOBAL"]
    
    return [
        f"{country_code}-{state_code}-{city}",  # Most specific: BR-SP-Campinas
        f"{country_code}-{state_code}",          # State level: BR-SP
        country_code,                            # Country level: BR
        "GLOBAL"                                 # Global fallback
    ]


def get_region_key(ip_address: str, level: str = "STATE") -> str:
    """
    Get region key at specified level for an IP.
    
    Args:
        ip_address: IP to lookup
        level: "CITY", "STATE", "COUNTRY", or "GLOBAL"
    
    Returns:
        Region key string (e.g., "BR-SP" for STATE level)
    """
    location = detect_location(ip_address)
    hierarchy = get_region_hierarchy(location)
    
    level_map = {
        "CITY": 0,
        "STATE": 1,
        "COUNTRY": 2,
        "GLOBAL": 3
    }
    
    idx = level_map.get(level, 1)
    if idx < len(hierarchy):
        return hierarchy[idx]
    return "GLOBAL"


def find_best_coordinator_region(worker_region: str, available_regions: List[str]) -> Optional[str]:
    """
    Find the best matching coordinator region for a worker.
    
    Tries to match most specific region first, then falls back to parent regions.
    
    Args:
        worker_region: Worker's full region key (e.g., "BR-SP-Campinas")
        available_regions: List of coordinator region keys
    
    Returns:
        Best matching coordinator region, or None if no match
    """
    # Parse worker region into hierarchy
    parts = worker_region.split("-")
    
    # Try from most specific to least specific
    for i in range(len(parts), 0, -1):
        candidate = "-".join(parts[:i])
        if candidate in available_regions:
            return candidate
    
    # No regional match, check for GLOBAL
    if "GLOBAL" in available_regions:
        return "GLOBAL"
    
    return None


class RegionTopology:
    """
    Manages the hierarchical topology of coordinators.
    Thread-safe registry of coordinators and their regions.
    """
    
    def __init__(self):
        self.coordinators: Dict[str, Dict] = {}  # {region_key: coordinator_info}
        self._lock = None  # Will use threading.Lock() when needed
    
    def register_coordinator(self, region_key: str, worker_id: str, url: str, level: str = "STATE"):
        """Register a worker as coordinator for a region."""
        self.coordinators[region_key] = {
            "worker_id": worker_id,
            "url": url,
            "level": level,
            "registered_at": time.time(),
            "last_seen": time.time()
        }
    
    def unregister_coordinator(self, region_key: str):
        """Remove a coordinator."""
        self.coordinators.pop(region_key, None)
    
    def get_coordinator(self, region_key: str) -> Optional[Dict]:
        """Get coordinator info for a specific region."""
        coord = self.coordinators.get(region_key)
        if coord and time.time() - coord["last_seen"] < 120:  # 2 min timeout
            return coord
        return None
    
    def find_coordinator_for_worker(self, worker_ip: str) -> Optional[Dict]:
        """Find the best coordinator for a worker based on its IP."""
        location = detect_location(worker_ip)
        hierarchy = get_region_hierarchy(location)
        
        # Try each level of hierarchy
        for region_key in hierarchy[:-1]:  # Exclude GLOBAL (that's the master)
            coord = self.get_coordinator(region_key)
            if coord:
                return coord
        
        return None  # Worker should report directly to master
    
    def update_coordinator_heartbeat(self, region_key: str):
        """Update last_seen timestamp for a coordinator."""
        if region_key in self.coordinators:
            self.coordinators[region_key]["last_seen"] = time.time()
    
    def get_topology(self) -> Dict[str, Dict]:
        """Get full topology for API response."""
        # Filter out stale coordinators
        now = time.time()
        active = {}
        for region, info in self.coordinators.items():
            if now - info["last_seen"] < 120:
                active[region] = {
                    "coordinator_id": info["worker_id"],
                    "url": info["url"],
                    "level": info["level"]
                }
        return active
    
    def find_parent_coordinator(self, region_key: str) -> Optional[Dict]:
        """Find parent coordinator in hierarchy (BR-SP -> BR -> GLOBAL)."""
        parts = region_key.split('-')
        for i in range(len(parts) - 1, 0, -1):
            parent_key = '-'.join(parts[:i])
            coord = self.get_coordinator(parent_key)
            if coord:
                return coord
        return None  # Parent = Master

    def get_parent_region(self, region_key: str) -> Optional[str]:
        """Get parent region for hierarchical routing."""
        parts = region_key.split("-")
        if len(parts) > 1:
            return "-".join(parts[:-1])
        return "GLOBAL" if region_key != "GLOBAL" else None


# Global topology instance
TOPOLOGY = RegionTopology()


# --- UTILITY FUNCTIONS ---

def format_region_display(region_key: str) -> str:
    """Format region key for human display."""
    if region_key == "GLOBAL":
        return "🌍 Global"
    
    parts = region_key.split("-")
    if len(parts) == 1:
        return f"🏳️ {parts[0]}"  # Country
    elif len(parts) == 2:
        return f"📍 {parts[0]}/{parts[1]}"  # State
    else:
        return f"🏙️ {'/'.join(parts)}"  # City


def estimate_latency_bucket(region_a: str, region_b: str) -> str:
    """
    Estimate latency bucket between two regions.
    Returns: "LOW" (<50ms), "MEDIUM" (50-150ms), "HIGH" (>150ms)
    """
    if region_a == region_b:
        return "LOW"
    
    parts_a = region_a.split("-")
    parts_b = region_b.split("-")
    
    # Same country
    if len(parts_a) > 0 and len(parts_b) > 0 and parts_a[0] == parts_b[0]:
        return "MEDIUM"
    
    return "HIGH"
