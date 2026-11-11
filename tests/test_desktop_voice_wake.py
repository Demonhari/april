"""Offline privacy, routing and opt-in tests for macOS wake phrase.

No microphones, model files, actual audio, providers or system speech engine.
"""

from __future__ import annotations

import json
import os
import plistlib
import stat
import sys
import time
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from apps.desktop.airpods_auto_voice import AudioDevice, AudioSnapshot
from apps.desktop.voice_wake import DesktopVoiceWake, LAUNCH_AGENT_LABEL

SPEAKER = AudioDevice(101, "built-in-speaker", "MacBook Speakers", "bltn")
BUILTIN_MIC = AudioDevice(102, "built-in-mic", "MacBook Microphone", "bltn")
BLUETOOTH = AudioDevice(71, "bluetooth-headphones", "Headphones", "blue")


class FakeHeadphones:
    def __init__(self) -> None:
        self.active = False

    def status(self) -> dict[str, bool]:
        return {
            "active": self.active,
            "enabled": self.active,
            "mic_ready": self.active and getattr(self, "mic_ready", True),
        }

    def approved_wake_device(self, snapshot: AudioSnapshot) -> AudioDevice | None:
        if not self.active or not getattr(self, "mic_ready", True):
            return None
        return (
            snapshot.by_uid(BLUETOOTH.uid)
            if snapshot.output_uid == BLUETOOTH.uid else None
        )


class FakeWindow:
    def __init__(self) -> None:
        self.shown = 0

    def show(self) -> None:
        self.shown += 1

    def restore(self) -> None:
        pass


def fake_appkit() -> ModuleType:
    module = ModuleType("AppKit")
    module.__spec__ = ModuleSpec("AppKit", loader=None)
    module.NSApp = SimpleNamespace(activateIgnoringOtherApps_=lambda _value: None)
    return module


def test_failed_handsfree_allows_exact_enrolled_headset_wake_only(
    tmp_path: Path,
) -> None:
    headphones = FakeHeadphones()
    headphones.active = True
    current = [AudioSnapshot((SPEAKER, BLUETOOTH), BLUETOOTH.uid)]
    spoken: list[list[str]] = []
    now = [100.0]
    wake = DesktopVoiceWake(
        tmp_path, headphones, snapshot=lambda: current[0],
        speak=spoken.append, now=lambda: now[0],
    )
    wake._enabled = True
    wake._window = FakeWindow()
    with (
        patch.object(wake.voice_style, "cached_speech", return_value=("Serena", 154)),
        patch.dict("sys.modules", {"AppKit": fake_appkit()}),
    ):
        assert not wake.recognized("Hey April")  # Hands-free owns mic until failure.
        wake.set_handsfree_state("handsfree_error")
        assert wake.status()["headset_wake_fallback"] is True
        assert wake.recognized("Hey April")
        assert spoken[-1][-3:-1] == ["-a", str(BLUETOOTH.id)]
        now[0] += 20
        wake.set_handsfree_state("handsfree_on")
        assert not wake.recognized("Hey April")  # Restore hands-free ownership.
        assert len(spoken) == 1

    wake.set_handsfree_state("handsfree_error")
    headphones.active = False  # No stale AirPods route authorization.
    current[0] = AudioSnapshot((SPEAKER, BLUETOOTH), BLUETOOTH.uid)
    assert not wake.recognized("Hey April")
    headphones.active = True
    headphones.mic_ready = False
    assert not wake.recognized("Hey April")
    wake._enabled = False
    assert not wake.recognized("Hey April")


def test_native_handsfree_failure_event_updates_wake_owner(tmp_path: Path) -> None:
    from apps.desktop.native_app import NativeBridge

    class FakeWake:
        def __init__(self) -> None:
            self.events: list[str] = []

        def set_handsfree_state(self, action: str) -> None:
            self.events.append(action)

    wake = FakeWake()
    bridge = NativeBridge(SimpleNamespace(voice_wake=wake))
    with patch("apps.desktop.native_app.event", return_value=True):
        assert bridge.ui_event("handsfree", "handsfree_error")
        assert bridge.ui_event("handsfree", "handsfree_on")
        assert not bridge.ui_event("handsfree", "unapproved_action")
    assert wake.events == ["handsfree_error", "handsfree_on"]


def test_wake_is_off_by_default_and_does_not_claim_identity(tmp_path: Path) -> None:
    headphones = FakeHeadphones()
    events: list[list[str]] = []
    wake = DesktopVoiceWake(
        tmp_path, headphones, snapshot=lambda: AudioSnapshot(
            (SPEAKER,), SPEAKER.uid
        ), speak=events.append,
    )
    assert not wake.status()["enabled"]
    assert not wake.status()["identity_verified"]
    with patch("apps.desktop.voice_wake._voice_name", return_value="Serena"):
        assert wake.recognized("April wake up") is False
    assert events == []
    assert not (tmp_path / "data" / "desktop_wake.json").exists()


def test_builtin_route_requires_supported_live_default_input_and_output(
    tmp_path: Path,
) -> None:
    route = [AudioSnapshot((SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid)]
    wake = DesktopVoiceWake(
        tmp_path, FakeHeadphones(), snapshot=lambda: route[0],
    )
    with patch("apps.desktop.voice_wake.event") as log_event:
        assert wake._speaker_device() == SPEAKER
        route[0] = AudioSnapshot(
            (SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid,
            default_input_supported=False,
        )
        assert wake._speaker_device() is None
        route[0] = AudioSnapshot(
            (AudioDevice(102, BUILTIN_MIC.uid, BUILTIN_MIC.name, "bltn", None), SPEAKER),
            SPEAKER.uid, BUILTIN_MIC.uid,
        )
        assert wake._speaker_device() is None
    assert log_event.call_count == 3
    assert log_event.call_args_list[-1].kwargs["input_route"] == "built_in"


def test_builtin_route_enumeration_errors_fail_closed(tmp_path: Path) -> None:
    wake = DesktopVoiceWake(
        tmp_path, FakeHeadphones(),
        snapshot=lambda: (_ for _ in ()).throw(RuntimeError("private details")),
    )
    with patch("apps.desktop.voice_wake.event") as log_event:
        assert wake._speaker_device() is None
    assert log_event.call_args.kwargs["reason"] == "coreaudio_scan_failed"


def test_recognition_diagnostics_are_owner_enabled_and_temporary(
    tmp_path: Path,
) -> None:
    wake = DesktopVoiceWake(
        tmp_path, FakeHeadphones(), snapshot=lambda: AudioSnapshot(),
    )
    assert wake.configure_recognition_diagnostics(True) == {
        "ok": False, "error": "wake_not_configured",
    }
    wake._enabled = True
    with patch.object(wake, "_schedule_listening") as schedule:
        assert wake.configure_recognition_diagnostics(True) == {
            "ok": True, "enabled": True,
        }
        assert wake.status()["recognition_diagnostics"] is True
        assert wake._recognition_diagnostics_timer is not None
        assert wake.configure_recognition_diagnostics(False) == {
            "ok": True, "enabled": False,
        }
        assert wake.status()["recognition_diagnostics"] is False
    assert schedule.call_count == 2


def test_wake_success_waits_for_greeting_process_completion(tmp_path: Path) -> None:
    wake = DesktopVoiceWake(tmp_path, FakeHeadphones())

    class Process:
        def __init__(self, result: int) -> None:
            self.result = result

        def wait(self, timeout: int) -> int:
            assert timeout == 30
            return self.result

    with patch("apps.desktop.voice_wake.event") as log:
        wake._finish_greeting(
            Process(0), time.monotonic(), "built_in", None, None, "hey_april",
        )
    states = [
        call.kwargs.get("state") for call in log.call_args_list
        if call.args == ("wake.detected",)
    ]
    assert states == ["success"]
    completed = next(
        call for call in log.call_args_list
        if call.args == ("wake.greeting",)
    )
    assert completed.kwargs["state"] == "playback_completed"
    assert 0 <= completed.kwargs["playback_ms"] <= 300_000

    with patch("apps.desktop.voice_wake.event") as log:
        wake._finish_greeting(
            Process(1), time.monotonic(), "built_in", None, None, "hey_april",
        )
    assert not any(call.args == ("wake.detected",) for call in log.call_args_list)
    assert any(
        call.args == ("wake.greeting",)
        and call.kwargs.get("reason") == "say_failed"
        for call in log.call_args_list
    )


def test_zero_exit_does_not_report_success_after_output_route_changes(
    tmp_path: Path,
) -> None:
    wake = DesktopVoiceWake(
        tmp_path, FakeHeadphones(),
        snapshot=lambda: AudioSnapshot(
            (SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid,
        ),
    )

    class Process:
        def wait(self, timeout: int) -> int:
            assert timeout == 30
            return 0

    with patch("apps.desktop.voice_wake.event") as log:
        wake._finish_greeting(
            Process(), time.monotonic(), "built_in", 999, "different-device",
            "april_wake_up",
        )
    assert not any(
        call.args == ("wake.detected",) and call.kwargs.get("state") == "success"
        for call in log.call_args_list
    )
    assert any(
        call.args == ("wake.greeting",)
        and call.kwargs.get("reason") == "audio_route_changed"
        for call in log.call_args_list
    )


def test_only_exact_phrase_triggers_and_only_on_mac_speaker(tmp_path: Path) -> None:
    headphones = FakeHeadphones()
    now = [100.0]
    events: list[list[str]] = []
    route = [AudioSnapshot((SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid)]
    wake = DesktopVoiceWake(
        tmp_path, headphones, snapshot=lambda: route[0],
        speak=events.append, now=lambda: now[0],
    )
    wake._enabled = True
    window = FakeWindow()
    wake._window = window
    wake._wake_phrases = ["hey april", "april wake up"]
    with (
        patch.object(wake.voice_style, "cached_speech", return_value=("Serena", 154)),
        patch("sys.platform", "linux"),
        patch.dict("sys.modules", {"AppKit": fake_appkit()}),
    ):
        assert not wake.recognized("wake up")
        assert wake.recognized("April wake up")
        assert not wake.recognized("April wake up")  # Cooldown and replay resistance.
        spoken, rate = wake.voice_style.delivery(
            "Welcome back sir", greeting=True,
        )
        assert events == [[
            "/usr/bin/say", "-v", "Serena", "-r", str(rate), "-a",
            str(SPEAKER.id), spoken,
        ]]
        assert events[0][-1] == "Welcome back sir"
        assert "[[" not in events[0][-1]
        assert window.shown == 1
        now[0] += 13.0
        headphones.active = True
        assert not wake.recognized("Hey April")
        headphones.active = False
        # Even if Mac speakers are the selected route, a connected headset
        # prohibits Scenario 2's open-speaker greeting.
        route[0] = AudioSnapshot((SPEAKER, BLUETOOTH), SPEAKER.uid)
        assert not wake.recognized("April, wake up")
        route[0] = AudioSnapshot((SPEAKER, BLUETOOTH), BLUETOOTH.uid)
        assert not wake.recognized("April, wake up")
    assert len(events) == 1  # Never speaks through another pair of headphones.


def test_opt_in_persists_0600_without_enabling_system_microphone(tmp_path: Path) -> None:
    wake = DesktopVoiceWake(
        tmp_path, FakeHeadphones(), snapshot=lambda: AudioSnapshot(),
    )
    with (
        patch("apps.desktop.voice_wake._mac_available", return_value=True),
        patch("apps.desktop.voice_wake.quiet_wake_available", return_value=True),
        patch.object(wake, "_schedule_listening"),
        patch.object(
            wake, "_agent_path",
            return_value=tmp_path / "LaunchAgents" / (LAUNCH_AGENT_LABEL + ".plist"),
        ),
    ):
        result = wake.configure(True, at_login=False)
        assert result["ok"]
        assert wake.status()["enabled"]
        assert wake.status()["listening"] is False
        saved = tmp_path / "data" / "desktop_wake.json"
        assert saved.stat().st_uid == os.getuid()
        assert stat.S_IMODE(saved.stat().st_mode) == 0o600
        assert json.loads(saved.read_text())["at_login"] is False
        assert wake.configure(False, at_login=False)["ok"]
        assert json.loads(saved.read_text())["enabled"] is False


def test_explicit_login_opt_in_writes_owner_approved_agent(tmp_path: Path) -> None:
    launch_agent = tmp_path / "LaunchAgents" / (LAUNCH_AGENT_LABEL + ".plist")
    fake_executable = tmp_path / "Applications" / "APRIL.app" / "Contents" / "MacOS" / "APRIL"
    fake_executable.parent.mkdir(parents=True)
    fake_executable.write_text("app")
    wake = DesktopVoiceWake(
        tmp_path, FakeHeadphones(), snapshot=lambda: AudioSnapshot(),
    )
    with (
        patch("apps.desktop.voice_wake._mac_available", return_value=True),
        patch("apps.desktop.voice_wake.quiet_wake_available", return_value=True),
        patch.object(wake, "_schedule_listening"),
        patch.object(wake, "_agent_path", return_value=launch_agent),
        patch.object(wake, "_app_executable", return_value=fake_executable),
    ):
        assert wake.configure(True, at_login=True)["ok"]
        with launch_agent.open("rb") as stream:
            plist = plistlib.load(stream)
        assert plist["Label"] == LAUNCH_AGENT_LABEL
        assert plist["ProgramArguments"] == [str(fake_executable), "--background"]
        assert plist["RunAtLoad"] is True
        assert stat.S_IMODE(launch_agent.stat().st_mode) == 0o600
        assert wake.configure(False)["ok"]
        assert not launch_agent.exists()


def test_unrelated_login_item_is_never_overwritten_or_deleted(tmp_path: Path) -> None:
    launch_agent = tmp_path / "LaunchAgents" / (LAUNCH_AGENT_LABEL + ".plist")
    launch_agent.parent.mkdir()
    with launch_agent.open("wb") as stream:
        plistlib.dump({"Label": "other.app"}, stream)
    wake = DesktopVoiceWake(
        tmp_path, FakeHeadphones(), snapshot=lambda: AudioSnapshot(),
    )
    with (
        patch("apps.desktop.voice_wake._mac_available", return_value=True),
        patch("apps.desktop.voice_wake.quiet_wake_available", return_value=True),
        patch.object(wake, "_schedule_listening"),
        patch.object(wake, "_agent_path", return_value=launch_agent),
    ):
        assert not wake.configure(False)["ok"]
    assert launch_agent.exists()


def test_wake_listener_releases_microphone_for_connected_airpods(tmp_path: Path) -> None:
    phones = FakeHeadphones()
    phones.active = True
    wake = DesktopVoiceWake(
        tmp_path, phones, snapshot=lambda: AudioSnapshot(
            (SPEAKER, BLUETOOTH), BLUETOOTH.uid
        ),
    )
    wake._enabled = True

    class FakeRecognizer:
        def __init__(self) -> None:
            self.stopped = False

        def stopListening(self) -> None:
            self.stopped = True

    recognizer = FakeRecognizer()
    wake._recognizer = recognizer
    wake._delegate = object()

    with patch.dict(sys.modules, {"AppKit": SimpleNamespace(NSSpeechRecognizer=object)}):
        wake._apply_listening()
    assert recognizer.stopped
    assert wake._recognizer is None
    assert wake._delegate is None
