"""Opt-in macOS wake phrase listener for APRIL's desktop process.

Uses the system command recognizer instead of APRIL-managed AI or wake models.
No listener is started until the owner enables it. The wake phrase is never an
authorization credential: it can only reveal the desktop and play a greeting.
"""

from __future__ import annotations

import importlib.util
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from apps.desktop.airpods_auto_voice import AirPodsAutoVoice, CoreAudioReader
from apps.desktop.diagnostics import event
from apps.desktop.silent_wake import DictationResult, QuietMacWake
from apps.desktop.silent_wake import available as quiet_wake_available
from apps.desktop.voice_style import AprilVoiceStyle
from apps.desktop.wake_phrases import (
    DEFAULT_WAKE_PHRASES,
    WakePhraseValidationError,
    normalize_wake_phrase,
    recovery_backoff,
    validate_wake_phrases,
)

PHRASES = ("Hey April",)
LAUNCH_AGENT_LABEL = "local.april.assistant.voice-wake"
_MIN_GREET_INTERVAL = 12.0
_WAKE_DIAGNOSTICS_SECONDS = 300
# Supervised helper restarts: 2, 4, 8, 16, 32, 60, 60 ... seconds. A helper
# that stayed listening this long before exiting resets the backoff.
_HELPER_RESTART_MAX_DELAY = 60.0
_HELPER_STABLE_SECONDS = 60.0
# CoreAudio reads can fail or report a device "not alive" for a moment
# during sleep/wake or when another app reconfigures the device. Do not tear
# the listener down for one bad poll. Privacy-relevant route changes
# (Bluetooth output, hands-free active, output not selected) still stop it
# immediately.
_TRANSIENT_ROUTE_REASONS = frozenset({"coreaudio_scan_failed", "device_not_alive"})
_ROUTE_GRACE_SECONDS = 4.0
_DELEGATE_CLASS: Any = None


def _delegate_type() -> Any:
    """Create one Objective-C class name for the lifetime of this process."""
    global _DELEGATE_CLASS
    if _DELEGATE_CLASS is None:
        from Foundation import NSObject

        class AprilVoiceWakeDelegate(NSObject):
            def speechRecognizer_didRecognizeCommand_(self, _recognizer: Any, phrase: Any) -> None:
                self._april_wake_callback(str(phrase))

        _DELEGATE_CLASS = AprilVoiceWakeDelegate
    return _DELEGATE_CLASS


def _mac_available() -> bool:
    return sys.platform == "darwin" and importlib.util.find_spec("AppKit") is not None


def _voice_name(style: AprilVoiceStyle) -> str | None:
    """Return only an installed female voice from the owner's selected style."""
    return style.speech()[0]


def _owner_file(path: Path, *, write: bool) -> None:
    parent = path.parent
    if parent.is_symlink() or path.is_symlink():
        raise ValueError("Unsafe wake configuration path.")
    if write:
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if parent.exists() and parent.stat().st_uid != os.getuid():
        raise ValueError("Wake configuration does not belong to this Mac user.")
    if path.exists() and path.stat().st_uid != os.getuid():
        raise ValueError("Wake configuration owner mismatch.")


def _atomic_write(path: Path, data: bytes) -> None:
    _owner_file(path, write=True)
    fd, staged = tempfile.mkstemp(prefix=".april-wake-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(staged, path)
    finally:
        if os.path.exists(staged):
            os.unlink(staged)


class DesktopVoiceWake:
    """Microphone command recognizer; never authenticates users or invokes tools."""

    def __init__(
        self,
        home: Path,
        airpods: AirPodsAutoVoice,
        *,
        snapshot: Callable[[], Any] | None = None,
        speak: Callable[[list[str]], Any] | None = None,
        now: Callable[[], float] = time.monotonic,
        voice_style: AprilVoiceStyle | None = None,
        conversation_enabled: Callable[[], bool] | None = None,
    ) -> None:
        self.path = home / "data" / "desktop_wake.json"
        self._airpods = airpods
        self._conversation_enabled = conversation_enabled or (lambda: False)
        self._conversation_active = False
        self._webview_ready = False
        self._pending_conversation_wake: int | None = None
        self.voice_style = (
            voice_style or getattr(airpods, "voice_style", None) or AprilVoiceStyle(home)
        )
        self._snapshot = snapshot
        if self._snapshot is None and sys.platform == "darwin":
            try:
                self._snapshot = CoreAudioReader().snapshot
            except OSError:
                # A missing audio device should not prevent the desktop opening.
                self._snapshot = None
        self._speak = speak or self._spawn_say
        self._now = now
        self._enabled = False
        self._at_login = False
        # Quiet is the preferred option for new installs. It does not use
        # NSSpeechRecognizer's floating microphone feedback UI or chime.
        self._mode = "quiet"
        self._wake_phrases = list(DEFAULT_WAKE_PHRASES)
        self._recognizer_mode: str | None = None

        def on_wake_phrase(phrase: str) -> None:
            self.recognized(phrase)

        self._quiet = QuietMacWake(on_wake_phrase, on_exit=self._helper_exited)
        self._helper_restarts = 0
        self._helper_restart_timer: threading.Timer | None = None
        self._listening_since: float | None = None
        # Reader-thread bookkeeping must never wait on _lock: the main thread
        # can hold _lock while joining that reader in _stop_recognizer.
        self._supervisor_lock = threading.Lock()
        self._last_route_reason = "none"
        self._route_grace_until = 0.0
        self._route_grace_timer: threading.Timer | None = None
        self._error = ""
        self._last = float("-inf")
        self._recognizer: Any = None
        self._delegate: Any = None
        self._window: Any = None
        self._lock = threading.RLock()
        self._started = False
        self._route_stop = threading.Event()
        self._route_thread: threading.Thread | None = None
        self._last_route_signature: tuple[object, ...] | None = None
        # A failed AirPods hands-free session can hand wake ownership back
        # to the explicitly enabled on-device recognizer. Never activate this
        # from a greeting or route change alone.
        self._headset_wake_fallback = False
        self._recognition_diagnostics_until = 0.0
        self._recognition_diagnostics_timer: threading.Timer | None = None
        self._read()

    def _read(self) -> None:
        try:
            _owner_file(self.path, write=False)
            if not self.path.is_file():
                return
            blob = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(blob, dict) or blob.get("version") != 1:
                return
            self._enabled = blob.get("enabled") is True
            self._at_login = blob.get("at_login") is True
            try:
                self._wake_phrases = validate_wake_phrases(
                    blob.get("wake_phrases", list(DEFAULT_WAKE_PHRASES))
                )
            except WakePhraseValidationError:
                self._wake_phrases = list(DEFAULT_WAKE_PHRASES)
            # Legacy profiles transparently choose quiet mode. They can opt
            # back into Apple's old recognizer from Settings if unsupported.
            mode = blob.get("mode")
            self._mode = mode if mode in {"quiet", "legacy"} else "quiet"
        except (OSError, ValueError, TypeError):
            self._enabled = False
            self._at_login = False

    def _save(self) -> None:
        _atomic_write(
            self.path,
            json.dumps(
                {
                    "version": 1,
                    "enabled": self._enabled,
                    "at_login": self._at_login,
                    "mode": self._mode,
                    "wake_phrases": self._wake_phrases,
                },
                sort_keys=True,
            ).encode("utf-8"),
        )

    @staticmethod
    def _agent_path() -> Path:
        return Path.home() / "Library" / "LaunchAgents" / (LAUNCH_AGENT_LABEL + ".plist")

    @staticmethod
    def _app_executable() -> Path:
        return Path.home() / "Applications" / "APRIL.app" / "Contents" / "MacOS" / "APRIL"

    def _sync_login_agent(self, enabled: bool) -> None:
        path = self._agent_path()
        _owner_file(path, write=enabled)
        if not enabled:
            if path.exists():
                with path.open("rb") as stream:
                    current = plistlib.load(stream)
                if not isinstance(current, dict) or current.get("Label") != LAUNCH_AGENT_LABEL:
                    raise ValueError("Unrelated login item cannot be removed.")
                path.unlink()
            return
        binary = self._app_executable()
        if not binary.is_file():
            raise ValueError("Install APRIL.app before enabling launch at login.")
        if path.exists():
            with path.open("rb") as stream:
                existing = plistlib.load(stream)
            if not isinstance(existing, dict) or existing.get("Label") != LAUNCH_AGENT_LABEL:
                raise ValueError("Unrelated login item cannot be replaced.")
        plist = {
            "Label": LAUNCH_AGENT_LABEL,
            "ProgramArguments": [str(binary), "--background"],
            "RunAtLoad": True,
            "KeepAlive": False,
            "ProcessType": "Interactive",
        }
        _atomic_write(path, plistlib.dumps(plist))

    def status(self) -> dict[str, object]:
        with self._lock:
            return {
                "supported": _mac_available(),
                "enabled": self._enabled,
                "listening": (
                    self._recognizer is not None
                    and (self._recognizer_mode != "quiet" or self._quiet.listening)
                ),
                "at_login": self._at_login,
                "phrase": self._wake_phrases[0],
                "wake_phrases": list(self._wake_phrases),
                "error": self._quiet.last_error
                or (
                    (
                        "recovering"
                        if self._quiet.state in {"recovering", "interrupted"}
                        else "waiting_for_permissions"
                    )
                    if self._mode == "quiet" and self._quiet.running and not self._quiet.listening
                    else self._error
                ),
                "listener_state": (
                    self._quiet.state
                    if self._mode == "quiet"
                    else ("listening" if self._recognizer is not None else "stopped")
                ),
                "identity_verified": False,
                "mode": self._mode,
                "quiet_supported": quiet_wake_available(),
                "voice_ready": self.voice_style.voices_ready,
                "headset_wake_fallback": self._headset_wake_fallback,
                "recognition_diagnostics": self._recognition_diagnostics_active(),
            }

    def _recognition_diagnostics_active(self) -> bool:
        with self._lock:
            return self._recognition_diagnostics_until > time.monotonic()

    def configure_recognition_diagnostics(self, enabled: bool) -> dict[str, object]:
        """Opt in to five minutes of transcript-free recognizer categories."""
        if type(enabled) is not bool:
            return {"ok": False, "error": "invalid_option"}
        with self._lock:
            if enabled and (not self._enabled or self._mode != "quiet"):
                return {"ok": False, "error": "wake_not_configured"}
            if self._recognition_diagnostics_timer is not None:
                self._recognition_diagnostics_timer.cancel()
                self._recognition_diagnostics_timer = None
            if enabled:
                self._recognition_diagnostics_until = time.monotonic() + _WAKE_DIAGNOSTICS_SECONDS
                timer = threading.Timer(
                    _WAKE_DIAGNOSTICS_SECONDS,
                    self._expire_recognition_diagnostics,
                )
                timer.daemon = True
                self._recognition_diagnostics_timer = timer
                timer.start()
            else:
                self._recognition_diagnostics_until = 0.0
        self._schedule_listening()
        event(
            "wake.recognition",
            state="enabled" if enabled else "disabled",
            diagnostics_active=enabled,
        )
        return {"ok": True, "enabled": enabled}

    def _expire_recognition_diagnostics(self) -> None:
        with self._lock:
            if self._recognition_diagnostics_until > time.monotonic():
                return
            self._recognition_diagnostics_until = 0.0
            self._recognition_diagnostics_timer = None
        event("wake.recognition", state="disabled", diagnostics_active=False)
        self._schedule_listening()

    def configure(
        self,
        enabled: bool,
        at_login: bool = False,
        mode: str | None = None,
    ) -> dict[str, object]:
        if (
            not isinstance(enabled, bool)
            or not isinstance(at_login, bool)
            or (mode is not None and mode not in {"quiet", "legacy"})
        ):
            event("wake.configure", state="rejected", reason="invalid_option")
            return {"ok": False, "error": "invalid_option"}
        if enabled and not _mac_available():
            event("wake.configure", state="rejected", reason="macos_recognizer_unavailable")
            return {"ok": False, "error": "macos_recognizer_unavailable"}
        if enabled and (mode or self._mode) == "quiet" and not quiet_wake_available():
            event("wake.configure", state="rejected", reason="quiet_wake_unavailable")
            return {"ok": False, "error": "quiet_wake_unavailable"}
        if enabled and (mode or self._mode) == "quiet":
            self._quiet.clear_error()
            with self._lock:
                self._helper_restarts = 0  # the owner just asked again
        try:
            self._sync_login_agent(enabled and at_login)
            with self._lock:
                diagnostics_disabled = (
                    not enabled or (mode or self._mode) != "quiet"
                ) and self._recognition_diagnostics_until > 0
                if diagnostics_disabled:
                    self._recognition_diagnostics_until = 0.0
                    timer = self._recognition_diagnostics_timer
                    self._recognition_diagnostics_timer = None
                    if timer is not None:
                        timer.cancel()
                self._enabled = enabled
                self._at_login = enabled and at_login
                if mode is not None:
                    self._mode = mode
                self._save()
            self._schedule_listening()
        except (OSError, ValueError, RuntimeError):
            event("wake.configure", state="failed", reason="wake_configuration_failed")
            return {"ok": False, "error": "wake_configuration_failed"}
        event(
            "wake.configure",
            enabled=enabled,
            state="enabled" if enabled else "disabled",
        )
        if diagnostics_disabled:
            event("wake.recognition", state="disabled", diagnostics_active=False)
        return {"ok": True, "status": self.status()}

    def configure_phrases(self, values: list[str]) -> dict[str, object]:
        """Atomically update owner preference, then restart only the wake task."""
        try:
            phrases = validate_wake_phrases(values)
        except WakePhraseValidationError as error:
            return {"ok": False, "error": str(error)}
        with self._lock:
            old = self._wake_phrases
            self._wake_phrases = phrases
            try:
                self._save()
            except (OSError, ValueError):
                self._wake_phrases = old
                return {"ok": False, "error": "wake_configuration_failed"}
            # The helper recompiles the owner-private custom vocabulary.
            if self._quiet.running:
                self._quiet.set_phrases(phrases)
            if not self._conversation_active and self._recognizer is not None:
                self._stop_recognizer()
        self._schedule_listening()
        event("wake.configure", state="enabled", count=len(phrases))
        return {"ok": True, "status": self.status()}

    def pause_wake(self) -> bool:
        """Keep one signed helper alive while native dictation owns its tap."""
        with self._lock:
            if not self._conversation_active:
                return False
            if not self._quiet.running:
                if not quiet_wake_available():
                    return False
                started = self._quiet.start(
                    on_authorized=lambda: None,
                    diagnostics=self._recognition_diagnostics_active(),
                    phrases=self._wake_phrases,
                )
                if not started:
                    return False
                self._recognizer = self._quiet
                self._recognizer_mode = "quiet"
        return self._quiet.pause_wake()

    def resume_wake(self) -> bool:
        return self._quiet.resume_wake()

    def dictate(self, timeout: float = 32.0) -> DictationResult:
        with self._lock:
            if not self._conversation_active:
                return DictationResult(reason="helper_unavailable")
        if not self._quiet.running:
            return DictationResult(reason="helper_unavailable")
        return self._quiet.dictate(timeout=timeout)

    def cancel_dictation(self) -> None:
        self._quiet.cancel_dictation()

    def set_handsfree_state(self, action: str) -> None:
        """Transfer microphone ownership using a fixed trusted WebView event.

        A successful hands-free session owns headset capture. Only an explicit
        failure permits on-device wake on the previously enrolled headset.
        Wake still requires the owner's separate enable setting.
        """
        if action not in {"handsfree_on", "handsfree_off", "handsfree_error"}:
            return
        fallback = action == "handsfree_error"
        with self._lock:
            changed = self._headset_wake_fallback != fallback
            self._headset_wake_fallback = fallback
        if changed:
            self._schedule_listening()

    def set_conversation_active(self, active: bool) -> None:
        """Transfer quiet-wake microphone ownership to/from Conversation Mode."""
        with self._lock:
            if self._conversation_active == active:
                return
            self._conversation_active = active
        if not active:
            self.resume_wake()
        self._schedule_listening()

    def _wake_output_device(self) -> Any:
        """Use Mac speakers or the enrolled AirPods only after hands-free fails."""
        try:
            status = self._airpods.status()
        except Exception:
            self._last_route_reason = "audio_route_changed"
            return None
        if status.get("active"):
            # Every refusal below concerns an active hands-free headset.
            self._last_route_reason = "audio_route_changed"
            if not (
                self._headset_wake_fallback
                and status.get("enabled") is True
                and status.get("mic_ready") is True
                and self._snapshot is not None
            ):
                self._last_route_reason = "audio_route_changed"
                return None
            try:
                snapshot = self._snapshot()
                # Trust only the EXACT enrolled CoreAudio output+mic pair,
                # validated again against the current route, not an older poll.
                return self._airpods.approved_wake_device(snapshot)
            except Exception:
                return None
        return self._speaker_device()

    def start(self, window: Any) -> None:
        with self._lock:
            self._window = window
            self._started = True
        event("wake.listener", enabled=self._enabled, state="started")

        def prepare_voice() -> None:
            voices = self.voice_style.prepare()
            event("wake.voice", state="ready", supported=bool(voices))

        threading.Thread(
            target=prepare_voice,
            name="april-system-voice-discovery",
            daemon=True,
        ).start()
        self._schedule_listening()
        if self._route_thread is None and _mac_available():
            self._route_stop.clear()
            self._route_thread = threading.Thread(
                target=self._monitor_routes,
                name="april-voice-wake-audio-route",
                daemon=True,
            )
            self._route_thread.start()

    def _monitor_routes(self) -> None:
        """Track permitted wake routes without interfering with hands-free audio."""
        old: tuple[int, str] | None = None
        while not self._route_stop.is_set():
            device = self._wake_output_device()
            route = (device.id, device.uid) if device is not None else None
            if route != old:
                self._schedule_listening()
                old = route
            self._route_stop.wait(2)

    def _schedule_listening(self) -> None:
        if not self._started or not _mac_available():
            return
        try:
            from Foundation import NSOperationQueue
        except ImportError:
            with self._lock:
                self._error = "The macOS speech recognizer is not installed."
            return

        # AppKit recognition belongs to Cocoa's main run loop.
        def change() -> None:
            try:
                self._apply_listening()
            except Exception:
                with self._lock:
                    self._error = "The system wake recognizer could not start."
                event("wake.error", state="failed", reason="macos_recognizer_unavailable")

        if threading.current_thread() is threading.main_thread():
            change()
        else:
            NSOperationQueue.mainQueue().addOperationWithBlock_(change)

    def _quiet_listening(self) -> None:
        """Helper confirmed audio is flowing into an active recognition task."""
        with self._supervisor_lock:
            if self._listening_since is None:
                self._listening_since = time.monotonic()
        self._schedule_listening()

    def _helper_exited(self, recoverable: bool) -> None:
        """Restart a helper that ended on its own, with bounded backoff.

        Permission or missing-assets failures are not retried: they need the
        owner. Everything else (crash, capture lost, SIGPIPE) used to leave
        wake silently dead until the next route change.
        """
        with self._supervisor_lock:
            listening_since, self._listening_since = self._listening_since, None
        with self._lock:
            if (
                listening_since is not None
                and time.monotonic() - listening_since >= _HELPER_STABLE_SECONDS
            ):
                self._helper_restarts = 0
            if (
                not recoverable
                or not self._started
                or not (self._enabled or self._conversation_active)
                or self._mode != "quiet"
            ):
                return
            if self._helper_restart_timer is not None:
                return
            self._helper_restarts += 1
            delay = min(_HELPER_RESTART_MAX_DELAY, recovery_backoff(self._helper_restarts))
            timer = threading.Timer(delay, self._supervised_restart)
            timer.daemon = True
            self._helper_restart_timer = timer
        event("wake.listener", state="backoff", attempt=self._helper_restarts, enabled=True)
        timer.start()

    def _supervised_restart(self) -> None:
        with self._lock:
            self._helper_restart_timer = None
            if not self._started or not (self._enabled or self._conversation_active):
                return
            # The exit cleared last_error's purpose: allow a fresh attempt.
            self._quiet.last_error = ""
        if self._conversation_active:
            self.pause_wake()
        else:
            self._schedule_listening()

    def _cancel_timers(self) -> None:
        with self._lock:
            timers = (self._helper_restart_timer, self._route_grace_timer)
            self._helper_restart_timer = None
            self._route_grace_timer = None
            self._route_grace_until = 0.0
        for timer in timers:
            if timer is not None:
                timer.cancel()

    def _route_grace(self) -> bool:
        """True while a transient CoreAudio failure is being tolerated."""
        if self._last_route_reason not in _TRANSIENT_ROUTE_REASONS or self._recognizer is None:
            self._route_grace_until = 0.0
            return False
        now = time.monotonic()
        if self._route_grace_until == 0.0:
            self._route_grace_until = now + _ROUTE_GRACE_SECONDS
            timer = threading.Timer(_ROUTE_GRACE_SECONDS + 0.25, self._schedule_listening)
            timer.daemon = True
            previous, self._route_grace_timer = self._route_grace_timer, timer
            if previous is not None:
                previous.cancel()
            timer.start()
            return True
        return now < self._route_grace_until

    def _stop_recognizer(self) -> None:
        with self._supervisor_lock:
            self._listening_since = None  # an intentional stop is not "stable"
        if self._recognizer is not None:
            if self._recognizer_mode == "quiet":
                self._quiet.stop()
            else:
                self._recognizer.stopListening()
        self._recognizer = None
        self._recognizer_mode = None
        self._delegate = None

    def _apply_listening(self) -> None:
        with self._lock:
            if self._conversation_active:
                return  # Pause/reuse existing native process, never stop/restart it.
            allowed = (
                self._enabled
                and not self._conversation_active
                and self._wake_output_device() is not None
            )
            if not allowed:
                if self._enabled and not self._conversation_active and self._route_grace():
                    return
                self._route_grace_until = 0.0
                if self._recognizer is not None:
                    self._stop_recognizer()
                event(
                    "wake.listener",
                    state="stopped" if self._enabled else "disabled",
                    enabled=self._enabled,
                )
                return
            self._route_grace_until = 0.0
            if (
                self._recognizer is not None
                and self._recognizer_mode == self._mode
                and (
                    self._mode != "quiet"
                    or (
                        self._quiet.running
                        and self._quiet.diagnostics_enabled
                        == self._recognition_diagnostics_active()
                    )
                )
            ):
                return
            if self._recognizer is not None:
                self._stop_recognizer()

            if self._mode == "quiet":
                if not quiet_wake_available():
                    self._error = (
                        "Quiet wake needs Apple's Speech and AVFoundation "
                        "framework bindings. Use the installed Mac desktop app."
                    )
                    event("wake.error", state="failed", reason="quiet_wake_unavailable")
                    return
                try:
                    started = self._quiet.start(
                        on_authorized=self._quiet_listening,
                        diagnostics=self._recognition_diagnostics_active(),
                        phrases=self._wake_phrases,
                    )
                except Exception:
                    started = False
                    self._quiet.last_error = "quiet_wake_unavailable"
                if started:
                    self._recognizer = self._quiet
                    self._recognizer_mode = "quiet"
                    self._error = ""
                else:
                    # Privacy permission requests may be in progress. Never
                    # silently fall back to the floating old microphone widget.
                    self._error = self._quiet.last_error or "Waiting for Speech permission."
                return

            from AppKit import NSSpeechRecognizer

            delegate = _delegate_type().alloc().init()
            delegate._april_wake_callback = self.recognized
            recognizer = NSSpeechRecognizer.alloc().init()
            if recognizer is None:
                self._error = "macOS command recognition is unavailable."
                event("wake.error", state="failed", reason="macos_recognizer_unavailable")
                return
            recognizer.setCommands_(list(self._wake_phrases))
            recognizer.setListensInForegroundOnly_(False)
            recognizer.setBlocksOtherRecognizers_(False)
            recognizer.setDelegate_(delegate)
            recognizer.startListening()
            self._delegate = delegate
            self._recognizer = recognizer
            self._recognizer_mode = "legacy"
            self._error = ""
            event("wake.listener", state="listening", enabled=True)

    def _speaker_device(self) -> Any:
        if self._snapshot is None:
            self._report_route(None, "coreaudio_unavailable")
            return None
        try:
            snapshot = self._snapshot()
            device = snapshot.by_uid(snapshot.output_uid or "")
            microphone = snapshot.by_uid(snapshot.input_uid or "")
            reason = "none"
            # Bluetooth presence is decided first, so a Bluetooth device that
            # is mid-connection (briefly "not alive") can never be mistaken
            # for a transient fault that earns route grace.
            if any(candidate.bluetooth for candidate in snapshot.devices):
                reason = "audio_route_changed"
            elif not snapshot.default_output_supported or not snapshot.default_input_supported:
                reason = "coreaudio_scan_failed"
            elif device is None:
                reason = "not_selected"
            elif microphone is None:
                reason = "microphone_unavailable"
            elif device.alive is not True or microphone.alive is not True:
                reason = "device_not_alive"
            elif device.bluetooth or device.transport != "bltn" or microphone.transport != "bltn":
                reason = "not_selected"
            self._report_route(snapshot, reason)
            if reason != "none":
                return None
            # Scenario 2 must not speak on Mac speakers if Bluetooth
            # headphones are connected but not selected as the output.
            return device
        except Exception:
            self._report_route(None, "coreaudio_scan_failed")
            # No route information at all: fail closed, no grace period.
            self._last_route_reason = "route_unknown"
            return None

    @staticmethod
    def _route_kind(device: Any) -> str:
        if device is None:
            return "missing"
        if device.bluetooth:
            return "bluetooth"
        if device.transport == "bltn":
            return "built_in"
        return "other"

    def _report_route(self, snapshot: Any, reason: str) -> None:
        self._last_route_reason = reason
        if snapshot is None:
            input_route = output_route = "missing"
            input_supported = output_supported = False
            count = alive_unknown_count = 0
        else:
            input_route = self._route_kind(snapshot.by_uid(snapshot.input_uid or ""))
            output_route = self._route_kind(snapshot.by_uid(snapshot.output_uid or ""))
            input_supported = snapshot.default_input_supported
            output_supported = snapshot.default_output_supported
            count = len(snapshot.devices)
            alive_unknown_count = snapshot.alive_unknown_count
        signature = (
            input_route,
            output_route,
            input_supported,
            output_supported,
            count,
            alive_unknown_count,
            reason,
        )
        if signature == self._last_route_signature:
            return
        self._last_route_signature = signature
        event(
            "wake.route",
            state="selected" if reason == "none" else "unselected",
            reason=reason,
            input_route=input_route,
            output_route=output_route,
            input_supported=input_supported,
            output_supported=output_supported,
            count=count,
            alive_unknown_count=alive_unknown_count,
        )

    @staticmethod
    def _spawn_say(arguments: list[str]) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            arguments,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _finish_greeting(
        self,
        process: Any,
        playback_started: float,
        output_route: str,
        expected_output_id: int | None,
        expected_output_uid: str | None,
        wake_phrase: int,
    ) -> None:
        try:
            return_code = process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            with suppress(OSError):
                process.terminate()
            event("wake.greeting", state="failed", reason="say_timeout", phrase_index=wake_phrase)
            event("wake.error", state="failed", reason="say_timeout")
            return
        except OSError:
            event("wake.greeting", state="failed", reason="say_failed", phrase_index=wake_phrase)
            event("wake.error", state="failed", reason="say_failed")
            return
        if return_code != 0:
            event("wake.greeting", state="failed", reason="say_failed", phrase_index=wake_phrase)
            event("wake.error", state="failed", reason="say_failed")
            return
        if expected_output_id is not None and expected_output_uid is not None:
            current_output = self._wake_output_device()
            if (
                current_output is None
                or current_output.id != expected_output_id
                or current_output.uid != expected_output_uid
            ):
                event(
                    "wake.greeting",
                    state="failed",
                    reason="audio_route_changed",
                    phrase_index=wake_phrase,
                )
                event("wake.error", state="failed", reason="audio_route_changed")
                return
        event(
            "wake.greeting",
            state="playback_completed",
            playback_ms=min(300_000, max(0, int((time.monotonic() - playback_started) * 1000))),
            output_route=output_route,
            phrase_index=wake_phrase,
        )
        event("wake.detected", state="success", phrase_index=wake_phrase)
        self._signal_conversation(wake_phrase)

    def recognized(self, phrase: str) -> bool:
        """A wake is not identity authentication, authorization or a tool call."""
        if not isinstance(phrase, str):
            return False
        normalized_phrase = normalize_wake_phrase(phrase)
        with self._lock:
            if normalized_phrase not in self._wake_phrases or self._conversation_active:
                return False
            wake_phrase = self._wake_phrases.index(normalized_phrase)
        detected_at = time.monotonic()
        event("wake.detected", state="started", latency_ms=0, phrase_index=wake_phrase)
        if not self.voice_style.voices_ready:
            # Only when the startup scan failed or is still running: one
            # bounded `say -v ?` (typically well under a second), taken
            # outside _lock so no other wake bookkeeping waits on it.
            self.voice_style.prepare()
        with self._lock:
            now = self._now()
            if not self._enabled or now - self._last < _MIN_GREET_INTERVAL:
                event("wake.detected", state="rejected", phrase_index=wake_phrase)
                return False
            # An active hands-free session always owns the AirPods mic. Only
            # an explicit failed session may enable enrolled-headset wake.
            if self._airpods.status().get("active") and not self._headset_wake_fallback:
                event(
                    "wake.detected",
                    state="rejected",
                    reason="audio_route_changed",
                    phrase_index=wake_phrase,
                )
                return False
            output = self._wake_output_device()
            if output is None:
                event(
                    "wake.detected",
                    state="rejected",
                    reason="not_selected",
                    phrase_index=wake_phrase,
                )
                return False
            voice, rate = self.voice_style.cached_speech()
            if voice is None:
                reason = (
                    "no_female_voice"
                    if self.voice_style.voices_ready
                    else "voice_discovery_pending"
                )
                if reason == "no_female_voice":
                    self._error = "Install Moira or Serena in macOS speech settings."
                event("wake.error", state="failed", reason=reason, phrase_index=wake_phrase)
                return False
            self._last = now
            window = self._window
        if window is None:
            event(
                "wake.error",
                state="failed",
                reason="wake_window_unavailable",
                phrase_index=wake_phrase,
            )
            return False
        try:
            window.show()
            window.restore()
            from AppKit import NSApp

            NSApp.activateIgnoringOtherApps_(True)
        except Exception:
            event(
                "wake.error", state="failed", reason="wake_window_failed", phrase_index=wake_phrase
            )
            return False
        event(
            "wake.recognition",
            state="window_activated",
            latency_ms=min(100_000, max(0, int((time.monotonic() - detected_at) * 1000))),
            phrase_index=wake_phrase,
        )
        current_output = self._wake_output_device()
        if (
            current_output is None
            or current_output.id != output.id
            or current_output.uid != output.uid
        ):
            event(
                "wake.error", state="failed", reason="audio_route_changed", phrase_index=wake_phrase
            )
            return False
        output = current_output
        # Explicit output ID prevents greeting through a later Bluetooth route.
        try:
            spoken, rate = self.voice_style.delivery(
                "Welcome back sir",
                greeting=True,
                voice_selection=(voice, rate),
            )
            playback_started = time.monotonic()
            process = self._speak(
                [
                    "/usr/bin/say",
                    "-v",
                    voice,
                    "-r",
                    str(rate),
                    "-a",
                    str(output.id),
                    spoken,
                ],
            )
        except OSError:
            event("wake.error", state="failed", reason="say_failed", phrase_index=wake_phrase)
            return False
        route = self._route_kind(output)
        event(
            "wake.greeting",
            state="started",
            latency_ms=min(100_000, max(0, int((time.monotonic() - detected_at) * 1000))),
            output_route=route,
            phrase_index=wake_phrase,
        )
        if process is None:
            # Dependency-injected test speakers complete synchronously.
            event(
                "wake.greeting",
                state="playback_completed",
                playback_ms=0,
                output_route=route,
                phrase_index=wake_phrase,
            )
            event("wake.detected", state="success", phrase_index=wake_phrase)
            self._signal_conversation(wake_phrase)
        else:
            threading.Thread(
                target=self._finish_greeting,
                args=(process, playback_started, route, output.id, output.uid, wake_phrase),
                name="april-wake-greeting-completion",
                daemon=True,
            ).start()
        return True

    def _signal_conversation(self, wake_phrase: int) -> None:
        if not self._conversation_enabled() or self._window is None:
            return
        with self._lock:
            if not self._webview_ready:
                self._pending_conversation_wake = wake_phrase
                return
        try:
            evaluate = getattr(self._window, "evaluate_js", None)
            if callable(evaluate):
                evaluate("window.AprilConversationWake && window.AprilConversationWake()")
        except Exception:
            event("conversation.start", state="failed", reason="webview_unavailable")

    def set_webview_ready(self) -> None:
        """Deliver one fixed wake signal after the bundled UI has booted."""
        with self._lock:
            self._webview_ready = True
            wake_phrase = self._pending_conversation_wake
            self._pending_conversation_wake = None
        if wake_phrase is not None:
            self._signal_conversation(wake_phrase)

    def stop(self) -> None:
        self._route_stop.set()
        if self._route_thread is not None:
            self._route_thread.join(timeout=3)
            self._route_thread = None
        with self._lock:
            self._started = False
            self._enabled = False  # Only in memory; the owner preference persists.
            self._recognition_diagnostics_until = 0.0
            timer = self._recognition_diagnostics_timer
            self._recognition_diagnostics_timer = None
        if timer is not None:
            timer.cancel()
        self._cancel_timers()
        # The WebView exits on the macOS main thread, which is also where
        # Cocoa's command recognition is owned.
        with suppress(Exception):
            self._stop_recognizer()
        self._quiet.stop()
