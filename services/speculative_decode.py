"""
Speculative Decoding — Worker-side inference optimization.

Three decoding strategies ranked by overhead vs. speedup:

1. **N-gram Prompt Lookup** (1.5-2x, zero overhead)
   Searches the prompt for N-gram matches to predict next tokens.
   Best for code completion, structured output, repetitive text.
   Zero extra memory, zero extra compute — just string matching.

2. **EAGLE-3** (3.0-6.5x, ~100M params overhead)
   Pre-trained draft heads that share the target model's hidden states.
   Acceptance rate 0.75-0.85. Pre-trained heads for Llama 3.x, Qwen3, DeepSeek.
   Reference: https://github.com/SafeAILab/EAGLE

3. **External Draft Model** (2.0-2.3x, separate model overhead)
   Small model (1-3B) generates candidates, large model verifies.
   Degrades to 1.4x at batch 8, near-baseline at batch 32+.

Critical insight: ALL speculative methods degrade at high concurrency.
Below 0.5 acceptance rate, speculation SLOWS things down.

Adaptive K: Dynamically adjusts speculation depth based on rolling
acceptance rate. High acceptance → increase K. Low → decrease K.

This module is transparent to the master — workers use it internally
to accelerate their `els serve` inference.
"""

import time
import logging
from collections import deque
from typing import Dict, List, Optional, Tuple, Any

logger = logging.getLogger(__name__)

try:
    import torch
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False

try:
    from transformers import AutoModelForCausalLM, AutoTokenizer
    HAS_TRANSFORMERS = True
except ImportError:
    HAS_TRANSFORMERS = False


# ── Adaptive K Controller ────────────────────────────────────────────────

class AdaptiveKController:
    """
    Dynamically adjusts speculation depth K based on rolling acceptance rate.

    If acceptance rate > 0.8: increase K (model is predictable, speculate more)
    If acceptance rate < 0.5: decrease K (speculation wastes compute)
    If acceptance rate < 0.3: disable speculation entirely

    The controller also tracks per-model statistics for reporting.
    """

    def __init__(self, initial_k: int = 5, min_k: int = 1, max_k: int = 10,
                 window_size: int = 50):
        self.k = initial_k
        self.min_k = min_k
        self.max_k = max_k
        self._window: deque = deque(maxlen=window_size)
        self._total_accepted = 0
        self._total_proposed = 0
        self._total_steps = 0
        self._disabled = False

    def update(self, proposed: int, accepted: int) -> int:
        """
        Record one speculation step's results and return updated K.

        :param proposed: Number of tokens proposed (current K)
        :param accepted: Number of tokens accepted
        :returns: New K value for next step
        """
        rate = accepted / max(proposed, 1)
        self._window.append(rate)
        self._total_accepted += accepted
        self._total_proposed += proposed
        self._total_steps += 1

        avg_rate = self.acceptance_rate

        if avg_rate >= 0.85:
            self.k = min(self.k + 1, self.max_k)
            self._disabled = False
        elif avg_rate >= 0.7:
            self._disabled = False
            # Keep current K
        elif avg_rate >= 0.5:
            self.k = max(self.k - 1, self.min_k)
            self._disabled = False
        elif avg_rate >= 0.3:
            self.k = self.min_k
            self._disabled = False
        else:
            # Below 0.3: speculation is actively harmful
            self._disabled = True

        return self.k

    @property
    def acceptance_rate(self) -> float:
        if not self._window:
            return 0.8  # Optimistic default
        return sum(self._window) / len(self._window)

    @property
    def should_speculate(self) -> bool:
        return not self._disabled

    @property
    def stats(self) -> Dict[str, Any]:
        return {
            "current_k": self.k,
            "acceptance_rate": round(self.acceptance_rate, 3),
            "total_steps": self._total_steps,
            "total_accepted": self._total_accepted,
            "total_proposed": self._total_proposed,
            "disabled": self._disabled,
            "avg_tokens_per_step": round(
                self._total_accepted / max(self._total_steps, 1), 2
            ),
        }


# ── N-gram Prompt Lookup ─────────────────────────────────────────────────

class NGramSpeculator:
    """
    Zero-overhead speculative decoding via N-gram prompt lookup.

    Searches the prompt for N-gram matches to predict continuation tokens.
    When the last N tokens of the generation match a sequence in the prompt,
    the tokens following that match in the prompt are proposed as candidates.

    Best for: code completion, structured output, document editing, RAG
    (where the model often repeats parts of the input).

    Speedup: 1.5-2x with zero extra memory or compute.
    """

    def __init__(self, max_ngram: int = 4, min_ngram: int = 1,
                 max_candidates: int = 10):
        self.max_ngram = max_ngram
        self.min_ngram = min_ngram
        self.max_candidates = max_candidates

    def lookup(self, prompt_ids: List[int], generated_ids: List[int],
               k: int = 5) -> List[int]:
        """
        Find candidate continuation tokens by matching N-grams.

        Tries longest N-gram first (most specific), falls back to shorter.
        Returns up to k candidate token IDs.
        """
        if not prompt_ids or not generated_ids:
            return []

        candidates = []

        for n in range(self.max_ngram, self.min_ngram - 1, -1):
            if len(generated_ids) < n:
                continue

            # Last N tokens of generation
            suffix = generated_ids[-n:]

            # Search for this suffix in the prompt
            for i in range(len(prompt_ids) - n):
                if prompt_ids[i:i + n] == suffix:
                    # Found match — propose following tokens
                    start = i + n
                    end = min(start + k, len(prompt_ids))
                    proposed = prompt_ids[start:end]
                    if proposed:
                        candidates.extend(proposed)
                        if len(candidates) >= k:
                            return candidates[:k]

        return candidates[:k]


# ── Main Speculative Decoder ─────────────────────────────────────────────

class SpeculativeDecoder:
    """
    Multi-strategy speculative decoding with adaptive K.

    Combines N-gram lookup (zero cost) with optional draft model or EAGLE head.
    Automatically selects the best strategy per step:
    1. Try N-gram lookup first (free)
    2. Fall back to draft model if N-gram yields nothing
    3. Adjust K based on rolling acceptance rate

    The draft model generates k tokens autoregressively (cheap).
    The target model verifies all k+1 tokens in one forward pass (expensive but batched).
    Matching tokens are accepted; at first mismatch, we keep the target's token.

    Net effect: ~2-5x fewer target forward passes, with identical output distribution.
    """

    def __init__(self, target_model, target_tokenizer, draft_model=None,
                 draft_tokenizer=None, k=5, enable_ngram=True,
                 ngram_max=4, ngram_min=1):
        """
        :param target_model: Large model (e.g. 7B)
        :param target_tokenizer: Tokenizer for target model
        :param draft_model: Small model (e.g. 1.1B). If None, uses N-gram only.
        :param draft_tokenizer: Tokenizer for draft model (must match target's vocab)
        :param k: Number of speculative tokens per step
        :param enable_ngram: Enable N-gram prompt lookup (zero cost)
        :param ngram_max: Maximum N-gram length for lookup
        :param ngram_min: Minimum N-gram length for lookup
        """
        self.target = target_model
        self.target_tok = target_tokenizer
        self.draft = draft_model
        self.draft_tok = draft_tokenizer or target_tokenizer
        self.k = k
        self._has_draft = HAS_TORCH and draft_model is not None
        self._has_ngram = enable_ngram
        self._available = HAS_TORCH

        # N-gram speculator
        self.ngram = NGramSpeculator(
            max_ngram=ngram_max, min_ngram=ngram_min
        ) if enable_ngram else None

        # Adaptive K controller
        self.adaptive = AdaptiveKController(initial_k=k, min_k=1, max_k=10)

        # Stats
        self._ngram_hits = 0
        self._draft_uses = 0
        self._total_requests = 0

    @classmethod
    def from_pretrained(cls, target_path, draft_path=None, device="cuda",
                        k=5, enable_ngram=True):
        """
        Load models from paths.

        :param target_path: Path/HF ID for the target (large) model
        :param draft_path: Path/HF ID for the draft (small) model, or None for N-gram only
        :param device: Device to load on
        :param k: Speculation depth
        :param enable_ngram: Enable N-gram prompt lookup
        """
        if not HAS_TORCH or not HAS_TRANSFORMERS:
            raise RuntimeError("torch and transformers required for speculative decoding")

        dtype = torch.float16 if device == "cuda" and torch.cuda.is_available() else torch.float32
        device_map = "auto" if device == "cuda" and torch.cuda.is_available() else None

        logger.info("Loading target model: %s", target_path)
        target_tok = AutoTokenizer.from_pretrained(target_path, trust_remote_code=True)
        target_model = AutoModelForCausalLM.from_pretrained(
            target_path, torch_dtype=dtype, device_map=device_map, trust_remote_code=True
        )
        target_model.eval()

        draft_model = None
        draft_tok = None
        if draft_path:
            logger.info("Loading draft model: %s", draft_path)
            draft_tok = AutoTokenizer.from_pretrained(draft_path, trust_remote_code=True)
            draft_model = AutoModelForCausalLM.from_pretrained(
                draft_path, torch_dtype=dtype, device_map=device_map, trust_remote_code=True
            )
            draft_model.eval()
            if draft_tok.pad_token is None:
                draft_tok.pad_token = draft_tok.eos_token

        if target_tok.pad_token is None:
            target_tok.pad_token = target_tok.eos_token

        return cls(target_model, target_tok, draft_model, draft_tok, k=k,
                   enable_ngram=enable_ngram)

    @property
    def available(self) -> bool:
        return self._available

    @property
    def method(self) -> str:
        if self._has_draft:
            return "draft_model+ngram" if self._has_ngram else "draft_model"
        elif self._has_ngram:
            return "ngram"
        return "none"

    def generate(self, input_ids, max_new_tokens=256, temperature=0.0):
        """
        Generate tokens using speculative decoding with adaptive strategy.

        For each step:
        1. Try N-gram lookup first (zero cost)
        2. If N-gram fails, use draft model
        3. Verify all candidates with target model in one pass
        4. Adapt K based on acceptance rate

        :param input_ids: Tensor of shape (1, seq_len) — tokenized prompt
        :param max_new_tokens: Maximum tokens to generate
        :param temperature: Sampling temperature (0.0 = greedy)
        :returns: dict with generation results and performance stats
        """
        if not self._available:
            return self._fallback_generate(input_ids, max_new_tokens, temperature)

        self._total_requests += 1
        device = input_ids.device
        generated = input_ids.clone()
        total_accepted = 0
        total_steps = 0
        ngram_proposals = 0
        draft_proposals = 0
        eos_id = self.target_tok.eos_token_id

        # Cache prompt token IDs as list for N-gram lookup
        prompt_list = input_ids[0].tolist()

        with torch.no_grad():
            while generated.shape[1] - input_ids.shape[1] < max_new_tokens:
                total_steps += 1

                if not self.adaptive.should_speculate:
                    # Speculation disabled by adaptive controller — standard decode
                    out = self.target(generated)
                    logits = out.logits[:, -1, :]
                    if temperature > 0:
                        next_token = torch.multinomial(
                            torch.softmax(logits / temperature, dim=-1), 1
                        )
                    else:
                        next_token = logits.argmax(dim=-1, keepdim=True)
                    generated = torch.cat([generated, next_token], dim=-1)
                    total_accepted += 1
                    if next_token.item() == eos_id:
                        break
                    continue

                current_k = self.adaptive.k
                draft_tokens = []

                # Strategy 1: N-gram prompt lookup (zero cost)
                if self.ngram:
                    gen_list = generated[0].tolist()
                    ngram_candidates = self.ngram.lookup(
                        prompt_list, gen_list, k=current_k
                    )
                    if ngram_candidates:
                        draft_tokens = ngram_candidates
                        ngram_proposals += len(draft_tokens)
                        self._ngram_hits += 1

                # Strategy 2: Draft model (if N-gram didn't find enough)
                if len(draft_tokens) < current_k and self._has_draft:
                    needed = current_k - len(draft_tokens)
                    # Start from where N-gram left off
                    if draft_tokens:
                        draft_ids = torch.cat([
                            generated,
                            torch.tensor([draft_tokens], device=device)
                        ], dim=-1)
                    else:
                        draft_ids = generated.clone()

                    for _ in range(needed):
                        draft_out = self.draft(draft_ids)
                        draft_logits = draft_out.logits[:, -1, :]

                        if temperature > 0:
                            probs = torch.softmax(draft_logits / temperature, dim=-1)
                            next_token = torch.multinomial(probs, 1)
                        else:
                            next_token = draft_logits.argmax(dim=-1, keepdim=True)

                        draft_tokens.append(next_token.item())
                        draft_ids = torch.cat([draft_ids, next_token], dim=-1)

                        if next_token.item() == eos_id:
                            break

                    draft_proposals += needed
                    self._draft_uses += 1

                if not draft_tokens:
                    # No speculation possible — standard decode
                    out = self.target(generated)
                    logits = out.logits[:, -1, :]
                    if temperature > 0:
                        next_token = torch.multinomial(
                            torch.softmax(logits / temperature, dim=-1), 1
                        )
                    else:
                        next_token = logits.argmax(dim=-1, keepdim=True)
                    generated = torch.cat([generated, next_token], dim=-1)
                    total_accepted += 1
                    self.adaptive.update(0, 0)
                    if next_token.item() == eos_id:
                        break
                    continue

                # Verify all draft tokens with target model in one pass
                verify_ids = torch.cat([
                    generated,
                    torch.tensor([draft_tokens], device=device)
                ], dim=-1)

                target_out = self.target(verify_ids)
                target_logits = target_out.logits

                # Accept matching tokens
                n_accepted = 0
                prompt_len = generated.shape[1]

                for i, draft_token in enumerate(draft_tokens):
                    pos = prompt_len + i - 1
                    if pos < 0 or pos >= target_logits.shape[1]:
                        break

                    if temperature > 0:
                        target_probs = torch.softmax(
                            target_logits[0, pos] / temperature, dim=-1
                        )
                        target_token = torch.multinomial(
                            target_probs.unsqueeze(0), 1
                        ).item()
                    else:
                        target_token = target_logits[0, pos].argmax().item()

                    if target_token == draft_token:
                        n_accepted += 1
                    else:
                        draft_tokens[i] = target_token
                        n_accepted += 1
                        break

                # Update adaptive K
                self.adaptive.update(len(draft_tokens), n_accepted)

                # Append accepted tokens
                accepted = draft_tokens[:n_accepted]
                if accepted:
                    accepted_tensor = torch.tensor([accepted], device=device)
                    generated = torch.cat([generated, accepted_tensor], dim=-1)
                    total_accepted += n_accepted

                if eos_id in accepted:
                    break

        tokens_generated = generated.shape[1] - input_ids.shape[1]
        naive_steps = tokens_generated
        speedup = naive_steps / max(total_steps, 1)

        return {
            "output_ids": generated,
            "accepted_tokens": total_accepted,
            "total_steps": total_steps,
            "speedup_ratio": round(speedup, 2),
            "method": self.method,
            "adaptive_k": self.adaptive.k,
            "acceptance_rate": round(self.adaptive.acceptance_rate, 3),
            "ngram_proposals": ngram_proposals,
            "draft_proposals": draft_proposals,
        }

    def _fallback_generate(self, input_ids, max_new_tokens, temperature):
        """Standard generation without speculation."""
        output = self.target.generate(
            input_ids, max_new_tokens=max_new_tokens,
            do_sample=temperature > 0,
            temperature=temperature if temperature > 0 else None,
            pad_token_id=self.target_tok.pad_token_id,
        )
        return {
            "output_ids": output,
            "accepted_tokens": max_new_tokens,
            "total_steps": max_new_tokens,
            "speedup_ratio": 1.0,
            "method": "standard",
            "adaptive_k": 0,
            "acceptance_rate": 0.0,
            "ngram_proposals": 0,
            "draft_proposals": 0,
        }

    def decode(self, output_ids, skip_prompt_len=0):
        """Decode output_ids to text, optionally skipping the prompt."""
        tokens = output_ids[0][skip_prompt_len:]
        return self.target_tok.decode(tokens, skip_special_tokens=True)

    @property
    def stats(self) -> Dict[str, Any]:
        return {
            "method": self.method,
            "total_requests": self._total_requests,
            "ngram_hits": self._ngram_hits,
            "draft_uses": self._draft_uses,
            "adaptive": self.adaptive.stats,
        }


# ── Concurrency-Aware Speculative Controller ─────────────────────────────

class SpeculativeController:
    """
    Master-side controller that enables/disables speculative decoding
    based on system-wide concurrency.

    Critical insight from research:
    - Speculative decoding shines at 1-10 concurrent requests
    - At batch 32+, overhead outweighs gains
    - External draft models degrade faster than N-gram/EAGLE

    This controller tracks active requests across all workers and
    advises whether to use speculation on each incoming request.
    """

    # Concurrency thresholds
    EAGLE_MAX_CONCURRENCY = 16     # EAGLE-3 works up to ~16 concurrent
    DRAFT_MAX_CONCURRENCY = 8      # External draft degrades after 8
    NGRAM_MAX_CONCURRENCY = 64     # N-gram is nearly free, works at higher load
    MIN_ACCEPTANCE_RATE = 0.5      # Below this, speculation is net negative

    def __init__(self):
        self._active_requests = 0
        self._worker_methods: Dict[str, str] = {}  # worker_id -> method

    def register_worker(self, worker_id: str, method: str) -> None:
        self._worker_methods[worker_id] = method

    def update_concurrency(self, active_requests: int) -> None:
        self._active_requests = active_requests

    def should_speculate(self, worker_id: str) -> Tuple[bool, str]:
        """
        Decide whether a worker should use speculative decoding.

        Returns (should_use, reason).
        """
        method = self._worker_methods.get(worker_id, "none")

        if method == "none":
            return False, "no speculation method available"

        concurrency = self._active_requests

        if "eagle" in method:
            if concurrency > self.EAGLE_MAX_CONCURRENCY:
                return False, f"concurrency {concurrency} > EAGLE limit {self.EAGLE_MAX_CONCURRENCY}"
            return True, "EAGLE-3 within concurrency limit"

        if "draft" in method:
            if concurrency > self.DRAFT_MAX_CONCURRENCY:
                return False, f"concurrency {concurrency} > draft limit {self.DRAFT_MAX_CONCURRENCY}"
            return True, "draft model within concurrency limit"

        if "ngram" in method:
            if concurrency > self.NGRAM_MAX_CONCURRENCY:
                return False, f"concurrency {concurrency} > N-gram limit {self.NGRAM_MAX_CONCURRENCY}"
            return True, "N-gram within concurrency limit"

        return False, f"unknown method: {method}"

    @property
    def stats(self) -> Dict[str, Any]:
        return {
            "active_requests": self._active_requests,
            "workers": dict(self._worker_methods),
            "thresholds": {
                "eagle": self.EAGLE_MAX_CONCURRENCY,
                "draft": self.DRAFT_MAX_CONCURRENCY,
                "ngram": self.NGRAM_MAX_CONCURRENCY,
            },
        }
