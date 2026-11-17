"""Opt-in macOS system speech for completed APRIL replies.

The native WebView already has an AirPods-only greeting path. General read-aloud
must not depend on an unconfigured hosted TTS API: use the owner's installed
system voice and pin playback to the currently selected CoreAudio output.
Nothing is synthesized or uploaded by APRIL and no shell is invoked.
"""

from __future__ import annotations

import re
import subprocess
import threading
from collections.abc import Callable
from typing import Any

from apps.desktop.airpods_auto_voice import AirPodsAutoVoice
from apps.desktop.voice_style import AprilVoiceStyle

_MAX_REPLY_CHARS = 1500
_CODE_SENTENCE = "I've put the code in chat."
_TRUNCATION_SENTENCE = "The rest is in chat."


def sanitize_spoken_reply(text: str, limit: int = _MAX_REPLY_CHARS) -> str:
    """Remove display markup and code before text reaches the system voice."""
    if not isinstance(text, str):
        return ""
    text = re.sub(r"```[\s\S]*?```", " " + _CODE_SENTENCE + " ", text)
    text = re.sub(r"```[\s\S]*$", " " + _CODE_SENTENCE + " ", text)
    text = re.sub(r"`[^`]*`", " " + _CODE_SENTENCE + " ", text)
    text = re.sub(r"!?\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(
        r"^\s*[-*+]\s+(.+)$",
        lambda match: match.group(1).rstrip(".!?") + ".",
        text,
        flags=re.MULTILINE,
    )
    text = re.sub(
        r"^\s*\d+[.)]\s+(.+)$",
        lambda match: match.group(1).rstrip(".!?") + ".",
        text,
        flags=re.MULTILINE,
    )
    text = re.sub(r"[*_~]{1,3}", "", text)
    text = re.sub(r"\[\[[^\]]*\]\]", "", text)
    text = re.sub(r"[ \t\r\n]+", " ", text).strip()
    if len(text) <= limit:
        return text
    prefix = text[: max(0, limit - len(_TRUNCATION_SENTENCE) - 1)]
    boundary = max(prefix.rfind(". "), prefix.rfind("? "), prefix.rfind("! "))
    prefix = prefix[: boundary + 1] if boundary > 0 else ""
    return (prefix + " " + _TRUNCATION_SENTENCE).strip()


class MacSpeechPlayback:
    """One bounded local utterance at a time, with explicit stop and route checks."""

    def __init__(
        self,
        airpods: AirPodsAutoVoice,
        voice_style: AprilVoiceStyle,
        *,
        spawn: Callable[..., Any] = subprocess.Popen,
    ) -> None:
        self._airpods = airpods
        self._voice_style = voice_style
        self._spawn = spawn
        self._lock = threading.RLock()
        self._process: Any | None = None
        self._speech_done_seq = 0
        self._airpods_seq_seen = 0
        self._delivery_sequence = 0
        self._delivery_sessions: dict[str, tuple[str, int]] = {}

    def status(self) -> dict[str, object]:
        with self._lock:
            process = self._process
            speaking = process is not None and process.poll() is None
        try:
            headphones = self._airpods.status()
            speaking = speaking or bool(headphones.get("greeting"))
            headphone_seq = headphones.get("speech_done_seq", 0)
            if isinstance(headphone_seq, int):
                with self._lock:
                    completed = max(0, headphone_seq - self._airpods_seq_seen)
                    self._speech_done_seq += completed
                    self._airpods_seq_seen = max(self._airpods_seq_seen, headphone_seq)
        except (OSError, ValueError):
            pass
        with self._lock:
            speech_done_seq = self._speech_done_seq
        return {
            "ok": True,
            "speaking": speaking,
            "voice_installed": self._voice_style.speech()[0] is not None,
            "speech_done_seq": speech_done_seq,
        }

    def begin_reply(self, first_chunk: str) -> dict[str, object]:
        """Freeze voice and expressive rate once for a streamed reply."""
        clean = sanitize_spoken_reply(first_chunk)
        voice, base_rate = self._voice_style.speech()
        if voice is None or not clean:
            return {"ok": False, "error": "voice_not_installed"}
        _, rate = self._voice_style.delivery(clean, voice_selection=(voice, base_rate))
        with self._lock:
            self._delivery_sequence += 1
            delivery_id = str(self._delivery_sequence)
            self._delivery_sessions[delivery_id] = (voice, rate)
        return {"ok": True, "delivery_id": delivery_id}

    def end_reply(self, delivery_id: str) -> dict[str, object]:
        with self._lock:
            self._delivery_sessions.pop(delivery_id, None)
        return {"ok": True}

    def speak_reply(self, text: str, delivery_id: str | None = None) -> dict[str, object]:
        spoken_text = sanitize_spoken_reply(text)
        if not 1 <= len(spoken_text) <= _MAX_REPLY_CHARS:
            return {"ok": False, "error": "invalid_speech_text"}
        if delivery_id is None:
            voice, base_rate = self._voice_style.speech()
            delivery_rate: int | None = None
        else:
            with self._lock:
                delivery = self._delivery_sessions.get(delivery_id)
            if delivery is None:
                return {"ok": False, "error": "speech_delivery_unavailable"}
            voice, delivery_rate = delivery
            base_rate = 0
        if voice is None:
            return {"ok": False, "error": "voice_not_installed"}
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return {"ok": False, "error": "speech_in_progress"}
            try:
                snapshot = self._airpods._read_snapshot()
                device = snapshot.by_uid(snapshot.output_uid or "")
            except (OSError, AttributeError, ValueError):
                return {"ok": False, "error": "audio_route_unavailable"}
            if device is None:
                return {"ok": False, "error": "no_output_device"}
            if device.bluetooth:
                # No sound may escape to an un-enrolled Bluetooth output.
                try:
                    if not self._airpods.status().get("active"):
                        return {"ok": False, "error": "selected_airpods_not_active"}
                    return self._airpods.speak_reply(
                        spoken_text, voice_selection=(voice, delivery_rate or base_rate)
                    )
                except (OSError, ValueError):
                    return {"ok": False, "error": "speech_failed"}
            if delivery_rate is None:
                spoken, rate = self._voice_style.delivery(spoken_text)
            else:
                spoken, rate = spoken_text, delivery_rate
            spoken = sanitize_spoken_reply(spoken)
            if not spoken:
                return {"ok": False, "error": "invalid_speech_text"}
            try:
                process = self._spawn(
                    [
                        "/usr/bin/say",
                        "-v",
                        voice,
                        "-r",
                        str(rate),
                        "-a",
                        str(device.id),
                        spoken,
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                return {"ok": False, "error": "speech_failed"}
            self._process = process
        threading.Thread(
            target=self._reap,
            args=(process,),
            name="april-system-speech",
            daemon=True,
        ).start()
        return {"ok": True}

    def _reap(self, process: Any) -> None:
        try:
            process.wait(timeout=180)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        finally:
            with self._lock:
                self._speech_done_seq += 1
                if self._process is process:
                    self._process = None

    def stop_reply(self) -> dict[str, object]:
        with self._lock:
            process = self._process
            if process is not None and process.poll() is None:
                try:
                    process.terminate()
                except OSError:
                    return {"ok": False, "error": "speech_stop_failed"}
                return {"ok": True}
        # May also stop an explicitly enrolled AirPods hands-free reply.
        try:
            return self._airpods.stop_reply()
        except (OSError, ValueError, AttributeError):
            return {"ok": False, "error": "speech_stop_failed"}
