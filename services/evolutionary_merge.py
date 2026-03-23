"""
Evolutionary Model Merging — Elysium Protocol v2, Innovation #2
================================================================

Instead of averaging gradients (FedAvg), workers train independently and their
checkpoints are merged using weight-surgery techniques (TIES, DARE, SLERP).
An evolutionary algorithm discovers optimal merge recipes across generations.

Merge scope:
- INTRA-PATH ONLY: merges workers that trained the SAME path/model
- NEVER inter-path (paths learn incompatible representations)
- In DiPaCo mode, each path has its own EvolutionaryMerger instance

Based on: Sakana AI "Evolutionary Optimization of Model Merging Recipes" (2024)
"""

import base64
import copy
import hashlib
import io
import logging
import random
import threading
import time
import zlib
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger("elysium.evolutionary_merge")


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

class MergeMethod(Enum):
    TIES = "ties"
    DARE = "dare"
    SLERP = "slerp"
    TASK_ARITHMETIC = "task_arithmetic"
    LINEAR = "linear"


@dataclass
class MergeRecipe:
    """A single merge recipe describing how to combine N model checkpoints."""
    method: MergeMethod
    weights: List[float]          # per-model contribution weight
    density: float = 0.8          # TIES: fraction of params to keep
    drop_rate: float = 0.9        # DARE: fraction of delta params to drop
    slerp_t: float = 0.5          # SLERP: interpolation parameter
    layer_weights: Optional[Dict[str, float]] = None  # per-layer overrides
    recipe_id: str = ""
    fitness: float = float("inf")  # lower = better (eval loss)
    generation: int = 0

    def __post_init__(self):
        if not self.recipe_id:
            self.recipe_id = hashlib.sha256(
                f"{self.method.value}-{self.weights}-{self.density}-"
                f"{self.drop_rate}-{self.slerp_t}-{random.random()}".encode()
            ).hexdigest()[:12]


@dataclass
class MergeGeneration:
    """One generation of the evolutionary search."""
    generation_num: int
    recipes: List[MergeRecipe]
    best_recipe: Optional[MergeRecipe] = None
    best_fitness: float = float("inf")
    timestamp: float = field(default_factory=time.time)


# ---------------------------------------------------------------------------
# Core merge operations (operate on state_dict tensors)
# ---------------------------------------------------------------------------

def _decode_checkpoint(weights_b64: str) -> Dict[str, np.ndarray]:
    """Decode a base64+zlib checkpoint into a dict of numpy arrays."""
    try:
        import torch
        raw = zlib.decompress(base64.b64decode(weights_b64))
        buf = io.BytesIO(raw)
        state_dict = torch.load(buf, map_location="cpu", weights_only=False)
        return {k: v.numpy() for k, v in state_dict.items()}
    except Exception:
        raw = zlib.decompress(base64.b64decode(weights_b64))
        return np.load(io.BytesIO(raw), allow_pickle=True).item()


def _encode_checkpoint(state: Dict[str, np.ndarray]) -> str:
    """Encode a numpy state_dict back to base64+zlib."""
    try:
        import torch
        torch_state = {k: torch.from_numpy(v) for k, v in state.items()}
        buf = io.BytesIO()
        torch.save(torch_state, buf)
        compressed = zlib.compress(buf.getvalue(), level=6)
        return base64.b64encode(compressed).decode("utf-8")
    except Exception:
        buf = io.BytesIO()
        np.save(buf, state)
        compressed = zlib.compress(buf.getvalue(), level=6)
        return base64.b64encode(compressed).decode("utf-8")


def _compute_task_vector(finetuned: Dict[str, np.ndarray],
                         base: Dict[str, np.ndarray]) -> Dict[str, np.ndarray]:
    """Compute delta: finetuned - base (the 'task vector')."""
    delta = {}
    for key in finetuned:
        if key in base and finetuned[key].shape == base[key].shape:
            delta[key] = finetuned[key] - base[key]
    return delta


def linear_merge(models: List[Dict[str, np.ndarray]],
                 weights: List[float]) -> Dict[str, np.ndarray]:
    """Simple weighted average of model parameters."""
    w = np.array(weights) / sum(weights)
    merged = {}
    keys = set(models[0].keys())
    for key in keys:
        arrays = [m[key] for m in models if key in m]
        if len(arrays) == len(models):
            merged[key] = sum(a * w_i for a, w_i in zip(arrays, w))
        else:
            merged[key] = models[0][key]
    return merged


def ties_merge(base: Dict[str, np.ndarray],
               models: List[Dict[str, np.ndarray]],
               weights: List[float],
               density: float = 0.8) -> Dict[str, np.ndarray]:
    """
    TIES-Merging: Trim, Elect Sign, Disjoint Merge.

    1. Trim: zero out low-magnitude deltas (keep top `density` fraction)
    2. Elect Sign: for each param, majority vote on sign direction
    3. Merge: average only params whose sign agrees with elected sign
    """
    task_vectors = [_compute_task_vector(m, base) for m in models]
    merged = {}

    for key in base:
        deltas = [tv.get(key) for tv in task_vectors]
        deltas = [d for d in deltas if d is not None]
        if not deltas:
            merged[key] = base[key].copy()
            continue

        trimmed = []
        for d in deltas:
            flat = d.flatten()
            threshold_idx = max(1, int(len(flat) * (1 - density)))
            threshold = np.sort(np.abs(flat))[threshold_idx]
            mask = np.abs(d) >= threshold
            trimmed.append(d * mask)

        # Elect sign: majority vote
        sign_sum = sum(np.sign(t) for t in trimmed)
        elected_sign = np.sign(sign_sum)

        # Merge only agreeing params
        w_norm = np.array(weights[:len(trimmed)]) / sum(weights[:len(trimmed)])
        combined = np.zeros_like(base[key], dtype=np.float64)
        counts = np.zeros_like(base[key], dtype=np.float64)

        for t, w_i in zip(trimmed, w_norm):
            agree = np.sign(t) == elected_sign
            combined += t * agree * w_i
            counts += agree.astype(np.float64)

        counts = np.maximum(counts, 1e-8)
        merged[key] = base[key] + (combined / counts).astype(base[key].dtype)

    return merged


def dare_merge(base: Dict[str, np.ndarray],
               models: List[Dict[str, np.ndarray]],
               weights: List[float],
               drop_rate: float = 0.9) -> Dict[str, np.ndarray]:
    """
    DARE: Drop And REscale.

    Drop `drop_rate` fraction of delta params randomly, then rescale
    remaining by 1/(1-drop_rate) to preserve expected value.
    Proven effective even with 90-99% drop rate.
    """
    task_vectors = [_compute_task_vector(m, base) for m in models]
    merged = {}
    keep_rate = 1.0 - drop_rate
    scale = 1.0 / max(keep_rate, 1e-8)

    for key in base:
        combined = np.zeros_like(base[key], dtype=np.float64)
        w_norm = np.array(weights[:len(task_vectors)])
        w_norm = w_norm / w_norm.sum()

        for tv, w_i in zip(task_vectors, w_norm):
            if key not in tv:
                continue
            delta = tv[key]
            # Random binary mask: keep with probability (1-drop_rate)
            mask = np.random.binomial(1, keep_rate, size=delta.shape)
            combined += delta * mask * scale * w_i

        merged[key] = (base[key] + combined).astype(base[key].dtype)

    return merged


def slerp_merge(model_a: Dict[str, np.ndarray],
                model_b: Dict[str, np.ndarray],
                t: float = 0.5) -> Dict[str, np.ndarray]:
    """
    Spherical Linear Interpolation (SLERP) between two models.

    Interpolates on the hypersphere surface instead of linearly,
    preserving weight magnitude better than linear interpolation.
    """
    merged = {}
    for key in model_a:
        if key not in model_b:
            merged[key] = model_a[key].copy()
            continue

        a = model_a[key].flatten().astype(np.float64)
        b = model_b[key].flatten().astype(np.float64)

        # Normalize
        norm_a = np.linalg.norm(a)
        norm_b = np.linalg.norm(b)
        if norm_a < 1e-10 or norm_b < 1e-10:
            merged[key] = ((1 - t) * model_a[key] + t * model_b[key]).astype(
                model_a[key].dtype)
            continue

        a_unit = a / norm_a
        b_unit = b / norm_b

        # Clamp dot product to valid range for arccos
        dot = np.clip(np.dot(a_unit, b_unit), -1.0, 1.0)
        omega = np.arccos(dot)

        if omega < 1e-6:
            # Nearly identical: linear interpolation
            result = (1 - t) * a + t * b
        else:
            sin_omega = np.sin(omega)
            result = (np.sin((1 - t) * omega) / sin_omega * a +
                      np.sin(t * omega) / sin_omega * b)

        # Interpolate magnitudes
        merged_norm = (1 - t) * norm_a + t * norm_b
        result_norm = np.linalg.norm(result)
        if result_norm > 1e-10:
            result = result * (merged_norm / result_norm)

        merged[key] = result.reshape(model_a[key].shape).astype(
            model_a[key].dtype)

    return merged


def task_arithmetic_merge(base: Dict[str, np.ndarray],
                          models: List[Dict[str, np.ndarray]],
                          weights: List[float]) -> Dict[str, np.ndarray]:
    """
    Task Arithmetic: add weighted task vectors to base model.
    Simple but effective for combining specialized models.
    """
    task_vectors = [_compute_task_vector(m, base) for m in models]
    merged = {}

    for key in base:
        combined = np.zeros_like(base[key], dtype=np.float64)
        for tv, w in zip(task_vectors, weights):
            if key in tv:
                combined += tv[key] * w
        merged[key] = (base[key] + combined).astype(base[key].dtype)

    return merged


# ---------------------------------------------------------------------------
# Recipe execution
# ---------------------------------------------------------------------------

def execute_merge(recipe: MergeRecipe,
                  base_model: Dict[str, np.ndarray],
                  finetuned_models: List[Dict[str, np.ndarray]]
                  ) -> Dict[str, np.ndarray]:
    """Execute a merge recipe on a set of models."""
    weights = recipe.weights[:len(finetuned_models)]
    if not weights:
        weights = [1.0] * len(finetuned_models)

    if recipe.method == MergeMethod.TIES:
        return ties_merge(base_model, finetuned_models, weights, recipe.density)

    elif recipe.method == MergeMethod.DARE:
        return dare_merge(base_model, finetuned_models, weights, recipe.drop_rate)

    elif recipe.method == MergeMethod.SLERP:
        if len(finetuned_models) == 2:
            return slerp_merge(finetuned_models[0], finetuned_models[1],
                               recipe.slerp_t)
        # For >2 models: sequential pairwise SLERP
        result = finetuned_models[0]
        for i in range(1, len(finetuned_models)):
            t = weights[i] / (weights[i - 1] + weights[i] + 1e-8)
            result = slerp_merge(result, finetuned_models[i], t)
        return result

    elif recipe.method == MergeMethod.TASK_ARITHMETIC:
        return task_arithmetic_merge(base_model, finetuned_models, weights)

    elif recipe.method == MergeMethod.LINEAR:
        return linear_merge(finetuned_models, weights)

    raise ValueError(f"Unknown merge method: {recipe.method}")


# ---------------------------------------------------------------------------
# Evolutionary engine
# ---------------------------------------------------------------------------

class EvolutionaryMerger:
    """
    Evolutionary search over merge recipes.

    Each generation:
    1. Generate K candidate recipes (mutation + crossover of survivors)
    2. Execute each recipe to produce a merged model
    3. Evaluate each merged model on validation set
    4. Select top recipes as parents for next generation
    """

    def __init__(self,
                 population_size: int = 12,
                 survivors_per_gen: int = 4,
                 mutation_rate: float = 0.3,
                 crossover_rate: float = 0.5,
                 max_generations: int = 10):
        self.population_size = population_size
        self.survivors_per_gen = survivors_per_gen
        self.mutation_rate = mutation_rate
        self.crossover_rate = crossover_rate
        self.max_generations = max_generations
        self.history: List[MergeGeneration] = []
        self.best_recipe: Optional[MergeRecipe] = None
        self.best_fitness = float("inf")
        self.lock = threading.Lock()

    def seed_population(self, num_models: int) -> List[MergeRecipe]:
        """Generate initial diverse population of merge recipes."""
        recipes = []
        methods = list(MergeMethod)

        for method in methods:
            for _ in range(max(1, self.population_size // len(methods))):
                weights = [random.uniform(0.3, 1.5) for _ in range(num_models)]
                recipe = MergeRecipe(
                    method=method,
                    weights=weights,
                    density=random.uniform(0.5, 1.0),
                    drop_rate=random.uniform(0.7, 0.99),
                    slerp_t=random.uniform(0.2, 0.8),
                    generation=0
                )
                recipes.append(recipe)

        return recipes[:self.population_size]

    def mutate(self, recipe: MergeRecipe, generation: int) -> MergeRecipe:
        """Create a mutated copy of a recipe."""
        new = MergeRecipe(
            method=recipe.method,
            weights=list(recipe.weights),
            density=recipe.density,
            drop_rate=recipe.drop_rate,
            slerp_t=recipe.slerp_t,
            generation=generation
        )

        # Mutate method (rare)
        if random.random() < 0.1:
            new.method = random.choice(list(MergeMethod))

        # Mutate weights (gaussian perturbation)
        if random.random() < self.mutation_rate:
            idx = random.randint(0, len(new.weights) - 1)
            new.weights[idx] = max(0.01, new.weights[idx] +
                                   random.gauss(0, 0.2))

        # Mutate density
        if random.random() < self.mutation_rate:
            new.density = np.clip(new.density + random.gauss(0, 0.1), 0.1, 1.0)

        # Mutate drop rate
        if random.random() < self.mutation_rate:
            new.drop_rate = np.clip(new.drop_rate + random.gauss(0, 0.05),
                                    0.5, 0.999)

        # Mutate slerp_t
        if random.random() < self.mutation_rate:
            new.slerp_t = np.clip(new.slerp_t + random.gauss(0, 0.1),
                                  0.05, 0.95)

        return new

    def crossover(self, parent_a: MergeRecipe,
                  parent_b: MergeRecipe,
                  generation: int) -> MergeRecipe:
        """Create offspring by combining two parent recipes."""
        child = MergeRecipe(
            method=random.choice([parent_a.method, parent_b.method]),
            weights=[
                a if random.random() < 0.5 else b
                for a, b in zip(parent_a.weights, parent_b.weights)
            ],
            density=(parent_a.density + parent_b.density) / 2,
            drop_rate=(parent_a.drop_rate + parent_b.drop_rate) / 2,
            slerp_t=(parent_a.slerp_t + parent_b.slerp_t) / 2,
            generation=generation
        )
        return child

    def evolve_generation(self,
                          base_model: Dict[str, np.ndarray],
                          finetuned_models: List[Dict[str, np.ndarray]],
                          eval_fn: Callable[[Dict[str, np.ndarray]], float],
                          parents: Optional[List[MergeRecipe]] = None,
                          generation: int = 0
                          ) -> MergeGeneration:
        """
        Run one generation of evolutionary search.

        Args:
            base_model: The base/pretrained model weights
            finetuned_models: List of worker-finetuned model weights
            eval_fn: Function that takes merged weights and returns loss (lower=better)
            parents: Previous generation's survivors (None for initial)
            generation: Current generation number

        Returns:
            MergeGeneration with evaluated recipes
        """
        # Generate candidates
        if parents is None:
            candidates = self.seed_population(len(finetuned_models))
        else:
            candidates = []
            # Keep survivors
            candidates.extend(parents)
            # Generate offspring
            while len(candidates) < self.population_size:
                if random.random() < self.crossover_rate and len(parents) >= 2:
                    p_a, p_b = random.sample(parents, 2)
                    child = self.crossover(p_a, p_b, generation)
                else:
                    parent = random.choice(parents)
                    child = self.mutate(parent, generation)
                candidates.append(child)

        # Evaluate each candidate
        for recipe in candidates:
            try:
                merged = execute_merge(recipe, base_model, finetuned_models)
                recipe.fitness = eval_fn(merged)
                recipe.generation = generation
            except Exception as e:
                logger.warning(f"Recipe {recipe.recipe_id} failed: {e}")
                recipe.fitness = float("inf")

        # Sort by fitness (lower = better)
        candidates.sort(key=lambda r: r.fitness)

        gen = MergeGeneration(
            generation_num=generation,
            recipes=candidates,
            best_recipe=candidates[0] if candidates else None,
            best_fitness=candidates[0].fitness if candidates else float("inf"),
        )

        with self.lock:
            self.history.append(gen)
            if gen.best_fitness < self.best_fitness:
                self.best_fitness = gen.best_fitness
                self.best_recipe = copy.deepcopy(gen.best_recipe)
                logger.info(
                    f"[EvoMerge] Gen {generation}: new best "
                    f"{gen.best_recipe.method.value} "
                    f"fitness={gen.best_fitness:.4f}"
                )

        return gen

    def run_evolution(self,
                      base_model: Dict[str, np.ndarray],
                      finetuned_models: List[Dict[str, np.ndarray]],
                      eval_fn: Callable[[Dict[str, np.ndarray]], float],
                      patience: int = 3
                      ) -> Tuple[MergeRecipe, Dict[str, np.ndarray]]:
        """
        Full evolutionary search across multiple generations.

        Args:
            base_model: Base/pretrained weights
            finetuned_models: Worker checkpoint weights
            eval_fn: Evaluation function (weights -> loss)
            patience: Stop if no improvement for N generations

        Returns:
            (best_recipe, best_merged_model)
        """
        parents = None
        no_improvement = 0
        prev_best = float("inf")

        for gen_num in range(self.max_generations):
            gen = self.evolve_generation(
                base_model, finetuned_models, eval_fn, parents, gen_num
            )

            logger.info(
                f"[EvoMerge] Gen {gen_num}: best={gen.best_fitness:.4f} "
                f"method={gen.best_recipe.method.value if gen.best_recipe else 'N/A'}"
            )

            # Early stopping with patience
            if gen.best_fitness < prev_best - 1e-4:
                no_improvement = 0
                prev_best = gen.best_fitness
            else:
                no_improvement += 1

            if no_improvement >= patience:
                logger.info(
                    f"[EvoMerge] Early stop at gen {gen_num} "
                    f"(no improvement for {patience} gens)"
                )
                break

            # Select survivors for next generation
            parents = gen.recipes[:self.survivors_per_gen]

        # Produce final merged model with best recipe
        best = self.best_recipe
        if best is None:
            logger.warning("[EvoMerge] No successful recipe found, using linear merge")
            best = MergeRecipe(
                method=MergeMethod.LINEAR,
                weights=[1.0] * len(finetuned_models)
            )

        final_model = execute_merge(best, base_model, finetuned_models)
        return best, final_model

    def get_stats(self) -> Dict[str, Any]:
        """Return evolution statistics."""
        return {
            "generations_completed": len(self.history),
            "best_fitness": self.best_fitness,
            "best_method": self.best_recipe.method.value if self.best_recipe else None,
            "best_recipe_id": self.best_recipe.recipe_id if self.best_recipe else None,
            "total_recipes_evaluated": sum(
                len(g.recipes) for g in self.history
            ),
            "history": [
                {
                    "generation": g.generation_num,
                    "best_fitness": g.best_fitness,
                    "best_method": g.best_recipe.method.value if g.best_recipe else None,
                    "num_recipes": len(g.recipes),
                }
                for g in self.history
            ],
        }


# ---------------------------------------------------------------------------
# Integration helper: merge checkpoints from b64 format
# ---------------------------------------------------------------------------

def evolutionary_merge_checkpoints(
    base_weights_b64: str,
    worker_checkpoints: Dict[str, Dict],  # {worker_id: {'weights': b64, 'step': int}}
    eval_fn: Optional[Callable] = None,
    max_generations: int = 8,
    population_size: int = 10
) -> Tuple[str, MergeRecipe, Dict]:
    """
    High-level function to replace CheckpointManager._merge_checkpoints().

    Args:
        base_weights_b64: Base model checkpoint (b64+zlib)
        worker_checkpoints: Dict of worker checkpoints
        eval_fn: Optional evaluation function. If None, uses default
                 (gradient norm diversity maximization)
        max_generations: Number of evolutionary generations
        population_size: Candidates per generation

    Returns:
        (merged_weights_b64, best_recipe, stats)
    """
    # Decode all checkpoints
    base = _decode_checkpoint(base_weights_b64)
    models = []
    for wid in sorted(worker_checkpoints.keys()):
        cp = worker_checkpoints[wid]
        models.append(_decode_checkpoint(cp['weights']))

    if len(models) < 2:
        # Not enough models to merge — return the one we have
        if models:
            return worker_checkpoints[sorted(worker_checkpoints.keys())[0]]['weights'], \
                   MergeRecipe(method=MergeMethod.LINEAR, weights=[1.0]), {}
        return base_weights_b64, MergeRecipe(method=MergeMethod.LINEAR, weights=[1.0]), {}

    # Default eval: minimize average distance from all models
    # (preserves information from all workers)
    if eval_fn is None:
        def eval_fn(merged: Dict[str, np.ndarray]) -> float:
            total_dist = 0.0
            for m in models:
                for key in merged:
                    if key in m:
                        total_dist += np.mean((merged[key] - m[key]) ** 2)
            return total_dist / len(models)

    merger = EvolutionaryMerger(
        population_size=population_size,
        max_generations=max_generations,
        survivors_per_gen=max(2, population_size // 3),
    )

    best_recipe, merged_model = merger.run_evolution(
        base, models, eval_fn
    )

    merged_b64 = _encode_checkpoint(merged_model)
    stats = merger.get_stats()

    logger.info(
        f"[EvoMerge] Complete: {stats['generations_completed']} gens, "
        f"best={best_recipe.method.value} fitness={best_recipe.fitness:.4f}"
    )

    return merged_b64, best_recipe, stats
