"""Offline regression tests for opt-in, exact-UID AirPods activation.

No Bluetooth hardware, microphone, real voice, audio files, or network access.
"""

from __future__ import annotations

import json
import os
import stat
import threading
from pathlib import Path
from unittest.mock import patch

from apps.desktop.airpods_auto_voice import (
    AirPodsAutoVoice,
    AudioDevice,
    AudioSnapshot,
)
from apps.desktop.voice_style import AprilVoiceStyle

MY_AIRPODS = AudioDevice(71, "Bluetooth-UID-my-airpods", "My AirPods Pro", "blue")
OTHER_AIRPODS = AudioDevice(72, "Bluetooth-UID-other-airpods", "My AirPods Pro", "blue")
MY_MIC = AudioDevice(73, "Bluetooth-UID-my-airpods-mic", "My AirPods Pro", "blue")
MAC_SPEAKERS = AudioDevice(2, "mac-speaker-uid", "MacBook Speakers", "bltn")
MAC_MIC = AudioDevice(3, "mac-microphone-uid", "MacBook Microphone", "bltn")


class Reader:
    def __init__(self, snapshot: AudioSnapshot) -> None:
        self.current = snapshot

    def snapshot(self) -> AudioSnapshot:
        return self.current


def snap(
    output: str = MY_AIRPODS.uid, microphone: str = MY_MIC.uid
) -> AudioSnapshot:
    return AudioSnapshot(
        (MY_AIRPODS, OTHER_AIRPODS, MY_MIC, MAC_SPEAKERS, MAC_MIC),
        output_uid=output,
        input_uid=microphone,
    )


def test_airpods_disabled_until_exact_uid_is_explicitly_approved(tmp_path: Path) -> None:
    reader = Reader(snap())
    monitor = AirPodsAutoVoice(tmp_path, reader=reader)
    assert monitor.status()["enabled"] is False
    assert not (tmp_path / "data" / "airpods_auto_voice.json").exists()
    devices = monitor.available_devices()["devices"]
    assert len(devices) == 3
    assert [item["active_output"] for item in devices].count(True) == 1
    assert monitor.configure(MAC_SPEAKERS.uid, True) == {
        "ok": False, "error": "bluetooth_device_not_connected",
    }
    assert monitor.configure("unverified-string", True)["ok"] is False
    assert monitor.configure(MY_AIRPODS.uid, True)["ok"] is True
    assert monitor.status()["active"] is True
    assert monitor.status()["mic_ready"] is True
    saved = tmp_path / "data" / "airpods_auto_voice.json"
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert saved.stat().st_uid == os.getuid()
    assert json.loads(saved.read_text())["output_uid"] == MY_AIRPODS.uid

    restarted = AirPodsAutoVoice(tmp_path, reader=reader)
    assert restarted.status()["enabled"] is True
    assert restarted.status()["active"] is False  # No phantom greeting at startup.


def test_reject_inactive_airpods_endpoint_even_when_name_matches(
    tmp_path: Path,
) -> None:
    reader = Reader(snap(output=MY_AIRPODS.uid))
    monitor = AirPodsAutoVoice(tmp_path, reader=reader)
    # Both endpoints appear connected under an identical display name.
    # Enrolling the inactive one would silently prevent the greeting.
    failed = monitor.configure(OTHER_AIRPODS.uid, True)
    assert failed == {"ok": False, "error": "selected_airpods_not_active"}
    assert monitor.status()["enabled"] is False
    assert not (tmp_path / "data" / "airpods_auto_voice.json").exists()

    assert monitor.configure(MY_AIRPODS.uid, True)["ok"]
    original = (tmp_path / "data" / "airpods_auto_voice.json").read_bytes()
    reader.current = snap(output=OTHER_AIRPODS.uid)
    # A stale Voice settings view cannot re-bind an inactive endpoint.
    failed = monitor.configure(MY_AIRPODS.uid, True)
    assert failed == {"ok": False, "error": "selected_airpods_not_active"}
    assert (tmp_path / "data" / "airpods_auto_voice.json").read_bytes() == original
    assert monitor.status()["enabled"] is True

    # Re-enrol the actual current Mac output to recover.
    assert monitor.configure(OTHER_AIRPODS.uid, True)["ok"]
    assert monitor.status()["active"] is True


def test_status_identifies_stale_saved_uid_without_exposing_it(tmp_path: Path) -> None:
    reader = Reader(snap(output=OTHER_AIRPODS.uid))
    monitor = AirPodsAutoVoice(tmp_path, reader=reader)
    assert monitor.configure(OTHER_AIRPODS.uid, True)["ok"]

    # An earlier version enrolled the wrong endpoint, while another same-name
    # Bluetooth endpoint became the active output later.
    reader.current = snap(output=MY_AIRPODS.uid)
    scanned = monitor.available_devices()
    assert scanned["status"]["reenroll_needed"] is True
    assert scanned["status"]["selected_output_enrolled"] is False
    assert sum(bool(d["active_output"]) for d in scanned["devices"]) == 1
    assert sum(bool(d["enrolled"]) for d in scanned["devices"]) == 1
    active = next(d for d in scanned["devices"] if d["active_output"])
    saved = next(d for d in scanned["devices"] if d["enrolled"])
    assert active["uid"] != saved["uid"]
    assert "output_uid" not in scanned["status"]
    assert "input_uid" not in scanned["status"]

    # The owner explicitly approves the new active CoreAudio output.
    assert monitor.configure(MY_AIRPODS.uid, True)["ok"]
    updated = monitor.available_devices()
    assert updated["status"]["reenroll_needed"] is False
    assert updated["status"]["selected_output_enrolled"] is True
    assert any(d["active_output"] and d["enrolled"] for d in updated["devices"])


def test_earphones_with_same_name_cannot_activate_other_uid(tmp_path: Path) -> None:
    reader = Reader(snap())
    monitor = AirPodsAutoVoice(tmp_path, reader=reader)
    assert monitor.configure(MY_AIRPODS.uid, True)["ok"]
    greeted: list[str] = []
    signal = threading.Event()

    def fake_greet(device: AudioDevice, *, activate: bool) -> None:
        greeted.append(device.uid)
        signal.set()

    with patch.object(monitor, "_greet", side_effect=fake_greet):
        reader.current = snap(output=MAC_SPEAKERS.uid)
        monitor._observe(reader.snapshot())
        reader.current = snap(output=OTHER_AIRPODS.uid)
        monitor._observe(reader.snapshot())
        assert greeted == []
        assert not monitor.status()["active"]
        reader.current = snap(output=MY_AIRPODS.uid)
        monitor._observe(reader.snapshot())
        assert signal.wait(timeout=2)
        assert greeted == [MY_AIRPODS.uid]
        monitor._observe(reader.snapshot())
        assert len(greeted) == 1  # No replay on repeated polling.
    assert len(greeted) == 1


def test_autovoice_requires_matching_approved_bluetooth_microphone(
    tmp_path: Path,
) -> None:
    reader = Reader(snap(microphone=MAC_MIC.uid))
    monitor = AirPodsAutoVoice(tmp_path, reader=reader)
    assert monitor.configure(MY_AIRPODS.uid, True)["ok"]
    assert not monitor.status()["mic_ready"]
    # Changing the default to the AirPods mic does not silently expand consent.
    reader.current = snap()
    monitor._observe(reader.snapshot())
    assert not monitor.status()["mic_ready"]
    assert monitor.configure(MY_AIRPODS.uid, True)["ok"]
    assert monitor.status()["mic_ready"]
    reader.current = snap(microphone=MAC_MIC.uid)
    monitor._observe(reader.snapshot())
    assert monitor.status()["active"] is True
    assert monitor.status()["mic_ready"] is False


def test_wake_fallback_rechecks_exact_enrolled_output_and_mic(
    tmp_path: Path,
) -> None:
    reader = Reader(snap())
    monitor = AirPodsAutoVoice(tmp_path, reader=reader)
    assert monitor.configure(MY_AIRPODS.uid, True)["ok"]

    assert monitor.approved_wake_device(snap()) == MY_AIRPODS
    # A route change can occur before the ordinary one-second watcher polls.
    assert monitor.approved_wake_device(snap(output=OTHER_AIRPODS.uid)) is None
    assert monitor.approved_wake_device(snap(microphone=MAC_MIC.uid)) is None
    assert monitor.configure("", False)["ok"]
    assert monitor.approved_wake_device(snap()) is None


def test_disabling_revokes_pair_without_deleting_owner_data(tmp_path: Path) -> None:
    reader = Reader(snap())
    monitor = AirPodsAutoVoice(tmp_path, reader=reader)
    assert monitor.configure(MY_AIRPODS.uid, True)["ok"]
    assert monitor.configure("", False)["ok"]
    assert monitor.status()["enabled"] is False
    reader.current = snap(output=MAC_SPEAKERS.uid)
    monitor._observe(reader.snapshot())
    reader.current = snap()
    monitor._observe(reader.snapshot())
    assert monitor.status()["active"] is False
    assert monitor.status()["ready_seq"] == 0


def test_greeting_is_sent_only_to_selected_airpods_device(tmp_path: Path) -> None:
    reader = Reader(snap())
    style = AprilVoiceStyle(tmp_path, voice_names=lambda: {"serena"})
    monitor = AirPodsAutoVoice(tmp_path, reader=reader, voice_style=style)
    assert monitor.configure(MY_AIRPODS.uid, True)["ok"]
    commands: list[list[str]] = []

    class FakeProcess:
        def poll(self) -> int:
            return 0

        def wait(self, timeout: float) -> int:
            return 0

    def fake_popen(argv: list[str], **_kwargs: object) -> FakeProcess:
        commands.append(argv)
        return FakeProcess()

    with (
        patch.object(monitor, "_choose_voice", return_value="Serena"),
        patch("apps.desktop.airpods_auto_voice.subprocess.Popen", side_effect=fake_popen),
    ):
        monitor._greet(MY_AIRPODS, activate=True)
    assert len(commands) == 1
    spoken, rate = monitor.voice_style.delivery("Welcome back sir", greeting=True)
    assert commands[0] == [
        "/usr/bin/say", "-v", "Serena", "-r", str(rate),
        "-a", str(MY_AIRPODS.id), spoken,
    ]
    assert commands[0][-1] == "Welcome back sir"
    assert "[[" not in commands[0][-1]  # No audible pmod/pbas markup.
    assert monitor.status()["ready_seq"] == 1
    reader.current = snap(output=MAC_SPEAKERS.uid)
    monitor._observe(reader.snapshot())
    assert monitor.speak_reply("Secret transcript")["ok"] is False
    assert len(commands) == 1
