"""Deterministic, on-device emotional delivery for the macOS say synthesizer.

This does not create a new voice or claim that Apple system speech becomes a
neural emotional performance. Small, optional legacy speech commands adjust
pitch modulation and insert pauses; support varies with installed voices.
No model calls, audio uploads, cloud charges, or speaker/owner classification.

Speech content is untrusted: strip embedded commands before inserting only
April's known, bounded commands, so a response can never alter speech volume,
voice or device routing by smuggling directives.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

EMOTION_MODES = (
    ("auto", "Automatic · subtle context-aware delivery"),
    ("warm", "Warm and welcoming"),
    ("cheerful", "Cheerful and upbeat"),
    ("reassuring", "Gentle and reassuring"),
    ("focused", "Focused and serious"),
    ("neutral", "Neutral · original macOS voice"),
)
INTENSITIES = (
    ("off", "Off · unchanged system voice"),
    ("subtle", "Subtle · recommended"),
    ("expressive", "Expressive · stronger emphasis"),
)
MODES = frozenset(mode for mode, _label in EMOTION_MODES)
LEVELS = frozenset(level for level, _label in INTENSITIES)

# Relative pitch changes are deliberately small, keeping the installed female
# voice recognizable. macOS enhanced voices may ignore embedded commands.
@dataclass(frozen=True)
class Inflection:
    rate_delta: int
    pitch: float
    modulation: float
    pause_ms: int


_TONES = {
    "neutral": Inflection(0, 0.0, 0.0, 0),
    "warm": Inflection(-3, 0.4, 0.8, 75),
    "cheerful": Inflection(7, 1.2, 1.9, 90),
    "reassuring": Inflection(-10, -0.6, 1.1, 150),
    "focused": Inflection(-6, -0.3, 0.6, 130),
}
_ALLOWED_MAX_TEXT = 1500
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")


def detected_tone(text: str) -> str:
    """Tiny deterministic cue table. Examines ONLY APRIL's response text.

    It does not infer the user's mood from their words, appearance or voice.
    No content or detected tone is written to the diagnostic log.
    """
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
    """Return safe say text and bounded word rate for the pinned output device.

    Legacy [[pmod/pbas/slnc]] commands are best-effort; the enhanced voices may
    ignore them. Never let user/model text supply raw speech-control commands.
    """
    if not isinstance(text, str):
        raise TypeError("Voice text must be a string")
    if len(text) > _ALLOWED_MAX_TEXT:
        text = text[:_ALLOWED_MAX_TEXT]
    if mode not in MODES or intensity not in LEVELS:
        raise ValueError("Unknown emotion setting")
    if type(base_rate) is not int or not 120 <= base_rate <= 210:
        raise ValueError("Invalid system voice speech rate")

    # A model response can contain malicious or ordinary text with old Apple
    # [[...]] directives. Prevent those directives reaching macOS unchanged.
    clean = text.replace("[[", "[").replace("]]", "]")
    if intensity == "off" or mode == "neutral":
        return clean, base_rate

    tone = (
        ("warm" if greeting else detected_tone(clean))
        if mode == "auto" else mode
    )
    shape = _TONES[tone]
    factor = 1.0 if intensity == "subtle" else 1.75
    rate = max(120, min(210, base_rate + round(shape.rate_delta * factor)))
    pitch = round(shape.pitch * factor, 2)
    modulation = round(shape.modulation * factor, 2)
    pause = min(260, round(shape.pause_ms * factor))
    prefix = f"[[pbas {pitch:+.2f}; pmod {modulation:+.2f}]]"
    suffix = f"[[pmod {-modulation:+.2f}; pbas {-pitch:+.2f}]]"

    # Pause only between up to four sentences; never create a huge command
    # string or unexpected audio. No newline/control injection is permitted.
    parts = _SENTENCE_BOUNDARY.split(clean, maxsplit=4)
    spoken = f"[[slnc {pause}]]".join(parts)
    return prefix + spoken + suffix, rate
