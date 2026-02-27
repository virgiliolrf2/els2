"""
Hybrid Training Coordinator — Combines Backprop, Evolutionary, and Forward-Forward

Auto-assigns the optimal training algorithm to each worker based on hardware
capabilities, network bandwidth, and reliability. Aggregates updates from
heterogeneous algorithms into unified model updates.

This enables a training swarm where:
  - RTX 4090s run DiLoCo + Backprop (high precision)
  - RTX 3060s run DiLoCo + BitNet Backprop (reduced VRAM)
  - CPUs run Evolutionary Strategies (zero backprop)
  - Unreliable/mobile nodes run Evolutionary (minimal communication)
  - High-bandwidth clusters run Forward-Forward (layer-parallel)
"""

import time
import logging
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List, Tuple
from enum import Enum

import torch
import numpy as np

logger = logging.getLogger("training.hybrid")


class TrainingAlgorithm(Enum):
    DILOCO_BACKPROP = "diloco_backprop"
    DILOCO_BITNET = "diloco_bitnet"
    EVOLUTIONARY = "evolutionary"
    FORWARD_FORWARD = "forward_forward"


@dataclass
class WorkerCapabilities:
    """Hardware and network capabilities of a worker."""
    worker_id: str
    gpu_available: bool = False
    gpu_vram_gb: float = 0.0
    gpu_name: str = ""
    cpu_cores: int = 1
    ram_gb: float = 4.0
    bandwidth_mbps: float = 10.0
    reliability_score: float = 1.0  # 0-1, based on uptime history
    energy_cost_kwh: float = 0.1
    supports_bitnet: bool = True
    supports_backward: bool = True


@dataclass
class HybridTrainingConfig:
    """Configuration for hybrid multi-algorithm training."""
    strategy: str = "auto"
    gpu_vram_threshold_gb: float = 8.0
    bandwidth_threshold_mbps: float = 10.0
    reliability_threshold: float = 0.8
    trust_window: int = 10  # generations/steps to evaluate trust
    min_workers_per_algorithm: int = 1
    aggregation_weights: Optional[Dict[str, float]] = None  # manual override


class AlgorithmTrustTracker:
    """
    Tracks how much each algorithm contributes to model improvement.
    Used to weight aggregation from different algorithms.
    """

    def __init__(self, window_size: int = 10):
        self.window_size = window_size
        self.history: Dict[str, List[float]] = {
            alg.value: [] for alg in TrainingAlgorithm
        }

    def record(self, algorithm: str, loss_delta: float):
        """Record the loss improvement from an algorithm's update."""
        if algorithm not in self.history:
            self.history[algorithm] = []
        self.history[algorithm].append(loss_delta)
        if len(self.history[algorithm]) > self.window_size:
            self.history[algorithm] = self.history[algorithm][-self.window_size:]

    def get_trust_scores(self) -> Dict[str, float]:
        """
        Compute trust scores for each algorithm.
        Higher = more trusted = higher weight in aggregation.
        """
        scores = {}
        for alg, deltas in self.history.items():
            if not deltas:
                scores[alg] = 1.0  # Default trust for unused algorithms
                continue
            # Algorithms that consistently reduce loss get higher trust
            mean_delta = np.mean(deltas)
            # Normalize: positive delta = loss decreased = good
            scores[alg] = max(0.1, 1.0 + mean_delta * 10)
        # Normalize to sum to 1
        total = sum(scores.values())
        return {k: v / total for k, v in scores.items()}


class HybridCoordinator:
    """
    Coordinates training across workers using different algorithms.

    Auto-assigns algorithms based on worker hardware, then aggregates
    updates from all algorithms with trust-weighted combination.
    """

    def __init__(self, config: Optional[HybridTrainingConfig] = None):
        self.config = config or HybridTrainingConfig()
        self.worker_assignments: Dict[str, TrainingAlgorithm] = {}
        self.trust_tracker = AlgorithmTrustTracker(self.config.trust_window)
        self.step = 0
        self.pending_updates: Dict[str, List[Dict[str, torch.Tensor]]] = {
            alg.value: [] for alg in TrainingAlgorithm
        }

    def assign_algorithm(self, capabilities: WorkerCapabilities) -> TrainingAlgorithm:
        """
        Decide which training algorithm a worker should use.

        Decision tree:
        1. GPU with ≥24GB VRAM + good bandwidth → DiLoCo + Backprop
        2. GPU with 8-24GB + good bandwidth → DiLoCo + BitNet
        3. GPU with <8GB or CPU → Evolutionary
        4. Any hardware + poor bandwidth → Evolutionary
        5. Any hardware + poor reliability → Evolutionary
        6. GPU + good bandwidth + P2P capable → Forward-Forward (layer-parallel)
        """
        if self.config.strategy != "auto":
            mapping = {
                "backprop_only": TrainingAlgorithm.DILOCO_BACKPROP,
                "evo_only": TrainingAlgorithm.EVOLUTIONARY,
                "ff_only": TrainingAlgorithm.FORWARD_FORWARD,
                "bitnet_only": TrainingAlgorithm.DILOCO_BITNET,
            }
            return mapping.get(self.config.strategy, TrainingAlgorithm.DILOCO_BACKPROP)

        # Check reliability first
        if capabilities.reliability_score < self.config.reliability_threshold:
            alg = TrainingAlgorithm.EVOLUTIONARY
        # Check bandwidth
        elif capabilities.bandwidth_mbps < self.config.bandwidth_threshold_mbps:
            alg = TrainingAlgorithm.EVOLUTIONARY
        # Check GPU availability and VRAM
        elif not capabilities.gpu_available or not capabilities.supports_backward:
            alg = TrainingAlgorithm.EVOLUTIONARY
        elif capabilities.gpu_vram_gb >= 24:
            alg = TrainingAlgorithm.DILOCO_BACKPROP
        elif capabilities.gpu_vram_gb >= self.config.gpu_vram_threshold_gb:
            alg = TrainingAlgorithm.DILOCO_BITNET
        else:
            alg = TrainingAlgorithm.EVOLUTIONARY

        self.worker_assignments[capabilities.worker_id] = alg
        logger.info(
            f"[Hybrid] Worker {capabilities.worker_id}: {alg.value} "
            f"(GPU: {capabilities.gpu_name or 'CPU'}, "
            f"VRAM: {capabilities.gpu_vram_gb:.0f}GB, "
            f"BW: {capabilities.bandwidth_mbps:.0f}Mbps)"
        )
        return alg

    def receive_update(
        self,
        algorithm: str,
        update: Dict[str, torch.Tensor],
        worker_id: str,
    ):
        """
        Receive a model update from a worker.
        Updates are buffered until aggregation.
        """
        if algorithm not in self.pending_updates:
            self.pending_updates[algorithm] = []
        self.pending_updates[algorithm].append(update)

    def aggregate(
        self,
        base_model_state: Dict[str, torch.Tensor],
    ) -> Tuple[Dict[str, torch.Tensor], Dict[str, Any]]:
        """
        Aggregate updates from all algorithms into a single model update.

        Uses trust-weighted combination:
          combined_update = sum(trust_i * mean_update_i for each algorithm)

        Returns (aggregated_update, stats).
        """
        # Get trust scores
        if self.config.aggregation_weights:
            trust_scores = self.config.aggregation_weights
        else:
            trust_scores = self.trust_tracker.get_trust_scores()

        # Average updates within each algorithm
        algorithm_updates: Dict[str, Dict[str, torch.Tensor]] = {}
        for alg, updates in self.pending_updates.items():
            if not updates:
                continue
            # Average all updates from this algorithm
            avg_update = {}
            for key in updates[0]:
                stacked = torch.stack([u[key].float() for u in updates])
                avg_update[key] = stacked.mean(dim=0)
            algorithm_updates[alg] = avg_update

        if not algorithm_updates:
            return {}, {"error": "no updates to aggregate"}

        # Trust-weighted combination across algorithms
        combined = {}
        total_weight = 0
        for alg, update in algorithm_updates.items():
            weight = trust_scores.get(alg, 1.0 / len(algorithm_updates))
            total_weight += weight
            for key, tensor in update.items():
                if key not in combined:
                    combined[key] = torch.zeros_like(tensor)
                combined[key] += weight * tensor

        # Normalize
        if total_weight > 0:
            for key in combined:
                combined[key] /= total_weight

        # Stats
        stats = {
            "step": self.step,
            "algorithms_contributing": list(algorithm_updates.keys()),
            "trust_scores": trust_scores,
            "updates_per_algorithm": {
                alg: len(updates)
                for alg, updates in self.pending_updates.items()
            },
        }

        # Clear buffers
        self.pending_updates = {alg.value: [] for alg in TrainingAlgorithm}
        self.step += 1

        return combined, stats

    def update_trust(self, algorithm: str, validation_loss_delta: float):
        """Update trust score after seeing impact of an algorithm's contribution."""
        self.trust_tracker.record(algorithm, validation_loss_delta)

    def get_assignment_summary(self) -> Dict[str, int]:
        """Summary of how many workers use each algorithm."""
        summary: Dict[str, int] = {}
        for alg in self.worker_assignments.values():
            key = alg.value
            summary[key] = summary.get(key, 0) + 1
        return summary

    def state_dict(self) -> Dict[str, Any]:
        return {
            "step": self.step,
            "worker_assignments": {
                k: v.value for k, v in self.worker_assignments.items()
            },
            "trust_history": self.trust_tracker.history,
        }

    def load_state_dict(self, state: Dict[str, Any]):
        self.step = state.get("step", 0)
        self.worker_assignments = {
            k: TrainingAlgorithm(v)
            for k, v in state.get("worker_assignments", {}).items()
        }
        self.trust_tracker.history = state.get("trust_history", {
            alg.value: [] for alg in TrainingAlgorithm
        })
