"""Offline guards for APRIL's quiet system wake recognizer.

No macOS microphone is opened. Native AudioEngine callbacks are tested on
the owner's Intel Mac during acceptance, not simulated as a hardware pass.
"""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from apps.desktop.airpods_auto_voice import AudioDevice, AudioSnapshot
from apps.desktop.silent_wake import QuietMacWake, is_exact_wake_phrase
from apps.desktop.voice_wake import DesktopVoiceWake


@pytest.mark.parametrize(
    "phrase",
    ["Hey April", "hey, april!", "  APRIL wake up.  ", "April, wake up"],
)
def test_exact_wake_commands(phrase: str) -> None:
    assert is_exact_wake_phrase(phrase)


@pytest.mark.parametrize(
    "phrase",
    ["please hey april", "hey april send payment", "", "wake up",
     "something about april", "April approved the tool",
     "hey april " * 40],
)
def test_non_commands_never_wake_or_approve(phrase: str) -> None:
    assert not is_exact_wake_phrase(phrase)


def test_native_helper_keeps_listener_alive_and_has_redacted_recognition_signals() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "apps" / "desktop" / "APRILWakeHelper.swift"
    ).read_text(encoding="utf-8")
    # All stream and permission callbacks capture the listener weakly. Keep
    # it alive until the native run loop exits.
    assert "withExtendedLifetime(listener)" in source
    assert 'emit("RECOGNITION_RESULT")' in source
    assert 'emit("RECOGNITION_NONEXACT")' in source
    assert 'emit("RECOGNITION_ERROR")' in source
    # No raw recognized words should ever leave the native helper pipe.
    assert 'emit(result.bestTranscription' not in source


def test_helper_recognition_progress_is_logged_without_recognized_words() -> None:
    helper = SimpleNamespace(stdout=io.StringIO(
        "LISTENING\\nRECOGNITION_RESULT\\nRECOGNITION_NONEXACT\\n"
        "RECOGNITION_ERROR\\n"
    ))
    wake = QuietMacWake(lambda _: None)
    wake._session = 1
    wake._active = True
    with patch("apps.desktop.silent_wake.event") as log:
        wake._read_helper(helper, 1)
    reported = [(c.args[0], c.kwargs.get("state"), c.kwargs.get("reason"))
                for c in log.call_args_list]
    assert ("wake.recognition", "started", None) in reported
    assert ("wake.recognition", "rejected", "wake_phrase_nonexact") in reported
    assert ("wake.recognition", "failed", "quiet_wake_interrupted") in reported
    assert not any("Hey April" in str(value) for value in log.call_args_list)


def test_quiet_engine_reports_unavailable_without_accessing_audio() -> None:
    engine = QuietMacWake(lambda _text: pytest.fail("No wake event expected"))
    with patch("apps.desktop.silent_wake.available", return_value=False):
        assert not engine.start(on_authorized=lambda: None)
    assert engine.last_error == "quiet_wake_unavailable"
    assert not engine.listening


def test_native_helper_requires_an_enumerated_input_device() -> None:
    helper = (
        Path(__file__).resolve().parents[1]
        / "apps" / "desktop" / "APRILWakeHelper.swift"
    ).read_text(encoding="utf-8")
    discovery = "AVCaptureDevice.DiscoverySession("
    assert discovery in helper
    assert helper.index(discovery) < helper.index("try audio.start()")
    assert "guard !audioInputs.isEmpty else" in helper
    assert 'emit("ERROR microphone_unavailable")' in helper


def test_native_helper_reports_listening_only_after_receiving_audio() -> None:
    helper = (
        Path(__file__).resolve().parents[1]
        / "apps" / "desktop" / "APRILWakeHelper.swift"
    ).read_text(encoding="utf-8")
    assert "let firstBuffer = !self.captureConfirmed" in helper
    assert 'self.queue.async { emit("LISTENING") }' in helper
    assert "queue.asyncAfter(deadline: .now() + 7)" in helper


def test_quiet_wake_changes_never_activate_legacy_nsspeechrecognizer(
    tmp_path: Path,
) -> None:
    speaker = AudioDevice(4, "built-in", "Mac", "bltn")
    microphone = AudioDevice(5, "built-in-mic", "Mac microphone", "bltn")
    headphones = SimpleNamespace(status=lambda: {"active": False})
    wake = DesktopVoiceWake(
        tmp_path, headphones,
        snapshot=lambda: AudioSnapshot((speaker, microphone), speaker.uid, microphone.uid),
    )
    wake._enabled = True
    wake._started = True
    with (
        patch("apps.desktop.voice_wake._mac_available", return_value=True),
        patch("apps.desktop.voice_wake.quiet_wake_available", return_value=False),
    ):
        wake._apply_listening()
    assert wake.status()["mode"] == "quiet"
    assert wake._recognizer is None
    assert "Quiet wake" in wake.status()["error"]


def test_quiet_wake_uses_apple_speech_without_starting_nsspeechrecognizer(
    tmp_path: Path,
) -> None:
    speaker = AudioDevice(4, "built-in", "Mac", "bltn")
    microphone = AudioDevice(5, "built-in-mic", "Mac microphone", "bltn")
    headphones = SimpleNamespace(status=lambda: {"active": False})
    wake = DesktopVoiceWake(
        tmp_path, headphones,
        snapshot=lambda: AudioSnapshot((speaker, microphone), speaker.uid, microphone.uid),
    )
    wake._enabled = True
    with (
        patch("apps.desktop.voice_wake.quiet_wake_available", return_value=True),
        patch.object(wake._quiet, "start", return_value=True) as start,
    ):
        wake._apply_listening()
    wake._quiet._active = True
    wake._quiet._listening = True
    start.assert_called_once()
    wake._quiet._active = True
    wake._quiet._listening = True
    assert wake.status()["mode"] == "quiet"
    assert wake.status()["listening"] is True
    assert wake._recognizer is wake._quiet
    assert wake._delegate is None  # No deprecated command feedback delegate.
    wake._stop_recognizer()


def test_legacy_engine_is_not_selected_without_explicit_mode_choice(
    tmp_path: Path,
) -> None:
    wake = DesktopVoiceWake(
        tmp_path, SimpleNamespace(status=lambda: {"active": False}),
        snapshot=lambda: AudioSnapshot(),
    )
    assert wake.status()["mode"] == "quiet"
    with patch("apps.desktop.voice_wake.quiet_wake_available", return_value=False):
        with patch("apps.desktop.voice_wake._mac_available", return_value=True):
            rejected = wake.configure(True, False, mode="quiet")
    assert rejected == {"ok": False, "error": "quiet_wake_unavailable"}
    assert not wake.status()["enabled"]
