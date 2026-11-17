"""Owner-private opt-in settings and route checks for desktop Conversation Mode."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from apps.desktop.voice_wake import _atomic_write, _owner_file

VoiceBrain = Literal["auto", "openai_chatgpt_plan", "codex_cli"]


class ConversationModeSettings:
    """Persist fixed enums and explicit microphone consent outside Web storage."""

    def __init__(self, home: Path) -> None:
        self.path = home / "data" / "conversation_mode.json"
        self.enabled = False
        self.microphone_consent = False
        self.silence_timeout = 60
        self.voice_brain: VoiceBrain = "openai_chatgpt_plan"
        self.show_what_i_said = False
        self._read()

    def _read(self) -> None:
        try:
            _owner_file(self.path, write=False)
            if not self.path.is_file():
                return
            value = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(value, dict) or value.get("version") != 1:
                return
            self.enabled = value.get("enabled") is True
            self.microphone_consent = value.get("microphone_consent") is True
            timeout = value.get("silence_timeout")
            self.silence_timeout = timeout if timeout in {30, 60, 120, 300, 600} else 60
            lane = value.get("voice_brain")
            self.voice_brain = (
                lane
                if lane in {"auto", "openai_chatgpt_plan", "codex_cli"}
                else "openai_chatgpt_plan"
            )
            self.show_what_i_said = value.get("show_what_i_said") is True
        except (OSError, ValueError, TypeError):
            return

    def configure(
        self,
        *,
        enabled: bool,
        microphone_consent: bool,
        silence_timeout: int,
        voice_brain: str,
        show_what_i_said: bool = False,
    ) -> bool:
        if (
            type(enabled) is not bool
            or type(microphone_consent) is not bool
            or type(silence_timeout) is not int
            or silence_timeout not in {30, 60, 120, 300, 600}
            or voice_brain not in {"auto", "openai_chatgpt_plan", "codex_cli"}
            or type(show_what_i_said) is not bool
        ):
            return False
        self.enabled = enabled
        self.microphone_consent = microphone_consent if enabled else False
        self.silence_timeout = silence_timeout
        self.voice_brain = voice_brain  # type: ignore[assignment]
        self.show_what_i_said = show_what_i_said
        payload = {
            "version": 1,
            "enabled": self.enabled,
            "microphone_consent": self.microphone_consent,
            "silence_timeout": self.silence_timeout,
            "voice_brain": self.voice_brain,
            "show_what_i_said": self.show_what_i_said,
        }
        try:
            _atomic_write(self.path, json.dumps(payload, separators=(",", ":")).encode())
        except (OSError, ValueError):
            return False
        return True

    def status(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "microphone_consent": self.microphone_consent,
            "silence_timeout": self.silence_timeout,
            "voice_brain": self.voice_brain,
            "show_what_i_said": self.show_what_i_said,
        }
