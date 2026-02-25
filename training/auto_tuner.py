"""
Distributed Auto-Tuner -- Population-Based Training (PBT)

Workers with spare VRAM run micro-experiments in parallel.
Results aggregated via gossip -> coordinator picks best config.
Top 20% configs survive, bottom 20% replaced by mutations of top.
Runs during first 5% of training steps, then freezes hyperparams.

Tunable hyperparameters:
- Learning rate (log-uniform [1e-5, 1e-2])
- Batch size (powers of 2: [8, 16, 32, 64])
- Warmup ratio ([0.01, 0.1])
- Weight decay ([0.0, 0.1])
- Gradient accumulation steps ([1, 2, 4, 8])

Reference:
    Jaderberg et al., "Population Based Training of Neural Networks" (2017).
    arXiv:1711.09846
"""

import random
import math
import time
import uuid
import copy
import logging
import threading
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass, field
from collections import defaultdict

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class HyperparamConfig:
    """A single hyperparameter configuration."""
    config_id: str
    lr: float
    batch_size: int
    warmup_ratio: float
    weight_decay: float
    grad_accum_steps: int

    # Results
    loss: float = float('inf')
    eval_metric: float = 0.0
    steps_trained: int = 0
    worker_id: str = ""

    # Metadata
    generation: int = 0
    parent_id: str = ""
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        """Serialise config to a plain dict for network transmission / storage."""
        return {
            "config_id": self.config_id,
            "lr": self.lr,
            "batch_size": self.batch_size,
            "warmup_ratio": self.warmup_ratio,
            "weight_decay": self.weight_decay,
            "grad_accum_steps": self.grad_accum_steps,
            "loss": self.loss,
            "eval_metric": self.eval_metric,
            "steps_trained": self.steps_trained,
            "worker_id": self.worker_id,
            "generation": self.generation,
            "parent_id": self.parent_id,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> 'HyperparamConfig':
        """Deserialise a config from a plain dict."""
        config = cls(
            config_id=d["config_id"],
            lr=d["lr"],
            batch_size=d["batch_size"],
            warmup_ratio=d["warmup_ratio"],
            weight_decay=d["weight_decay"],
            grad_accum_steps=d["grad_accum_steps"],
        )
        config.loss = d.get("loss", float('inf'))
        config.eval_metric = d.get("eval_metric", 0.0)
        config.steps_trained = d.get("steps_trained", 0)
        config.worker_id = d.get("worker_id", "")
        config.generation = d.get("generation", 0)
        config.parent_id = d.get("parent_id", "")
        config.created_at = d.get("created_at", time.time())
        return config

    def fitness(self) -> float:
        """
        Compute a scalar fitness score for ranking.

        Lower loss is better, higher eval_metric is better.
        If eval_metric is available (non-zero), it takes priority;
        otherwise we use negative loss (higher = better fitness).
        """
        if self.eval_metric > 0:
            return self.eval_metric
        if self.loss < float('inf'):
            return -self.loss
        return -float('inf')


# ---------------------------------------------------------------------------
# Population-Based Training
# ---------------------------------------------------------------------------

class PopulationBasedTrainer:
    """
    Population-Based Training for distributed hyperparameter optimisation.

    The coordinator maintains a population of hyperparameter configs.
    Workers request configs, run micro-experiments, and report results.
    Periodically, the population evolves: top performers survive, bottom
    performers are replaced by mutated copies of the top.

    Thread-safe: all mutable state is protected by a lock so the trainer
    can be used from concurrent Flask request handlers.
    """

    PARAM_RANGES: Dict[str, tuple] = {
        'lr': (1e-5, 1e-2, 'log_uniform'),
        'batch_size': ([8, 16, 32, 64], 'categorical'),
        'warmup_ratio': (0.01, 0.1, 'uniform'),
        'weight_decay': (0.0, 0.1, 'uniform'),
        'grad_accum_steps': ([1, 2, 4, 8], 'categorical'),
    }

    # Mutation perturbation factors for continuous parameters
    _PERTURB_FACTORS = [0.8, 1.0, 1.2]  # multiply by one of these
    # Probability of re-sampling a parameter from scratch during mutation
    _RESAMPLE_PROB = 0.20

    def __init__(
        self,
        population_size: int = 20,
        exploit_fraction: float = 0.2,
        explore_fraction: float = 0.2,
        total_steps: int = 10000,
        tuning_budget_fraction: float = 0.05,
        seed: Optional[int] = None,
    ):
        if population_size < 4:
            raise ValueError(
                f"population_size must be >= 4 for PBT to work, "
                f"got {population_size}"
            )
        if not 0.0 < exploit_fraction < 1.0:
            raise ValueError(
                f"exploit_fraction must be in (0, 1), got {exploit_fraction}"
            )
        if not 0.0 < explore_fraction < 1.0:
            raise ValueError(
                f"explore_fraction must be in (0, 1), got {explore_fraction}"
            )

        self._lock = threading.Lock()
        self._population: List[HyperparamConfig] = []
        self._population_size = population_size
        self._exploit_fraction = exploit_fraction
        self._explore_fraction = explore_fraction
        self._total_steps = total_steps
        self._tuning_budget = int(total_steps * tuning_budget_fraction)
        self._generation = 0
        self._best_config: Optional[HyperparamConfig] = None
        self._frozen = False

        # Track which configs are currently assigned to workers
        self._assigned: Dict[str, str] = {}  # config_id -> worker_id
        # All configs ever created, for history / diagnostics
        self._archive: List[HyperparamConfig] = []
        # Per-generation stats
        self._generation_stats: List[dict] = []

        # RNG for reproducibility
        self._rng = random.Random(seed)

        logger.info(
            "PopulationBasedTrainer initialised: pop_size=%d exploit=%.0f%% "
            "explore=%.0f%% budget=%d/%d steps",
            population_size,
            exploit_fraction * 100,
            explore_fraction * 100,
            self._tuning_budget,
            total_steps,
        )

    # ------------------------------------------------------------------
    # Initialisation
    # ------------------------------------------------------------------

    def initialize_population(self) -> List[HyperparamConfig]:
        """
        Create initial random population.

        Generates ``population_size`` random configs, seeding the search
        space with diverse starting points.  One config is always the
        "sensible default" (lr=3e-4, batch_size=32, etc.) to ensure we
        have at least one reasonable baseline.

        Returns
        -------
        List[HyperparamConfig]
            The initial population of configs.
        """
        with self._lock:
            self._population = []
            self._generation = 0
            self._frozen = False

            # Always include a sensible default as the first member
            default_config = HyperparamConfig(
                config_id=self._make_id(),
                lr=3e-4,
                batch_size=32,
                warmup_ratio=0.03,
                weight_decay=0.01,
                grad_accum_steps=1,
                generation=0,
            )
            self._population.append(default_config)
            self._archive.append(copy.deepcopy(default_config))

            # Fill the rest with random configs
            for _ in range(self._population_size - 1):
                config = self._random_config()
                self._population.append(config)
                self._archive.append(copy.deepcopy(config))

            logger.info(
                "Population initialised with %d configs (generation 0)",
                len(self._population),
            )

            return list(self._population)

    # ------------------------------------------------------------------
    # Config assignment
    # ------------------------------------------------------------------

    def get_config_for_worker(self, worker_id: str) -> Optional[HyperparamConfig]:
        """
        Assign a config to a worker for micro-experiment.

        Picks the config that has been trained the fewest steps and is
        not currently assigned to another worker.  If all configs are
        assigned, returns None (the worker should wait or do regular
        training).

        If the population is frozen, returns the best known config
        for the worker to use as final hyperparameters.

        Parameters
        ----------
        worker_id : str
            The ID of the worker requesting a config.

        Returns
        -------
        Optional[HyperparamConfig]
            The assigned config, or None if no config is available.
        """
        with self._lock:
            if self._frozen:
                # Tuning is done -- everyone uses the best config
                if self._best_config is not None:
                    cfg = copy.deepcopy(self._best_config)
                    cfg.worker_id = worker_id
                    return cfg
                return None

            if not self._population:
                logger.warning(
                    "get_config_for_worker called before initialize_population"
                )
                return None

            # Release any previous assignment for this worker
            stale_configs = [
                cid for cid, wid in self._assigned.items()
                if wid == worker_id
            ]
            for cid in stale_configs:
                del self._assigned[cid]

            # Find unassigned configs, sorted by fewest steps trained
            assigned_ids = set(self._assigned.keys())
            available = [
                c for c in self._population
                if c.config_id not in assigned_ids
            ]

            if not available:
                logger.debug(
                    "No unassigned configs available for worker '%s'",
                    worker_id,
                )
                return None

            # Pick the one with fewest steps (least evaluated)
            available.sort(key=lambda c: c.steps_trained)
            config = available[0]
            config.worker_id = worker_id
            self._assigned[config.config_id] = worker_id

            logger.debug(
                "Assigned config '%s' to worker '%s' (lr=%.2e bs=%d "
                "steps_so_far=%d)",
                config.config_id,
                worker_id,
                config.lr,
                config.batch_size,
                config.steps_trained,
            )

            return copy.deepcopy(config)

    # ------------------------------------------------------------------
    # Result reporting
    # ------------------------------------------------------------------

    def report_result(
        self,
        config_id: str,
        loss: float,
        eval_metric: float = 0.0,
        steps_trained: int = 0,
    ) -> None:
        """
        Report result from a micro-experiment.

        Updates the config's loss, eval_metric, and steps_trained.
        Also updates the best known config if this result is better.

        Parameters
        ----------
        config_id : str
            The config that was evaluated.
        loss : float
            Training loss achieved.
        eval_metric : float
            Optional evaluation metric (accuracy, F1, etc.).
            Higher is better.
        steps_trained : int
            Number of training steps completed with this config.
        """
        with self._lock:
            config = self._find_config(config_id)
            if config is None:
                logger.warning(
                    "report_result for unknown config '%s', ignoring",
                    config_id,
                )
                return

            config.loss = loss
            config.eval_metric = eval_metric
            config.steps_trained += steps_trained

            # Release assignment
            if config_id in self._assigned:
                del self._assigned[config_id]

            # Update best config
            if (
                self._best_config is None
                or config.fitness() > self._best_config.fitness()
            ):
                self._best_config = copy.deepcopy(config)
                logger.info(
                    "New best config '%s': lr=%.2e bs=%d loss=%.6f "
                    "eval=%.6f fitness=%.6f",
                    config.config_id,
                    config.lr,
                    config.batch_size,
                    config.loss,
                    config.eval_metric,
                    config.fitness(),
                )

            logger.debug(
                "Result for config '%s': loss=%.6f eval=%.6f steps=%d",
                config_id,
                loss,
                eval_metric,
                config.steps_trained,
            )

    # ------------------------------------------------------------------
    # Evolution
    # ------------------------------------------------------------------

    def evolve(self) -> List[HyperparamConfig]:
        """
        Run one PBT evolution step: exploit top, explore/mutate bottom.

        1. Sort population by fitness (descending).
        2. Top ``exploit_fraction`` survive unchanged.
        3. Bottom ``explore_fraction`` are replaced by mutated copies of
           randomly selected top configs.
        4. Middle configs survive but get a small perturbation with 50%
           probability (mild exploration).
        5. Generation counter increments.

        Does nothing if the population is frozen.

        Returns
        -------
        List[HyperparamConfig]
            The evolved population.
        """
        with self._lock:
            if self._frozen:
                logger.info("Population is frozen, skipping evolution")
                return list(self._population)

            if not self._population:
                logger.warning("evolve() called on empty population")
                return []

            # Only evolve configs that have been evaluated at least once
            evaluated = [c for c in self._population if c.loss < float('inf')]
            unevaluated = [c for c in self._population if c.loss == float('inf')]

            if len(evaluated) < 2:
                logger.info(
                    "Not enough evaluated configs (%d) for evolution, "
                    "skipping",
                    len(evaluated),
                )
                return list(self._population)

            # Sort by fitness descending (best first)
            evaluated.sort(key=lambda c: c.fitness(), reverse=True)

            n = len(evaluated)
            n_top = max(1, int(n * self._exploit_fraction))
            n_bottom = max(1, int(n * self._explore_fraction))

            top_configs = evaluated[:n_top]
            middle_configs = evaluated[n_top:n - n_bottom]
            # bottom_configs are replaced

            # Record generation stats before mutation
            gen_stats = {
                "generation": self._generation,
                "population_size": len(self._population),
                "evaluated": len(evaluated),
                "best_fitness": top_configs[0].fitness() if top_configs else None,
                "best_loss": top_configs[0].loss if top_configs else None,
                "best_lr": top_configs[0].lr if top_configs else None,
                "median_loss": evaluated[n // 2].loss if n > 0 else None,
                "worst_loss": evaluated[-1].loss if evaluated else None,
                "timestamp": time.time(),
            }
            self._generation_stats.append(gen_stats)

            self._generation += 1
            new_population: List[HyperparamConfig] = []

            # Top configs survive unchanged
            for config in top_configs:
                new_population.append(config)

            # Middle configs get mild perturbation with 50% chance
            for config in middle_configs:
                if self._rng.random() < 0.5:
                    mutated = self._mutate(config, mild=True)
                    new_population.append(mutated)
                else:
                    new_population.append(config)

            # Bottom configs are replaced by mutations of top configs
            for _ in range(n_bottom):
                parent = self._rng.choice(top_configs)
                child = self._mutate(parent, mild=False)
                new_population.append(child)

            # Add back any unevaluated configs (they haven't had a chance yet)
            new_population.extend(unevaluated)

            # If we lost configs due to rounding, fill with new random ones
            while len(new_population) < self._population_size:
                new_population.append(self._random_config())

            # Trim if we somehow have too many
            new_population = new_population[:self._population_size]

            self._population = new_population

            # Archive all new configs
            for config in new_population:
                self._archive.append(copy.deepcopy(config))

            logger.info(
                "Evolution gen %d: top=%d mid=%d replaced=%d unevaluated=%d "
                "best_fitness=%.6f",
                self._generation,
                n_top,
                len(middle_configs),
                n_bottom,
                len(unevaluated),
                top_configs[0].fitness() if top_configs else float('-inf'),
            )

            return list(self._population)

    # ------------------------------------------------------------------
    # Mutation
    # ------------------------------------------------------------------

    def _mutate(
        self, config: HyperparamConfig, mild: bool = False
    ) -> HyperparamConfig:
        """
        Create a mutated copy of a config.

        For each hyperparameter:
        - With probability ``_RESAMPLE_PROB`` (halved if ``mild``),
          re-sample from the full range.
        - Otherwise, perturb by a random factor from ``_PERTURB_FACTORS``
          (for continuous params) or shift by +/-1 index (for categorical).

        Parameters
        ----------
        config : HyperparamConfig
            The parent config to mutate.
        mild : bool
            If True, reduce perturbation intensity (for middle-tier configs).

        Returns
        -------
        HyperparamConfig
            A new config with mutated hyperparameters.
        """
        resample_p = self._RESAMPLE_PROB * (0.5 if mild else 1.0)

        new_id = self._make_id()
        child = HyperparamConfig(
            config_id=new_id,
            lr=config.lr,
            batch_size=config.batch_size,
            warmup_ratio=config.warmup_ratio,
            weight_decay=config.weight_decay,
            grad_accum_steps=config.grad_accum_steps,
            generation=self._generation,
            parent_id=config.config_id,
        )

        # --- Learning rate (log-uniform) ---
        if self._rng.random() < resample_p:
            child.lr = self._sample_param('lr')
        else:
            factor = self._rng.choice(self._PERTURB_FACTORS)
            child.lr = config.lr * factor
            lo, hi, _ = self.PARAM_RANGES['lr']
            child.lr = max(lo, min(hi, child.lr))

        # --- Batch size (categorical) ---
        if self._rng.random() < resample_p:
            child.batch_size = self._sample_param('batch_size')
        else:
            choices = self.PARAM_RANGES['batch_size'][0]
            try:
                idx = choices.index(config.batch_size)
            except ValueError:
                idx = len(choices) // 2
            # Shift by -1, 0, or +1
            shift = self._rng.choice([-1, 0, 1]) if not mild else 0
            new_idx = max(0, min(len(choices) - 1, idx + shift))
            child.batch_size = choices[new_idx]

        # --- Warmup ratio (uniform) ---
        if self._rng.random() < resample_p:
            child.warmup_ratio = self._sample_param('warmup_ratio')
        else:
            factor = self._rng.choice(self._PERTURB_FACTORS)
            child.warmup_ratio = config.warmup_ratio * factor
            lo, hi, _ = self.PARAM_RANGES['warmup_ratio']
            child.warmup_ratio = max(lo, min(hi, child.warmup_ratio))

        # --- Weight decay (uniform) ---
        if self._rng.random() < resample_p:
            child.weight_decay = self._sample_param('weight_decay')
        else:
            # Additive perturbation for weight decay since it can be 0
            perturbation = self._rng.gauss(0, 0.01) * (0.5 if mild else 1.0)
            child.weight_decay = config.weight_decay + perturbation
            lo, hi, _ = self.PARAM_RANGES['weight_decay']
            child.weight_decay = max(lo, min(hi, child.weight_decay))

        # --- Gradient accumulation steps (categorical) ---
        if self._rng.random() < resample_p:
            child.grad_accum_steps = self._sample_param('grad_accum_steps')
        else:
            choices = self.PARAM_RANGES['grad_accum_steps'][0]
            try:
                idx = choices.index(config.grad_accum_steps)
            except ValueError:
                idx = 0
            shift = self._rng.choice([-1, 0, 1]) if not mild else 0
            new_idx = max(0, min(len(choices) - 1, idx + shift))
            child.grad_accum_steps = choices[new_idx]

        logger.debug(
            "Mutated config '%s' -> '%s' (mild=%s): lr=%.2e->%.2e "
            "bs=%d->%d wd=%.4f->%.4f",
            config.config_id,
            child.config_id,
            mild,
            config.lr,
            child.lr,
            config.batch_size,
            child.batch_size,
            config.weight_decay,
            child.weight_decay,
        )

        return child

    # ------------------------------------------------------------------
    # Random config generation
    # ------------------------------------------------------------------

    def _random_config(self) -> HyperparamConfig:
        """
        Generate a random hyperparameter config.

        Each parameter is sampled independently from its defined range.

        Returns
        -------
        HyperparamConfig
            A new randomly-initialised config.
        """
        return HyperparamConfig(
            config_id=self._make_id(),
            lr=self._sample_param('lr'),
            batch_size=self._sample_param('batch_size'),
            warmup_ratio=self._sample_param('warmup_ratio'),
            weight_decay=self._sample_param('weight_decay'),
            grad_accum_steps=self._sample_param('grad_accum_steps'),
            generation=self._generation,
        )

    def _sample_param(self, param_name: str) -> Any:
        """
        Sample a single hyperparameter from its range.

        Supported distribution types:
        - 'log_uniform': sample uniformly in log-space between (lo, hi).
        - 'uniform': sample uniformly between (lo, hi).
        - 'categorical': sample uniformly from a list of discrete values.

        Parameters
        ----------
        param_name : str
            Name of the parameter (must be a key in PARAM_RANGES).

        Returns
        -------
        Any
            The sampled value.

        Raises
        ------
        ValueError
            If param_name is not in PARAM_RANGES or the distribution type
            is unknown.
        """
        if param_name not in self.PARAM_RANGES:
            raise ValueError(f"Unknown parameter: '{param_name}'")

        spec = self.PARAM_RANGES[param_name]

        if spec[-1] == 'log_uniform':
            lo, hi, _ = spec
            log_lo = math.log(lo)
            log_hi = math.log(hi)
            return math.exp(self._rng.uniform(log_lo, log_hi))

        elif spec[-1] == 'uniform':
            lo, hi, _ = spec
            return self._rng.uniform(lo, hi)

        elif spec[-1] == 'categorical':
            choices, _ = spec
            return self._rng.choice(choices)

        else:
            raise ValueError(
                f"Unknown distribution type '{spec[-1]}' for param '{param_name}'"
            )

    # ------------------------------------------------------------------
    # Best config
    # ------------------------------------------------------------------

    def get_best_config(self) -> Optional[HyperparamConfig]:
        """
        Return the best config found so far.

        Returns a deep copy so the caller cannot corrupt internal state.

        Returns
        -------
        Optional[HyperparamConfig]
            The config with the highest fitness, or None if no results
            have been reported yet.
        """
        with self._lock:
            if self._best_config is not None:
                return copy.deepcopy(self._best_config)
            return None

    # ------------------------------------------------------------------
    # Tuning phase management
    # ------------------------------------------------------------------

    def is_tuning_phase(self, current_step: int) -> bool:
        """
        Check if we are still in the tuning phase.

        The tuning phase lasts for the first ``tuning_budget_fraction``
        of total training steps.  After that, hyperparameters are frozen.

        Parameters
        ----------
        current_step : int
            The current global training step.

        Returns
        -------
        bool
            True if tuning is still active.
        """
        with self._lock:
            if self._frozen:
                return False
            return current_step < self._tuning_budget

    def should_freeze(self, current_step: int) -> bool:
        """
        Check if tuning should be frozen (past budget).

        If the budget has been exceeded and the population is not yet
        frozen, this method freezes it and returns True.  Subsequent
        calls return False (already frozen).

        Parameters
        ----------
        current_step : int
            The current global training step.

        Returns
        -------
        bool
            True if tuning was just frozen by this call.
        """
        with self._lock:
            if self._frozen:
                return False

            if current_step >= self._tuning_budget:
                self._frozen = True

                # Make sure we have a best config
                if self._best_config is None and self._population:
                    evaluated = [
                        c for c in self._population if c.loss < float('inf')
                    ]
                    if evaluated:
                        evaluated.sort(
                            key=lambda c: c.fitness(), reverse=True
                        )
                        self._best_config = copy.deepcopy(evaluated[0])

                best_desc = "none"
                if self._best_config:
                    best_desc = (
                        f"lr={self._best_config.lr:.2e} "
                        f"bs={self._best_config.batch_size} "
                        f"wd={self._best_config.weight_decay:.4f} "
                        f"warmup={self._best_config.warmup_ratio:.3f} "
                        f"accum={self._best_config.grad_accum_steps} "
                        f"loss={self._best_config.loss:.6f}"
                    )

                logger.info(
                    "Hyperparameter tuning FROZEN at step %d/%d "
                    "(gen %d, %d configs evaluated). Best: %s",
                    current_step,
                    self._total_steps,
                    self._generation,
                    len([c for c in self._population if c.loss < float('inf')]),
                    best_desc,
                )
                return True

            return False

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        """
        Return auto-tuning statistics.

        Returns
        -------
        dict
            Comprehensive statistics including population state, best
            config, generation history, and tuning phase status.
        """
        with self._lock:
            # Population summary
            evaluated = [c for c in self._population if c.loss < float('inf')]
            losses = [c.loss for c in evaluated]
            lrs = [c.lr for c in evaluated]

            pop_configs = [
                {
                    "config_id": c.config_id,
                    "lr": c.lr,
                    "batch_size": c.batch_size,
                    "warmup_ratio": round(c.warmup_ratio, 4),
                    "weight_decay": round(c.weight_decay, 4),
                    "grad_accum_steps": c.grad_accum_steps,
                    "loss": round(c.loss, 6) if c.loss < float('inf') else None,
                    "eval_metric": round(c.eval_metric, 6),
                    "steps_trained": c.steps_trained,
                    "fitness": round(c.fitness(), 6) if c.loss < float('inf') else None,
                    "generation": c.generation,
                    "worker_id": c.worker_id,
                }
                for c in sorted(
                    self._population,
                    key=lambda c: c.fitness(),
                    reverse=True,
                )
            ]

            best_dict = None
            if self._best_config is not None:
                best_dict = self._best_config.to_dict()
                best_dict["fitness"] = round(self._best_config.fitness(), 6)

            return {
                "frozen": self._frozen,
                "generation": self._generation,
                "population_size": len(self._population),
                "evaluated_count": len(evaluated),
                "tuning_budget_steps": self._tuning_budget,
                "total_steps": self._total_steps,
                "best_config": best_dict,
                "population": pop_configs,
                "loss_stats": {
                    "min": round(min(losses), 6) if losses else None,
                    "max": round(max(losses), 6) if losses else None,
                    "mean": round(sum(losses) / len(losses), 6) if losses else None,
                    "median": round(
                        sorted(losses)[len(losses) // 2], 6
                    ) if losses else None,
                },
                "lr_stats": {
                    "min": min(lrs) if lrs else None,
                    "max": max(lrs) if lrs else None,
                    "mean": sum(lrs) / len(lrs) if lrs else None,
                },
                "generation_history": self._generation_stats[-10:],
                "total_configs_created": len(self._archive),
                "assigned_count": len(self._assigned),
            }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _find_config(self, config_id: str) -> Optional[HyperparamConfig]:
        """Find a config in the current population by ID."""
        for config in self._population:
            if config.config_id == config_id:
                return config
        return None

    def _make_id(self) -> str:
        """Generate a unique config ID."""
        return f"cfg_{uuid.uuid4().hex[:12]}"
