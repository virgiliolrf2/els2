"""
Swarm AGI Architecture — Multi-Expert System with Autonomous Evolution

A network of specialized AI experts that:
  - Self-organize based on demand patterns
  - Train continuously 24/7 (not batch-mode)
  - Automatically spawn new experts when demand appears
  - Retire underperforming experts
  - Route queries to the best expert(s) for each task

This mirrors biological intelligence: modular, specialized, parallel,
and continuously adapting — not a single monolithic model.
"""

import time
import hashlib
import logging
import threading
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List, Tuple
from enum import Enum

logger = logging.getLogger("services.swarm_agi")


class ExpertStatus(Enum):
    INITIALIZING = "initializing"
    TRAINING = "training"
    READY = "ready"
    STALE = "stale"
    RETIRED = "retired"


@dataclass
class Expert:
    """A specialized model that's part of the swarm."""
    expert_id: str
    domain: str
    base_model: str
    model_registry_id: str = ""
    quality_score: float = 0.0
    specialization_score: float = 0.0
    status: ExpertStatus = ExpertStatus.INITIALIZING
    version: int = 1
    training_hours_total: float = 0.0
    assigned_workers: List[str] = field(default_factory=list)
    config: Dict[str, Any] = field(default_factory=dict)
    last_trained: float = 0.0
    created_at: float = 0.0
    query_count: int = 0
    avg_latency_ms: float = 0.0

    def to_dict(self) -> dict:
        return {
            'expert_id': self.expert_id,
            'domain': self.domain,
            'base_model': self.base_model,
            'model_registry_id': self.model_registry_id,
            'quality_score': self.quality_score,
            'specialization_score': self.specialization_score,
            'status': self.status.value,
            'version': self.version,
            'training_hours_total': self.training_hours_total,
            'assigned_workers': self.assigned_workers,
            'last_trained': self.last_trained,
            'created_at': self.created_at,
            'query_count': self.query_count,
        }


# ---------------------------------------------------------------------------
# Expert Registry
# ---------------------------------------------------------------------------

class ExpertRegistry:
    """Manages the lifecycle of experts in the swarm."""

    def __init__(self):
        self._experts: Dict[str, Expert] = {}
        self._lock = threading.Lock()

    def register(
        self,
        domain: str,
        base_model: str,
        config: Optional[Dict] = None,
        initial_job_id: Optional[str] = None,
    ) -> Expert:
        """Create and register a new expert."""
        expert_id = hashlib.sha256(
            f"{domain}-{base_model}-{time.time()}".encode()
        ).hexdigest()[:12]

        expert = Expert(
            expert_id=expert_id,
            domain=domain,
            base_model=base_model,
            config=config or {},
            created_at=time.time(),
        )

        if initial_job_id:
            expert.model_registry_id = initial_job_id
            expert.status = ExpertStatus.READY

        with self._lock:
            self._experts[expert_id] = expert

        logger.info(f"[Swarm] Registered expert {expert_id}: domain={domain}, model={base_model}")
        return expert

    def get(self, expert_id: str) -> Optional[Expert]:
        return self._experts.get(expert_id)

    def get_by_domain(self, domain: str) -> List[Expert]:
        """Get all active experts for a domain."""
        return [
            e for e in self._experts.values()
            if e.domain == domain and e.status in (ExpertStatus.READY, ExpertStatus.TRAINING)
        ]

    def get_active(self) -> List[Expert]:
        """Get all ready experts."""
        return [e for e in self._experts.values() if e.status == ExpertStatus.READY]

    def get_all(self) -> List[Expert]:
        return list(self._experts.values())

    def update_status(self, expert_id: str, status: ExpertStatus):
        if expert_id in self._experts:
            self._experts[expert_id].status = status

    def update_quality(self, expert_id: str, quality_score: float, specialization_score: float = 0.0):
        if expert_id in self._experts:
            self._experts[expert_id].quality_score = quality_score
            if specialization_score > 0:
                self._experts[expert_id].specialization_score = specialization_score

    def retire(self, expert_id: str, reason: str = ""):
        """Mark an expert as retired."""
        if expert_id in self._experts:
            self._experts[expert_id].status = ExpertStatus.RETIRED
            logger.info(f"[Swarm] Retired expert {expert_id}: {reason}")

    def assign_workers(self, expert_id: str, worker_ids: List[str]):
        if expert_id in self._experts:
            self._experts[expert_id].assigned_workers = worker_ids

    def record_query(self, expert_id: str, latency_ms: float):
        """Record that an expert was queried."""
        if expert_id in self._experts:
            e = self._experts[expert_id]
            e.query_count += 1
            # Exponential moving average of latency
            e.avg_latency_ms = 0.9 * e.avg_latency_ms + 0.1 * latency_ms

    def get_stats(self) -> Dict[str, Any]:
        experts = self._experts.values()
        status_counts = {}
        for e in experts:
            status_counts[e.status.value] = status_counts.get(e.status.value, 0) + 1

        domains = set(e.domain for e in experts)
        return {
            'total_experts': len(self._experts),
            'status_breakdown': status_counts,
            'domains': sorted(domains),
            'total_queries': sum(e.query_count for e in experts),
            'avg_quality': (
                sum(e.quality_score for e in experts) / max(len(self._experts), 1)
            ),
        }


# ---------------------------------------------------------------------------
# Swarm Orchestrator
# ---------------------------------------------------------------------------

class SwarmOrchestrator:
    """
    Manages the swarm as a whole: demand analysis, expert spawning,
    worker rebalancing, and continuous training.
    """

    def __init__(
        self,
        registry: ExpertRegistry,
        knowledge_bank=None,
        config: Optional[Dict[str, Any]] = None,
    ):
        self.registry = registry
        self.knowledge_bank = knowledge_bank
        self.config = config or {}
        self._demand_buffer: Dict[str, int] = {}  # domain → request count
        self._demand_window: float = 3600.0  # 1 hour window
        self._last_rebalance: float = 0.0
        self.auto_spawn_threshold = self.config.get('auto_spawn_threshold', 10)
        self.stale_threshold_hours = self.config.get('stale_threshold_hours', 24)
        self.min_workers_per_expert = self.config.get('min_workers_per_expert', 1)

    def record_demand(self, domain: str):
        """Record a request for a specific domain."""
        self._demand_buffer[domain] = self._demand_buffer.get(domain, 0) + 1

    def analyze_demand(self) -> Dict[str, Any]:
        """
        Analyze recent requests to identify:
        1. High-demand domains needing more workers
        2. Domains without an expert (need new expert)
        3. Under-utilized experts (can free workers)
        4. Stale experts (need retraining)
        """
        analysis = {
            'unserved_domains': [],
            'high_demand': [],
            'underutilized': [],
            'stale_experts': [],
        }

        # Find unserved domains
        active_domains = set(e.domain for e in self.registry.get_active())
        for domain, count in self._demand_buffer.items():
            if domain not in active_domains:
                analysis['unserved_domains'].append({
                    'domain': domain,
                    'request_count': count,
                })
            elif count > self.auto_spawn_threshold:
                analysis['high_demand'].append({
                    'domain': domain,
                    'request_count': count,
                })

        # Find underutilized experts
        for expert in self.registry.get_active():
            if expert.query_count == 0 and expert.domain not in self._demand_buffer:
                analysis['underutilized'].append(expert.to_dict())

        # Find stale experts
        now = time.time()
        for expert in self.registry.get_active():
            hours_since_train = (now - expert.last_trained) / 3600 if expert.last_trained else float('inf')
            if hours_since_train > self.stale_threshold_hours:
                analysis['stale_experts'].append({
                    'expert_id': expert.expert_id,
                    'domain': expert.domain,
                    'hours_since_train': round(hours_since_train, 1),
                })

        return analysis

    def auto_spawn_expert(
        self,
        domain: str,
        base_model: str = "meta-llama/Llama-3-8B",
    ) -> Optional[Expert]:
        """
        Automatically create a new expert for a domain.

        If Knowledge Bank is available, initializes from relevant skill vectors.
        """
        # Check if expert already exists for this domain
        existing = self.registry.get_by_domain(domain)
        if existing:
            logger.info(f"[Swarm] Expert for {domain} already exists")
            return existing[0]

        # Register new expert
        expert = self.registry.register(
            domain=domain,
            base_model=base_model,
            config={
                'auto_spawned': True,
                'spawn_reason': f"demand={self._demand_buffer.get(domain, 0)}",
            },
        )

        # Initialize from Knowledge Bank if available
        if self.knowledge_bank:
            skills = self.knowledge_bank.find_relevant_skills(
                query_tags=[domain],
                base_model=base_model,
                top_k=3,
            )
            if skills:
                expert.config['initialized_from_kb'] = True
                expert.config['skill_vectors'] = [sv.vector_id for sv, _ in skills]
                logger.info(
                    f"[Swarm] Expert {expert.expert_id} initialized from "
                    f"{len(skills)} Knowledge Bank vectors"
                )

        return expert

    def rebalance_workers(
        self,
        available_workers: List[str],
    ) -> Dict[str, List[str]]:
        """
        Redistribute workers among experts based on demand and quality.

        Returns: {expert_id: [worker_ids]}
        """
        active_experts = self.registry.get_active()
        if not active_experts or not available_workers:
            return {}

        # Score each expert: demand × quality
        scores = {}
        for e in active_experts:
            demand = self._demand_buffer.get(e.domain, 1)
            scores[e.expert_id] = demand * (1.0 + e.quality_score)

        total_score = sum(scores.values())
        if total_score <= 0:
            total_score = len(active_experts)

        # Allocate workers proportionally to score
        assignment: Dict[str, List[str]] = {}
        worker_idx = 0
        for e in active_experts:
            fraction = scores.get(e.expert_id, 1) / total_score
            n_workers = max(
                self.min_workers_per_expert,
                int(len(available_workers) * fraction),
            )
            assigned = available_workers[worker_idx:worker_idx + n_workers]
            assignment[e.expert_id] = assigned
            self.registry.assign_workers(e.expert_id, assigned)
            worker_idx += n_workers

        # Any remaining workers go to highest-scoring expert
        if worker_idx < len(available_workers):
            best_id = max(scores, key=scores.get)
            assignment[best_id].extend(available_workers[worker_idx:])
            self.registry.assign_workers(best_id, assignment[best_id])

        self._last_rebalance = time.time()
        self._demand_buffer.clear()

        return assignment

    def check_and_retire(self) -> List[str]:
        """Check for experts that should be retired."""
        retired = []
        for expert in self.registry.get_all():
            if expert.status == ExpertStatus.RETIRED:
                continue

            # Retire if quality is very low and not improving
            if expert.quality_score < 0.1 and expert.version > 3:
                self.registry.retire(expert.expert_id, "low quality after multiple versions")
                retired.append(expert.expert_id)

            # Retire if zero queries for a long time
            if (expert.query_count == 0 and
                time.time() - expert.created_at > 7 * 24 * 3600):  # 7 days
                self.registry.retire(expert.expert_id, "no queries in 7 days")
                retired.append(expert.expert_id)

        return retired

    def get_stats(self) -> Dict[str, Any]:
        """Get overall swarm statistics."""
        registry_stats = self.registry.get_stats()
        return {
            **registry_stats,
            'demand_buffer': dict(self._demand_buffer),
            'last_rebalance': self._last_rebalance,
            'config': self.config,
        }
