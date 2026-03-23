"""
Speculative Training Branches — Elysium Protocol v2, Innovation #5
====================================================================

Instead of all workers following the same path in the loss landscape,
different cells explore DIFFERENT DIRECTIONS simultaneously. At sync
points, the best branch is selected and others are discarded (or merged).

Analogous to speculative execution in CPUs, but for training:
- Step 0-K: all train the same base
- Step K: fork into N branches with different hyperparameters
- Step K+M: evaluate all branches, winner becomes new base
- Repeat: progressive refinement

This turns heterogeneity into an ADVANTAGE:
  more cells = more branches = wider exploration

The system naturally performs hyperparameter search as a byproduct
of distributed training.
"""

import copy
import hashlib
import logging
import random
import statistics
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger("elysium.speculative_training")


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

class BranchState(Enum):
    ACTIVE = "active"
    EVALUATING = "evaluating"
    WINNER = "winner"
    PRUNED = "pruned"
    MERGED = "merged"


@dataclass
class HyperparamConfig:
    """Hyperparameter configuration for a training branch."""
    learning_rate: float = 2e-4
    warmup_steps: int = 100
    weight_decay: float = 0.01
    lr_scheduler: str = "cosine"
    gradient_accumulation: int = 4
    max_grad_norm: float = 1.0
    lora_rank: int = 16
    lora_alpha: int = 32
    lora_dropout: float = 0.05
    label_smoothing: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "learning_rate": self.learning_rate,
            "warmup_steps": self.warmup_steps,
            "weight_decay": self.weight_decay,
            "lr_scheduler": self.lr_scheduler,
            "gradient_accumulation": self.gradient_accumulation,
            "max_grad_norm": self.max_grad_norm,
            "lora_rank": self.lora_rank,
            "lora_alpha": self.lora_alpha,
            "lora_dropout": self.lora_dropout,
            "label_smoothing": self.label_smoothing,
        }

    @classmethod
    def from_dict(cls, d: Dict) -> "HyperparamConfig":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class TrainingBranch:
    """A speculative training branch."""
    branch_id: str
    base_step: int                           # Step where this branch forked
    hyperparams: HyperparamConfig
    cell_id: Optional[str] = None            # Assigned cell
    state: BranchState = BranchState.ACTIVE
    eval_loss: float = float("inf")
    eval_perplexity: float = float("inf")
    steps_trained: int = 0
    checkpoint_b64: Optional[str] = None     # Latest checkpoint
    created_at: float = field(default_factory=time.time)
    parent_branch_id: Optional[str] = None   # Branch this was forked from

    def to_dict(self) -> Dict[str, Any]:
        return {
            "branch_id": self.branch_id,
            "base_step": self.base_step,
            "hyperparams": self.hyperparams.to_dict(),
            "cell_id": self.cell_id,
            "state": self.state.value,
            "eval_loss": self.eval_loss,
            "eval_perplexity": self.eval_perplexity,
            "steps_trained": self.steps_trained,
            "parent_branch_id": self.parent_branch_id,
        }


@dataclass
class SpeculativeGeneration:
    """One generation of speculative branches."""
    generation_num: int
    base_step: int
    branches: List[TrainingBranch]
    winner: Optional[TrainingBranch] = None
    timestamp: float = field(default_factory=time.time)


# ---------------------------------------------------------------------------
# Hyperparameter mutation
# ---------------------------------------------------------------------------

def mutate_hyperparams(base: HyperparamConfig,
                       mutation_strength: float = 0.3,
                       ) -> HyperparamConfig:
    """
    Create a mutated variant of hyperparameters.

    Uses log-normal perturbation for learning rate (multiplicative)
    and gaussian perturbation for other params.
    """
    new = copy.deepcopy(base)

    # Learning rate: log-normal perturbation (multiplicative)
    if random.random() < 0.8:
        factor = np.exp(random.gauss(0, mutation_strength))
        new.learning_rate = np.clip(base.learning_rate * factor, 1e-6, 1e-2)

    # Warmup steps: gaussian perturbation
    if random.random() < 0.5:
        delta = int(random.gauss(0, base.warmup_steps * mutation_strength))
        new.warmup_steps = max(0, base.warmup_steps + delta)

    # Weight decay: log-normal
    if random.random() < 0.4:
        factor = np.exp(random.gauss(0, mutation_strength * 0.5))
        new.weight_decay = np.clip(base.weight_decay * factor, 0, 0.3)

    # Scheduler: random switch (rare)
    if random.random() < 0.15:
        new.lr_scheduler = random.choice(["cosine", "linear", "constant"])

    # Gradient accumulation: discrete mutation
    if random.random() < 0.3:
        new.gradient_accumulation = random.choice([1, 2, 4, 8, 16])

    # Max grad norm
    if random.random() < 0.3:
        new.max_grad_norm = np.clip(
            base.max_grad_norm + random.gauss(0, 0.3), 0.1, 5.0
        )

    # LoRA params (rare — these are structural)
    if random.random() < 0.2:
        new.lora_rank = random.choice([8, 16, 32, 64])
        new.lora_alpha = new.lora_rank * 2

    if random.random() < 0.2:
        new.lora_dropout = np.clip(
            base.lora_dropout + random.gauss(0, 0.02), 0, 0.2
        )

    # Label smoothing
    if random.random() < 0.2:
        new.label_smoothing = np.clip(
            base.label_smoothing + random.gauss(0, 0.03), 0, 0.2
        )

    return new


def crossover_hyperparams(parent_a: HyperparamConfig,
                          parent_b: HyperparamConfig) -> HyperparamConfig:
    """Uniform crossover between two parent configs."""
    fields = list(HyperparamConfig.__dataclass_fields__.keys())
    child_dict = {}
    for f in fields:
        if random.random() < 0.5:
            child_dict[f] = getattr(parent_a, f)
        else:
            child_dict[f] = getattr(parent_b, f)
    return HyperparamConfig(**child_dict)


# ---------------------------------------------------------------------------
# SpeculativeTrainer
# ---------------------------------------------------------------------------

class SpeculativeTrainer:
    """
    Orchestrates speculative training branches across cells.

    Lifecycle:
    1. create_branches(): Fork N branches from current base
    2. Cells train their assigned branches independently
    3. evaluate_branches(): Fast eval on validation set
    4. select_winner(): Best branch becomes new base
    5. Repeat from step 1

    The system progressively narrows the search space:
    - Early generations: high mutation (explore broadly)
    - Later generations: low mutation (exploit best region)
    """

    def __init__(self,
                 num_branches: int = 4,
                 steps_per_branch: int = 500,
                 eval_samples: int = 200,
                 exploration_decay: float = 0.85):
        self.num_branches = num_branches
        self.steps_per_branch = steps_per_branch
        self.eval_samples = eval_samples
        self.exploration_decay = exploration_decay
        self.generations: List[SpeculativeGeneration] = []
        self.current_base_config: Optional[HyperparamConfig] = None
        self.current_base_checkpoint: Optional[str] = None
        self.mutation_strength = 0.5  # Decays over generations

    def create_branches(self,
                        base_step: int,
                        base_config: HyperparamConfig,
                        base_checkpoint: Optional[str] = None,
                        num_branches: Optional[int] = None,
                        ) -> List[TrainingBranch]:
        """
        Create N speculative branches from the current base.

        Branch 0 is always the "control" (unchanged hyperparams).
        Branches 1..N-1 are mutations of the base.
        """
        n = num_branches or self.num_branches
        self.current_base_config = base_config
        self.current_base_checkpoint = base_checkpoint

        branches = []

        # Branch 0: control (same hyperparams)
        control = TrainingBranch(
            branch_id=self._gen_branch_id(base_step, 0),
            base_step=base_step,
            hyperparams=copy.deepcopy(base_config),
            checkpoint_b64=base_checkpoint,
        )
        branches.append(control)

        # Branches 1..N-1: mutations
        for i in range(1, n):
            mutated_config = mutate_hyperparams(
                base_config, self.mutation_strength
            )
            branch = TrainingBranch(
                branch_id=self._gen_branch_id(base_step, i),
                base_step=base_step,
                hyperparams=mutated_config,
                checkpoint_b64=base_checkpoint,
            )
            branches.append(branch)

        logger.info(
            f"[Speculative] Created {n} branches at step {base_step}, "
            f"mutation_strength={self.mutation_strength:.2f}"
        )
        for b in branches:
            logger.debug(
                f"  Branch {b.branch_id}: "
                f"lr={b.hyperparams.learning_rate:.2e}, "
                f"warmup={b.hyperparams.warmup_steps}, "
                f"wd={b.hyperparams.weight_decay:.4f}"
            )

        return branches

    def assign_branches_to_cells(self,
                                 branches: List[TrainingBranch],
                                 cell_ids: List[str],
                                 cell_compute_scores: Optional[Dict[str, float]] = None
                                 ) -> Dict[str, TrainingBranch]:
        """
        Assign branches to cells.

        Strategy:
        - Control branch → strongest cell (most reliable evaluation)
        - Riskier branches → cells with more compute (can handle variance)
        - If more cells than branches: multiple cells per branch (replication)
        - If more branches than cells: drop excess branches
        """
        if not cell_ids:
            return {}

        assignments = {}

        if cell_compute_scores:
            # Sort cells by compute score descending
            sorted_cells = sorted(
                cell_ids,
                key=lambda c: cell_compute_scores.get(c, 0),
                reverse=True
            )
        else:
            sorted_cells = list(cell_ids)

        for i, branch in enumerate(branches[:len(sorted_cells)]):
            cell_id = sorted_cells[i % len(sorted_cells)]
            branch.cell_id = cell_id
            assignments[cell_id] = branch

        return assignments

    def update_branch(self, branch_id: str, steps_trained: int,
                      eval_loss: float, checkpoint_b64: Optional[str] = None):
        """Update a branch with training results from its cell."""
        for gen in reversed(self.generations):
            for branch in gen.branches:
                if branch.branch_id == branch_id:
                    branch.steps_trained = steps_trained
                    branch.eval_loss = eval_loss
                    if eval_loss > 0:
                        branch.eval_perplexity = np.exp(min(eval_loss, 20))
                    if checkpoint_b64:
                        branch.checkpoint_b64 = checkpoint_b64
                    return

    def select_winner(self,
                      branches: List[TrainingBranch],
                      generation_num: int
                      ) -> Optional[TrainingBranch]:
        """
        Select the winning branch from evaluated candidates.

        Selection: lowest eval_loss wins.
        Tie-breaking: prefer control branch (stability).
        """
        evaluated = [b for b in branches
                     if b.eval_loss < float("inf") and
                     b.state == BranchState.ACTIVE]

        if not evaluated:
            logger.warning("[Speculative] No branches evaluated successfully")
            return None

        # Sort by eval loss
        evaluated.sort(key=lambda b: b.eval_loss)
        winner = evaluated[0]
        winner.state = BranchState.WINNER

        # Mark others as pruned
        for b in branches:
            if b.branch_id != winner.branch_id:
                b.state = BranchState.PRUNED

        # Update base config for next generation
        self.current_base_config = winner.hyperparams
        self.current_base_checkpoint = winner.checkpoint_b64

        # Decay mutation strength (exploit more, explore less)
        self.mutation_strength *= self.exploration_decay

        gen = SpeculativeGeneration(
            generation_num=generation_num,
            base_step=winner.base_step,
            branches=branches,
            winner=winner,
        )
        self.generations.append(gen)

        logger.info(
            f"[Speculative] Gen {generation_num} winner: "
            f"{winner.branch_id} (loss={winner.eval_loss:.4f}, "
            f"lr={winner.hyperparams.learning_rate:.2e})"
        )

        return winner

    def branch_and_bound(self, branches: List[TrainingBranch],
                         threshold_multiplier: float = 1.5
                         ) -> List[TrainingBranch]:
        """
        Early pruning: kill branches that are clearly worse than the best.

        Called periodically during training (not just at eval time).
        Branches with loss > best_loss * threshold are killed early,
        freeing their cells for better work.
        """
        active = [b for b in branches
                  if b.state == BranchState.ACTIVE and b.eval_loss < float("inf")]

        if len(active) < 2:
            return branches

        best_loss = min(b.eval_loss for b in active)
        threshold = best_loss * threshold_multiplier

        pruned_count = 0
        for b in branches:
            if (b.state == BranchState.ACTIVE and
                b.eval_loss > threshold and
                b.eval_loss < float("inf")):
                b.state = BranchState.PRUNED
                pruned_count += 1

        if pruned_count > 0:
            logger.info(
                f"[Speculative] Branch-and-bound: pruned {pruned_count} "
                f"branches (threshold={threshold:.4f})"
            )

        return branches

    def get_stats(self) -> Dict[str, Any]:
        return {
            "total_generations": len(self.generations),
            "current_mutation_strength": round(self.mutation_strength, 3),
            "current_base_lr": (
                self.current_base_config.learning_rate
                if self.current_base_config else None
            ),
            "generations": [
                {
                    "num": g.generation_num,
                    "base_step": g.base_step,
                    "num_branches": len(g.branches),
                    "winner_id": g.winner.branch_id if g.winner else None,
                    "winner_loss": g.winner.eval_loss if g.winner else None,
                    "winner_lr": (
                        g.winner.hyperparams.learning_rate
                        if g.winner else None
                    ),
                }
                for g in self.generations
            ],
        }

    @staticmethod
    def _gen_branch_id(base_step: int, index: int) -> str:
        raw = f"branch-{base_step}-{index}-{time.time()}"
        return hashlib.sha256(raw.encode()).hexdigest()[:12]
