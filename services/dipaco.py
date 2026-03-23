"""
DiPaCo — Distributed Path Composition — Elysium Protocol v2, Innovation #1
=============================================================================

Instead of all workers training the SAME model, the model is decomposed
into modular "paths". Each cell trains a different path. A router selects
the best path for each input at inference time.

Adding workers = BIGGER model (more paths), not just faster training.

Key insight: Google proved with DiPaCo that 256 paths of 150M params each
EXCEEDS a 1B dense model. This inverts cluster logic: instead of splitting
a large model across expensive GPUs, you COMPOSE a large model from small
pieces on cheap GPUs.

CRITICAL: Evolutionary Merge operates INTRA-path only. Paths are composed
via router (MoE), NEVER merged inter-path (incompatible representations).

Based on: Google DeepMind "DiPaCo: Distributed Path Composition" (2024)
"""

import hashlib
import logging
import random
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import numpy as np

logger = logging.getLogger("elysium.dipaco")


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

class PathState(Enum):
    INITIALIZING = "initializing"
    TRAINING = "training"
    EVALUATING = "evaluating"
    ACTIVE = "active"        # Ready for inference
    DEGRADED = "degraded"    # Some workers lost
    RETIRED = "retired"      # Replaced by better path


@dataclass
class ModelPath:
    """
    A single path through the model.

    In transformer terms: a path is a subset of layers that form
    a complete input→output function. Multiple paths share some
    layers (embedding, final head) but have independent middle layers.
    """
    path_id: str
    path_index: int                          # 0-indexed position
    layer_indices: List[int]                 # Which layers this path uses
    shared_layer_indices: List[int]          # Layers shared with all paths
    cell_ids: List[str] = field(default_factory=list)   # Assigned cells
    state: PathState = PathState.INITIALIZING
    eval_loss: float = float("inf")
    eval_perplexity: float = float("inf")
    steps_trained: int = 0
    checkpoint_b64: Optional[str] = None
    compute_score: float = 0.0               # Total compute of assigned cells
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path_id": self.path_id,
            "path_index": self.path_index,
            "layer_indices": self.layer_indices,
            "shared_layers": self.shared_layer_indices,
            "cell_ids": self.cell_ids,
            "state": self.state.value,
            "eval_loss": self.eval_loss,
            "steps_trained": self.steps_trained,
            "compute_score": self.compute_score,
        }


@dataclass
class PathRouter:
    """
    Routes documents to paths.

    Uses hash-based routing for zero-communication assignment.
    Each document is deterministically assigned to exactly one path
    based on its content hash.

    At inference time, a learned router (lightweight MLP) selects
    the best path for each input.
    """
    num_paths: int
    routing_method: str = "hash"  # "hash" or "learned"
    # Learned router weights (trained on validation set)
    router_weights: Optional[np.ndarray] = None

    def route_document(self, document_hash: str) -> int:
        """Assign a document to a path (training time)."""
        h = int(hashlib.sha256(document_hash.encode()).hexdigest(), 16)
        return h % self.num_paths

    def route_batch(self, document_hashes: List[str]) -> Dict[int, List[int]]:
        """
        Route a batch of documents to paths.

        Returns: {path_index: [batch_indices]}
        """
        routing = defaultdict(list)
        for i, doc_hash in enumerate(document_hashes):
            path_idx = self.route_document(doc_hash)
            routing[path_idx].append(i)
        return dict(routing)

    def route_inference(self, input_embedding: np.ndarray) -> int:
        """
        Route an inference request to the best path (inference time).

        Uses learned router if available, otherwise hash-based.
        """
        if self.router_weights is not None and len(self.router_weights) > 0:
            # Simple linear router: score = embedding @ weights
            scores = input_embedding @ self.router_weights
            return int(np.argmax(scores))
        # Fallback: random (should be replaced with learned router)
        return random.randint(0, self.num_paths - 1)


# ---------------------------------------------------------------------------
# Model decomposition
# ---------------------------------------------------------------------------

@dataclass
class ModelDecomposition:
    """
    Describes how a transformer model is decomposed into paths.

    Structure:
    - Shared layers: embedding + final LM head (always shared)
    - Path-specific layers: middle transformer blocks
    - Each path gets a non-overlapping subset of middle layers

    For a 32-layer model with 4 paths:
    - Shared: layers 0-1 (embedding) + layer 31 (head)
    - Path 0: layers 2-9
    - Path 1: layers 10-17
    - Path 2: layers 18-24
    - Path 3: layers 25-30
    """
    total_layers: int
    num_paths: int
    shared_prefix: int = 2    # First N layers shared (embedding)
    shared_suffix: int = 1    # Last N layers shared (head)
    paths: List[ModelPath] = field(default_factory=list)
    router: Optional[PathRouter] = None

    def decompose(self):
        """Create path assignments from model structure."""
        available_layers = list(range(
            self.shared_prefix,
            self.total_layers - self.shared_suffix
        ))
        shared = (list(range(self.shared_prefix)) +
                  list(range(self.total_layers - self.shared_suffix,
                             self.total_layers)))

        chunk_size = len(available_layers) // self.num_paths
        self.paths = []

        for i in range(self.num_paths):
            start = i * chunk_size
            end = start + chunk_size if i < self.num_paths - 1 else len(available_layers)
            path_layers = available_layers[start:end]

            path = ModelPath(
                path_id=f"path-{i:03d}",
                path_index=i,
                layer_indices=path_layers,
                shared_layer_indices=shared,
            )
            self.paths.append(path)

        self.router = PathRouter(num_paths=self.num_paths)

        logger.info(
            f"[DiPaCo] Decomposed {self.total_layers}-layer model into "
            f"{self.num_paths} paths, {len(shared)} shared layers"
        )
        for p in self.paths:
            logger.debug(
                f"  {p.path_id}: layers {p.layer_indices[0]}-"
                f"{p.layer_indices[-1]} ({len(p.layer_indices)} layers)"
            )


def decompose_state_dict(state_dict: Dict[str, np.ndarray],
                         decomposition: ModelDecomposition
                         ) -> Tuple[Dict[str, np.ndarray],
                                    List[Dict[str, np.ndarray]]]:
    """
    Split a model state_dict into shared params + per-path params.

    Returns:
        (shared_params, [path_0_params, path_1_params, ...])
    """
    shared = {}
    path_params = [{} for _ in decomposition.paths]

    for key, value in state_dict.items():
        # Detect layer index from key name
        layer_idx = _extract_layer_index(key)

        if layer_idx is None:
            # Non-layer params (embedding, head, etc.) → shared
            shared[key] = value
        elif layer_idx in decomposition.paths[0].shared_layer_indices:
            shared[key] = value
        else:
            # Find which path owns this layer
            for i, path in enumerate(decomposition.paths):
                if layer_idx in path.layer_indices:
                    path_params[i][key] = value
                    break
            else:
                # Layer not assigned to any path → shared
                shared[key] = value

    return shared, path_params


def compose_state_dict(shared_params: Dict[str, np.ndarray],
                       path_params: List[Dict[str, np.ndarray]],
                       path_index: int
                       ) -> Dict[str, np.ndarray]:
    """
    Compose a full model state_dict from shared + one path's params.

    Used by workers to construct their training model.
    """
    composed = dict(shared_params)
    composed.update(path_params[path_index])
    return composed


def _extract_layer_index(key: str) -> Optional[int]:
    """
    Extract transformer layer index from a state_dict key.

    Handles patterns like:
    - "model.layers.5.self_attn.q_proj.weight"
    - "transformer.h.12.mlp.fc1.weight"
    - "encoder.layer.3.attention.self.query.weight"
    """
    import re
    patterns = [
        r'\.layers\.(\d+)\.',
        r'\.layer\.(\d+)\.',
        r'\.h\.(\d+)\.',
        r'\.blocks\.(\d+)\.',
        r'\.block\.(\d+)\.',
    ]
    for pattern in patterns:
        match = re.search(pattern, key)
        if match:
            return int(match.group(1))
    return None


# ---------------------------------------------------------------------------
# DiPaCo Engine
# ---------------------------------------------------------------------------

class DiPaCoEngine:
    """
    Orchestrates Distributed Path Composition across the swarm.

    Responsibilities:
    - Decompose model into paths
    - Assign paths to cells
    - Coordinate path-level DiLoCo sync
    - Manage router training
    - Compose final MoE model
    """

    def __init__(self, num_paths: int = 4,
                 shared_prefix: int = 2,
                 shared_suffix: int = 1,
                 sync_router_every: int = 100):
        self.num_paths = num_paths
        self.shared_prefix = shared_prefix
        self.shared_suffix = shared_suffix
        self.sync_router_every = sync_router_every
        self.decomposition: Optional[ModelDecomposition] = None
        self.path_metrics: Dict[str, Dict] = {}  # path_id → metrics
        self.lock = threading.Lock()

    def decompose_model(self, total_layers: int) -> ModelDecomposition:
        """
        Decompose a model into paths.

        Automatically adjusts num_paths if model is too small.
        """
        available = total_layers - self.shared_prefix - self.shared_suffix
        actual_paths = min(self.num_paths, max(1, available))

        self.decomposition = ModelDecomposition(
            total_layers=total_layers,
            num_paths=actual_paths,
            shared_prefix=self.shared_prefix,
            shared_suffix=self.shared_suffix,
        )
        self.decomposition.decompose()
        return self.decomposition

    def assign_paths_to_cells(self,
                              cell_compute_scores: Dict[str, float]
                              ) -> Dict[str, str]:
        """
        Assign paths to cells, balanced by compute power.

        More powerful cells get paths first.
        Multiple cells can train the same path (more workers = faster).

        Returns: {cell_id: path_id}
        """
        if not self.decomposition:
            raise RuntimeError("Model not decomposed yet")

        # Sort cells by compute score descending
        sorted_cells = sorted(
            cell_compute_scores.items(),
            key=lambda x: x[1],
            reverse=True
        )

        assignments = {}
        path_loads = defaultdict(float)

        for cell_id, score in sorted_cells:
            # Assign to path with least compute assigned so far
            min_path = min(
                range(len(self.decomposition.paths)),
                key=lambda i: path_loads[i]
            )
            path = self.decomposition.paths[min_path]
            path.cell_ids.append(cell_id)
            path.compute_score += score
            path_loads[min_path] += score
            assignments[cell_id] = path.path_id

        logger.info(
            f"[DiPaCo] Assigned {len(sorted_cells)} cells to "
            f"{len(self.decomposition.paths)} paths"
        )
        for p in self.decomposition.paths:
            logger.debug(
                f"  {p.path_id}: {len(p.cell_ids)} cells, "
                f"compute={p.compute_score:.1f}"
            )

        return assignments

    def update_path_metrics(self, path_id: str,
                            eval_loss: float,
                            steps_trained: int,
                            checkpoint_b64: Optional[str] = None):
        """Update training metrics for a path."""
        with self.lock:
            self.path_metrics[path_id] = {
                "eval_loss": eval_loss,
                "eval_perplexity": np.exp(min(eval_loss, 20)),
                "steps_trained": steps_trained,
                "timestamp": time.time(),
            }

            if self.decomposition:
                for p in self.decomposition.paths:
                    if p.path_id == path_id:
                        p.eval_loss = eval_loss
                        p.eval_perplexity = np.exp(min(eval_loss, 20))
                        p.steps_trained = steps_trained
                        if checkpoint_b64:
                            p.checkpoint_b64 = checkpoint_b64
                        p.state = PathState.TRAINING
                        break

    def should_respawn_path(self, path_id: str) -> bool:
        """
        Check if a path should be re-initialized (too poor performance).

        A path is respawned if its eval loss is >2x the best path's loss
        after sufficient training steps.
        """
        with self.lock:
            if not self.path_metrics:
                return False

            path_met = self.path_metrics.get(path_id)
            if not path_met or path_met["steps_trained"] < 200:
                return False

            best_loss = min(
                m["eval_loss"] for m in self.path_metrics.values()
                if m["eval_loss"] < float("inf")
            )

            return path_met["eval_loss"] > best_loss * 2.0

    def adaptive_path_spawn(self, new_cells: List[str],
                            cell_compute_scores: Dict[str, float]
                            ) -> Optional[ModelPath]:
        """
        Spawn a new path when the swarm grows.

        Called when new cells join that don't have a path assignment.
        If we have enough new compute, add a new path to increase
        model capacity.
        """
        if not self.decomposition:
            return None

        new_compute = sum(
            cell_compute_scores.get(c, 0) for c in new_cells
        )
        avg_path_compute = (
            sum(p.compute_score for p in self.decomposition.paths) /
            max(len(self.decomposition.paths), 1)
        )

        # Need at least 50% of average path compute to justify new path
        if new_compute < avg_path_compute * 0.5:
            return None

        # Create new path (would need to also split layers)
        # For now, assign new cells to the weakest existing path
        weakest = min(
            self.decomposition.paths,
            key=lambda p: p.compute_score
        )
        for cell_id in new_cells:
            weakest.cell_ids.append(cell_id)
            weakest.compute_score += cell_compute_scores.get(cell_id, 0)

        logger.info(
            f"[DiPaCo] Reinforced weakest path {weakest.path_id} "
            f"with {len(new_cells)} new cells "
            f"(compute: {weakest.compute_score:.1f})"
        )
        return weakest

    def get_inference_config(self) -> Dict[str, Any]:
        """
        Get configuration for inference with the composed model.

        At inference time: router selects best path per input,
        only that path's layers are executed.
        """
        if not self.decomposition:
            return {}

        active_paths = [
            p for p in self.decomposition.paths
            if p.state in (PathState.ACTIVE, PathState.TRAINING)
        ]

        return {
            "num_paths": len(active_paths),
            "routing_method": "hash",  # or "learned" when router is trained
            "paths": [p.to_dict() for p in active_paths],
            "shared_layers": (
                self.decomposition.paths[0].shared_layer_indices
                if self.decomposition.paths else []
            ),
            "inference_cost_per_token": f"1/{len(active_paths)} of full model",
        }

    def get_stats(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "num_paths": (
                    len(self.decomposition.paths)
                    if self.decomposition else 0
                ),
                "total_layers": (
                    self.decomposition.total_layers
                    if self.decomposition else 0
                ),
                "paths": (
                    [p.to_dict() for p in self.decomposition.paths]
                    if self.decomposition else []
                ),
                "path_metrics": dict(self.path_metrics),
            }
