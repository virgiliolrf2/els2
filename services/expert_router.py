"""
Expert Router — Intelligent Query Routing for the Swarm

Decides which expert(s) should handle each incoming request.
Supports:
  - Single-expert routing (fastest)
  - Cascade routing (consult secondary if primary is uncertain)
  - Multi-expert combination (blend outputs from several experts)

Learns from user feedback to improve routing accuracy over time.
"""

import time
import logging
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List, Tuple
from collections import defaultdict

logger = logging.getLogger("services.expert_router")


@dataclass
class RoutingResult:
    """Result of routing a query to expert(s)."""
    primary_expert_id: str
    primary_confidence: float
    secondary_experts: List[Tuple[str, float]] = field(default_factory=list)
    strategy_used: str = "keyword"
    routing_time_ms: float = 0.0


class ExpertRouter:
    """
    Routes queries to the best expert(s) in the swarm.

    Uses a combination of:
    1. Keyword/domain matching (fast, rule-based)
    2. Historical performance data (learned from feedback)
    3. Confidence-based cascade (consult multiple experts if uncertain)
    """

    def __init__(self, registry, config: Optional[Dict] = None):
        self.registry = registry
        self.config = config or {}
        self.confidence_threshold = self.config.get('confidence_threshold', 0.7)
        self.cascade_enabled = self.config.get('cascade_enabled', True)
        self.max_cascade_depth = self.config.get('max_cascade_depth', 3)

        # Learning from feedback
        self._domain_accuracy: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
        self._domain_counts: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self._routing_log: List[Dict] = []

    def route(
        self,
        query: str,
        domain_hint: Optional[str] = None,
        language: Optional[str] = None,
        task_type: Optional[str] = None,
    ) -> RoutingResult:
        """
        Route a query to the best expert.

        Args:
            query: The user's query text
            domain_hint: Optional explicit domain (e.g., "medical", "code")
            language: Language code (e.g., "pt", "en")
            task_type: Task type (e.g., "qa", "generation", "classification")
        """
        start_time = time.time()
        active_experts = self.registry.get_active()

        if not active_experts:
            return RoutingResult(
                primary_expert_id="",
                primary_confidence=0.0,
                strategy_used="no_experts",
            )

        # Score each expert
        scores: List[Tuple[str, float]] = []
        for expert in active_experts:
            score = self._score_expert(expert, query, domain_hint, language, task_type)
            scores.append((expert.expert_id, score))

        scores.sort(key=lambda x: x[1], reverse=True)

        primary_id, primary_conf = scores[0]

        # Record routing for the primary expert
        self.registry.record_query(
            primary_id,
            (time.time() - start_time) * 1000,
        )

        result = RoutingResult(
            primary_expert_id=primary_id,
            primary_confidence=primary_conf,
            secondary_experts=scores[1:self.max_cascade_depth],
            strategy_used="scored",
            routing_time_ms=round((time.time() - start_time) * 1000, 2),
        )

        # Log routing decision
        self._routing_log.append({
            'timestamp': time.time(),
            'query_hash': hash(query) % 10**8,
            'primary': primary_id,
            'confidence': primary_conf,
            'domain_hint': domain_hint,
        })
        if len(self._routing_log) > 10000:
            self._routing_log = self._routing_log[-5000:]

        return result

    def _score_expert(
        self,
        expert,
        query: str,
        domain_hint: Optional[str],
        language: Optional[str],
        task_type: Optional[str],
    ) -> float:
        """Score how well an expert matches a query."""
        score = 0.0

        # Domain match (strongest signal)
        if domain_hint:
            if expert.domain == domain_hint:
                score += 5.0
            elif domain_hint in expert.domain or expert.domain in domain_hint:
                score += 3.0

        # Keyword matching in query
        domain_keywords = expert.domain.lower().replace('_', ' ').split()
        query_lower = query.lower()
        for keyword in domain_keywords:
            if keyword in query_lower:
                score += 2.0

        # Quality score
        score += expert.quality_score * 2.0

        # Specialization bonus
        score += expert.specialization_score * 1.5

        # Historical accuracy for this domain
        if domain_hint and domain_hint in self._domain_accuracy:
            acc = self._domain_accuracy[domain_hint].get(expert.expert_id, 0.5)
            count = self._domain_counts[domain_hint].get(expert.expert_id, 0)
            # Bayesian: weight historical data more with more observations
            confidence = min(1.0, count / 20.0)
            score += acc * confidence * 3.0

        # Latency penalty (prefer faster experts)
        if expert.avg_latency_ms > 0:
            score -= min(1.0, expert.avg_latency_ms / 5000.0)

        # Normalize to [0, 1]
        return min(1.0, max(0.0, score / 15.0))

    def route_with_cascade(
        self,
        query: str,
        domain_hint: Optional[str] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """
        Cascade routing: if primary expert has low confidence,
        consult secondary experts.
        """
        result = self.route(query, domain_hint, **kwargs)

        if result.primary_confidence >= self.confidence_threshold:
            return {
                'experts': [result.primary_expert_id],
                'confidences': [result.primary_confidence],
                'strategy': 'single',
            }

        # Low confidence → cascade
        experts_to_consult = [result.primary_expert_id]
        confidences = [result.primary_confidence]

        for expert_id, conf in result.secondary_experts:
            experts_to_consult.append(expert_id)
            confidences.append(conf)
            if len(experts_to_consult) >= self.max_cascade_depth:
                break

        return {
            'experts': experts_to_consult,
            'confidences': confidences,
            'strategy': 'cascade',
        }

    def learn_from_feedback(
        self,
        expert_id: str,
        domain: str,
        feedback_score: float,
    ):
        """
        Update routing model based on user feedback.

        feedback_score: 0-1, where 1 = perfect response
        """
        count = self._domain_counts[domain].get(expert_id, 0)
        old_acc = self._domain_accuracy[domain].get(expert_id, 0.5)

        # Exponential moving average
        new_count = count + 1
        alpha = 1.0 / new_count
        new_acc = (1 - alpha) * old_acc + alpha * feedback_score

        self._domain_accuracy[domain][expert_id] = new_acc
        self._domain_counts[domain][expert_id] = new_count

    def get_stats(self) -> Dict[str, Any]:
        return {
            'total_routings': len(self._routing_log),
            'domains_tracked': len(self._domain_accuracy),
            'cascade_enabled': self.cascade_enabled,
            'confidence_threshold': self.confidence_threshold,
            'recent_routings': self._routing_log[-10:],
        }


# ---------------------------------------------------------------------------
# Expert Combiner — blend outputs from multiple experts
# ---------------------------------------------------------------------------

class ExpertCombiner:
    """
    Combines outputs from multiple experts when no single expert is confident.

    Strategies:
      - weighted_average: blend outputs by confidence
      - best_of_n: generate N outputs, pick best
      - chain: experts process sequentially, each refining
    """

    def __init__(self, strategy: str = "weighted_average"):
        self.strategy = strategy

    def combine(
        self,
        outputs: List[Dict[str, Any]],
        confidences: List[float],
    ) -> Dict[str, Any]:
        """Combine outputs from multiple experts."""
        if not outputs:
            return {"error": "no outputs to combine"}

        if len(outputs) == 1:
            return outputs[0]

        if self.strategy == "best_of_n":
            # Pick the output with highest confidence
            best_idx = max(range(len(confidences)), key=lambda i: confidences[i])
            return {
                **outputs[best_idx],
                'combination_strategy': 'best_of_n',
                'selected_index': best_idx,
            }

        elif self.strategy == "weighted_average":
            # For text outputs, pick highest-confidence
            # For numeric outputs, weighted average
            total_conf = sum(confidences)
            if total_conf <= 0:
                total_conf = len(confidences)

            weights = [c / total_conf for c in confidences]
            best_idx = max(range(len(weights)), key=lambda i: weights[i])

            return {
                **outputs[best_idx],
                'combination_strategy': 'weighted_average',
                'num_experts_consulted': len(outputs),
                'weights': [round(w, 3) for w in weights],
            }

        elif self.strategy == "chain":
            # Each expert builds on the previous output
            result = outputs[0]
            for i in range(1, len(outputs)):
                # Merge metadata
                result = {
                    **result,
                    f'expert_{i}_output': outputs[i].get('text', ''),
                    'combination_strategy': 'chain',
                }
            return result

        return outputs[0]
