"""
Evolutionary Strategies (ES) Engine for Zero-Communication Distributed Training

Natural Evolution Strategies adapted for LLM fine-tuning. Each worker independently
evaluates perturbed model variants and reports fitness scores. Communication is
minimal: only (seed, fitness) pairs (~40 bytes) instead of full gradients (~28MB+).

Advantages over backpropagation:
  - Zero backward pass → 60% less memory per worker
  - Embarrassingly parallel → linear scaling with workers
  - Fault-tolerant → losing a worker loses 1/N evaluations
  - Hardware-agnostic → runs on CPU, GPU, mobile, anything with forward pass

References:
  - "Evolution Strategies as a Scalable Alternative to RL" (Salimans et al., OpenAI, 2017)
  - "Natural Evolution Strategies" (Wierstra et al., 2014)
  - "Large-Scale Evolution of Image Classifiers" (Real et al., Google Brain, 2017)
"""

import time
import math
import hashlib
import logging
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any, Tuple, Callable

import torch
import numpy as np

logger = logging.getLogger("training.evolutionary")


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass
class EvolutionaryConfig:
    """Configuration for evolutionary strategies training."""
    population_size: int = 100
    sigma: float = 0.02
    learning_rate: float = 0.01
    antithetic: bool = True
    fitness_shaping: bool = True
    weight_decay: float = 0.005
    max_generations: int = 1000
    elite_ratio: float = 0.1
    adaptive_sigma: bool = True
    sigma_min: float = 0.001
    sigma_max: float = 0.1
    sigma_decay: float = 0.999
    adam_beta1: float = 0.9
    adam_beta2: float = 0.999
    adam_eps: float = 1e-8
    fitness_fn: str = "loss"  # "loss" (minimize) or "accuracy" (maximize)
    evaluation_batch_size: int = 32
    evaluation_steps: int = 10


# ---------------------------------------------------------------------------
# Shared Noise Table — memory-efficient perturbation generation
# ---------------------------------------------------------------------------

class SharedNoiseTable:
    """
    Pre-computed Gaussian noise table shared across all workers.

    Each seed is an index into this table. Workers only need the table and
    a seed to reproduce any perturbation deterministically.

    Memory: ~250MB for 250M floats (shared, allocated once).
    Per-perturbation memory: O(1) via slice views.
    """

    def __init__(self, size: int = 50_000_000, seed: int = 42):
        logger.info(f"[ES] Allocating shared noise table: {size} floats ({size * 4 / 1e6:.0f} MB)")
        rng = np.random.RandomState(seed)
        self.noise = rng.randn(size).astype(np.float32)
        self.size = size

    def get(self, index: int, length: int) -> np.ndarray:
        """Get a slice of noise starting at index, wrapping around if needed."""
        index = index % self.size
        if index + length <= self.size:
            return self.noise[index:index + length]
        # Wrap around
        first_part = self.noise[index:]
        remaining = length - len(first_part)
        return np.concatenate([first_part, self.noise[:remaining]])

    def sample_index(self, rng: np.random.RandomState, length: int) -> int:
        """Sample a random valid index for a noise vector of given length."""
        return rng.randint(0, self.size)


# ---------------------------------------------------------------------------
# Adam-like optimizer for ES gradient updates
# ---------------------------------------------------------------------------

class ESAdamOptimizer:
    """Adam optimizer for parameter vectors estimated by ES."""

    def __init__(self, num_params: int, lr: float = 0.01,
                 beta1: float = 0.9, beta2: float = 0.999, eps: float = 1e-8):
        self.lr = lr
        self.beta1 = beta1
        self.beta2 = beta2
        self.eps = eps
        self.m = np.zeros(num_params, dtype=np.float32)
        self.v = np.zeros(num_params, dtype=np.float32)
        self.t = 0

    def step(self, gradient: np.ndarray) -> np.ndarray:
        """Compute Adam update from estimated gradient."""
        self.t += 1
        self.m = self.beta1 * self.m + (1 - self.beta1) * gradient
        self.v = self.beta2 * self.v + (1 - self.beta2) * (gradient ** 2)
        m_hat = self.m / (1 - self.beta1 ** self.t)
        v_hat = self.v / (1 - self.beta2 ** self.t)
        return self.lr * m_hat / (np.sqrt(v_hat) + self.eps)


# ---------------------------------------------------------------------------
# Fitness shaping (rank-based normalization)
# ---------------------------------------------------------------------------

def compute_centered_ranks(fitnesses: np.ndarray) -> np.ndarray:
    """
    Rank-based fitness shaping. Replaces raw fitness values with centered
    ranks to reduce impact of outliers.

    Maps fitnesses to [-0.5, 0.5] based on rank order.
    """
    n = len(fitnesses)
    ranks = np.zeros(n)
    sorted_indices = np.argsort(fitnesses)
    for rank, idx in enumerate(sorted_indices):
        ranks[idx] = rank
    # Normalize to [-0.5, 0.5]
    ranks = ranks / (n - 1) - 0.5
    return ranks


# ---------------------------------------------------------------------------
# Main Evolutionary Engine
# ---------------------------------------------------------------------------

class EvolutionaryEngine:
    """
    Natural Evolution Strategies (NES) engine for distributed LLM training.

    Workflow per generation:
      1. Master generates N seeds (each ~32 bytes)
      2. Each worker receives: current_params_hash + seed
      3. Worker applies perturbation: model_i = model + sigma * noise(seed)
      4. Worker evaluates fitness (forward pass only, no backward)
      5. Worker returns: (seed, fitness) — only ~40 bytes!
      6. Master aggregates: gradient = sum(fitness_i * noise(seed_i)) / N
      7. Master updates model via Adam

    Total communication per generation: N × 40 bytes ≈ 4KB for 100 workers
    """

    def __init__(
        self,
        model: torch.nn.Module,
        config: EvolutionaryConfig,
        noise_table: Optional[SharedNoiseTable] = None,
    ):
        self.model = model
        self.config = config
        self.noise_table = noise_table or SharedNoiseTable()
        self.generation = 0
        self.sigma = config.sigma
        self.best_fitness = float('inf') if config.fitness_fn == 'loss' else float('-inf')
        self.fitness_history: List[float] = []

        # Flatten model parameters
        self.param_shapes = {}
        self.param_offsets = {}
        offset = 0
        for name, param in model.named_parameters():
            if param.requires_grad:
                numel = param.numel()
                self.param_shapes[name] = param.shape
                self.param_offsets[name] = (offset, offset + numel)
                offset += numel

        self.num_params = offset
        self.param_vector = self._flatten_params()
        self.optimizer = ESAdamOptimizer(
            self.num_params, config.learning_rate,
            config.adam_beta1, config.adam_beta2, config.adam_eps,
        )

        logger.info(
            f"[ES] Initialized: {self.num_params:,} trainable params, "
            f"population={config.population_size}, sigma={config.sigma}"
        )

    def _flatten_params(self) -> np.ndarray:
        """Flatten model parameters into a single vector."""
        params = []
        for name, param in self.model.named_parameters():
            if param.requires_grad:
                params.append(param.data.cpu().numpy().flatten())
        return np.concatenate(params).astype(np.float32)

    def _unflatten_params(self, vector: np.ndarray):
        """Set model parameters from a flat vector."""
        for name, param in self.model.named_parameters():
            if name in self.param_offsets:
                start, end = self.param_offsets[name]
                shape = self.param_shapes[name]
                param.data.copy_(
                    torch.from_numpy(vector[start:end].reshape(shape))
                )

    # ----- Seed generation (master side) -----

    def generate_seeds(self) -> List[int]:
        """Generate seeds for one generation of perturbations."""
        rng = np.random.RandomState(self.generation * 1000)
        n = self.config.population_size
        if self.config.antithetic:
            n = n // 2  # Each seed generates two evaluations (+/-)
        seeds = [self.noise_table.sample_index(rng, self.num_params) for _ in range(n)]
        return seeds

    # ----- Perturbation (worker side) -----

    def apply_perturbation(self, seed: int, sign: float = 1.0):
        """
        Apply a perturbation to the model parameters.
        sign=+1.0 for positive perturbation, -1.0 for antithetic.
        """
        noise = self.noise_table.get(seed, self.num_params)
        perturbed = self.param_vector + sign * self.sigma * noise
        self._unflatten_params(perturbed)

    def restore_params(self):
        """Restore original (unperturbed) parameters."""
        self._unflatten_params(self.param_vector)

    # ----- Evaluation (worker side) -----

    def evaluate_perturbation(
        self,
        seed: int,
        eval_fn: Callable[[], float],
    ) -> List[Tuple[int, float, float]]:
        """
        Evaluate a perturbation (and its antithetic pair if configured).

        Args:
            seed: Noise table index
            eval_fn: Callable that returns fitness (loss or accuracy)

        Returns:
            List of (seed, sign, fitness) tuples
        """
        results = []

        # Positive perturbation
        self.apply_perturbation(seed, sign=1.0)
        fitness_pos = eval_fn()
        results.append((seed, 1.0, fitness_pos))

        # Antithetic (negative) perturbation
        if self.config.antithetic:
            self.apply_perturbation(seed, sign=-1.0)
            fitness_neg = eval_fn()
            results.append((seed, -1.0, fitness_neg))

        # Restore original params
        self.restore_params()

        return results

    # ----- Aggregation (master side) -----

    def aggregate_generation(
        self,
        results: List[Tuple[int, float, float]],
    ) -> Dict[str, Any]:
        """
        Aggregate fitness results from all workers and update model.

        Args:
            results: List of (seed, sign, fitness) from all workers

        Returns:
            Dict with generation stats
        """
        if not results:
            return {"generation": self.generation, "error": "no results"}

        seeds = np.array([r[0] for r in results])
        signs = np.array([r[1] for r in results])
        fitnesses = np.array([r[2] for r in results])

        # Fitness shaping: rank-based normalization
        if self.config.fitness_shaping:
            shaped_fitnesses = compute_centered_ranks(fitnesses)
        else:
            # Normalize raw fitnesses
            f_mean = fitnesses.mean()
            f_std = fitnesses.std() + 1e-8
            shaped_fitnesses = (fitnesses - f_mean) / f_std

        # For loss minimization, negate (we want to descend)
        if self.config.fitness_fn == "loss":
            shaped_fitnesses = -shaped_fitnesses

        # Estimate gradient: g = (1 / (N * sigma)) * sum(F_i * noise_i * sign_i)
        gradient = np.zeros(self.num_params, dtype=np.float32)
        for i, (seed, sign, _) in enumerate(results):
            noise = self.noise_table.get(seed, self.num_params)
            gradient += shaped_fitnesses[i] * sign * noise

        gradient /= (len(results) * self.sigma)

        # Weight decay
        if self.config.weight_decay > 0:
            gradient += self.config.weight_decay * self.param_vector

        # Adam update
        update = self.optimizer.step(gradient)
        self.param_vector -= update
        self._unflatten_params(self.param_vector)

        # Adaptive sigma
        mean_fitness = fitnesses.mean()
        if self.config.adaptive_sigma:
            is_better = (
                mean_fitness < self.best_fitness
                if self.config.fitness_fn == "loss"
                else mean_fitness > self.best_fitness
            )
            if is_better:
                self.sigma = max(self.config.sigma_min, self.sigma * self.config.sigma_decay)
                self.best_fitness = mean_fitness
            else:
                self.sigma = min(self.config.sigma_max, self.sigma * 1.01)

        self.fitness_history.append(mean_fitness)
        self.generation += 1

        return {
            "generation": self.generation,
            "mean_fitness": float(mean_fitness),
            "best_fitness": float(min(fitnesses) if self.config.fitness_fn == "loss" else max(fitnesses)),
            "worst_fitness": float(max(fitnesses) if self.config.fitness_fn == "loss" else min(fitnesses)),
            "sigma": float(self.sigma),
            "num_evaluations": len(results),
            "gradient_norm": float(np.linalg.norm(gradient)),
        }

    # ----- State management -----

    def state_dict(self) -> Dict[str, Any]:
        return {
            "generation": self.generation,
            "sigma": self.sigma,
            "best_fitness": self.best_fitness,
            "param_vector": self.param_vector.copy(),
            "optimizer_m": self.optimizer.m.copy(),
            "optimizer_v": self.optimizer.v.copy(),
            "optimizer_t": self.optimizer.t,
            "fitness_history": self.fitness_history[-100:],
        }

    def load_state_dict(self, state: Dict[str, Any]):
        self.generation = state["generation"]
        self.sigma = state["sigma"]
        self.best_fitness = state["best_fitness"]
        self.param_vector = state["param_vector"].copy()
        self.optimizer.m = state["optimizer_m"].copy()
        self.optimizer.v = state["optimizer_v"].copy()
        self.optimizer.t = state["optimizer_t"]
        self.fitness_history = state.get("fitness_history", [])
        self._unflatten_params(self.param_vector)

    def get_stats(self) -> Dict[str, Any]:
        return {
            "generation": self.generation,
            "sigma": self.sigma,
            "best_fitness": self.best_fitness,
            "num_params": self.num_params,
            "recent_fitness": self.fitness_history[-10:] if self.fitness_history else [],
        }


# ---------------------------------------------------------------------------
# Distributed helpers — minimal communication protocol
# ---------------------------------------------------------------------------

def serialize_seeds(seeds: List[int], generation: int) -> bytes:
    """Serialize seeds for network transmission. Tiny payload: ~N*4 bytes."""
    import struct
    header = struct.pack("<II", generation, len(seeds))
    body = struct.pack(f"<{len(seeds)}I", *seeds)
    return header + body


def deserialize_seeds(data: bytes) -> Tuple[int, List[int]]:
    """Deserialize seeds from network payload."""
    import struct
    generation, n = struct.unpack("<II", data[:8])
    seeds = list(struct.unpack(f"<{n}I", data[8:8 + n * 4]))
    return generation, seeds


def serialize_fitness_results(results: List[Tuple[int, float, float]]) -> bytes:
    """Serialize (seed, sign, fitness) results. ~12 bytes per result."""
    import struct
    header = struct.pack("<I", len(results))
    parts = [header]
    for seed, sign, fitness in results:
        parts.append(struct.pack("<Iff", seed, sign, fitness))
    return b''.join(parts)


def deserialize_fitness_results(data: bytes) -> List[Tuple[int, float, float]]:
    """Deserialize fitness results."""
    import struct
    n = struct.unpack("<I", data[:4])[0]
    results = []
    offset = 4
    for _ in range(n):
        seed, sign, fitness = struct.unpack("<Iff", data[offset:offset + 12])
        results.append((seed, sign, fitness))
        offset += 12
    return results
