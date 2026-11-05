"""Quiet macOS wake through APRIL's signed native Apple Speech helper.

The helper uses only Apple's on-device Speech and AVAudioEngine APIs. It emits
fixed state tokens and never sends APRIL transcripts, audio, or wake text over
its pipe. PyObjC AVFoundation is not imported because its CoreMedia wheel can
require Swift libraries absent from a host macOS installation.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from apps.desktop.diagnostics import event

_ALLOWED = frozenset({"hey april", "april wake up"})
_WS = re.compile(r"\s+")
_NON_WORD = re.compile(r"[^a-z\s]")
_HELPER_ERRORS = frozenset({
    "speech_permission_denied", "microphone_permission_denied",
    "on_device_speech_unavailable", "microphone_unavailable",
})


def is_exact_wake_phrase(result_text: str) -> bool:
    """Recognize only a complete final wake command, not arbitrary dictation."""
    if not isinstance(result_text, str) or len(result_text) > 180:
        return False
    text = _WS.sub(" ", _NON_WORD.sub(" ", result_text.lower())).strip()
    return text in _ALLOWED


def _helper_path() -> Path | None:
    configured = os.environ.get("APRIL_WAKE_HELPER")
    if configured:
        return Path(configured)
    source = Path(__file__).resolve().parents[2]
    return (
        source.parents[1] / "Helpers" / "APRILWakeHelper.app" / "Contents"
        / "MacOS" / "APRILWakeHelper"
    )


def available() -> bool:
    helper = _helper_path()
    return bool(
        sys.platform == "darwin" and helper is not None
        and helper.is_file() and os.access(helper, os.X_OK)
    )


class QuietMacWake:
    """Own one native listener process and consume fixed status tokens only."""

    def __init__(self, on_command: Callable[[str], None]) -> None:
        self._on_command = on_command
        self._process: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._session = 0
        self._active = False
        self._listening = False
        self._blocked = False
        self._on_authorized: Callable[[], None] | None = None
        self._lock = threading.RLock()
        self.last_error = ""

    @property
    def listening(self) -> bool:
        with self._lock:
            return self._active and self._listening

    @property
    def running(self) -> bool:
        with self._lock:
            return bool(
                self._active and self._process is not None
                and self._process.poll() is None
            )

    def clear_error(self) -> None:
        """Allow a fresh permission attempt after the owner changes settings."""
        with self._lock:
            self._blocked = False
            self.last_error = ""

    def start(self, *, on_authorized: Callable[[], None]) -> bool:
        """Launch the bundled helper after the owner enables quiet wake."""
        helper = _helper_path()
        if (
            sys.platform != "darwin" or helper is None
            or not helper.is_file() or not os.access(helper, os.X_OK)
        ):
            self.last_error = "quiet_wake_unavailable"
            return False
        with self._lock:
            if self._blocked:
                return False
            if self._active and self._process is not None and self._process.poll() is None:
                return True
            self._on_authorized = on_authorized
            self._session += 1
            session = self._session
        try:
            process = subprocess.Popen(
                [str(helper), "--listen"], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, bufsize=1,
            )
        except OSError:
            self.last_error = "quiet_wake_helper_failed"
            event("wake.error", state="failed", reason=self.last_error)
            return False
        with self._lock:
            self._process = process
            self._active = True
            self._listening = False
            self.last_error = ""
        reader = threading.Thread(
            target=self._read_helper, args=(process, session),
            name="april-native-wake-status", daemon=True,
        )
        self._reader = reader
        reader.start()
        event("wake.listener", state="starting", enabled=True)
        return True

    def _read_helper(self, process: subprocess.Popen[str], session: int) -> None:
        if process.stdout is None:
            return
        for raw in process.stdout:
            message = raw.strip()
            with self._lock:
                if session != self._session:
                    return
            if message == "LISTENING":
                with self._lock:
                    self._listening = True
                    self.last_error = ""
                    callback = self._on_authorized
                event("wake.listener", state="listening", enabled=True)
                if callback is not None:
                    callback()
            elif message == "RECOGNITION_RESULT":
                # No transcription leaves Apple's helper, including in logs.
                event("wake.recognition", state="started")
            elif message == "RECOGNITION_NONEXACT":
                event(
                    "wake.recognition", state="rejected",
                    reason="wake_phrase_nonexact",
                )
            elif message == "RECOGNITION_ERROR":
                event(
                    "wake.recognition", state="failed",
                    reason="quiet_wake_interrupted",
                )
            elif message == "DETECTED":
                # Window operations stay on Cocoa's main thread. No recognized
                # words cross the helper pipe.
                from Foundation import NSOperationQueue
                NSOperationQueue.mainQueue().addOperationWithBlock_(
                    lambda: self._on_command("Hey April")
                )
            elif message.startswith("ERROR "):
                code = message[6:]
                if code in _HELPER_ERRORS:
                    with self._lock:
                        self.last_error = code
                        self._blocked = True
                        self._listening = False
                    event("wake.error", state="failed", reason=code)
        with self._lock:
            if session == self._session:
                self._active = False
                self._listening = False
                if not self.last_error:
                    self.last_error = "quiet_wake_interrupted"
                    event("wake.error", state="failed", reason=self.last_error)

    def stop(self) -> None:
        with self._lock:
            self._session += 1
            self._active = False
            self._listening = False
            process, reader = self._process, self._reader
            self._process = None
            self._reader = None
            self._on_authorized = None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=2)
