"""Offline privacy, routing and opt-in tests for macOS wake phrase.

No microphones, model files, actual audio, providers or system speech engine.
"""

from __future__ import annotations

import json
import os
import plistlib
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from apps.desktop.airpods_auto_voice import AudioDevice, AudioSnapshot
from apps.desktop.voice_wake import DesktopVoiceWake, LAUNCH_AGENT_LABEL

SPEAKER = AudioDevice(101, "built-in-speaker", "MacBook Speakers", "bltn")
BLUETOOTH = AudioDevice(71, "bluetooth-headphones", "Headphones", "blue")


class FakeHeadphones:
    def __init__(self) -> None:
        self.active = False

    def status(self) -> dict[str, bool]:
        return {"active": self.active}


class FakeWindow:
    def __init__(self) -> None:
        self.shown = 0

    def show(self) -> None:
        self.shown += 1

    def restore(self) -> None:
        pass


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


def test_only_exact_phrase_triggers_and_only_on_mac_speaker(tmp_path: Path) -> None:
    headphones = FakeHeadphones()
    now = [100.0]
    events: list[list[str]] = []
    route = [AudioSnapshot((SPEAKER,), SPEAKER.uid)]
    wake = DesktopVoiceWake(
        tmp_path, headphones, snapshot=lambda: route[0],
        speak=events.append, now=lambda: now[0],
    )
    wake._enabled = True
    window = FakeWindow()
    wake._window = window
    with (
        patch("apps.desktop.voice_wake._voice_name", return_value="Serena"),
        patch("sys.platform", "linux"),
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
