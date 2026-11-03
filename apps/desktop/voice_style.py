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
        ("Moira", "Serena", "Samantha", "Karen", "Tessa"), 170,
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
        self._voice_names = voice_names
        self._load()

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
                json.dump({"version": 1, "preset": self._style}, target)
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
        """Return an installed *female* named voice and bounded word rate."""
        preset = self.choice()
        available = self._voice_names()
        voice = next(
            (v for v in preset.voices if v.casefold() in available), None,
        )
        return voice, preset.rate

    def status(self) -> dict[str, object]:
        preset = self.choice()
        actual, rate = self.speech()
        return {
            "ok": True,
            "selected": preset.id,
            "selected_label": preset.label,
            "voice": actual,
            "preferred_voice": preset.voices[0],
            "fallback": actual is not None and actual != preset.voices[0],
            "voice_installed": actual is not None,
            "rate": rate,
            "options": [{"id": item.id, "label": item.label} for item in PRESETS],
            "description": (
                "Original Irish-influenced assistant style using macOS voices; "
                "not the film actor's recorded voice."
            ),
        }

    def configure(self, preset_id: str) -> dict[str, object]:
        if not isinstance(preset_id, str) or preset_id not in BY_ID:
            return {"ok": False, "error": "invalid_voice_preset"}
        with self._lock:
            old = self._style
            if old != preset_id:
                self._style = preset_id
                try:
                    self._save()
                except OSError:
                    self._style = old
                    return {"ok": False, "error": "voice_settings_unavailable"}
        event("voice.style", state="success", action=BY_ID[preset_id].id)
        return {"ok": True, "status": self.status()}
