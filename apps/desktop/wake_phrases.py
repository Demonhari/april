"""Owner-private wake-phrase validation and bounded recovery policy.

No user phrase is ever passed to the diagnostics logger. Only normalized
phrases approved by this module enter the native Apple Speech helper.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

DEFAULT_WAKE_PHRASES: tuple[str, ...] = ("hey april",)
_NON_WORD = re.compile(r"[^a-z0-9\s]")
_SPACES = re.compile(r"\s+")
# Greetings are valid when immediately paired with April. Bare filler is not.
_FILLER = frozenset({"a", "an", "and", "at", "for", "is", "it", "of", "or", "the", "to"})


class WakePhraseValidationError(ValueError):
    """Fixed code safe to show in Settings without echoing owner phrases."""


def normalize_wake_phrase(value: str) -> str:
    """Lowercase, remove punctuation and collapse whitespace."""
    if not isinstance(value, str):
        raise WakePhraseValidationError("wake_phrase_invalid_type")
    return _SPACES.sub(" ", _NON_WORD.sub(" ", value.lower())).strip()


def validate_wake_phrases(values: Sequence[str]) -> list[str]:
    """Validate atomically; reject the entire list if any phrase is invalid."""
    if not isinstance(values, (list, tuple)):
        raise WakePhraseValidationError("wake_phrases_invalid_type")
    if not 1 <= len(values) <= 8:
        raise WakePhraseValidationError("wake_phrases_invalid_count")
    normalized: list[str] = []
    for value in values:
        phrase = normalize_wake_phrase(value)
        words = phrase.split()
        if not 2 <= len(words) <= 5 or len(phrase) > 40:
            raise WakePhraseValidationError("wake_phrase_invalid_length")
        if "april" not in words:
            raise WakePhraseValidationError("wake_phrase_requires_april")
        if all(word in _FILLER or word == "april" for word in words):
            raise WakePhraseValidationError("wake_phrase_not_distinctive")
        if phrase in normalized:
            raise WakePhraseValidationError("wake_phrase_duplicate")
        normalized.append(phrase)
    return normalized


def recovery_backoff(attempt: int) -> float:
    """First actual retry at 2 s, then 4, 8, ... capped at 60 seconds."""
    return min(60.0, 2.0 ** max(1, min(attempt, 10)))
