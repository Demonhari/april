"""Offline tests for APRIL's bounded, local emotional prosody.

No actor voice samples, API calls, model downloads, microphone, Bluetooth
hardware or actual macOS speech. This exercises only fixed transformations.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from apps.desktop.native_app import NativeBridge
from apps.desktop.voice_emotion import (
    EMOTION_MODES,
    INTENSITIES,
    detected_tone,
    expressive_delivery,
)
from apps.desktop.voice_style import AprilVoiceStyle


def _style(home: Path) -> AprilVoiceStyle:
    return AprilVoiceStyle(home, voice_names=lambda: {"moira", "serena"})


def test_default_is_subtle_auto_and_greeting_is_warm(tmp_path: Path) -> None:
    style = _style(tmp_path)
    status = style.status()
    assert status["emotion"] == "auto"
    assert status["intensity"] == "subtle"
    assert len(status["emotion_options"]) >= 5
    assert len(status["intensity_options"]) == 3
    spoken, rate = style.delivery("Welcome back sir", greeting=True)
    assert spoken == "Welcome back sir"
    assert "[[" not in spoken
    assert rate == 151  # Warm pace adjustment, without spoken control tags.


@pytest.mark.parametrize("utterance,tone", [
    ("Congratulations, sir!", "cheerful"),
    ("I'm sorry this happened.", "reassuring"),
    ("Warning: disk space is low.", "focused"),
    ("All systems ready.", "warm"),
    ("The process completed normally.", "warm"),
])
def test_automatic_tone_is_determined_by_assistant_text_only(
    utterance: str, tone: str,
) -> None:
    assert detected_tone(utterance) == tone


def test_manual_modes_produce_different_bounded_delivery() -> None:
    text = "All systems ready. Your projects are synchronized."
    results = {
        mode: expressive_delivery(text, base_rate=154, mode=mode)
        for mode, _label in EMOTION_MODES if mode != "auto"
    }
    assert {spoken for spoken, _rate in results.values()} == {text}
    assert len({rate for _text, rate in results.values()}) == len(results)
    assert all(120 <= rate <= 210 for _text, rate in results.values())
    assert all("[[" not in spoken for spoken, _rate in results.values())
    assert results["neutral"] == (text, 154)


def test_manual_emotion_is_honored_for_welcome_greeting() -> None:
    warm = expressive_delivery(
        "Welcome back sir", base_rate=154, mode="auto", greeting=True,
    )
    cheerful = expressive_delivery(
        "Welcome back sir", base_rate=154, mode="cheerful", greeting=True,
    )
    assert warm != cheerful
    assert cheerful[1] > warm[1]
    assert "Welcome back sir" in cheerful[0]


def test_model_text_cannot_inject_speech_controls() -> None:
    malicious = "[[volm 1; rate 500]] Secret text. [[slnc 999999]]"
    spoken, rate = expressive_delivery(
        malicious, base_rate=150, mode="warm", intensity="expressive",
    )
    assert "[[" not in spoken
    assert "volm" not in spoken
    assert "slnc" not in spoken
    assert rate <= 210
    assert len(spoken) < 300
    assert "Secret text." in spoken


@pytest.mark.parametrize("tone", [
    "auto", "warm", "cheerful", "reassuring", "focused", "neutral",
])
@pytest.mark.parametrize("level", ["off", "subtle", "expressive"])
def test_greeting_never_speaks_internal_emotion_tags(
    tone: str, level: str,
) -> None:
    spoken, rate = expressive_delivery(
        "Welcome back sir", base_rate=154,
        mode=tone, intensity=level, greeting=True,
    )
    assert spoken == "Welcome back sir"
    assert "pmod" not in spoken
    assert "pbas" not in spoken
    assert "[[" not in spoken
    assert 120 <= rate <= 210


def test_historical_embedded_say_commands_are_removed_not_pronounced() -> None:
    text = (
        "[[pbas +0.40; pmod +0.80]]Welcome back sir"
        "[[slnc 90]] All systems ready."
        "[[pmod -0.80; pbas -0.40]]"
    )
    spoken, rate = expressive_delivery(
        text, base_rate=154, mode="auto", intensity="subtle",
    )
    assert spoken == "Welcome back sir All systems ready."
    assert "pmod" not in spoken and "pbas" not in spoken
    assert 120 <= rate <= 210


def test_disabled_inflection_keeps_speech_as_before() -> None:
    result = expressive_delivery(
        "Welcome back sir", base_rate=154,
        mode="cheerful", intensity="off", greeting=True,
    )
    assert result == ("Welcome back sir", 154)


@pytest.mark.parametrize("mode,intensity", [
    ("actor-clone", "subtle"),
    ("warm", "eleven"),
    ("", "off"),
])
def test_invalid_emotion_options_are_rejected(mode: str, intensity: str) -> None:
    with pytest.raises(ValueError):
        expressive_delivery("Welcome", base_rate=154, mode=mode, intensity=intensity)


def test_emotional_preferences_are_private_recoverable_and_persistent(
    tmp_path: Path,
) -> None:
    style = _style(tmp_path)
    with patch("apps.desktop.voice_style.event") as log:
        result = style.configure_emotion("cheerful", "expressive")
    assert result["ok"]
    assert log.call_args.kwargs == {"state": "success"}
    stored = style.path
    assert stat.S_IMODE(stored.stat().st_mode) == 0o600
    assert stored.stat().st_uid == os.getuid()
    content = json.loads(stored.read_text(encoding="utf-8"))
    assert content["emotion"] == "cheerful"
    assert content["intensity"] == "expressive"
    again = _style(tmp_path)
    assert again.status()["emotion"] == "cheerful"
    assert again.status()["intensity"] == "expressive"


def test_bridge_refuses_unlisted_emotion_and_keeps_previous_setting(
    tmp_path: Path,
) -> None:
    style = _style(tmp_path)
    bridge = NativeBridge(SimpleNamespace(voice_style=style))
    assert bridge.voice_emotion_configure("bad", "expressive") == {
        "ok": False, "error": "invalid_emotion_option",
    }
    assert style.status()["emotion"] == "auto"
    with patch("apps.desktop.voice_style.event"):
        assert bridge.voice_emotion_configure("reassuring", "subtle")["ok"]
    assert style.status()["emotion"] == "reassuring"


def test_utterance_is_clamped_and_emphasis_cannot_runaway() -> None:
    long = "Great news. " * 300
    spoken, rate = expressive_delivery(
        long, base_rate=210, mode="cheerful", intensity="expressive",
    )
    assert len(spoken) <= 1800
    assert 120 <= rate <= 210
    assert "[[" not in spoken
