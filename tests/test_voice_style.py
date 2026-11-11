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
    assert profile.speech() == ("Moira", 154)
    result = profile.status()
    assert result["selected"] == "friday_inspired"
    assert result["voice"] == "Moira"
    assert result["fallback"] is False
    assert len(result["options"]) == 3
    assert not profile.path.exists()  # No surprise preference creation.


def test_prepared_voice_selection_avoids_repeated_system_voice_scans(
    tmp_path: Path,
) -> None:
    calls = [0]

    def names() -> set[str]:
        calls[0] += 1
        return {"moira", "serena"}

    profile = AprilVoiceStyle(tmp_path, voice_names=names)
    assert profile.cached_speech() == (None, 154)
    profile.prepare()
    selection = profile.cached_speech()
    assert selection == ("Moira", 154)
    spoken, rate = profile.delivery(
        "Welcome back sir", greeting=True, voice_selection=selection,
    )
    assert spoken == "Welcome back sir"
    assert 120 <= rate <= 210
    assert profile.status()["voice"] == "Moira"
    assert calls == [1]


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
    assert profile.speech() == ("Serena", 154)
    assert profile.status()["fallback"] is True
    assert profile.status()["preferred_voice"] == "Moira"

    unavailable = voice_style(tmp_path, "unknown-male")
    assert unavailable.speech() == (None, 154)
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
        "version": 1, "preset": "british_calm",
        "emotion": "auto", "intensity": "subtle",
    }
    trace.assert_called_once_with(
        "voice.style", state="success", action="british_calm"
    )
    again = voice_style(tmp_path, "moira", "serena")
    assert again.speech() == ("Serena", 166)


def test_owner_can_tune_installed_voice_and_speech_pace(tmp_path: Path) -> None:
    style = voice_style(tmp_path, "moira", "serena", "samantha")
    with patch("apps.desktop.voice_style.event"):
        updated = style.configure_delivery(voice="Serena", rate=145)
    assert updated["ok"]
    assert style.speech() == ("Serena", 145)
    assert stat.S_IMODE(style.path.stat().st_mode) == 0o600
    stored = json.loads(style.path.read_text(encoding="utf-8"))
    assert stored == {
        "version": 1, "preset": "friday_inspired",
        "voice_override": "Serena", "rate": 145,
        "emotion": "auto", "intensity": "subtle",
    }
    loaded = voice_style(tmp_path, "moira", "serena")
    assert loaded.speech() == ("Serena", 145)
    assert loaded.status()["installed_voices"] == ["Moira", "Serena"]


def test_changing_voice_profile_resets_old_manual_voice_and_pace(
    tmp_path: Path,
) -> None:
    profile = voice_style(tmp_path, "moira", "serena", "samantha")
    with patch("apps.desktop.voice_style.event"):
        assert profile.configure_delivery(voice="Samantha", rate=205)["ok"]
        assert profile.speech() == ("Samantha", 205)
        assert profile.configure("british_calm")["ok"]
    assert profile.speech() == ("Serena", 166)
    assert profile.status()["voice_override"] is None
    saved = json.loads(profile.path.read_text(encoding="utf-8"))
    assert saved == {
        "version": 1, "preset": "british_calm",
        "emotion": "auto", "intensity": "subtle",
    }


def test_delivery_rejects_uninstalled_voice_and_unsafe_rate(tmp_path: Path) -> None:
    style = voice_style(tmp_path, "moira")
    assert style.configure_delivery(voice="Unknown") == {
        "ok": False, "error": "invalid_voice_choice",
    }
    assert style.configure_delivery(voice="Serena") == {
        "ok": False, "error": "voice_not_installed",
    }
    assert style.configure_delivery(rate=999) == {
        "ok": False, "error": "invalid_voice_rate",
    }
    assert style.configure_delivery(rate=True) == {
        "ok": False, "error": "invalid_voice_rate",
    }
    assert style.speech() == ("Moira", 154)
    assert not style.path.exists()


def test_native_preview_is_fixed_phrase_and_output_pinned(tmp_path: Path) -> None:
    style = voice_style(tmp_path, "moira")
    output = AudioSnapshot((SPEAKER,), SPEAKER.uid)
    airpods = SimpleNamespace(
        _read_snapshot=lambda: output,
        status=lambda: {"active": False},
    )
    bridge = NativeBridge(SimpleNamespace(voice_style=style, airpods=airpods))
    with (
        patch("apps.desktop.native_app.subprocess.Popen") as popen,
        patch("apps.desktop.native_app.event"),
    ):
        assert bridge.voice_style_preview()["ok"]
        argv = popen.call_args.args[0]
        spoken, rate = style.delivery("Good evening, sir. All systems are ready.")
        assert argv == [
            "/usr/bin/say", "-v", "Moira", "-r", str(rate),
            "-a", str(SPEAKER.id), spoken,
        ]
        assert popen.call_args.kwargs.get("shell") is None


def test_native_preview_uses_mac_speakers_even_when_headphones_are_connected(
    tmp_path: Path,
) -> None:
    style = voice_style(tmp_path, "moira")
    output = AudioSnapshot((SPEAKER, AIRPODS), SPEAKER.uid)
    bridge = NativeBridge(SimpleNamespace(
        voice_style=style, airpods=SimpleNamespace(
            _read_snapshot=lambda: output,
            status=lambda: {"active": False},
        ),
    ))
    with patch("apps.desktop.native_app.subprocess.Popen") as popen:
        assert bridge.voice_style_preview() == {"ok": True}
        assert popen.call_args.args[0][6] == str(SPEAKER.id)


def test_native_preview_blocks_unenrolled_bluetooth_device(tmp_path: Path) -> None:
    style = voice_style(tmp_path, "moira")
    output = AudioSnapshot((AIRPODS,), AIRPODS.uid)
    airpods = SimpleNamespace(
        _read_snapshot=lambda: output,
        status=lambda: {"active": False},
    )
    bridge = NativeBridge(SimpleNamespace(voice_style=style, airpods=airpods))
    with patch("apps.desktop.native_app.subprocess.Popen") as popen:
        assert bridge.voice_style_preview() == {
            "ok": False, "error": "selected_airpods_not_active",
        }
        popen.assert_not_called()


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
        spoken, rate = voice.delivery("Welcome back sir", greeting=True)
        assert commands[-1] == [
            "/usr/bin/say", "-v", "Moira", "-r", str(rate),
            "-a", str(AIRPODS.id), spoken,
        ]
        assert commands[-1][-1] == "Welcome back sir"
        assert "[[" not in commands[-1][-1]
        with patch("apps.desktop.voice_style.event"):
            assert voice.configure("british_calm")["ok"]
        airpods._greet(AIRPODS, activate=False, message="Systems ready.")
        spoken, rate = voice.delivery("Systems ready.", greeting=False)
        assert commands[-1] == [
            "/usr/bin/say", "-v", "Serena", "-r", str(rate),
            "-a", str(AIRPODS.id), spoken,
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
        snapshot=lambda: AudioSnapshot(
            (SPEAKER, AudioDevice(102, "builtin-mic", "Mac microphone", "bltn")),
            SPEAKER.uid,
            "builtin-mic",
        ),
        speak=commands.append, now=lambda: now[0],
    )
    wake._enabled = True
    assert wake.configure_phrases(["April wake up", "Hey April"])["ok"] is True
    style.prepare()
    from importlib.machinery import ModuleSpec
    from types import ModuleType
    appkit = ModuleType("AppKit")
    appkit.__spec__ = ModuleSpec("AppKit", loader=None)
    appkit.NSApp = SimpleNamespace(activateIgnoringOtherApps_=lambda _value: None)
    wake._window = SimpleNamespace(show=lambda: None, restore=lambda: None)
    with patch.dict("sys.modules", {"AppKit": appkit}):
        assert wake.recognized("April wake up")
    spoken, rate = style.delivery("Welcome back sir", greeting=True)
    assert commands[-1] == [
        "/usr/bin/say", "-v", "Moira", "-r", str(rate),
        "-a", str(SPEAKER.id), spoken,
    ]
    with patch("apps.desktop.voice_style.event"):
        assert style.configure("british_calm")["ok"]
    now[0] += 13
    with patch.dict("sys.modules", {"AppKit": appkit}):
        assert wake.recognized("Hey April")
    spoken, rate = style.delivery("Welcome back sir", greeting=True)
    assert commands[-1] == [
        "/usr/bin/say", "-v", "Serena", "-r", str(rate),
        "-a", str(SPEAKER.id), spoken,
    ]
    assert all(command[-2] == str(SPEAKER.id) for command in commands)
