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
from apps.desktop.silent_wake import (
    QuietMacWake,
    _parse_diagnostic_message,
    is_exact_wake_phrase,
)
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
    assert 'next.contextualStrings = wakePhrases + ["APRIL"]' in source
    assert '"Hey April", "April wake up", "April", "Hey, April"' in source
    assert "utteranceBoundaryWakePhrase(segments)" in source
    assert 'case ("kAFAssistantErrorDomain", 1100): return "task_already_active"' in source
    assert 'arguments == ["--self-test-matcher"]' in source
    # No raw recognized words should ever leave the native helper pipe.
    assert 'emit(result.bestTranscription' not in source


def test_helper_recognition_progress_is_logged_without_recognized_words() -> None:
    helper = SimpleNamespace(stdout=io.StringIO(
        "LISTENING\nRECOGNITION_RESULT\nRECOGNITION_NONEXACT\n"
        "RECOGNITION_ERROR\n"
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


def test_owner_diagnostic_parser_accepts_categories_but_never_transcript_text() -> None:
    parsed = _parse_diagnostic_message(
        "DIAG|partial|exact_hey_april|2|7|840|2|3|1|1|0|hey_april|none|0"
    )
    assert parsed == {
        "kind": "partial", "category": "exact_hey_april",
        "generation": 2, "callback": 7, "age_ms": 840,
        "words": 2, "alternatives": 3, "alternative_wake_token": True,
        "wake_candidate": True, "wake_emitted": False,
        "wake_phrase": "hey_april",
        "error_category": "none",
        "error_code": 0,
        "wake_distance": 20,
    }
    assert _parse_diagnostic_message(
        "DIAG|partial|Hey April|2|7|840|2|3|1|1|0|hey_april|none|0"
    ) is None
    assert _parse_diagnostic_message(
        "DIAG|partial|phrase_with_extra_words|2|7|999999|2|3|1|0|0|none|none|0"
    ) is None
    contextual_match = _parse_diagnostic_message(
        "DIAG|partial|phrase_with_extra_words|2|8|910|4|2|1|1|1|april_wake_up|none|0"
    )
    assert contextual_match is not None
    assert contextual_match["wake_candidate"] is True
    assert contextual_match["wake_emitted"] is True
    task_conflict = _parse_diagnostic_message(
        "DIAG|error|callback_error|2|9|100|0|0|0|0|0|none|task_already_active|1100"
    )
    assert task_conflict is not None
    assert task_conflict["error_category"] == "task_already_active"
    assert task_conflict["error_code"] == 1100
    zero_code_error = _parse_diagnostic_message(
        "DIAG|error|callback_error|2|10|110|0|0|0|0|0|none|unknown_error|0"
    )
    assert zero_code_error is not None
    assert zero_code_error["error_code"] == 0


def test_owner_diagnostics_log_each_result_callback_as_redacted_metadata() -> None:
    helper = SimpleNamespace(stdout=io.StringIO(
        "DIAG|partial|exact_hey_april|1|1|350|2|1|1|1|1|hey_april|none|0\n"
        "DIAG|final|phrase_with_extra_words|1|2|920|5|0|0|0|0|none|none|0\n"
    ))
    wake = QuietMacWake(lambda _: None)
    wake._session = 1
    wake._active = True
    wake._diagnostics_enabled = True
    with patch("apps.desktop.silent_wake.event") as log:
        wake._read_helper(helper, 1)
    details = [call.kwargs for call in log.call_args_list if call.args == ("wake.recognition",)]
    assert len(details) == 2
    assert details[0]["phrase_category"] == "exact_hey_april"
    assert details[0]["phrase_match"] is True
    assert details[0]["detected_emitted"] is True
    assert details[0]["alternative_wake_token"] is True
    assert details[0]["phrase_index"] == 0
    assert isinstance(details[0]["phrase_index"], int)
    assert details[1]["result_kind"] == "final"
    assert details[1]["phrase_category"] == "phrase_with_extra_words"
    assert all("wake_phrase" not in call.kwargs for call in log.call_args_list)
    assert all(
        value not in {"Hey April", "hey april", "april wake up"}
        for call in log.call_args_list for value in call.kwargs.values()
    )
    assert not any("Hey April" in str(call) for call in log.call_args_list)


def test_detected_token_reaches_the_main_thread_callback() -> None:
    from types import ModuleType

    scheduled: list[object] = []
    foundation = ModuleType("Foundation")
    foundation.NSOperationQueue = SimpleNamespace(
        mainQueue=lambda: SimpleNamespace(
            addOperationWithBlock_=scheduled.append,
        ),
    )
    received: list[str] = []
    helper = SimpleNamespace(stdout=io.StringIO(
        "DETECTED|hey_april\nDETECTED|april_wake_up\n"
    ))
    wake = QuietMacWake(received.append)
    wake._session = 1
    wake._active = True
    with (
        patch.dict("sys.modules", {"Foundation": foundation}),
        patch("apps.desktop.silent_wake.event") as log,
    ):
        wake._read_helper(helper, 1)
        assert len(scheduled) == 2
        scheduled[0]()
        scheduled[1]()
    assert received == ["Hey April", "April wake up"]
    assert [call.kwargs.get("state") for call in log.call_args_list
            if call.args == ("wake.recognition",)] == [
                "matched", "matched", "delivered", "delivered",
            ]


def test_callback_delivery_failure_is_reported_without_transcript() -> None:
    from types import ModuleType

    foundation = ModuleType("Foundation")
    foundation.NSOperationQueue = SimpleNamespace(
        mainQueue=lambda: SimpleNamespace(addOperationWithBlock_=lambda block: block()),
    )
    helper = SimpleNamespace(stdout=io.StringIO("DETECTED\n"))
    wake = QuietMacWake(lambda _phrase: (_ for _ in ()).throw(RuntimeError("private")))
    wake._session = 1
    wake._active = True
    with (
        patch.dict("sys.modules", {"Foundation": foundation}),
        patch("apps.desktop.silent_wake.event") as log,
    ):
        wake._read_helper(helper, 1)
    assert any(
        call.args == ("wake.error",)
        and call.kwargs.get("reason") == "wake_callback_failed"
        for call in log.call_args_list
    )
    assert not any("private" in str(call) for call in log.call_args_list)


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
    assert 'guard !audioInputs.isEmpty else { fatal("microphone_unavailable") }' in helper


def test_native_helper_reports_listening_only_after_audio_feeds_an_active_task() -> None:
    helper = (
        Path(__file__).resolve().parents[1]
        / "apps" / "desktop" / "APRILWakeHelper.swift"
    ).read_text(encoding="utf-8")
    # The tap only signals a task that actually exists...
    assert "let firstBufferForTask = activeRequest != nil && !self.tapFedRequest" in helper
    # ...the queue re-checks that task is still the current one...
    assert "guard running, generation == current, task != nil else { return }" in helper
    # ...and LISTENING is only emitted by that transition.
    assert helper.count('emit("LISTENING")') == 1
    assert helper.count("transition(.listening)") == 1
    # No audio within 7 s of engine start still fails closed.
    assert "private let initialCaptureTimeout: TimeInterval = 7" in helper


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
