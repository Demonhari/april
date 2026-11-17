"""Exact-device, opt-in AirPods activation for APRIL's installed Mac application.

CoreAudio device UIDs are local, persistent per-instance identifiers; names
are display-only and never used as the activation authority. Only an active,
selected Bluetooth audio output can trigger a greeting. No microphone or AI
service is opened by this module. User data stays in an owner-private file.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from apps.desktop.diagnostics import event
from apps.desktop.voice_style import AprilVoiceStyle

_GREETING = "Welcome back sir"
_BLUETOOTH = frozenset({"blue", "blea"})
_MAX_UID = 512


def _fourcc(value: str) -> int:
    return int.from_bytes(value.encode("ascii"), "big")


class _Address(ctypes.Structure):
    _fields_ = [
        ("selector", ctypes.c_uint32),
        ("scope", ctypes.c_uint32),
        ("element", ctypes.c_uint32),
    ]


@dataclass(frozen=True)
class AudioDevice:
    id: int
    uid: str
    name: str
    transport: str
    alive: bool | None = True

    @property
    def bluetooth(self) -> bool:
        return self.transport in _BLUETOOTH


@dataclass(frozen=True)
class AudioSnapshot:
    devices: tuple[AudioDevice, ...] = ()
    output_uid: str | None = None
    input_uid: str | None = None
    default_output_supported: bool = True
    default_input_supported: bool = True
    alive_unknown_count: int = 0

    def by_uid(self, uid: str) -> AudioDevice | None:
        return next((device for device in self.devices if device.uid == uid), None)


class DeviceReader(Protocol):
    def snapshot(self) -> AudioSnapshot: ...


class CoreAudioReader:
    """Uses macOS CoreAudio directly; no Homebrew or Bluetooth permissions."""

    def __init__(self) -> None:
        if sys.platform != "darwin":
            raise OSError("CoreAudio is available only on macOS")
        self._audio = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        self._cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self._audio.AudioObjectGetPropertyDataSize.argtypes = [
            ctypes.c_uint32,
            ctypes.POINTER(_Address),
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        self._audio.AudioObjectGetPropertyDataSize.restype = ctypes.c_int32
        self._audio.AudioObjectGetPropertyData.argtypes = [
            ctypes.c_uint32,
            ctypes.POINTER(_Address),
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_void_p,
        ]
        self._audio.AudioObjectGetPropertyData.restype = ctypes.c_int32
        self._audio.AudioObjectHasProperty.argtypes = [
            ctypes.c_uint32,
            ctypes.POINTER(_Address),
        ]
        self._audio.AudioObjectHasProperty.restype = ctypes.c_bool
        self._cf.CFStringGetCString.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_long,
            ctypes.c_uint32,
        ]
        self._cf.CFStringGetCString.restype = ctypes.c_bool
        self._cf.CFRelease.argtypes = [ctypes.c_void_p]
        self._cf.CFRelease.restype = None

    @staticmethod
    def _address(selector: str) -> _Address:
        return _Address(_fourcc(selector), _fourcc("glob"), 0)

    def _size(self, obj: int, selector: str) -> int:
        address = self._address(selector)
        size = ctypes.c_uint32()
        error = self._audio.AudioObjectGetPropertyDataSize(
            obj, ctypes.byref(address), 0, None, ctypes.byref(size)
        )
        if error:
            raise OSError(f"CoreAudio selector unavailable: {selector}")
        if size.value > 65536 or size.value % 4:
            raise OSError("Unexpectedly large CoreAudio device list")
        return size.value

    def _has_property(self, obj: int, selector: str) -> bool:
        address = self._address(selector)
        return bool(self._audio.AudioObjectHasProperty(obj, ctypes.byref(address)))

    def _uint(self, obj: int, selector: str) -> int:
        address = self._address(selector)
        value = ctypes.c_uint32()
        size = ctypes.c_uint32(ctypes.sizeof(value))
        error = self._audio.AudioObjectGetPropertyData(
            obj,
            ctypes.byref(address),
            0,
            None,
            ctypes.byref(size),
            ctypes.byref(value),
        )
        if error or size.value != ctypes.sizeof(value):
            raise OSError(f"Could not query CoreAudio selector: {selector}")
        return value.value

    def _string(self, obj: int, selector: str) -> str:
        address = self._address(selector)
        value = ctypes.c_void_p()
        size = ctypes.c_uint32(ctypes.sizeof(value))
        error = self._audio.AudioObjectGetPropertyData(
            obj,
            ctypes.byref(address),
            0,
            None,
            ctypes.byref(size),
            ctypes.byref(value),
        )
        if error or not value.value:
            raise OSError(f"Could not query CoreAudio string: {selector}")
        try:
            buffer = ctypes.create_string_buffer(2048)
            ok = self._cf.CFStringGetCString(value, buffer, ctypes.sizeof(buffer), 0x08000100)
            if not ok:
                raise OSError("CoreAudio device label could not be decoded")
            return buffer.value.decode("utf-8", errors="replace")
        finally:
            self._cf.CFRelease(value)

    def snapshot(self) -> AudioSnapshot:
        size = self._size(1, "dev#")
        ids = (ctypes.c_uint32 * (size // 4))()
        address = self._address("dev#")
        length = ctypes.c_uint32(size)
        error = self._audio.AudioObjectGetPropertyData(
            1,
            ctypes.byref(address),
            0,
            None,
            ctypes.byref(length),
            ids,
        )
        if error:
            raise OSError("Could not enumerate CoreAudio devices")
        if length.value > size or length.value % 4:
            raise OSError("CoreAudio returned an invalid device list size")
        devices = []
        alive_unknown_count = 0
        for value in ids[: length.value // 4]:
            try:
                uid = self._string(value, "uid ")
            except OSError:
                continue
            name = ""
            if self._has_property(value, "lnam"):
                with contextlib.suppress(OSError):
                    name = self._string(value, "lnam")
            transport = "unknown"
            if self._has_property(value, "tran"):
                with contextlib.suppress(OSError):
                    transport = (
                        self._uint(value, "tran")
                        .to_bytes(4, "big")
                        .decode("ascii", errors="replace")
                    )
            alive: bool | None = None
            if self._has_property(value, "livn"):
                with contextlib.suppress(OSError):
                    alive = bool(self._uint(value, "livn"))
            if alive is False:
                continue
            if alive is None:
                alive_unknown_count += 1
            devices.append(AudioDevice(value, uid, name, transport, alive))

        output_supported = self._has_property(1, "dOut")
        input_supported = self._has_property(1, "dIn ")
        output_id = 0
        input_id = 0
        if output_supported:
            try:
                output_id = self._uint(1, "dOut")
            except OSError:
                output_supported = False
        if input_supported:
            try:
                input_id = self._uint(1, "dIn ")
            except OSError:
                input_supported = False
        output = next((d.uid for d in devices if d.id == output_id), None)
        mic = next((d.uid for d in devices if d.id == input_id), None)
        return AudioSnapshot(
            tuple(devices),
            output,
            mic,
            default_output_supported=output_supported,
            default_input_supported=input_supported,
            alive_unknown_count=alive_unknown_count,
        )


class AirPodsAutoVoice:
    """Single-owner exact-UID monitor; greetings never target Mac speakers."""

    def __init__(
        self,
        home: Path,
        *,
        reader: DeviceReader | None = None,
        interval: float = 1.0,
        voice_style: AprilVoiceStyle | None = None,
    ) -> None:
        self.path = home / "data" / "airpods_auto_voice.json"
        self.voice_style = voice_style or AprilVoiceStyle(home)
        self._lock = threading.RLock()
        self._speech_gate = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._speech: subprocess.Popen[bytes] | None = None
        self._interval = max(0.2, interval)
        self._reader = reader
        if self._reader is None and sys.platform == "darwin":
            with contextlib.suppress(OSError, AttributeError, ValueError):
                self._reader = CoreAudioReader()
        self._enabled = False
        self._uid = ""
        self._input_uid = ""
        self._name = ""
        self._active = False
        self._primed = False
        self._ready_seq = 0
        self._speech_done_seq = 0
        self._last_auto_greeting = 0.0
        self._error = ""
        self._snapshot = AudioSnapshot()
        self._last_route_state: tuple[bool, bool, bool, bool] | None = None
        self._scan_error_logged = False
        self._read_settings()

    def _read_settings(self) -> None:
        if self.path.is_symlink() or not self.path.is_file():
            return
        try:
            if self.path.stat().st_uid != os.getuid():
                return
            settings = json.loads(self.path.read_text(encoding="utf-8"))
            uid = settings.get("output_uid")
            if isinstance(uid, str) and 0 < len(uid) <= _MAX_UID:
                self._uid = uid
                self._enabled = settings.get("enabled") is True
                self._input_uid = str(settings.get("input_uid") or "")[:_MAX_UID]
                self._name = str(settings.get("name") or "")[:120]
        except (ValueError, OSError, TypeError):
            self._enabled = False

    def _save(self) -> None:
        parent = self.path.parent
        if parent.is_symlink() or self.path.is_symlink():
            raise ValueError("Unsafe APRIL headphone settings path")
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if parent.stat().st_uid != os.getuid():
            raise ValueError("APRIL headphone settings must belong to the owner")
        blob = json.dumps(
            {
                "version": 1,
                "enabled": self._enabled,
                "output_uid": self._uid,
                "input_uid": self._input_uid,
                "name": self._name,
            },
            sort_keys=True,
        )
        fd, temp = tempfile.mkstemp(prefix=".airpods-", dir=parent)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(blob)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, self.path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    def _read_snapshot(self) -> AudioSnapshot:
        if self._reader is None:
            return AudioSnapshot()
        try:
            snapshot = self._reader.snapshot()
            if self._scan_error_logged:
                event("airpods.scan", state="ready", supported=True)
            self._scan_error_logged = False
            return snapshot
        except Exception:
            # An OS audio inspection failure must never kill the watcher
            # thread or leak hardware identifiers into user-visible logs.
            if not self._scan_error_logged:
                event("airpods.error", state="failed", reason="coreaudio_scan_failed")
                self._scan_error_logged = True
            return AudioSnapshot()

    def available_devices(self) -> dict[str, object]:
        snapshot = self._read_snapshot()
        with self._lock:
            enrolled_uid = self._uid
            enabled = self._enabled
        items = [
            {
                "uid": d.uid,
                "name": d.name[:120],
                "active_output": d.uid == snapshot.output_uid,
                # Compare *exact* CoreAudio UIDs in Python; the UI never
                # needs the previously saved UID to explain stale enrolment.
                "enrolled": enabled and d.uid == enrolled_uid,
            }
            for d in snapshot.devices
            if d.bluetooth
        ]
        selected = next((d for d in items if d["active_output"]), None)
        enrolled_active = bool(enabled and selected is not None and selected["enrolled"])
        reenroll_needed = bool(enabled and selected is not None and not enrolled_active)
        status = self.status()
        status["selected_output_enrolled"] = enrolled_active
        status["reenroll_needed"] = reenroll_needed
        event(
            "airpods.scan",
            supported=self._reader is not None,
            count=len(items),
            active=selected is not None,
            enrolled_active=enrolled_active,
            reenroll_needed=reenroll_needed,
        )
        return {
            "supported": self._reader is not None,
            "devices": items,
            "status": status,
        }

    def configure(self, uid: str, enabled: bool) -> dict[str, object]:
        if not isinstance(enabled, bool) or not isinstance(uid, str):
            event("airpods.enroll", state="rejected", reason="invalid_selection")
            return {"ok": False, "error": "invalid_selection"}
        if enabled:
            snapshot = self._read_snapshot()
            if len(uid) > _MAX_UID:
                event("airpods.enroll", state="rejected", reason="invalid_selection")
                return {"ok": False, "error": "invalid_selection"}
            chosen = snapshot.by_uid(uid)
            if chosen is None or not chosen.bluetooth or not chosen.uid or chosen.alive is not True:
                event(
                    "airpods.enroll",
                    state="rejected",
                    reason="bluetooth_device_not_connected",
                )
                return {"ok": False, "error": "bluetooth_device_not_connected"}
            # AirPods can surface multiple CoreAudio endpoints with the same
            # display name. Only the *current default output UID* can be
            # enrolled; otherwise an apparently successful registration can
            # never play a greeting through the selected route.
            if chosen.uid != snapshot.output_uid:
                event(
                    "airpods.enroll",
                    state="rejected",
                    reason="selected_airpods_not_active",
                    active=False,
                )
                return {"ok": False, "error": "selected_airpods_not_active"}
            # Binding the microphone UID also prevents activating another mic.
            mic = snapshot.by_uid(snapshot.input_uid or "")
            input_uid = (
                mic.uid
                if mic
                and mic.bluetooth
                and (mic.uid == chosen.uid or mic.name.casefold() == chosen.name.casefold())
                else ""
            )
            with self._lock:
                self._uid = chosen.uid
                self._input_uid = input_uid
                self._name = chosen.name[:120]
                self._enabled = True
                self._snapshot = snapshot
                self._active = chosen.uid == snapshot.output_uid
                self._primed = True  # Enrollment never causes surprise speech.
                self._error = ""
                self._save()
            event(
                "airpods.enroll",
                state="success",
                enabled=True,
                active=chosen.uid == snapshot.output_uid,
                mic_ready=bool(input_uid),
            )
        else:
            with self._lock:
                self._enabled = False
                self._active = False
                self._error = ""
                self._save()
                self._cancel_speech()
            event("airpods.disable", state="disabled", enabled=False)
        return {"ok": True, "status": self.status()}

    def _active_device(self, snapshot: AudioSnapshot) -> AudioDevice | None:
        selected = snapshot.by_uid(self._uid)
        if (
            not self._enabled
            or selected is None
            or not selected.bluetooth
            or selected.alive is not True
            or snapshot.output_uid != self._uid
        ):
            return None
        return selected

    def _can_use_mic(self, snapshot: AudioSnapshot) -> bool:
        if not self._input_uid:
            return False
        mic = snapshot.by_uid(snapshot.input_uid or "")
        return bool(
            mic is not None and mic.alive is True and mic.bluetooth and mic.uid == self._input_uid
        )

    def approved_wake_device(self, snapshot: AudioSnapshot) -> AudioDevice | None:
        """Recheck exact enrolled output AND mic for the on-device wake fallback.

        This is a trusted Python-only route gate; no device UID or label is
        returned to model output or the browser. The caller supplies a fresh
        CoreAudio snapshot to defeat route changes between watcher polls.
        """
        with self._lock:
            if not self._enabled or not self._active:
                return None
            selected = self._active_device(snapshot)
            return selected if selected is not None and self._can_use_mic(snapshot) else None

    def status(self) -> dict[str, object]:
        with self._lock:
            snapshot = self._snapshot
            active = self._active_device(snapshot) is not None and self._active
            return {
                "supported": self._reader is not None,
                "enabled": self._enabled,
                "name": self._name,
                "active": active,
                "mic_ready": active and self._can_use_mic(snapshot),
                "ready_seq": self._ready_seq,
                "speech_done_seq": self._speech_done_seq,
                "greeting": self._speech_gate.locked(),
                "error": self._error,
            }

    def _cancel_speech(self) -> None:
        # Caller holds the lock.
        process = self._speech
        if process is not None and process.poll() is None:
            process.terminate()

    def _choose_voice(self) -> str | None:
        # The same explicitly selected voice style is used for greetings and
        # assistant replies, without cloning a performer or loading an AI model.
        return self.voice_style.speech()[0]

    def _greet(
        self,
        device: AudioDevice,
        *,
        activate: bool,
        message: str = _GREETING,
        voice_selection: tuple[str | None, int] | None = None,
    ) -> None:
        if not self._speech_gate.acquire(blocking=False):
            event("airpods.greeting", state="rejected", reason="speech_in_progress")
            return
        try:
            voice = voice_selection[0] if voice_selection is not None else self._choose_voice()
            if not voice:
                with self._lock:
                    self._error = "Install a female macOS voice such as Moira or Serena."
                event("airpods.greeting", state="failed", reason="no_female_voice")
                return
            with self._lock:
                latest = self._read_snapshot()
                if (
                    not self._enabled
                    or not self._active
                    or self._active_device(latest) is None
                    or latest.output_uid != device.uid
                    or self._stop.is_set()
                ):
                    event("airpods.greeting", state="rejected", reason="device_changed")
                    return
                try:
                    spoken, rate = self.voice_style.delivery(
                        message, greeting=activate, voice_selection=voice_selection
                    )
                    self._speech = subprocess.Popen(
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
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        stdin=subprocess.DEVNULL,
                    )
                    process = self._speech
                    event("airpods.greeting", state="started")
                except OSError:
                    self._error = "macOS speech could not start."
                    event("airpods.greeting", state="failed", reason="say_failed")
                    return
            try:
                returncode = process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.terminate()
                returncode = -1
                event("airpods.greeting", state="failed", reason="say_timeout")
            with self._lock:
                if self._speech is process:
                    self._speech = None
                still_active = self._active_device(self._read_snapshot()) is not None
                if returncode == 0 and activate and still_active:
                    self._ready_seq += 1
                    self._error = ""
                elif returncode:
                    self._error = "Unable to play the greeting through the selected AirPods."
            if returncode == 0:
                event("airpods.greeting", state="success", active=still_active)
            elif returncode != -1:
                event("airpods.greeting", state="failed", reason="say_failed")
        finally:
            with self._lock:
                self._speech_done_seq += 1
            self._speech_gate.release()

    def speak_reply(
        self,
        text: str,
        *,
        voice_selection: tuple[str | None, int] | None = None,
    ) -> dict[str, object]:
        """Read a bounded reply only through the owner-selected AirPods."""
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1500:
            return {"ok": False, "error": "invalid_speech_text"}
        with self._lock:
            snapshot = self._read_snapshot()
            device = self._active_device(snapshot)
            if device is None or not self._can_use_mic(snapshot):
                return {"ok": False, "error": "selected_airpods_not_active"}
            if self._speech_gate.locked():
                return {"ok": False, "error": "speech_in_progress"}
        threading.Thread(
            target=self._greet,
            args=(device,),
            kwargs={"activate": False, "message": text.strip(), "voice_selection": voice_selection},
            name="april-headphone-spoken-reply",
            daemon=True,
        ).start()
        return {"ok": True}

    def stop_reply(self) -> dict[str, object]:
        """Stop active AirPods speech without changing headset enrollment."""
        with self._lock:
            process = self._speech
            if process is not None and process.poll() is None:
                try:
                    process.terminate()
                except OSError:
                    return {"ok": False, "error": "speech_stop_failed"}
        return {"ok": True}

    def test_greeting(self) -> dict[str, object]:
        with self._lock:
            snapshot = self._read_snapshot()
            selected = self._active_device(snapshot)
            if selected is None:
                event(
                    "airpods.greeting",
                    state="rejected",
                    reason="selected_airpods_not_active",
                )
                return {"ok": False, "error": "selected_airpods_not_active"}
            if self._speech_gate.locked():
                event("airpods.greeting", state="rejected", reason="greeting_in_progress")
                return {"ok": False, "error": "greeting_in_progress"}
        threading.Thread(
            target=self._greet,
            args=(selected,),
            kwargs={"activate": True},
            name="april-headphone-greeting-test",
            daemon=True,
        ).start()
        return {"ok": True}

    def _observe(self, snapshot: AudioSnapshot) -> None:
        greet: AudioDevice | None = None
        with self._lock:
            active_device = self._active_device(snapshot)
            active = active_device is not None
            previous = self._active
            self._snapshot = snapshot
            self._active = active
            mic_ready = active and self._can_use_mic(snapshot)
            connected = any(
                device.bluetooth and device.uid == self._uid for device in snapshot.devices
            )
            new_route_state = (self._enabled, active, mic_ready, connected)
            if new_route_state != self._last_route_state:
                event(
                    "airpods.route",
                    state="selected" if active else "unselected",
                    enabled=self._enabled,
                    active=active,
                    mic_ready=mic_ready,
                    supported=self._reader is not None,
                    reason=(
                        "needs_enrollment"
                        if not self._enabled
                        else "not_connected"
                        if not connected
                        else "mic_not_ready"
                        if active and not mic_ready
                        else "audio_route_changed"
                    ),
                )
                self._last_route_state = new_route_state
            if not active and previous:
                self._cancel_speech()
            if self._primed and active and not previous:
                # Bluetooth audio may route-flap for a few seconds during
                # handshake. Avoid repeated unsolicited greetings.
                now = time.monotonic()
                if now - self._last_auto_greeting >= 10:
                    self._last_auto_greeting = now
                    greet = active_device
            self._primed = True
        if greet is not None:
            threading.Thread(
                target=self._greet,
                args=(greet,),
                kwargs={"activate": True},
                name="april-headphone-welcome",
                daemon=True,
            ).start()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._observe(self._read_snapshot())
            self._stop.wait(self._interval)

    def start(self) -> None:
        event("airpods.scan", supported=self._reader is not None)
        if self._reader is None:
            event("airpods.error", state="failed", reason="coreaudio_unavailable")
            return
        if self._thread is not None:
            return
        self._stop.clear()
        # Prime before starting; connecting while the app was closed must
        # not replay a "new connection" greeting on every April launch.
        self._observe(self._read_snapshot())
        self._thread = threading.Thread(
            target=self._run,
            name="april-airpods-device-watch",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._cancel_speech()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
