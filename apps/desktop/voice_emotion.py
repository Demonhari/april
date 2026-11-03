"""Plain-text, bounded emotional delivery for macOS system voices.

macOS `say` can SPEAK older embedded [[pmod/pbas/slnc]] control tokens aloud
instead of applying them. Never insert synthesizer markup into spoken text.

The local system-voice path supports modest rate changes only. Some natural
expressiveness comes from the installed voice's own sentence prosody, but it
is not a neural emotional TTS engine. Keep voice selection, consent and
explicit audio-device routing in the caller; no network or model calls here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

EMOTION_MODES = (
    ("auto", "Automatic · subtle context-aware pacing"),
    ("warm", "Warm and welcoming"),
    ("cheerful", "Cheerful and upbeat"),
    ("reassuring", "Gentle and reassuring"),
    ("focused", "Focused and serious"),
    ("neutral", "Neutral · original macOS voice"),
)
INTENSITIES = (
    ("off", "Off · unchanged system voice"),
    ("subtle", "Subtle · recommended"),
    ("expressive", "Expressive · stronger pacing"),
)
MODES = frozenset(mode for mode, _ in EMOTION_MODES)
LEVELS = frozenset(level for level, _ in INTENSITIES)


@dataclass(frozen=True)
class Inflection:
    rate_delta: int


# macOS say -r is supported, while literal [[pitch/pause]] tags are not
# reliable with enhanced system voices and are therefore forbidden.
_TONES = {
    "neutral": Inflection(0),
    "warm": Inflection(-3),
    "cheerful": Inflection(7),
    "reassuring": Inflection(-10),
    "focused": Inflection(-6),
}
_ALLOWED_MAX_TEXT = 1500
# Old synthesizer directives and model-supplied [[...]] blocks must never
# reach `say` as audible "pmod minus zero point eight" technical instructions.
_INLINE_MARKUP = re.compile(r"\[\[[^\]\r\n]{0,1500}\]\]")
_SPACES = re.compile(r"\s+")


def detected_tone(text: str) -> str:
    """Classify only simple leading cues in APRIL's own response, never the user."""
    beginning = text.casefold().strip()[:100]
    if beginning.startswith((
        "congratulations", "great news", "excellent news",
        "wonderful news", "well done", "fantastic news",
    )):
        return "cheerful"
    if beginning.startswith((
        "i'm sorry", "i am sorry", "sorry to hear",
        "that sounds difficult", "i understand this is hard",
        "take your time",
    )):
        return "reassuring"
    if beginning.startswith((
        "warning", "attention", "be careful", "important:",
        "security alert", "urgent:",
    )):
        return "focused"
    return "warm"


def expressive_delivery(
    text: str,
    *,
    base_rate: int,
    mode: str = "auto",
    intensity: str = "subtle",
    greeting: bool = False,
) -> tuple[str, int]:
    """Return ONLY plain speech text and a bounded rate for macOS `say`.

    No embedded synthesis commands, raw markup, shell or audio output-device
    choices. This also sanitizes old commands if stored in a historic reply.
    """
    if not isinstance(text, str):
        raise TypeError("Voice text must be a string")
    if mode not in MODES or intensity not in LEVELS:
        raise ValueError("Unknown emotion setting")
    if type(base_rate) is not int or not 120 <= base_rate <= 210:
        raise ValueError("Invalid system voice speech rate")

    clean = _SPACES.sub(
        " ", _INLINE_MARKUP.sub(" ", text[:_ALLOWED_MAX_TEXT])
    ).strip()
    if intensity == "off" or mode == "neutral":
        return clean, base_rate

    tone = (
        ("warm" if greeting else detected_tone(clean))
        if mode == "auto" else mode
    )
    shape = _TONES[tone]
    factor = 1.0 if intensity == "subtle" else 1.75
    rate = max(120, min(210, base_rate + round(shape.rate_delta * factor)))
    return clean, rate
