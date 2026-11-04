"""Offline checks for Mac read-aloud routing, privacy and cancellation."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

from apps.desktop.airpods_auto_voice import AudioDevice, AudioSnapshot
from apps.desktop.mac_speech import MacSpeechPlayback
from apps.desktop.native_app import NativeBridge
from apps.desktop.voice_style import AprilVoiceStyle

SPEAKER = AudioDevice(7, "mac-speaker", "Mac Speakers", "bltn")
AIRPODS = AudioDevice(13, "approved-airpods", "AirPods", "blue")


def _style(path: Path) -> AprilVoiceStyle:
    return AprilVoiceStyle(path, voice_names=lambda: {"moira"})


class FakeAirPods:
    def __init__(self, snapshot: AudioSnapshot, *, active: bool = False) -> None:
        self.snapshot = snapshot
        self.active = active
        self.reply = ""

    def _read_snapshot(self) -> AudioSnapshot:
        return self.snapshot

    def status(self) -> dict[str, object]:
        return {"active": self.active, "greeting": False}

    def speak_reply(self, text: str) -> dict[str, object]:
        self.reply = text
        return {"ok": True}

    def stop_reply(self) -> dict[str, object]:
        return {"ok": True}


class FakeProcess:
    def __init__(self) -> None:
        self.stopped = False
        self.complete = threading.Event()

    def poll(self) -> int | None:
        return 0 if self.stopped else None

    def terminate(self) -> None:
        self.stopped = True
        self.complete.set()

    def wait(self, *, timeout: int) -> int:
        if not self.complete.wait(0.05):
            raise subprocess.TimeoutExpired("say", timeout)
        return 0

    def kill(self) -> None:
        self.terminate()


def test_mac_speech_uses_selected_output_and_plain_text(tmp_path: Path) -> None:
    args: list[list[str]] = []
    process = FakeProcess()
    airpods = FakeAirPods(AudioSnapshot((SPEAKER, AIRPODS), SPEAKER.uid))
    playback = MacSpeechPlayback(
        airpods, _style(tmp_path), spawn=lambda argv, **_kw: (args.append(argv), process)[1]
    )
    assert playback.speak_reply("Hello [[pmod -0.8]] there.") == {"ok": True}
    spoken, rate = _style(tmp_path).delivery("Hello [[pmod -0.8]] there.")
    assert args == [[
        "/usr/bin/say", "-v", "Moira", "-r", str(rate),
        "-a", str(SPEAKER.id), spoken,
    ]]
    assert "[[" not in args[0][-1]
    assert playback.status()["speaking"]
    assert playback.stop_reply() == {"ok": True}
    assert not playback.status()["speaking"]


def test_mac_speech_rejects_unknown_bluetooth_route(tmp_path: Path) -> None:
    args: list[list[str]] = []
    airpods = FakeAirPods(AudioSnapshot((AIRPODS,), AIRPODS.uid))
    speech = MacSpeechPlayback(
        airpods, _style(tmp_path), spawn=lambda argv, **_kw: args.append(argv)
    )
    assert speech.speak_reply("Private reply") == {
        "ok": False, "error": "selected_airpods_not_active"
    }
    assert not args
    airpods.active = True
    assert speech.speak_reply("Private reply") == {"ok": True}
    assert airpods.reply == "Private reply"
    assert not args


def test_mac_speech_fails_closed_for_invalid_or_unavailable_audio(tmp_path: Path) -> None:
    speech = MacSpeechPlayback(
        FakeAirPods(AudioSnapshot()), _style(tmp_path)
    )
    assert speech.speak_reply("")["error"] == "invalid_speech_text"
    assert speech.speak_reply("x" * 1501)["error"] == "invalid_speech_text"
    assert speech.speak_reply("Hello")["error"] == "no_output_device"
    missing = MacSpeechPlayback(
        FakeAirPods(AudioSnapshot((SPEAKER,), SPEAKER.uid)),
        AprilVoiceStyle(tmp_path, voice_names=set),
    )
    assert missing.speak_reply("Hello")["error"] == "voice_not_installed"


def test_native_bridge_exposes_stop_and_status_without_credentials(tmp_path: Path) -> None:
    airpods = FakeAirPods(AudioSnapshot((SPEAKER,), SPEAKER.uid))
    commands: list[list[str]] = []
    process = FakeProcess()
    speaker = MacSpeechPlayback(
        airpods, _style(tmp_path),
        spawn=lambda argv, **_kw: (commands.append(argv), process)[1],
    )
    bridge = NativeBridge(SimpleNamespace(mac_speech=speaker))
    assert bridge.mac_speech_status()["voice_installed"]
    assert bridge.mac_speak_reply("Done.")["ok"]
    assert bridge.mac_stop_reply() == {"ok": True}
    assert not bridge.mac_speech_status()["speaking"]
    assert commands and commands[0][0] == "/usr/bin/say"
