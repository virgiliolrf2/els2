"""
Energy-Aware Scheduler — Train with the cheapest energy on the planet

Extends the job scheduler to consider energy costs, enabling:
  - Priority for workers with cheap/renewable energy
  - "Follow the sun" migration: jobs move to regions with lowest energy cost
  - Green mode: prefer renewable energy sources
  - Energy arbitrage: train during off-peak hours at each region

A training job can "follow the sun" around the planet, always using
the cheapest energy available, reducing cost by 3-7x vs fixed location.
"""

import time
import logging
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List, Tuple
from datetime import datetime, timezone

logger = logging.getLogger("services.energy_scheduler")


# ---------------------------------------------------------------------------
# Energy Profile
# ---------------------------------------------------------------------------

@dataclass
class EnergyProfile:
    """Energy profile for a worker node."""
    worker_id: str
    current_cost_kwh: float = 0.10  # USD per kWh
    energy_source: str = "grid"  # grid, solar, wind, mixed, nuclear
    timezone: str = "UTC"
    peak_hours: Tuple[int, int] = (18, 22)  # 6pm-10pm local
    off_peak_cost: float = 0.05
    peak_cost: float = 0.20
    carbon_intensity: float = 400.0  # gCO2/kWh
    renewable_fraction: float = 0.0  # 0-1
    gpu_power_watts: float = 350.0
    reported_at: float = 0.0

    @property
    def cost_per_gpu_hour(self) -> float:
        """Compute cost per GPU-hour at current energy rate."""
        return self.current_cost_kwh * self.gpu_power_watts / 1000.0

    @property
    def is_peak(self) -> bool:
        """Check if current time is peak hours for this worker."""
        try:
            from zoneinfo import ZoneInfo
            now = datetime.now(ZoneInfo(self.timezone))
        except (ImportError, Exception):
            now = datetime.now(timezone.utc)
        hour = now.hour
        start, end = self.peak_hours
        if start <= end:
            return start <= hour < end
        return hour >= start or hour < end  # wraps midnight


# ---------------------------------------------------------------------------
# Region energy cost lookup (defaults when workers don't report)
# ---------------------------------------------------------------------------

DEFAULT_ENERGY_COSTS = {
    # Region: (off_peak $/kWh, peak $/kWh, renewable_fraction, carbon_intensity gCO2/kWh)
    "BR": (0.06, 0.12, 0.83, 70),     # Brazil — mostly hydro
    "NO": (0.04, 0.08, 0.98, 20),     # Norway — hydro + wind
    "IS": (0.03, 0.06, 0.99, 10),     # Iceland — geothermal
    "CA": (0.05, 0.10, 0.67, 130),    # Canada
    "FR": (0.07, 0.15, 0.90, 55),     # France — nuclear
    "US": (0.06, 0.15, 0.22, 380),    # USA average
    "DE": (0.10, 0.25, 0.50, 350),    # Germany
    "GB": (0.09, 0.20, 0.43, 230),    # UK
    "JP": (0.12, 0.25, 0.20, 460),    # Japan
    "CN": (0.05, 0.10, 0.30, 560),    # China
    "IN": (0.04, 0.08, 0.20, 700),    # India
    "AU": (0.08, 0.18, 0.32, 530),    # Australia
    "KR": (0.08, 0.15, 0.08, 420),    # South Korea
}


def get_default_energy(region_code: str) -> Tuple[float, float, float, float]:
    """Get default energy costs for a region."""
    code = (region_code or "US").upper()[:2]
    return DEFAULT_ENERGY_COSTS.get(code, (0.10, 0.20, 0.20, 400))


# ---------------------------------------------------------------------------
# Energy-Aware Scheduler
# ---------------------------------------------------------------------------

class EnergyAwareScheduler:
    """
    Extends job scheduling to consider energy costs.

    Workers with cheaper/greener energy get priority for compute tasks.
    Jobs can migrate between workers as energy costs change throughout the day.
    """

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.worker_profiles: Dict[str, EnergyProfile] = {}
        self.energy_history: List[Dict[str, Any]] = []
        self.green_mode = self.config.get("green_mode", False)
        self.cost_optimization = self.config.get("cost_optimization", True)

    def update_profile(self, worker_id: str, energy_data: dict):
        """
        Update a worker's energy profile from heartbeat data.

        energy_data expected keys:
          - cost_kwh: current electricity cost
          - source: energy source type
          - gpu_power_watts: measured GPU power draw
          - timezone: worker's timezone
        """
        region_code = energy_data.get("region", "US")
        defaults = get_default_energy(region_code)

        profile = EnergyProfile(
            worker_id=worker_id,
            current_cost_kwh=energy_data.get("cost_kwh", defaults[0]),
            energy_source=energy_data.get("source", "grid"),
            timezone=energy_data.get("timezone", "UTC"),
            off_peak_cost=energy_data.get("off_peak_cost", defaults[0]),
            peak_cost=energy_data.get("peak_cost", defaults[1]),
            renewable_fraction=energy_data.get("renewable_fraction", defaults[2]),
            carbon_intensity=energy_data.get("carbon_intensity", defaults[3]),
            gpu_power_watts=energy_data.get("gpu_power_watts", 350.0),
            reported_at=time.time(),
        )
        self.worker_profiles[worker_id] = profile

    def compute_effective_cost(self, worker_id: str) -> float:
        """
        Compute effective cost per GPU-hour for a worker.

        Considers:
        1. Current energy cost × GPU power consumption
        2. Green bonus (discount for renewable energy)
        3. Peak penalty (avoid peak hours)
        """
        profile = self.worker_profiles.get(worker_id)
        if not profile:
            return 0.10 * 0.35  # Default: $0.10/kWh × 350W

        base_cost = profile.cost_per_gpu_hour

        # Green bonus: up to 30% discount for renewable energy
        if self.green_mode:
            green_discount = profile.renewable_fraction * 0.3
            base_cost *= (1.0 - green_discount)

        # Peak penalty: 50% surcharge during peak hours
        if profile.is_peak:
            base_cost *= 1.5

        return base_cost

    def rank_workers_by_cost(
        self,
        worker_ids: List[str],
        prefer_green: bool = False,
    ) -> List[Tuple[str, float]]:
        """
        Rank workers by effective cost (cheapest first).

        Returns list of (worker_id, effective_cost) sorted ascending.
        """
        ranked = []
        for wid in worker_ids:
            cost = self.compute_effective_cost(wid)
            if prefer_green:
                profile = self.worker_profiles.get(wid)
                if profile:
                    # Bonus for high renewable fraction
                    cost *= (1.0 - profile.renewable_fraction * 0.2)
            ranked.append((wid, cost))

        ranked.sort(key=lambda x: x[1])
        return ranked

    def select_workers(
        self,
        available_workers: List[str],
        num_needed: int,
        energy_preference: str = "balanced",
    ) -> List[str]:
        """
        Select workers considering energy costs.

        energy_preference:
          - "cheapest": minimize cost above all
          - "greenest": prioritize renewable energy
          - "balanced": balance cost and sustainability
          - "fastest": ignore energy, use all available (original behavior)
        """
        if energy_preference == "fastest" or not self.cost_optimization:
            return available_workers[:num_needed]

        prefer_green = energy_preference in ("greenest", "balanced")
        ranked = self.rank_workers_by_cost(available_workers, prefer_green)

        # For "greenest", re-sort by renewable fraction
        if energy_preference == "greenest":
            ranked.sort(
                key=lambda x: self.worker_profiles.get(x[0], EnergyProfile(x[0])).renewable_fraction,
                reverse=True,
            )

        return [wid for wid, _ in ranked[:num_needed]]

    def should_migrate(
        self,
        current_worker: str,
        available_workers: List[str],
        migration_threshold: float = 0.5,
    ) -> Optional[str]:
        """
        Check if a running job should migrate to a cheaper worker.

        Returns target worker_id if migration is beneficial, None otherwise.
        Only recommends migration if savings exceed threshold (default 50%).
        """
        current_cost = self.compute_effective_cost(current_worker)
        if current_cost <= 0:
            return None

        best_worker = None
        best_cost = current_cost

        for wid in available_workers:
            if wid == current_worker:
                continue
            cost = self.compute_effective_cost(wid)
            if cost < best_cost:
                best_cost = cost
                best_worker = wid

        # Only migrate if savings are significant
        if best_worker and best_cost < current_cost * (1.0 - migration_threshold):
            return best_worker

        return None

    def get_network_energy_stats(self) -> Dict[str, Any]:
        """Get energy statistics across the network."""
        if not self.worker_profiles:
            return {"workers": 0, "message": "No energy data available"}

        costs = [p.cost_per_gpu_hour for p in self.worker_profiles.values()]
        renewables = [p.renewable_fraction for p in self.worker_profiles.values()]
        carbons = [p.carbon_intensity for p in self.worker_profiles.values()]

        # Group by region
        region_stats: Dict[str, List[float]] = {}
        for p in self.worker_profiles.values():
            tz = p.timezone.split("/")[0] if "/" in p.timezone else "Unknown"
            region_stats.setdefault(tz, []).append(p.cost_per_gpu_hour)

        return {
            "workers_reporting": len(self.worker_profiles),
            "avg_cost_gpu_hour": round(sum(costs) / len(costs), 4),
            "min_cost_gpu_hour": round(min(costs), 4),
            "max_cost_gpu_hour": round(max(costs), 4),
            "avg_renewable_fraction": round(sum(renewables) / len(renewables), 2),
            "avg_carbon_intensity": round(sum(carbons) / len(carbons), 1),
            "cheapest_region": min(region_stats.items(), key=lambda x: sum(x[1]) / len(x[1]))[0] if region_stats else "N/A",
            "greenest_workers": [
                p.worker_id for p in sorted(
                    self.worker_profiles.values(),
                    key=lambda p: p.renewable_fraction, reverse=True
                )[:5]
            ],
            "region_breakdown": {
                region: round(sum(costs_list) / len(costs_list), 4)
                for region, costs_list in region_stats.items()
            },
        }

    def estimate_job_cost(
        self,
        gpu_hours: float,
        worker_ids: Optional[List[str]] = None,
        energy_preference: str = "balanced",
    ) -> Dict[str, Any]:
        """Estimate total energy cost for a job."""
        if not worker_ids:
            worker_ids = list(self.worker_profiles.keys())

        if not worker_ids:
            return {"estimated_cost": gpu_hours * 0.035, "source": "default"}

        selected = self.select_workers(worker_ids, min(len(worker_ids), 10), energy_preference)
        costs = [self.compute_effective_cost(wid) for wid in selected]
        avg_cost = sum(costs) / max(len(costs), 1)

        return {
            "estimated_cost": round(gpu_hours * avg_cost, 4),
            "avg_cost_per_gpu_hour": round(avg_cost, 4),
            "workers_selected": len(selected),
            "energy_preference": energy_preference,
        }
