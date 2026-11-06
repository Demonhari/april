"""Original FRIDAY-inspired macOS voice presets for APRIL.

This is a style approximation using *installed* Apple system voices, not
Kerry Condon's performance, a voice clone, an imported movie sample, or a
locally loaded AI speech model. No files or audio are downloaded automatically.
Both AirPods and the Mac wake greeting share this single owner-controlled
voice preference.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from apps.desktop.diagnostics import event
from apps.desktop.voice_emotion import (
    EMOTION_MODES,
    INTENSITIES,
    LEVELS,
    MODES,
    expressive_delivery,
)


@dataclass(frozen=True, slots=True)
class VoicePreset:
    id: str
    label: str
    voices: tuple[str, ...]
    rate: int


# The first installed voice in each order wins; a *missing* Moira never
# silently sends speech to an unrelated or unknown system voice.
PRESETS: tuple[VoicePreset, ...] = (
    VoicePreset(
        "friday_inspired", "FRIDAY-inspired · Irish, poised",
        ("Moira", "Serena", "Samantha", "Karen", "Tessa"), 154,
    ),
    VoicePreset(
        "british_calm", "Calm British assistant",
        ("Serena", "Moira", "Samantha", "Karen", "Tessa"), 166,
    ),
    VoicePreset(
        "classic_female", "Classic female assistant",
        ("Samantha", "Serena", "Moira", "Karen", "Tessa"), 175,
    ),
)
BY_ID = {preset.id: preset for preset in PRESETS}
DEFAULT_PRESET = "friday_inspired"
# Narrow allowlist of Apple voices: voices are never supplied from AI output.
VOICE_NAMES = tuple(dict.fromkeys(v for p in PRESETS for v in p.voices))
MIN_RATE = 120
MAX_RATE = 210


def installed_system_voices() -> set[str]:
    """Read Apple voice names only, without opening microphones or speaking."""
    if sys.platform != "darwin":
        return set()
    try:
        result = subprocess.run(
            ["/usr/bin/say", "-v", "?"],
            capture_output=True, text=True, timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return set()
    if result.returncode != 0:
        return set()
    return {
        tokens[0].casefold()
        for line in result.stdout.splitlines()
        if (tokens := line.split("#", 1)[0].strip().split())
    }


class AprilVoiceStyle:
    """Atomic, private, versioned voice preset shared by all Mac audio routes."""

    def __init__(
        self, home: Path, *,
        voice_names: Callable[[], set[str]] = installed_system_voices,
    ) -> None:
        self.path = home / "data" / "system_voice.json"
        self._lock = threading.RLock()
        self._style = DEFAULT_PRESET
        self._selected_voice: str | None = None
        self._rate: int | None = None
        self._emotion = "auto"
        self._intensity = "subtle"
        self._voice_names = voice_names
        self._voice_names_lock = threading.Lock()
        self._installed_voice_names: set[str] | None = None
        self._load()

    @property
    def voices_ready(self) -> bool:
        with self._lock:
            return self._installed_voice_names is not None

    def prepare(self, *, refresh: bool = False) -> set[str]:
        """Discover approved system voices once, outside the wake callback."""
        with self._voice_names_lock:
            with self._lock:
                if self._installed_voice_names is not None and not refresh:
                    return set(self._installed_voice_names)
            voices = {name.casefold() for name in self._voice_names()}
            # An empty scan means `say -v ?` failed or timed out (every Mac
            # has system voices). Caching it would make every later wake
            # report no_female_voice until APRIL restarts; retry next time.
            if voices:
                with self._lock:
                    self._installed_voice_names = voices
            return set(voices)

    def cached_speech(self) -> tuple[str | None, int]:
        """Select the configured voice without invoking system discovery."""
        with self._lock:
            available = self._installed_voice_names
            preset = BY_ID[self._style]
            chosen, rate = self._selected_voice, self._rate
        if available is None:
            return None, rate if rate is not None else preset.rate
        voice = (
            chosen if chosen and chosen.casefold() in available
            else next((v for v in preset.voices if v.casefold() in available), None)
        )
        return voice, rate if rate is not None else preset.rate

    def _load(self) -> None:
        try:
            if self.path.parent.is_symlink() or self.path.is_symlink():
                return
            if not self.path.is_file() or self.path.stat().st_size > 4096:
                return
            if self.path.stat().st_uid != os.getuid():
                return
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != 1:
                return
            name = data.get("preset")
            if isinstance(name, str) and name in BY_ID:
                self._style = name
            preferred = data.get("voice_override")
            if isinstance(preferred, str) and preferred in VOICE_NAMES:
                self._selected_voice = preferred
            rate = data.get("rate")
            if type(rate) is int and MIN_RATE <= rate <= MAX_RATE:
                self._rate = rate
            emotion = data.get("emotion")
            if isinstance(emotion, str) and emotion in MODES:
                self._emotion = emotion
            intensity = data.get("intensity")
            if isinstance(intensity, str) and intensity in LEVELS:
                self._intensity = intensity
        except (OSError, ValueError, TypeError):
            # Bad or old preferences do not stop APRIL from starting.
            pass

    def _save(self) -> None:
        parent = self.path.parent
        if parent.is_symlink() or self.path.is_symlink():
            raise OSError("Unsafe APRIL voice preference path")
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if parent.stat().st_uid != os.getuid():
            raise OSError("APRIL voice preference directory is not owned by this user")
        if self.path.exists() and self.path.stat().st_uid != os.getuid():
            raise OSError("APRIL voice preference file is not owned by this user")
        parent.chmod(0o700)
        fd, staged = tempfile.mkstemp(prefix=".april-voice-", dir=parent)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as target:
                data: dict[str, str | int] = {
                    "version": 1,
                    "preset": self._style,
                    "emotion": self._emotion,
                    "intensity": self._intensity,
                }
                if self._selected_voice:
                    data["voice_override"] = self._selected_voice
                if self._rate is not None:
                    data["rate"] = self._rate
                json.dump(data, target)
                target.flush()
                os.fsync(target.fileno())
            os.replace(staged, self.path)
        finally:
            if os.path.exists(staged):
                os.unlink(staged)

    def choice(self) -> VoicePreset:
        with self._lock:
            return BY_ID[self._style]

    def speech(self) -> tuple[str | None, int]:
        """Return an installed, approved female voice and bounded word rate."""
        self.prepare()
        return self.cached_speech()

    def status(self) -> dict[str, object]:
        preset = self.choice()
        actual, rate = self.speech()
        with self._lock:
            selected_voice = self._selected_voice
            emotion, intensity = self._emotion, self._intensity
        installed = self.prepare()
        return {
            "ok": True,
            "selected": preset.id,
            "selected_label": preset.label,
            "voice": actual,
            "preferred_voice": selected_voice or preset.voices[0],
            "voice_override": selected_voice,
            "installed_voices": [
                v for v in VOICE_NAMES if v.casefold() in installed
            ],
            "fallback": (
                actual is not None and
                actual != (selected_voice or preset.voices[0])
            ),
            "voice_installed": actual is not None,
            "rate": rate,
            "options": [{"id": item.id, "label": item.label} for item in PRESETS],
            "emotion": emotion,
            "intensity": intensity,
            "emotion_options": [
                {"id": code, "label": label} for code, label in EMOTION_MODES
            ],
            "intensity_options": [
                {"id": code, "label": label} for code, label in INTENSITIES
            ],
            "description": (
                "Original assistant style using installed macOS voices; "
                "not the film actor's recorded voice."
            ),
        }

    def configure(self, preset_id: str) -> dict[str, object]:
        if not isinstance(preset_id, str) or preset_id not in BY_ID:
            return {"ok": False, "error": "invalid_voice_preset"}
        with self._lock:
            old = (self._style, self._selected_voice, self._rate)
            if self._style != preset_id:
                # A new preset should sound different immediately. Clear
                # earlier manual tuning; the owner may adjust it again.
                self._style = preset_id
                self._selected_voice = None
                self._rate = None
                try:
                    self._save()
                except OSError:
                    self._style, self._selected_voice, self._rate = old
                    return {"ok": False, "error": "voice_settings_unavailable"}
        event("voice.style", state="success", action=BY_ID[preset_id].id)
        return {"ok": True, "status": self.status()}

    def configure_delivery(
        self, *, voice: str | None = None, rate: int | None = None
    ) -> dict[str, object]:
        """Owner-selected installed system voice and speech pace only."""
        if (voice is not None and
                (not isinstance(voice, str) or voice not in VOICE_NAMES)):
            return {"ok": False, "error": "invalid_voice_choice"}
        if rate is not None and (
            type(rate) is not int or not MIN_RATE <= rate <= MAX_RATE
        ):
            return {"ok": False, "error": "invalid_voice_rate"}
        if voice is not None and voice.casefold() not in self.prepare(refresh=True):
            return {"ok": False, "error": "voice_not_installed"}
        with self._lock:
            old_voice, old_rate = self._selected_voice, self._rate
            if voice is not None:
                self._selected_voice = voice
            if rate is not None:
                self._rate = rate
            try:
                self._save()
            except OSError:
                self._selected_voice, self._rate = old_voice, old_rate
                return {"ok": False, "error": "voice_settings_unavailable"}
        event("voice.style", state="success", action=self._style)
        return {"ok": True, "status": self.status()}

    def configure_emotion(
        self, emotion: str, intensity: str
    ) -> dict[str, object]:
        """Persist fixed emotional prosody settings, never a transcript."""
        if (
            not isinstance(emotion, str) or emotion not in MODES
            or not isinstance(intensity, str) or intensity not in LEVELS
        ):
            return {"ok": False, "error": "invalid_emotion_option"}
        with self._lock:
            old = (self._emotion, self._intensity)
            self._emotion, self._intensity = emotion, intensity
            try:
                self._save()
            except OSError:
                self._emotion, self._intensity = old
                return {"ok": False, "error": "voice_settings_unavailable"}
        event("voice.emotion", state="success")
        return {"ok": True, "status": self.status()}

    def delivery(
        self, text: str, *, greeting: bool = False,
        voice_selection: tuple[str | None, int] | None = None,
    ) -> tuple[str, int]:
        """Build a speech payload for the already-authorized audio route."""
        voice, rate = voice_selection or self.speech()
        del voice  # Voice selection and routing are caller-owned.
        with self._lock:
            mode, intensity = self._emotion, self._intensity
        return expressive_delivery(
            text, base_rate=rate, mode=mode,
            intensity=intensity, greeting=greeting,
        )
