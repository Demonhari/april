"""Quiet macOS wake through APRIL's signed native Apple Speech helper.

The helper uses only Apple's on-device Speech and AVAudioEngine APIs. It emits
fixed wake-state tokens and returns dictation text only to its waiting caller.
PyObjC AVFoundation is not imported because its CoreMedia wheel can
require Swift libraries absent from a host macOS installation.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from apps.desktop.diagnostics import event
from apps.desktop.wake_phrases import DEFAULT_WAKE_PHRASES, validate_wake_phrases

_ALLOWED = frozenset({"hey april", "april wake up"})

# Helper wire reasons plus Python-only busy/unavailable: no arbitrary text.
_DICTATION_REASONS = frozenset(
    {
        "no_speech",
        "on_device_unavailable",
        "permission_denied",
        "audio_engine_failed",
        "cancelled",
        "timeout",
        "interrupted",
        "busy",
        "helper_unavailable",
    }
)
_LANGUAGE_MODEL_REASONS = frozenset(
    {
        "unsupported_os",
        "prepare_failed",
        "compile_failed",
        "assets_unavailable",
        "locale_mismatch",
    }
)


@dataclass(frozen=True, slots=True)
class DictationResult:
    """Unlogged text OR one allowlisted failure reason (never both)."""

    text: str | None = field(default=None, repr=False)
    reason: str | None = None


_WS = re.compile(r"\s+")
_NON_WORD = re.compile(r"[^a-z\s]")
_HELPER_ERRORS = frozenset(
    {
        "speech_permission_denied",
        "microphone_permission_denied",
        "on_device_speech_unavailable",
        "microphone_unavailable",
        "speech_service_unavailable",
    }
)
# These need an owner action (Privacy settings, Dictation, on-device assets).
# Retrying would only re-prompt or spin, so they block until reconfigured.
# ``microphone_unavailable`` is NOT blocking: a route change, sleep or a
# Bluetooth hand-off can briefly leave no capture device, and the supervisor
# in DesktopVoiceWake restarts the helper with bounded backoff.
_BLOCKING_ERRORS = frozenset(
    {
        "speech_permission_denied",
        "microphone_permission_denied",
        "on_device_speech_unavailable",
    }
)
# Recognition-request settings the helper may fall back through.
_REQUEST_PROFILES = frozenset({"contextual_search", "contextual", "plain"})
_WAKE_LOCALES = frozenset({"en_GB", "en_US", "en_IE", "en_IN", "en_AU"})
# Owner-approved Apple custom vocabulary lifecycle (fixed codes only).
_LANGUAGE_MODEL_STATES = frozenset({"preparing", "ready", "failed", "rejected"})
# Lifecycle states the native helper may report (fixed tokens only).
_HELPER_STATES = frozenset(
    {
        "starting",
        "waiting_permission",
        "recognizing",
        "recovering",
        "interrupted",
        "paused",
    }
)
_DIAGNOSTIC_KINDS = frozenset({"task", "partial", "final", "no_result", "error"})
_DIAGNOSTIC_CATEGORIES = frozenset(
    {
        "started",
        "exact_hey_april",
        "exact_april_wake_up",
        "phrase_with_extra_words",
        "partial_phrase",
        "wake_token_only",
        "other_speech",
        "empty",
        "callback_error",
    }
)
_DIAGNOSTIC_ERRORS = frozenset(
    {
        "none",
        "assets_missing",
        "dictation_disabled",
        "recognizer_initialization_failed",
        "request_cancelled",
        "speech_service_failure",
        "task_already_active",
        "speech_service_invalidated",
        "speech_service_interrupted",
        "no_speech",
        "speech_not_authorized",
        "speech_framework_error",
        "speech_service_other",
        "recognizer_service_other",
        "unknown_error",
    }
)


def _parse_diagnostic_message(message: str) -> dict[str, object] | None:
    """Accept only bounded category/number tokens; never accept speech text."""
    fields = message.split("|")
    if fields[0] != "DIAG" or len(fields) not in {14, 15}:
        return None
    # Field 15 (newer helpers): nearest letter edit distance to a wake
    # phrase, 0-20. A number only; no recognized words.
    distance_field = fields.pop() if len(fields) == 15 else "20"
    try:
        wake_distance = int(distance_field)
    except ValueError:
        return None
    if not 0 <= wake_distance <= 20:
        return None
    (
        _,
        kind,
        category,
        generation,
        callback,
        age_ms,
        words,
        alternatives,
        alt_wake,
        wake_candidate,
        wake_emitted,
        wake_phrase,
        error_category,
        error_code,
    ) = fields
    if kind not in _DIAGNOSTIC_KINDS or category not in _DIAGNOSTIC_CATEGORIES:
        return None
    try:
        values = tuple(int(value) for value in (generation, callback, age_ms, words, alternatives))
        error_code_value = int(error_code)
    except ValueError:
        return None
    generation_value, callback_value, age_value, words_value, alternatives_value = values
    if (
        not 1 <= generation_value <= 100_000
        or not 0 <= callback_value <= 100_000
        or not 0 <= age_value <= 300_000
        or not 0 <= words_value <= 100
        or not 0 <= alternatives_value <= 100
        or alt_wake not in {"0", "1"}
        or wake_candidate not in {"0", "1"}
        or wake_emitted not in {"0", "1"}
        or not (
            wake_phrase in {"none", "hey_april", "april_wake_up"}
            or (wake_phrase.isdigit() and 0 <= int(wake_phrase) <= 7)
        )
        or error_category not in _DIAGNOSTIC_ERRORS
        or not -100_000 <= error_code_value <= 100_000
    ):
        return None
    if kind == "task" and category != "started":
        return None
    if kind == "error" and category != "callback_error":
        return None
    if kind == "no_result" and category != "empty":
        return None
    if (kind == "error") != (error_category != "none"):
        return None
    if kind != "error" and error_code_value != 0:
        return None
    exact_phrase = {
        "exact_hey_april": "hey_april",
        "exact_april_wake_up": "april_wake_up",
    }.get(category)
    if exact_phrase is not None and wake_phrase != exact_phrase and not wake_phrase.isdigit():
        return None
    if (wake_candidate == "1") != (wake_phrase != "none"):
        return None
    if wake_emitted == "1" and wake_candidate != "1":
        return None
    if kind in {"task", "error", "no_result"} and (wake_candidate == "1" or wake_emitted == "1"):
        return None
    return {
        "kind": kind,
        "category": category,
        "generation": generation_value,
        "callback": callback_value,
        "age_ms": age_value,
        "words": words_value,
        "alternatives": alternatives_value,
        "alternative_wake_token": alt_wake == "1",
        "wake_candidate": wake_candidate == "1",
        "wake_emitted": wake_emitted == "1",
        "wake_phrase": wake_phrase,
        "error_category": error_category,
        "error_code": error_code_value,
        "wake_distance": wake_distance,
    }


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
        source.parents[1]
        / "Helpers"
        / "APRILWakeHelper.app"
        / "Contents"
        / "MacOS"
        / "APRILWakeHelper"
    )


def available() -> bool:
    helper = _helper_path()
    return bool(
        sys.platform == "darwin"
        and helper is not None
        and helper.is_file()
        and os.access(helper, os.X_OK)
    )


class QuietMacWake:
    """Own one native listener process and consume fixed status tokens only."""

    def __init__(
        self,
        on_command: Callable[[str], None],
        *,
        on_exit: Callable[[bool], None] | None = None,
    ) -> None:
        self._on_command = on_command
        # Called once when the helper ends on its own (not via stop()).
        # The argument says whether an automatic restart is appropriate.
        self._on_exit = on_exit
        self._process: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._session = 0
        self._active = False
        self._listening = False
        self._state = "stopped"
        self._blocked = False
        self._diagnostics_enabled = False
        self._on_authorized: Callable[[], None] | None = None
        self._phrases: list[str] = list(DEFAULT_WAKE_PHRASES)
        self._next_request = 0
        self._pending_id: str | None = None
        self._pending_event: threading.Event | None = None
        self._pending_result: DictationResult | None = None
        self._locale = "en_GB"
        self._lock = threading.RLock()
        self.last_error = ""

    @property
    def listening(self) -> bool:
        with self._lock:
            return self._active and self._listening

    @property
    def state(self) -> str:
        """Helper lifecycle state: stopped, starting, waiting_permission,
        listening, recognizing, recovering, interrupted or failed."""
        with self._lock:
            return self._state

    @property
    def running(self) -> bool:
        with self._lock:
            return bool(self._active and self._process is not None and self._process.poll() is None)

    @property
    def diagnostics_enabled(self) -> bool:
        with self._lock:
            return self._diagnostics_enabled

    def clear_error(self) -> None:
        """Allow a fresh permission attempt after the owner changes settings."""
        with self._lock:
            self._blocked = False
            self.last_error = ""

    def start(
        self,
        *,
        on_authorized: Callable[[], None],
        diagnostics: bool = False,
        phrases: list[str] | None = None,
    ) -> bool:
        """Launch the bundled helper after the owner enables quiet wake."""
        helper = _helper_path()
        if (
            sys.platform != "darwin"
            or helper is None
            or not helper.is_file()
            or not os.access(helper, os.X_OK)
        ):
            self.last_error = "quiet_wake_unavailable"
            return False
        restart = False
        with self._lock:
            if self._blocked:
                return False
            if self._active and self._process is not None and self._process.poll() is None:
                if self._diagnostics_enabled == diagnostics:
                    return True
                restart = True
        if restart:
            self.stop()
        with self._lock:
            self._on_authorized = on_authorized
            self._session += 1
            session = self._session
        try:
            arguments = [str(helper), "--listen"]
            if diagnostics:
                arguments.append("--diagnostics")
            process = subprocess.Popen(
                arguments,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
        except OSError:
            self.last_error = "quiet_wake_helper_failed"
            event("wake.error", state="failed", reason=self.last_error)
            return False
        with self._lock:
            self._process = process
            self._active = True
            self._listening = False
            self._state = "starting"
            self._diagnostics_enabled = diagnostics
            self.last_error = ""
        if phrases is not None:
            self._phrases = validate_wake_phrases(phrases)
        # One line of JSON on the existing stdin pipe, never a second IPC channel.
        self._send_command({"command": "wake_phrases", "phrases": self._phrases})
        reader = threading.Thread(
            target=self._read_helper,
            args=(process, session),
            name="april-native-wake-status",
            daemon=True,
        )
        self._reader = reader
        reader.start()
        event("wake.listener", state="starting", enabled=True)
        return True

    def _send_command(self, command: dict[str, object]) -> bool:
        """Atomic, lock-protected write; never log payloads or exceptions."""
        with self._lock:
            process = self._process
            if process is None or process.poll() is not None or process.stdin is None:
                return False
            try:
                process.stdin.write(json.dumps(command, separators=(",", ":")) + "\n")
                process.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

    def set_phrases(self, phrases: list[str]) -> bool:
        values = validate_wake_phrases(phrases)
        with self._lock:
            self._phrases = values
        return self._send_command({"command": "wake_phrases", "phrases": values})

    def pause_wake(self) -> bool:
        return self._send_command({"command": "wake_pause"})

    def resume_wake(self) -> bool:
        return self._send_command({"command": "wake_resume"})

    def _complete_dictation(self, request_id: str, result: DictationResult) -> None:
        with self._lock:
            if self._pending_id != request_id or self._pending_event is None:
                return
            self._pending_result = result
            self._pending_event.set()

    def dictate(self, timeout: float = 32.0) -> DictationResult:
        """One at a time; a timeout or interruption never reaches diagnostics."""
        if not isinstance(timeout, (float, int)) or not 1 <= timeout <= 32:
            return DictationResult(reason="timeout")
        with self._lock:
            if self._pending_id is not None:
                return DictationResult(reason="busy")
            if not self._active or self._process is None or self._process.poll() is not None:
                return DictationResult(reason="helper_unavailable")
            self._next_request += 1
            request_id = str(self._next_request)
            self._pending_id = request_id
            self._pending_result = None
            waiter = threading.Event()
            self._pending_event = waiter
        sent = self._send_command(
            {
                "command": "dictate_start",
                "request_id": request_id,
                "locale": self._locale,
                "max_ms": 30000,
                "endpoint_silence_ms": 1200,
            }
        )
        if not sent:
            self._complete_dictation(request_id, DictationResult(reason="helper_unavailable"))
        finished = waiter.wait(float(timeout))
        if not finished:
            self._send_command({"command": "dictate_cancel", "request_id": request_id})
        with self._lock:
            result = self._pending_result if finished else DictationResult(reason="timeout")
            self._pending_id = None
            self._pending_event = None
            self._pending_result = None
        return result or DictationResult(reason="helper_unavailable")

    def cancel_dictation(self) -> None:
        with self._lock:
            request_id = self._pending_id
        if request_id is not None:
            self._send_command({"command": "dictate_cancel", "request_id": request_id})
            self._complete_dictation(request_id, DictationResult(reason="cancelled"))

    def _read_helper(self, process: subprocess.Popen[str], session: int) -> None:
        if process.stdout is None:
            return
        for raw in process.stdout:
            # Bound protocol input before parsing, including UTF-8 expansion.
            if len(raw) > 16000:
                continue
            message = raw.strip()
            with self._lock:
                if session != self._session:
                    return
            if message.startswith("DICTATION_RESULT|"):
                fields = message.split("|", 2)
                if (
                    len(fields) == 3
                    and fields[1].isdigit()
                    and len(fields[1]) <= 12
                    and len(fields[2]) <= 2000
                ):
                    self._complete_dictation(fields[1], DictationResult(text=fields[2]))
                continue
            elif message.startswith("DICTATION_ERROR|"):
                fields = message.split("|", 2)
                if len(fields) == 3 and fields[1].isdigit() and fields[2] in _DICTATION_REASONS:
                    self._complete_dictation(fields[1], DictationResult(reason=fields[2]))
                continue
            elif message.startswith("BACKOFF|"):
                attempt = message.partition("|")[2]
                if attempt.isdigit() and 1 <= int(attempt) <= 1000:
                    event("wake.listener", state="backoff", attempt=int(attempt))
                continue
            elif message.startswith("DICTATION_STATE|"):
                if message.partition("|")[2] in {"listening", "finished", "failed"}:
                    continue
            if message == "LISTENING":
                # The helper sends this only once microphone buffers are
                # flowing into an active recognition task.
                with self._lock:
                    changed = self._state != "listening"
                    self._listening = True
                    self._state = "listening"
                    self.last_error = ""
                    callback = self._on_authorized
                if changed:
                    event("wake.listener", state="listening", enabled=True)
                if callback is not None:
                    callback()
            elif message.startswith("LANGMODEL|"):
                parts = message.split("|")
                if (
                    len(parts) in {3, 4}
                    and parts[1] in _LANGUAGE_MODEL_STATES
                    and parts[2].isdigit()
                    and int(parts[2]) <= 99
                    and (len(parts) == 3 or parts[3] in _LANGUAGE_MODEL_REASONS)
                ):
                    event(
                        "wake.recognition",
                        state="selected",
                        language_model=parts[1],
                        count=int(parts[2]),
                        language_model_reason=parts[3] if len(parts) == 4 else None,
                    )
            elif message.startswith("LOCALE|"):
                locale = message[7:].replace("-", "_")
                if locale in _WAKE_LOCALES:
                    event("wake.recognition", state="selected", locale=locale)
            elif message.startswith("PROFILE|"):
                profile = message[8:]
                if profile in _REQUEST_PROFILES:
                    event("wake.recognition", state="selected", request_profile=profile)
            elif message.startswith("STATE|"):
                helper_state = message[6:]
                if helper_state not in _HELPER_STATES:
                    continue
                with self._lock:
                    changed = self._state != helper_state
                    self._state = helper_state
                    # Recognizing is still listening; every other state
                    # means no task is currently consuming microphone audio.
                    self._listening = helper_state == "recognizing"
                    verbose = self._diagnostics_enabled
                # Speech activity is only logged in opt-in diagnostics.
                if changed and (helper_state != "recognizing" or verbose):
                    event("wake.listener", state=helper_state, enabled=True)
            elif message.startswith("DIAG|"):
                if not self.diagnostics_enabled:
                    continue
                diagnostic = _parse_diagnostic_message(message)
                if diagnostic is None:
                    continue
                kind = str(diagnostic["kind"])
                wake_phrase = diagnostic["wake_phrase"]
                phrase_index: int | None = None
                if isinstance(wake_phrase, str):
                    if wake_phrase.isdigit():
                        phrase_index = int(wake_phrase)
                    else:
                        phrase_index = {"hey_april": 0, "april_wake_up": 1}.get(wake_phrase)
                state = (
                    "started" if kind == "task" else "failed" if kind == "error" else "transcribing"
                )
                event(
                    "wake.recognition",
                    state=state,
                    reason=("quiet_wake_interrupted" if kind == "error" else None),
                    result_kind=kind,
                    phrase_category=diagnostic["category"],
                    task_generation=diagnostic["generation"],
                    callback_count=diagnostic["callback"],
                    task_age_ms=diagnostic["age_ms"],
                    word_count=diagnostic["words"],
                    alternative_count=diagnostic["alternatives"],
                    alternative_wake_token=diagnostic["alternative_wake_token"],
                    phrase_match=diagnostic["wake_candidate"],
                    detected_emitted=diagnostic["wake_emitted"],
                    phrase_index=phrase_index,
                    error_category=diagnostic["error_category"],
                    error_code=diagnostic["error_code"],
                    wake_distance=diagnostic["wake_distance"],
                    diagnostics_active=True,
                )
            elif message == "RECOGNITION_RESULT":
                # No transcription leaves Apple's helper, including in logs.
                if not self.diagnostics_enabled:
                    event("wake.recognition", state="started")
            elif message == "RECOGNITION_NONEXACT":
                if not self.diagnostics_enabled:
                    event(
                        "wake.recognition",
                        state="rejected",
                        reason="wake_phrase_nonexact",
                    )
            elif message == "RECOGNITION_ERROR":
                if not self.diagnostics_enabled:
                    event(
                        "wake.recognition",
                        state="failed",
                        reason="quiet_wake_interrupted",
                    )
            elif message == "DETECTED" or message.startswith("DETECTED|"):
                # Window operations stay on Cocoa's main thread. No recognized
                # words cross the helper pipe.
                phrase_code = message.partition("|")[2] or "hey_april"
                legacy = {"hey_april": (0, "Hey April"), "april_wake_up": (1, "April wake up")}
                if phrase_code in legacy:
                    index, phrase = legacy[phrase_code]
                elif phrase_code.isdigit() and len(phrase_code) <= 2:
                    index = int(phrase_code)
                    with self._lock:
                        if not 0 <= index < len(self._phrases):
                            continue
                        phrase = self._phrases[index]
                else:
                    continue
                event("wake.recognition", state="matched", phrase_index=index)

                def deliver(phrase: str = phrase, index: int = index) -> None:
                    event("wake.recognition", state="delivered", phrase_index=index)
                    try:
                        self._on_command(phrase)
                    except Exception:
                        event(
                            "wake.error",
                            state="failed",
                            reason="wake_callback_failed",
                        )

                try:
                    from Foundation import NSOperationQueue

                    NSOperationQueue.mainQueue().addOperationWithBlock_(deliver)
                except Exception:
                    event("wake.error", state="failed", reason="wake_callback_failed")
            elif message.startswith("ERROR "):
                code = message[6:]
                if code in _HELPER_ERRORS:
                    with self._lock:
                        self.last_error = code
                        self._blocked = code in _BLOCKING_ERRORS
                        self._listening = False
                        self._state = "failed"
                    event("wake.error", state="failed", reason=code)
        # End of stream: reap the process so no zombie helper lingers.
        wait = getattr(process, "wait", None)
        if callable(wait):
            with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                wait(timeout=3)
        with self._lock:
            if session != self._session:
                return  # stop() owns this shutdown.
            if (
                self._pending_id is not None
                and self._pending_event is not None
                and not self._pending_event.is_set()
            ):
                self._pending_result = DictationResult(reason="helper_unavailable")
                if self._pending_event is not None:
                    self._pending_event.set()
            self._active = False
            self._listening = False
            self._state = "failed"
            if not self.last_error:
                self.last_error = "quiet_wake_interrupted"
                event("wake.error", state="failed", reason=self.last_error)
            recoverable = not self._blocked
            on_exit = self._on_exit
        if on_exit is not None:
            # Run outside the reader so stop() joining this thread can never
            # wait on the owner's lock.
            def notify(callback: Callable[[bool], None] = on_exit) -> None:
                try:
                    callback(recoverable)
                except Exception:
                    event("wake.error", state="failed", reason="wake_callback_failed")

            threading.Thread(
                target=notify,
                name="april-native-wake-exit",
                daemon=True,
            ).start()

    def stop(self) -> None:
        self.cancel_dictation()
        with self._lock:
            self._session += 1
            self._active = False
            self._listening = False
            self._state = "stopped"
            process, reader = self._process, self._reader
            self._process = None
            self._reader = None
            self._on_authorized = None
            self._diagnostics_enabled = False
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=2)
