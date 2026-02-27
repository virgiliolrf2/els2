"""
Continuous Learning Pipeline — Keep Experts Always Up-to-Date

Pipeline that maintains experts in continuous training mode:
  - Ingests new data as it arrives
  - Detects data drift and triggers retraining
  - Incrementally updates experts (never from scratch)
  - Validates improvements before promoting
  - Contributes skill vectors to Knowledge Bank after each cycle
"""

import time
import logging
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List
from collections import defaultdict

logger = logging.getLogger("services.continuous_learning")


@dataclass
class DataBuffer:
    """Buffer for accumulating training data for an expert."""
    expert_id: str
    samples: List[Any] = field(default_factory=list)
    max_size: int = 10000
    created_at: float = field(default_factory=time.time)
    last_drain: float = 0.0

    @property
    def size(self) -> int:
        return len(self.samples)

    @property
    def is_full(self) -> bool:
        return len(self.samples) >= self.max_size

    def add(self, sample: Any):
        if len(self.samples) < self.max_size:
            self.samples.append(sample)
        else:
            # Reservoir sampling: randomly replace an existing sample
            import random
            idx = random.randint(0, len(self.samples))
            if idx < len(self.samples):
                self.samples[idx] = sample

    def drain(self) -> List[Any]:
        """Return all samples and clear the buffer."""
        samples = self.samples
        self.samples = []
        self.last_drain = time.time()
        return samples


@dataclass
class ContinuousLearningConfig:
    """Configuration for continuous learning pipeline."""
    min_samples_to_retrain: int = 100
    retrain_cooldown_hours: float = 1.0
    validation_split: float = 0.1
    improvement_threshold: float = 0.01  # 1% loss improvement required
    max_incremental_epochs: int = 3
    drift_detection_enabled: bool = True
    drift_threshold: float = 0.1
    auto_contribute_to_kb: bool = True
    buffer_max_size: int = 10000


class ContinuousLearningPipeline:
    """
    Orchestrates continuous training for swarm experts.

    Lifecycle for each expert:
    1. Data arrives → buffered per-expert
    2. Buffer reaches threshold → trigger incremental training
    3. Train on new data (few epochs, from current weights)
    4. Validate: improved? → promote new version
    5. Contribute skill vector to Knowledge Bank
    """

    def __init__(
        self,
        swarm_orchestrator=None,
        knowledge_bank=None,
        config: Optional[ContinuousLearningConfig] = None,
    ):
        self.swarm = swarm_orchestrator
        self.knowledge_bank = knowledge_bank
        self.config = config or ContinuousLearningConfig()
        self._buffers: Dict[str, DataBuffer] = {}
        self._retrain_history: List[Dict[str, Any]] = []
        self._drift_stats: Dict[str, List[float]] = defaultdict(list)

    def get_or_create_buffer(self, expert_id: str) -> DataBuffer:
        if expert_id not in self._buffers:
            self._buffers[expert_id] = DataBuffer(
                expert_id=expert_id,
                max_size=self.config.buffer_max_size,
            )
        return self._buffers[expert_id]

    def ingest_data(self, data: Any, domain_tags: List[str]):
        """
        Route incoming data to appropriate expert buffers.
        """
        if not self.swarm:
            return

        for tag in domain_tags:
            experts = self.swarm.registry.get_by_domain(tag)
            for expert in experts:
                buf = self.get_or_create_buffer(expert.expert_id)
                buf.add(data)

    def should_retrain(self, expert_id: str) -> Dict[str, Any]:
        """
        Decide if an expert needs retraining.

        Returns dict with 'should_retrain': bool and reason.
        """
        buf = self._buffers.get(expert_id)
        if not buf or buf.size < self.config.min_samples_to_retrain:
            return {'should_retrain': False, 'reason': 'insufficient_data', 'buffer_size': buf.size if buf else 0}

        # Cooldown check
        if buf.last_drain > 0:
            hours_since = (time.time() - buf.last_drain) / 3600
            if hours_since < self.config.retrain_cooldown_hours:
                return {
                    'should_retrain': False,
                    'reason': 'cooldown',
                    'hours_remaining': round(self.config.retrain_cooldown_hours - hours_since, 2),
                }

        # Data drift check
        if self.config.drift_detection_enabled:
            drift = self._check_drift(expert_id)
            if drift > self.config.drift_threshold:
                return {
                    'should_retrain': True,
                    'reason': 'data_drift',
                    'drift_score': round(drift, 4),
                    'buffer_size': buf.size,
                }

        return {
            'should_retrain': True,
            'reason': 'buffer_full',
            'buffer_size': buf.size,
        }

    def _check_drift(self, expert_id: str) -> float:
        """
        Simple data drift detection based on feature distribution changes.
        Returns drift score in [0, 1]. Higher = more drift.
        """
        stats = self._drift_stats.get(expert_id, [])
        if len(stats) < 2:
            return 0.0

        # Compare recent vs historical distribution
        recent = stats[-10:]
        historical = stats[:-10] if len(stats) > 10 else stats[:len(stats)//2]

        if not historical or not recent:
            return 0.0

        import numpy as np
        recent_mean = np.mean(recent)
        hist_mean = np.mean(historical)
        hist_std = np.std(historical) + 1e-8

        # Z-score drift metric
        drift = abs(recent_mean - hist_mean) / hist_std
        return min(1.0, drift / 3.0)  # Normalize: 3 sigma → drift=1.0

    def record_loss(self, expert_id: str, loss: float):
        """Record training loss for drift detection."""
        self._drift_stats[expert_id].append(loss)
        if len(self._drift_stats[expert_id]) > 1000:
            self._drift_stats[expert_id] = self._drift_stats[expert_id][-500:]

    def prepare_retrain_job(self, expert_id: str) -> Optional[Dict[str, Any]]:
        """
        Prepare a retraining job for an expert.

        Returns job config dict or None if not ready.
        """
        check = self.should_retrain(expert_id)
        if not check['should_retrain']:
            return None

        buf = self._buffers.get(expert_id)
        if not buf:
            return None

        expert = self.swarm.registry.get(expert_id) if self.swarm else None
        if not expert:
            return None

        # Drain buffer
        samples = buf.drain()

        # Split validation
        val_size = max(1, int(len(samples) * self.config.validation_split))
        train_data = samples[val_size:]
        val_data = samples[:val_size]

        job_config = {
            'expert_id': expert_id,
            'domain': expert.domain,
            'base_model': expert.base_model,
            'model_registry_id': expert.model_registry_id,
            'train_data': train_data,
            'val_data': val_data,
            'max_epochs': self.config.max_incremental_epochs,
            'incremental': True,
            'current_version': expert.version,
            'improvement_threshold': self.config.improvement_threshold,
            'reason': check['reason'],
        }

        logger.info(
            f"[CL] Prepared retrain for expert {expert_id} "
            f"({expert.domain}): {len(train_data)} samples, "
            f"reason={check['reason']}"
        )

        return job_config

    def finalize_retrain(
        self,
        expert_id: str,
        new_loss: float,
        old_loss: float,
        job_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Finalize a retraining cycle: validate improvement and promote.
        """
        improvement = (old_loss - new_loss) / max(old_loss, 1e-8)
        accepted = improvement >= self.config.improvement_threshold

        result = {
            'expert_id': expert_id,
            'old_loss': old_loss,
            'new_loss': new_loss,
            'improvement': round(improvement, 4),
            'accepted': accepted,
        }

        if accepted and self.swarm:
            expert = self.swarm.registry.get(expert_id)
            if expert:
                expert.version += 1
                expert.last_trained = time.time()
                expert.quality_score = min(1.0, 1.0 - new_loss)
                result['new_version'] = expert.version

                logger.info(
                    f"[CL] Expert {expert_id} promoted to v{expert.version} "
                    f"(improvement: {improvement:.2%})"
                )
        elif not accepted:
            logger.info(
                f"[CL] Expert {expert_id} retrain rejected "
                f"(improvement {improvement:.2%} < threshold {self.config.improvement_threshold:.2%})"
            )

        self._retrain_history.append({
            **result,
            'timestamp': time.time(),
        })
        if len(self._retrain_history) > 1000:
            self._retrain_history = self._retrain_history[-500:]

        return result

    def get_pipeline_stats(self) -> Dict[str, Any]:
        """Get continuous learning pipeline statistics."""
        buffer_stats = {
            eid: buf.size for eid, buf in self._buffers.items()
        }

        total_retrains = len(self._retrain_history)
        accepted = sum(1 for r in self._retrain_history if r.get('accepted'))

        return {
            'buffers': buffer_stats,
            'total_retrains': total_retrains,
            'accepted_retrains': accepted,
            'acceptance_rate': round(accepted / max(total_retrains, 1), 3),
            'drift_tracking': {
                eid: len(losses) for eid, losses in self._drift_stats.items()
            },
            'recent_retrains': self._retrain_history[-5:],
        }
