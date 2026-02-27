"""
Cascade Router — Routes inference requests to the smallest sufficient model.

Classifies query complexity using heuristics, then selects the appropriate
model tier. Simple queries (~80%) go to small/fast models; complex queries
go to larger models. Includes quality-based escalation.
"""

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class ModelTier:
    """A model available in the cascade."""
    model_id: str
    size_params: float  # in billions (e.g. 1.1, 7.0, 13.0)
    priority: int = 0   # lower = preferred for simple queries


class CascadeRouter:
    """
    Routes inference requests to the smallest model that can handle them.

    Complexity classification is heuristic-based (no ML model needed):
      - Simple: short messages, yes/no questions, greetings, factual lookups
      - Medium: moderate length, single-topic questions, code snippets
      - Complex: multi-turn, long context, code generation, reasoning, math
    """

    # Patterns that indicate complexity
    _COMPLEX_PATTERNS = [
        re.compile(r'\b(explain|analyze|compare|contrast|evaluate|synthesize)\b', re.I),
        re.compile(r'\b(step[\s-]?by[\s-]?step|think through|reasoning)\b', re.I),
        re.compile(r'```[\s\S]{50,}```', re.I),  # Large code blocks
        re.compile(r'\b(implement|refactor|debug|optimize|design)\b', re.I),
        re.compile(r'\b(proof|theorem|equation|integral|derivative)\b', re.I),
    ]

    _SIMPLE_PATTERNS = [
        re.compile(r'^(hi|hello|hey|thanks|thank you|ok|yes|no)\b', re.I),
        re.compile(r'^(what is|who is|when did|where is|how many)\b', re.I),
        re.compile(r'\?$'),  # Simple question ending in ?
    ]

    def __init__(self):
        self._tiers: List[ModelTier] = []

    def register_model(self, model_id: str, size_params: float, priority: int = 0):
        """Register a model in the cascade."""
        self._tiers.append(ModelTier(model_id=model_id, size_params=size_params, priority=priority))
        # Sort: smallest first (for simple routing)
        self._tiers.sort(key=lambda t: (t.size_params, t.priority))

    def classify_complexity(self, messages: list) -> str:
        """
        Classify the complexity of a message sequence.

        Returns: "simple", "medium", or "complex"
        """
        if not messages:
            return "simple"

        # Combine all user messages
        user_text = " ".join(
            m.get("content", "") for m in messages if m.get("role") == "user"
        )
        total_len = len(user_text)
        turn_count = sum(1 for m in messages if m.get("role") == "user")

        # Simple heuristics
        score = 0

        # Length-based
        if total_len < 50:
            score -= 2
        elif total_len < 200:
            score -= 1
        elif total_len > 500:
            score += 2
        elif total_len > 1000:
            score += 3

        # Turn count
        if turn_count > 5:
            score += 2
        elif turn_count > 2:
            score += 1

        # Pattern matching
        for pattern in self._COMPLEX_PATTERNS:
            if pattern.search(user_text):
                score += 2

        for pattern in self._SIMPLE_PATTERNS:
            if pattern.search(user_text):
                score -= 1

        # Code detection
        if '```' in user_text or 'def ' in user_text or 'function ' in user_text:
            score += 1

        # Classify
        if score <= -1:
            return "simple"
        elif score <= 2:
            return "medium"
        else:
            return "complex"

    def select_model(self, messages: list, available_models: Optional[List[str]] = None) -> Optional[str]:
        """
        Select the best model for the given messages.

        :param messages: Chat messages
        :param available_models: Optional filter — only consider these model_ids
        :returns: model_id or None
        """
        if not self._tiers:
            return None

        complexity = self.classify_complexity(messages)
        candidates = self._tiers
        if available_models:
            candidates = [t for t in candidates if t.model_id in available_models]
        if not candidates:
            return None

        if complexity == "simple":
            # Use smallest model
            return candidates[0].model_id
        elif complexity == "medium":
            # Use middle tier or smallest if only one
            mid = len(candidates) // 2
            return candidates[mid].model_id
        else:
            # Use largest model
            return candidates[-1].model_id

    def should_escalate(self, response_text: str) -> bool:
        """
        Detect low-quality responses that should be re-routed to a larger model.

        Checks for:
          - Excessive repetition
          - Too short for the prompt
          - Low coherence markers
        """
        if not response_text or len(response_text.strip()) < 10:
            return True

        # Repetition detection: check if any 4-gram repeats >3 times
        words = response_text.split()
        if len(words) >= 12:
            ngrams = [" ".join(words[i:i+4]) for i in range(len(words) - 3)]
            from collections import Counter
            counts = Counter(ngrams)
            if counts and counts.most_common(1)[0][1] > 3:
                return True

        # Refusal/confusion markers
        refusal_markers = [
            "i cannot", "i can't", "i'm not able",
            "as an ai", "i don't have",
        ]
        lower = response_text.lower()
        refusal_count = sum(1 for m in refusal_markers if m in lower)
        if refusal_count >= 2:
            return True

        return False

    def get_next_tier(self, current_model_id: str, available_models: Optional[List[str]] = None) -> Optional[str]:
        """Get the next larger model for escalation."""
        candidates = self._tiers
        if available_models:
            candidates = [t for t in candidates if t.model_id in available_models]

        found = False
        for tier in candidates:
            if found:
                return tier.model_id
            if tier.model_id == current_model_id:
                found = True

        return None  # Already at largest model
