"""Quiet wake phrase recognition through Apple's Speech + AVAudioEngine.

Unlike deprecated NSSpeechRecognizer this does not create its speech-command
feedback window or intentionally play a confirmation beep. Apple's OS microphone
privacy indicator cannot and must not be hidden.

The implementation is opt-in, requires macOS microphone and Speech permissions,
and requires the Apple on-device speech recognizer. No APRIL model is installed,
no speech audio/transcript is stored, and no speech is sent to Apple servers
when the on-device recognizer is unavailable (fail closed).

All native start/stop calls must run on macOS's main run loop. Mac hardware
acceptance and on-device language availability remain release requirements.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import threading
from collections.abc import Callable
from typing import Any

from apps.desktop.diagnostics import event

_ALLOWED = frozenset({"hey april", "april wake up"})
_WS = re.compile(r"\s+")
_NON_WORD = re.compile(r"[^a-z\s]")


def is_exact_wake_phrase(result_text: str) -> bool:
    """Recognize only a complete final wake command, not arbitrary dictated text."""
    if not isinstance(result_text, str) or len(result_text) > 180:
        return False
    text = _WS.sub(" ", _NON_WORD.sub(" ", result_text.lower())).strip()
    return text in _ALLOWED


def available() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        # Presence on disk is not enough: an incompatible PyObjC bridge may
        # have an import spec but fail when macOS loads the native framework.
        importlib.import_module("Speech")
        importlib.import_module("AVFoundation")
        return True
    except Exception:
        return False


class QuietMacWake:
    """Own one Apple Speech recognition session and one microphone audio tap."""

    def __init__(self, on_command: Callable[[str], None]) -> None:
        self._on_command = on_command
        self._engine: Any = None
        self._input: Any = None
        self._request: Any = None
        self._task: Any = None
        self._tap: Any = None
        self._handler: Any = None
        self._recognizer: Any = None
        self._session = 0
        self._active = False
        self._authorizing = False
        self._on_authorized: Callable[[], None] | None = None
        self._timer: threading.Timer | None = None
        self._fired_session = -1
        self._lock = threading.RLock()
        self.last_error = ""

    @property
    def listening(self) -> bool:
        return self._active

    def start(self, *, on_authorized: Callable[[], None]) -> bool:
        """Begin only after explicit consent; never fall back to old speech UI."""
        if not available():
            self.last_error = "quiet_wake_unavailable"
            return False
        with self._lock:
            if self._active:
                return True
            if self._authorizing:
                return False
            self._on_authorized = on_authorized

        import AVFoundation
        import Speech
        from Foundation import NSLocale

        status = int(Speech.SFSpeechRecognizer.authorizationStatus())
        if status == 0:
            # The owner enabled Quiet wake in April settings. Ask the operating
            # system once; it owns the permission prompt and privacy indicator.
            with self._lock:
                self._authorizing = True

            def authorized(value: int) -> None:
                with self._lock:
                    self._authorizing = False
                if int(value) == 3:
                    event("wake.permission", state="success")
                else:
                    self.last_error = "speech_permission_denied"
                    event("wake.permission", state="rejected")
                # Refresh status once on both decisions, including denial.
                on_authorized()

            Speech.SFSpeechRecognizer.requestAuthorization_(authorized)
            return False
        if status != 3:
            self.last_error = "speech_permission_denied"
            return False

        # Prefer British English, with other English locales as an on-device
        # fallback. Never permit cloud speech recognition for the wake phrase.
        recognizer = None
        for language in ("en_GB", "en_US", "en_IE"):
            locale = NSLocale.localeWithLocaleIdentifier_(language)
            candidate = Speech.SFSpeechRecognizer.alloc().initWithLocale_(locale)
            if (
                candidate is not None
                and candidate.isAvailable()
                and candidate.supportsOnDeviceRecognition()
            ):
                recognizer = candidate
                break
        if recognizer is None:
            self.last_error = "on_device_speech_unavailable"
            return False

        engine = AVFoundation.AVAudioEngine.alloc().init()
        node = engine.inputNode()
        fmt = node.outputFormatForBus_(0)
        request = Speech.SFSpeechAudioBufferRecognitionRequest.alloc().init()
        request.setRequiresOnDeviceRecognition_(True)
        request.setShouldReportPartialResults_(True)
        self._session += 1
        session = self._session

        def tap(buffer: Any, _when: Any) -> None:
            # The temporary PCM buffer is passed directly to the Apple Speech
            # engine; April never reads, stores or transmits microphone data.
            if session == self._session:
                request.appendAudioPCMBuffer_(buffer)

        def result_handler(result: Any, error: Any) -> None:
            if session != self._session:
                return
            if result is not None:
                # Parse in-memory only, accept the exact short wake phrase,
                # never send/store arbitrary recognized speech.
                words = str(result.bestTranscription().formattedString())
                if is_exact_wake_phrase(words):
                    with self._lock:
                        if self._fired_session == session:
                            return
                        self._fired_session = session

                    from Foundation import NSOperationQueue
                    NSOperationQueue.mainQueue().addOperationWithBlock_(
                        lambda: self._on_command("Hey April")
                    )
            if error is not None:
                # Error objects may contain private words/paths: only fixed
                # diagnostic codes leave this callback.
                self.last_error = "quiet_wake_interrupted"
                event("wake.error", state="failed", reason="quiet_wake_interrupted")

        try:
            node.installTapOnBus_bufferSize_format_block_(0, 1024, fmt, tap)
            engine.prepare()
            started = engine.startAndReturnError_(None)
            ok = started[0] if isinstance(started, tuple) else started
            if not ok:
                raise RuntimeError("macOS audio engine could not start")
            task = recognizer.recognitionTaskWithRequest_resultHandler_(
                request, result_handler
            )
        except Exception:
            try:
                node.removeTapOnBus_(0)
                engine.stop()
            except Exception:
                pass
            self.last_error = "quiet_wake_microphone_unavailable"
            event("wake.error", state="failed", reason="quiet_wake_microphone_unavailable")
            return False

        with self._lock:
            self._active = True
            self._recognizer = recognizer
            self._engine = engine
            self._input = node
            self._request = request
            self._task = task
            self._tap = tap
            self._handler = result_handler
            self.last_error = ""
        # Apple's streaming recognition tasks may stop after extended audio.
        # Renew on the macOS main queue rather than silently losing wake.
        timer = threading.Timer(42.0, self._renew)
        timer.daemon = True
        self._timer = timer
        timer.start()
        event("wake.listener", state="listening", enabled=True)
        return True

    def _renew(self) -> None:
        # AVAudioEngine and its input tap belong to the Cocoa main run loop.
        # Never stop the native engine from the timer's worker thread.
        from Foundation import NSOperationQueue

        def restart() -> None:
            with self._lock:
                callback = self._on_authorized
                running = self._active
            if not running or callback is None:
                return
            self.stop()
            # Host rechecks owner consent and selected audio output.
            callback()

        NSOperationQueue.mainQueue().addOperationWithBlock_(restart)

    def stop(self) -> None:
        with self._lock:
            self._session += 1
            self._active = False
            input_node, engine = self._input, self._engine
            request, task = self._request, self._task
            timer = self._timer
            self._timer = None
            self._input = self._engine = self._request = self._task = None
            self._recognizer = self._tap = self._handler = None
            self._on_authorized = None
        if timer is not None:
            timer.cancel()
        try:
            if input_node is not None:
                input_node.removeTapOnBus_(0)
            if engine is not None:
                engine.stop()
            if request is not None:
                request.endAudio()
            if task is not None:
                task.cancel()
        except Exception:
            pass
