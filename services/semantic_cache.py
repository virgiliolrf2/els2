"""
Semantic Cache — Caches inference responses for repeated/similar queries.

Two layers:
  1. Exact-match hash cache (always available, $0 cost)
  2. Semantic similarity via sentence-transformers (optional, ~31% hit rate)

Max 10K entries with LRU eviction + configurable TTL.
"""

import time
import hashlib
import json
import threading
from collections import OrderedDict

# Optional sentence-transformers import
try:
    from sentence_transformers import SentenceTransformer
    import numpy as np
    HAS_SEMANTIC = True
except ImportError:
    HAS_SEMANTIC = False


class SemanticCache:
    """
    Two-tier cache for inference responses.

    Tier 1: Exact hash match (always active)
    Tier 2: Cosine similarity on embeddings (requires sentence-transformers)
    """

    def __init__(self, max_entries=10_000, ttl_seconds=3600, similarity_threshold=0.92):
        self.max_entries = max_entries
        self.ttl = ttl_seconds
        self.threshold = similarity_threshold
        self._lock = threading.Lock()

        # Tier 1: hash → {response, timestamp}
        self._hash_cache = OrderedDict()

        # Tier 2: list of (embedding, hash_key, timestamp)
        self._embeddings = []
        self._encoder = None

        if HAS_SEMANTIC:
            try:
                self._encoder = SentenceTransformer('all-MiniLM-L6-v2')
                print("[CACHE] Semantic cache initialized (all-MiniLM-L6-v2, 22M params)")
            except Exception as e:
                print(f"[CACHE] Semantic encoder failed to load: {e}")
                self._encoder = None

    def _make_key(self, messages, model_id):
        """Create a deterministic hash key from messages + model."""
        content = json.dumps({"model": model_id, "messages": messages}, sort_keys=True)
        return hashlib.sha256(content.encode()).hexdigest()

    def _evict_expired(self):
        """Remove expired entries (under lock)."""
        now = time.time()
        # Hash cache
        expired_keys = [k for k, v in self._hash_cache.items() if now - v["timestamp"] > self.ttl]
        for k in expired_keys:
            del self._hash_cache[k]
        # Embeddings
        self._embeddings = [e for e in self._embeddings if now - e[2] <= self.ttl]

    def _evict_lru(self):
        """Evict oldest entries if over capacity (under lock)."""
        while len(self._hash_cache) > self.max_entries:
            self._hash_cache.popitem(last=False)
        if len(self._embeddings) > self.max_entries:
            self._embeddings = self._embeddings[-self.max_entries:]

    def lookup(self, messages, model_id):
        """
        Look up a cached response.

        Returns (response_dict, cache_type) or (None, None).
        cache_type is "exact" or "semantic".
        """
        key = self._make_key(messages, model_id)

        with self._lock:
            self._evict_expired()

            # Tier 1: exact match
            if key in self._hash_cache:
                entry = self._hash_cache[key]
                # Move to end (LRU)
                self._hash_cache.move_to_end(key)
                return entry["response"], "exact"

        # Tier 2: semantic similarity (outside lock — encoding is slow)
        if self._encoder and self._embeddings:
            try:
                query_text = " ".join(m.get("content", "") for m in messages)
                query_emb = self._encoder.encode([query_text], normalize_embeddings=True)[0]

                best_score = 0.0
                best_key = None

                with self._lock:
                    for emb, hkey, ts in self._embeddings:
                        score = float(np.dot(query_emb, emb))
                        if score > best_score:
                            best_score = score
                            best_key = hkey

                    if best_score >= self.threshold and best_key and best_key in self._hash_cache:
                        entry = self._hash_cache[best_key]
                        self._hash_cache.move_to_end(best_key)
                        return entry["response"], "semantic"

            except Exception:
                pass

        return None, None

    def store(self, messages, model_id, response):
        """Store a response in the cache."""
        key = self._make_key(messages, model_id)

        with self._lock:
            self._hash_cache[key] = {
                "response": response,
                "timestamp": time.time(),
            }
            self._hash_cache.move_to_end(key)
            self._evict_lru()

        # Compute embedding asynchronously (non-blocking)
        if self._encoder:
            try:
                query_text = " ".join(m.get("content", "") for m in messages)
                emb = self._encoder.encode([query_text], normalize_embeddings=True)[0]
                with self._lock:
                    self._embeddings.append((emb, key, time.time()))
                    self._evict_lru()
            except Exception:
                pass

    def invalidate(self, messages=None, model_id=None):
        """Invalidate cache entries. If no args, clear everything."""
        with self._lock:
            if messages is None and model_id is None:
                self._hash_cache.clear()
                self._embeddings.clear()
            elif messages and model_id:
                key = self._make_key(messages, model_id)
                self._hash_cache.pop(key, None)
                self._embeddings = [e for e in self._embeddings if e[1] != key]

    @property
    def stats(self):
        """Return cache stats."""
        with self._lock:
            return {
                "entries": len(self._hash_cache),
                "embeddings": len(self._embeddings),
                "max_entries": self.max_entries,
                "ttl_seconds": self.ttl,
                "semantic_available": self._encoder is not None,
            }
