"""Offline safety and parity tests for APRIL's original FRIDAY-inspired voice.

No voice models, actor recordings, network, microphone, installed Mac voices,
or actual audio devices are required.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from apps.desktop.airpods_auto_voice import AirPodsAutoVoice, AudioDevice, AudioSnapshot
from apps.desktop.native_app import NativeBridge
from apps.desktop.voice_style import AprilVoiceStyle, installed_system_voices
from apps.desktop.voice_wake import DesktopVoiceWake

AIRPODS = AudioDevice(91, "example-airpods-uid", "Example AirPods", "blue")
AIRPODS_MIC = AudioDevice(92, "example-airpods-mic", "Example AirPods", "blue")
SPEAKER = AudioDevice(2, "mac-speaker", "Mac Speakers", "bltn")


def voice_style(home: Path, *installed: str) -> AprilVoiceStyle:
    return AprilVoiceStyle(home, voice_names=lambda: set(installed))


def test_friday_style_is_default_and_prefers_installed_irish_voice(
    tmp_path: Path,
) -> None:
    profile = voice_style(tmp_path, "moira", "serena", "samantha")
    assert profile.choice().id == "friday_inspired"
    assert profile.speech() == ("Moira", 170)
    result = profile.status()
    assert result["selected"] == "friday_inspired"
    assert result["voice"] == "Moira"
    assert result["fallback"] is False
    assert len(result["options"]) == 3
    assert not profile.path.exists()  # No surprise preference creation.


def test_native_voice_style_bridge_rejects_unlisted_profiles(tmp_path: Path) -> None:
    style = voice_style(tmp_path, "moira", "serena")
    bridge = NativeBridge(SimpleNamespace(voice_style=style))
    assert bridge.voice_style_status()["selected"] == "friday_inspired"
    assert bridge.voice_style_configure("actor-clone") == {
        "ok": False, "error": "invalid_voice_preset",
    }
    assert style.choice().id == "friday_inspired"
    with patch("apps.desktop.voice_style.event"):
        assert bridge.voice_style_configure("british_calm")["ok"]
    assert bridge.voice_style_status()["voice"] == "Serena"


def test_missing_irish_voice_falls_back_only_to_installed_female_voice(
    tmp_path: Path,
) -> None:
    profile = voice_style(tmp_path, "serena", "unknown-male")
    assert profile.speech() == ("Serena", 170)
    assert profile.status()["fallback"] is True
    assert profile.status()["preferred_voice"] == "Moira"

    unavailable = voice_style(tmp_path, "unknown-male")
    assert unavailable.speech() == (None, 170)
    assert unavailable.status()["voice_installed"] is False


def test_voice_choice_persists_privately_and_does_not_change_airpods(
    tmp_path: Path,
) -> None:
    profile = voice_style(tmp_path, "moira", "serena", "samantha")
    with patch("apps.desktop.voice_style.event") as trace:
        result = profile.configure("british_calm")
    assert result["ok"] is True
    assert profile.speech() == ("Serena", 166)
    assert profile.path.stat().st_uid == os.getuid()
    assert stat.S_IMODE(profile.path.stat().st_mode) == 0o600
    assert json.loads(profile.path.read_text()) == {
        "version": 1, "preset": "british_calm"
    }
    trace.assert_called_once_with(
        "voice.style", state="success", action="british_calm"
    )
    again = voice_style(tmp_path, "moira", "serena")
    assert again.speech() == ("Serena", 166)


def test_invalid_preset_and_symlink_fail_closed_without_losing_old_style(
    tmp_path: Path,
) -> None:
    style = voice_style(tmp_path, "moira", "serena")
    assert style.configure("FRIDAY ACTOR CLONE") == {
        "ok": False, "error": "invalid_voice_preset",
    }
    assert not style.path.exists()
    style.path.parent.mkdir(parents=True)
    target = tmp_path / "unrelated.json"
    target.write_text('{"important": true}')
    style.path.symlink_to(target)
    assert style.configure("british_calm") == {
        "ok": False, "error": "voice_settings_unavailable",
    }
    assert style.choice().id == "friday_inspired"
    assert target.read_text() == '{"important": true}'


def test_mac_say_voice_discovery_does_not_speak() -> None:
    with (
        patch("apps.desktop.voice_style.sys.platform", "darwin"),
        patch("apps.desktop.voice_style.subprocess.run") as run,
    ):
        run.return_value = SimpleNamespace(
            returncode=0,
            stdout="Moira en_IE # Hello\nSerena en_GB # Hello\n",
        )
        assert installed_system_voices() == {"moira", "serena"}
        run.assert_called_once_with(
            ["/usr/bin/say", "-v", "?"], capture_output=True,
            text=True, timeout=5, check=False,
        )


def test_active_airpods_greeting_and_replies_follow_shared_voice_style(
    tmp_path: Path,
) -> None:
    class Reader:
        def snapshot(self) -> AudioSnapshot:
            return AudioSnapshot((AIRPODS, AIRPODS_MIC), AIRPODS.uid, AIRPODS_MIC.uid)

    voice = voice_style(tmp_path, "moira", "serena")
    airpods = AirPodsAutoVoice(tmp_path, reader=Reader(), voice_style=voice)
    assert airpods.configure(AIRPODS.uid, True)["ok"]
    commands: list[list[str]] = []

    class FakeSpeech:
        def poll(self) -> int:
            return 0

        def wait(self, timeout: float) -> int:
            return 0

    def spawn(argv: list[str], **_kwargs: object) -> FakeSpeech:
        commands.append(argv)
        return FakeSpeech()

    with patch("apps.desktop.airpods_auto_voice.subprocess.Popen", side_effect=spawn):
        airpods._greet(AIRPODS, activate=True)
        assert commands[-1] == [
            "/usr/bin/say", "-v", "Moira", "-r", "170",
            "-a", str(AIRPODS.id), "Welcome back sir",
        ]
        with patch("apps.desktop.voice_style.event"):
            assert voice.configure("british_calm")["ok"]
        airpods._greet(AIRPODS, activate=False, message="Systems ready.")
        assert commands[-1] == [
            "/usr/bin/say", "-v", "Serena", "-r", "166",
            "-a", str(AIRPODS.id), "Systems ready.",
        ]
    assert airpods.status()["ready_seq"] == 1


def test_mac_wake_uses_same_profile_but_keeps_approved_speaker_route(
    tmp_path: Path,
) -> None:
    style = voice_style(tmp_path, "moira", "serena")
    airpods = SimpleNamespace(status=lambda: {"active": False}, voice_style=style)
    commands: list[list[str]] = []
    now = [100.0]
    wake = DesktopVoiceWake(
        tmp_path, airpods, voice_style=style,
        snapshot=lambda: AudioSnapshot((SPEAKER,), SPEAKER.uid),
        speak=commands.append, now=lambda: now[0],
    )
    wake._enabled = True
    assert wake.recognized("April wake up")
    assert commands[-1] == [
        "/usr/bin/say", "-v", "Moira", "-r", "170",
        "-a", str(SPEAKER.id), "Welcome back sir",
    ]
    with patch("apps.desktop.voice_style.event"):
        assert style.configure("british_calm")["ok"]
    now[0] += 13
    assert wake.recognized("Hey April")
    assert commands[-1] == [
        "/usr/bin/say", "-v", "Serena", "-r", "166",
        "-a", str(SPEAKER.id), "Welcome back sir",
    ]
    assert all(command[-2] == str(SPEAKER.id) for command in commands)
