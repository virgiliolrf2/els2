"""
Knowledge Bank — Skill Vector Extraction, Storage, and Model Merging

Recycles knowledge from previous training runs so new trainings start "80% done".
Each completed training contributes "skill vectors" (LoRA deltas categorized by
domain) to a searchable bank. New jobs find relevant skills and compose an
initialization that dramatically accelerates convergence.

Key concepts:
  - SkillVector: A LoRA delta + metadata from a completed training
  - KnowledgeBank: Storage + FAISS index for similarity search
  - Model Merging: TIES, DARE, Task Arithmetic, SLERP for combining skills

References:
  - "Resolving Interference When Merging Models" (Yadav et al., 2023) — TIES
  - "Language Models are Super Mario" (Yu et al., 2023) — DARE
  - "Editing Models with Task Arithmetic" (Ilharco et al., 2023)
"""

import os
import json
import time
import hashlib
import logging
from dataclasses import dataclass, field, asdict
from typing import Optional, Dict, Any, List, Tuple
from pathlib import Path

import torch
import numpy as np

logger = logging.getLogger("services.knowledge_bank")


# ---------------------------------------------------------------------------
# SkillVector — represents knowledge from one training
# ---------------------------------------------------------------------------

@dataclass
class SkillVector:
    """A learned skill extracted from a completed training job."""
    vector_id: str
    source_job_id: str
    source_model: str
    domain_tags: List[str] = field(default_factory=list)
    quality_score: float = 0.0
    usage_count: int = 0
    total_royalties: float = 0.0
    owner_wallet_id: str = ""
    description: str = ""
    embedding: Optional[np.ndarray] = None
    weights_path: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0
    is_public: bool = True

    def to_dict(self) -> dict:
        d = asdict(self)
        if d.get("embedding") is not None:
            d["embedding"] = d["embedding"].tolist()
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "SkillVector":
        if d.get("embedding") is not None and isinstance(d["embedding"], list):
            d["embedding"] = np.array(d["embedding"], dtype=np.float32)
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


# ---------------------------------------------------------------------------
# Model Merging Strategies
# ---------------------------------------------------------------------------

def _ties_merge(
    task_vectors: List[Dict[str, torch.Tensor]],
    weights: Optional[List[float]] = None,
    density: float = 0.5,
) -> Dict[str, torch.Tensor]:
    """
    TIES Merging: Trim, Elect Sign, Disjoint Merge.

    1. Trim: zero out bottom (1-density) fraction of each vector
    2. Elect Sign: for each parameter, take majority sign across vectors
    3. Merge: average only values matching the elected sign

    Ref: Yadav et al., 2023
    """
    if not task_vectors:
        return {}

    if weights is None:
        weights = [1.0 / len(task_vectors)] * len(task_vectors)

    keys = task_vectors[0].keys()
    merged = {}

    for key in keys:
        tensors = [tv[key].float() for tv in task_vectors if key in tv]
        if not tensors:
            continue

        # 1. Trim: keep only top-density fraction (by magnitude)
        trimmed = []
        for t in tensors:
            flat = t.flatten()
            k = max(1, int(len(flat) * density))
            threshold = flat.abs().topk(k).values[-1]
            mask = flat.abs() >= threshold
            trimmed_flat = flat * mask.float()
            trimmed.append(trimmed_flat.view(t.shape))

        # 2. Elect Sign: majority vote
        stacked = torch.stack(trimmed)
        sign_sum = stacked.sign().sum(dim=0)
        elected_sign = sign_sum.sign()

        # 3. Merge: average values matching elected sign
        result = torch.zeros_like(trimmed[0])
        count = torch.zeros_like(trimmed[0])
        for i, t in enumerate(trimmed):
            mask = (t.sign() == elected_sign) | (elected_sign == 0)
            result += weights[i] * t * mask.float()
            count += mask.float() * weights[i]

        count = count.clamp(min=1e-8)
        merged[key] = result / count

    return merged


def _dare_merge(
    task_vectors: List[Dict[str, torch.Tensor]],
    weights: Optional[List[float]] = None,
    drop_rate: float = 0.5,
    seed: int = 42,
) -> Dict[str, torch.Tensor]:
    """
    DARE Merging: Drop And Rescale.

    For each task vector:
    1. Randomly drop (1-p) fraction of delta values
    2. Rescale remaining by 1/p to preserve expected magnitude
    3. Average the rescaled vectors

    Ref: Yu et al., 2023
    """
    if not task_vectors:
        return {}

    if weights is None:
        weights = [1.0 / len(task_vectors)] * len(task_vectors)

    torch.manual_seed(seed)
    keys = task_vectors[0].keys()
    merged = {}

    keep_rate = 1.0 - drop_rate

    for key in keys:
        tensors = [tv[key].float() for tv in task_vectors if key in tv]
        if not tensors:
            continue

        result = torch.zeros_like(tensors[0])
        for i, t in enumerate(tensors):
            # Drop & Rescale
            mask = (torch.rand_like(t) < keep_rate).float()
            dropped = t * mask / max(keep_rate, 1e-8)
            result += weights[i] * dropped

        merged[key] = result

    return merged


def _task_arithmetic_merge(
    task_vectors: List[Dict[str, torch.Tensor]],
    weights: Optional[List[float]] = None,
) -> Dict[str, torch.Tensor]:
    """
    Task Arithmetic: weighted sum of task vectors.
    Simple but effective for combining complementary skills.

    Ref: Ilharco et al., 2023
    """
    if not task_vectors:
        return {}

    if weights is None:
        weights = [1.0 / len(task_vectors)] * len(task_vectors)

    keys = task_vectors[0].keys()
    merged = {}

    for key in keys:
        tensors = [tv[key].float() for tv in task_vectors if key in tv]
        if not tensors:
            continue
        result = torch.zeros_like(tensors[0])
        for i, t in enumerate(tensors):
            result += weights[i] * t
        merged[key] = result

    return merged


def _slerp_merge(
    vector_a: Dict[str, torch.Tensor],
    vector_b: Dict[str, torch.Tensor],
    t: float = 0.5,
) -> Dict[str, torch.Tensor]:
    """
    Spherical Linear Interpolation (SLERP) between two task vectors.
    Better than linear interpolation for high-dimensional spaces.
    """
    merged = {}
    for key in vector_a:
        if key not in vector_b:
            merged[key] = vector_a[key]
            continue

        a = vector_a[key].float().flatten()
        b = vector_b[key].float().flatten()

        # Compute angle
        dot = torch.dot(a, b) / (a.norm() * b.norm() + 1e-8)
        dot = dot.clamp(-1, 1)
        omega = torch.acos(dot)

        if omega.abs() < 1e-6:
            # Vectors are nearly parallel, use linear interpolation
            merged[key] = ((1 - t) * vector_a[key] + t * vector_b[key])
        else:
            sin_omega = torch.sin(omega)
            merged[key] = (
                (torch.sin((1 - t) * omega) / sin_omega) * vector_a[key] +
                (torch.sin(t * omega) / sin_omega) * vector_b[key]
            )

    return merged


MERGE_STRATEGIES = {
    "ties": _ties_merge,
    "dare": _dare_merge,
    "task_arithmetic": _task_arithmetic_merge,
}


# ---------------------------------------------------------------------------
# Knowledge Bank
# ---------------------------------------------------------------------------

class KnowledgeBank:
    """
    Storage and retrieval system for skill vectors.

    Stores LoRA deltas from completed trainings, indexed by domain
    embeddings for fast similarity search. Supports model merging
    to compose initializations from multiple skill vectors.
    """

    def __init__(self, storage_dir: str, db=None):
        self.storage_dir = Path(storage_dir)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.vectors_dir = self.storage_dir / "vectors"
        self.vectors_dir.mkdir(exist_ok=True)
        self.db = db
        self._index: Dict[str, SkillVector] = {}
        self._embeddings: Optional[np.ndarray] = None
        self._embedding_ids: List[str] = []
        self._load_index()

    def _load_index(self):
        """Load skill vector metadata from disk."""
        index_path = self.storage_dir / "index.json"
        if index_path.exists():
            try:
                with open(index_path, 'r') as f:
                    data = json.load(f)
                for item in data:
                    sv = SkillVector.from_dict(item)
                    self._index[sv.vector_id] = sv
                self._rebuild_embeddings()
                logger.info(f"[KB] Loaded {len(self._index)} skill vectors from index")
            except Exception as e:
                logger.warning(f"[KB] Failed to load index: {e}")

    def _save_index(self):
        """Persist index to disk."""
        index_path = self.storage_dir / "index.json"
        data = [sv.to_dict() for sv in self._index.values()]
        with open(index_path, 'w') as f:
            json.dump(data, f, default=str)

    def _rebuild_embeddings(self):
        """Rebuild embedding matrix for similarity search."""
        self._embedding_ids = []
        embeddings = []
        for vid, sv in self._index.items():
            if sv.embedding is not None:
                self._embedding_ids.append(vid)
                embeddings.append(sv.embedding)
        if embeddings:
            self._embeddings = np.stack(embeddings)
        else:
            self._embeddings = None

    def _compute_embedding(self, lora_state: Dict[str, torch.Tensor], domain_tags: List[str]) -> np.ndarray:
        """
        Compute a fixed-size embedding for a skill vector.
        Uses a combination of weight statistics and domain tag hashing.
        """
        # Weight statistics (128-dim)
        stats = []
        for key in sorted(lora_state.keys())[:32]:
            t = lora_state[key].float()
            stats.extend([
                t.mean().item(),
                t.std().item(),
                t.abs().mean().item(),
                t.norm().item() / max(t.numel(), 1),
            ])
        # Pad/truncate to 128 dims
        stats = stats[:128]
        stats.extend([0.0] * (128 - len(stats)))

        # Domain tag hash (32-dim)
        tag_hash = np.zeros(32, dtype=np.float32)
        for tag in domain_tags:
            h = hashlib.md5(tag.encode()).digest()
            for i in range(32):
                tag_hash[i] += h[i % len(h)] / 255.0

        embedding = np.concatenate([np.array(stats, dtype=np.float32), tag_hash])
        # L2 normalize
        norm = np.linalg.norm(embedding)
        if norm > 0:
            embedding /= norm
        return embedding

    # ----- Core Operations -----

    def extract_skill_vector(
        self,
        job_id: str,
        trained_state_dict: Dict[str, torch.Tensor],
        base_state_dict: Dict[str, torch.Tensor],
        source_model: str,
        domain_tags: List[str],
        owner_wallet_id: str = "",
        metadata: Optional[dict] = None,
        quality_score: float = 0.0,
    ) -> SkillVector:
        """
        Extract a skill vector from a completed training.

        Computes delta = trained - base for all matching keys,
        then stores as a reusable LoRA-like adapter.
        """
        # Compute delta
        delta = {}
        for key in trained_state_dict:
            if key in base_state_dict:
                diff = trained_state_dict[key].cpu().float() - base_state_dict[key].cpu().float()
                if diff.abs().max().item() > 1e-8:  # Only store non-zero deltas
                    delta[key] = diff

        if not delta:
            logger.warning(f"[KB] No significant deltas found for job {job_id}")
            return None

        # Generate ID
        vector_id = hashlib.sha256(
            f"{job_id}-{time.time()}".encode()
        ).hexdigest()[:16]

        # Compute embedding
        embedding = self._compute_embedding(delta, domain_tags)

        # Save weights
        weights_path = str(self.vectors_dir / f"{vector_id}.pt")
        torch.save(delta, weights_path)

        # Create SkillVector
        sv = SkillVector(
            vector_id=vector_id,
            source_job_id=job_id,
            source_model=source_model,
            domain_tags=domain_tags,
            quality_score=quality_score,
            owner_wallet_id=owner_wallet_id,
            embedding=embedding,
            weights_path=weights_path,
            metadata=metadata or {},
            created_at=time.time(),
        )

        self._index[vector_id] = sv
        self._rebuild_embeddings()
        self._save_index()

        logger.info(
            f"[KB] Extracted skill vector {vector_id} from job {job_id}: "
            f"{len(delta)} layers, tags={domain_tags}"
        )
        return sv

    def find_relevant_skills(
        self,
        query_tags: Optional[List[str]] = None,
        query_embedding: Optional[np.ndarray] = None,
        base_model: Optional[str] = None,
        top_k: int = 5,
        min_quality: float = 0.0,
    ) -> List[Tuple[SkillVector, float]]:
        """
        Find skill vectors most relevant to a given task.

        Returns list of (SkillVector, similarity_score) sorted by relevance.
        """
        candidates = []

        for vid, sv in self._index.items():
            # Filter by base model compatibility
            if base_model and sv.source_model != base_model:
                continue
            # Filter by quality
            if sv.quality_score < min_quality:
                continue
            if not sv.is_public:
                continue
            candidates.append(sv)

        if not candidates:
            return []

        # Score candidates
        scored = []
        for sv in candidates:
            score = 0.0

            # Tag overlap score
            if query_tags and sv.domain_tags:
                overlap = len(set(query_tags) & set(sv.domain_tags))
                tag_score = overlap / max(len(set(query_tags) | set(sv.domain_tags)), 1)
                score += tag_score * 5.0

            # Embedding similarity (cosine)
            if query_embedding is not None and sv.embedding is not None:
                cos_sim = np.dot(query_embedding, sv.embedding) / (
                    np.linalg.norm(query_embedding) * np.linalg.norm(sv.embedding) + 1e-8
                )
                score += cos_sim * 3.0

            # Quality bonus
            score += sv.quality_score * 2.0

            # Usage popularity bonus (log scale)
            score += np.log1p(sv.usage_count) * 0.5

            scored.append((sv, score))

        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_k]

    def compose_initialization(
        self,
        skill_vectors: List[SkillVector],
        strategy: str = "ties",
        weights: Optional[List[float]] = None,
        **kwargs,
    ) -> Dict[str, torch.Tensor]:
        """
        Compose multiple skill vectors into a single initialization.

        Strategies:
          - ties: TIES merging (trim + elect sign + merge) — best for many vectors
          - dare: DARE (drop and rescale) — good for similar vectors
          - task_arithmetic: weighted sum — simple, good for few vectors
          - slerp: spherical interpolation — best for exactly 2 vectors
        """
        if not skill_vectors:
            return {}

        # Load weight deltas
        task_vectors = []
        for sv in skill_vectors:
            if os.path.exists(sv.weights_path):
                delta = torch.load(sv.weights_path, map_location="cpu", weights_only=True)
                task_vectors.append(delta)
            else:
                logger.warning(f"[KB] Weights not found: {sv.weights_path}")

        if not task_vectors:
            return {}

        if strategy == "slerp" and len(task_vectors) == 2:
            t = kwargs.get("t", 0.5)
            return _slerp_merge(task_vectors[0], task_vectors[1], t)
        elif strategy in MERGE_STRATEGIES:
            return MERGE_STRATEGIES[strategy](task_vectors, weights, **kwargs)
        else:
            return _task_arithmetic_merge(task_vectors, weights)

    def apply_initialization(
        self,
        model: torch.nn.Module,
        composed_delta: Dict[str, torch.Tensor],
        alpha: float = 1.0,
    ):
        """
        Apply a composed skill vector to a model.

        Adds the delta to matching parameters: param += alpha * delta
        """
        applied = 0
        model_state = model.state_dict()
        for key, delta in composed_delta.items():
            if key in model_state:
                model_state[key] = model_state[key].float() + alpha * delta.float()
                applied += 1
        model.load_state_dict(model_state, strict=False)
        logger.info(f"[KB] Applied initialization: {applied}/{len(composed_delta)} parameters")

    def record_usage(self, vector_ids: List[str], consumer_job_id: str, contribution_score: float = 0.0):
        """Record that skill vectors were used, increment usage counts."""
        for vid in vector_ids:
            if vid in self._index:
                self._index[vid].usage_count += 1
        self._save_index()

    # ----- Query helpers -----

    def get_vector(self, vector_id: str) -> Optional[SkillVector]:
        return self._index.get(vector_id)

    def list_vectors(
        self,
        base_model: Optional[str] = None,
        domain: Optional[str] = None,
        limit: int = 50,
    ) -> List[SkillVector]:
        """List skill vectors with optional filters."""
        results = []
        for sv in self._index.values():
            if base_model and sv.source_model != base_model:
                continue
            if domain and domain not in sv.domain_tags:
                continue
            results.append(sv)
        results.sort(key=lambda x: x.quality_score, reverse=True)
        return results[:limit]

    def get_stats(self) -> Dict[str, Any]:
        """Knowledge Bank statistics."""
        all_tags = set()
        all_models = set()
        for sv in self._index.values():
            all_tags.update(sv.domain_tags)
            all_models.add(sv.source_model)

        return {
            "total_vectors": len(self._index),
            "unique_domains": len(all_tags),
            "domain_tags": sorted(all_tags),
            "supported_models": sorted(all_models),
            "total_usage": sum(sv.usage_count for sv in self._index.values()),
            "avg_quality": (
                np.mean([sv.quality_score for sv in self._index.values()])
                if self._index else 0
            ),
        }

    def delete_vector(self, vector_id: str) -> bool:
        """Remove a skill vector from the bank."""
        if vector_id not in self._index:
            return False
        sv = self._index.pop(vector_id)
        if os.path.exists(sv.weights_path):
            os.remove(sv.weights_path)
        self._rebuild_embeddings()
        self._save_index()
        return True
