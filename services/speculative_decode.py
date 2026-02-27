"""
Speculative Decoding — Worker-side inference optimization.

Uses a small draft model (1-3B params) to generate k candidate tokens,
then the target model (7B+) verifies all k+1 positions in a single forward
pass. Accepted matching tokens skip expensive autoregressive steps.

Achieves 2-3x speedup with zero quality degradation.

This module is transparent to the master — workers use it internally
to accelerate their `els serve` inference.
"""

import time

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


class SpeculativeDecoder:
    """
    Speculative decoding with a draft-verify loop.

    The draft model generates k tokens autoregressively (cheap).
    The target model verifies all k+1 tokens in one forward pass (expensive but batched).
    Matching tokens are accepted; at first mismatch, we keep the target's token.

    Net effect: ~2-3x fewer target forward passes, with identical output distribution.
    """

    def __init__(self, target_model, target_tokenizer, draft_model=None, draft_tokenizer=None, k=5):
        """
        :param target_model: Large model (e.g. 7B)
        :param target_tokenizer: Tokenizer for target model
        :param draft_model: Small model (e.g. 1.1B). If None, falls back to normal decoding.
        :param draft_tokenizer: Tokenizer for draft model (must match target's vocab)
        :param k: Number of speculative tokens per step
        """
        self.target = target_model
        self.target_tok = target_tokenizer
        self.draft = draft_model
        self.draft_tok = draft_tokenizer or target_tokenizer
        self.k = k
        self._available = HAS_TORCH and draft_model is not None

    @classmethod
    def from_pretrained(cls, target_path, draft_path, device="cuda", k=5):
        """
        Load both models from paths.

        :param target_path: Path/HF ID for the target (large) model
        :param draft_path: Path/HF ID for the draft (small) model
        :param device: Device to load on
        :param k: Speculation depth
        """
        if not HAS_TORCH or not HAS_TRANSFORMERS:
            raise RuntimeError("torch and transformers required for speculative decoding")

        dtype = torch.float16 if device == "cuda" and torch.cuda.is_available() else torch.float32
        device_map = "auto" if device == "cuda" and torch.cuda.is_available() else None

        print(f"[SPEC-DECODE] Loading target model: {target_path}")
        target_tok = AutoTokenizer.from_pretrained(target_path, trust_remote_code=True)
        target_model = AutoModelForCausalLM.from_pretrained(
            target_path, torch_dtype=dtype, device_map=device_map, trust_remote_code=True
        )
        target_model.eval()

        print(f"[SPEC-DECODE] Loading draft model: {draft_path}")
        draft_tok = AutoTokenizer.from_pretrained(draft_path, trust_remote_code=True)
        draft_model = AutoModelForCausalLM.from_pretrained(
            draft_path, torch_dtype=dtype, device_map=device_map, trust_remote_code=True
        )
        draft_model.eval()

        if target_tok.pad_token is None:
            target_tok.pad_token = target_tok.eos_token
        if draft_tok.pad_token is None:
            draft_tok.pad_token = draft_tok.eos_token

        return cls(target_model, target_tok, draft_model, draft_tok, k=k)

    @torch.no_grad()
    def generate(self, input_ids, max_new_tokens=256, temperature=0.0):
        """
        Generate tokens using speculative decoding.

        :param input_ids: Tensor of shape (1, seq_len) — tokenized prompt
        :param max_new_tokens: Maximum tokens to generate
        :param temperature: Sampling temperature (0.0 = greedy)
        :returns: dict with 'output_ids', 'accepted_tokens', 'total_steps', 'speedup_ratio'
        """
        if not self._available:
            # Fallback to standard generation
            output = self.target.generate(
                input_ids, max_new_tokens=max_new_tokens,
                do_sample=temperature > 0, temperature=temperature if temperature > 0 else None,
                pad_token_id=self.target_tok.pad_token_id,
            )
            return {
                "output_ids": output,
                "accepted_tokens": max_new_tokens,
                "total_steps": max_new_tokens,
                "speedup_ratio": 1.0,
            }

        device = input_ids.device
        generated = input_ids.clone()
        total_accepted = 0
        total_steps = 0
        eos_id = self.target_tok.eos_token_id

        while generated.shape[1] - input_ids.shape[1] < max_new_tokens:
            total_steps += 1

            # Step 1: Draft model generates k tokens autoregressively
            draft_ids = generated.clone()
            draft_tokens = []
            for _ in range(self.k):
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

            if not draft_tokens:
                break

            # Step 2: Target model verifies all k+1 positions in one pass
            verify_ids = torch.cat([
                generated,
                torch.tensor([draft_tokens], device=device)
            ], dim=-1)

            target_out = self.target(verify_ids)
            target_logits = target_out.logits

            # Step 3: Compare and accept matching tokens
            n_accepted = 0
            prompt_len = generated.shape[1]

            for i, draft_token in enumerate(draft_tokens):
                pos = prompt_len + i - 1  # logit position for this token
                if pos < 0 or pos >= target_logits.shape[1]:
                    break

                if temperature > 0:
                    target_probs = torch.softmax(target_logits[0, pos] / temperature, dim=-1)
                    target_token = torch.multinomial(target_probs.unsqueeze(0), 1).item()
                else:
                    target_token = target_logits[0, pos].argmax().item()

                if target_token == draft_token:
                    n_accepted += 1
                else:
                    # Mismatch: accept target's token at this position
                    draft_tokens[i] = target_token
                    n_accepted += 1
                    break

            # Append accepted tokens
            accepted = draft_tokens[:n_accepted]
            if accepted:
                accepted_tensor = torch.tensor([accepted], device=device)
                generated = torch.cat([generated, accepted_tensor], dim=-1)
                total_accepted += n_accepted

            # Check for EOS
            if eos_id in accepted:
                break

        # Calculate speedup
        tokens_generated = generated.shape[1] - input_ids.shape[1]
        naive_steps = tokens_generated  # Without speculation, this would be 1 step per token
        speedup = naive_steps / max(total_steps, 1)

        return {
            "output_ids": generated,
            "accepted_tokens": total_accepted,
            "total_steps": total_steps,
            "speedup_ratio": round(speedup, 2),
        }

    def decode(self, output_ids, skip_prompt_len=0):
        """Decode output_ids to text, optionally skipping the prompt."""
        tokens = output_ids[0][skip_prompt_len:]
        return self.target_tok.decode(tokens, skip_special_tokens=True)
