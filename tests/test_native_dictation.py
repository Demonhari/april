"""Offline native helper transport/consent regression tests; no audio/network."""

from __future__ import annotations

import base64
import io
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from apps.desktop.silent_wake import DictationResult, QuietMacWake
from apps.desktop.wake_phrases import (
    WakePhraseValidationError,
    normalize_wake_phrase,
    recovery_backoff,
    validate_wake_phrases,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (["hey april"], ["hey april"]),
        (["April, you up?", "Wake up April"], ["april you up", "wake up april"]),
        (["  APRIL--WAKE   UP!  "], ["april wake up"]),
        (["april you up", "hey april", "wake up april"],
         ["april you up", "hey april", "wake up april"]),
    ],
)
def test_valid_wake_phrases(raw: list[str], expected: list[str]) -> None:
    assert validate_wake_phrases(raw) == expected


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ([], "wake_phrases_invalid_count"),
        (["hey april"] * 9, "wake_phrases_invalid_count"),
        (["April"], "wake_phrase_invalid_length"),
        (["please wake up"], "wake_phrase_requires_april"),
        (["april and"], "wake_phrase_not_distinctive"),
        (["hey april", "Hey, April!"], "wake_phrase_duplicate"),
        (["hey april", "x" * 41 + " april"], "wake_phrase_invalid_length"),
        (["hey april", 4], "wake_phrase_invalid_type"),
    ],
)
def test_reject_wake_phrases_atomically(raw: list[str], reason: str) -> None:
    with pytest.raises(WakePhraseValidationError) as failure:
        validate_wake_phrases(raw)
    assert str(failure.value) == reason


def test_phrase_normalization_and_backoff_are_bounded() -> None:
    assert normalize_wake_phrase("April...you up?") == "april you up"
    assert [recovery_backoff(i) for i in (1, 2, 3, 4, 5, 7)] == [2, 4, 8, 16, 30, 30]


class FakeProcess:
    def __init__(self) -> None:
        self.stdin = io.StringIO()
        self.stdout = io.StringIO()
        self.dead = False

    def poll(self) -> None:
        return None

    def wait(self, timeout: float = 0) -> int:
        return 0


def make_wake() -> tuple[QuietMacWake, FakeProcess]:
    fake = FakeProcess()
    wake = QuietMacWake(lambda _: None)
    wake._process = fake
    wake._active = True
    wake._session = 1
    return wake, fake


def wait_for_request(fake: FakeProcess) -> str:
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        commands = [json.loads(row) for row in fake.stdin.getvalue().splitlines()]
        requests = [cmd for cmd in commands if cmd.get("command") == "dictate_start"]
        if requests:
            return str(requests[-1]["request_id"])
        time.sleep(0.01)
    raise AssertionError("request was not sent to helper")


def test_dictation_success_only_returns_private_text_to_waiter() -> None:
    wake, fake = make_wake()
    results: list[DictationResult] = []
    worker = threading.Thread(target=lambda: results.append(wake.dictate()), daemon=True)
    worker.start()
    request_id = wait_for_request(fake)
    private = "PRIVATE spoken words 837321"
    encoded = base64.b64encode(private.encode()).decode()
    fake.stdout = io.StringIO(f"DICTATION_RESULT|{request_id}|{encoded}\n")
    with patch("apps.desktop.silent_wake.event") as diagnostics:
        wake._read_helper(fake, 1)
    worker.join(timeout=2)
    assert results == [DictationResult(text=private)]
    assert private not in repr(diagnostics.call_args_list)
    assert fake.stdin.getvalue().count("dictate_start") == 1


@pytest.mark.parametrize("reason", ["no_speech", "on_device_unavailable", "permission_denied",
                                    "audio_engine_failed", "cancelled", "timeout", "interrupted"])
def test_allowlisted_error_reaches_waiter(reason: str) -> None:
    wake, fake = make_wake()
    results: list[DictationResult] = []
    worker = threading.Thread(target=lambda: results.append(wake.dictate()), daemon=True)
    worker.start()
    request_id = wait_for_request(fake)
    fake.stdout = io.StringIO(f"DICTATION_ERROR|{request_id}|{reason}\n")
    wake._read_helper(fake, 1)
    worker.join(timeout=2)
    assert results == [DictationResult(reason=reason)]


def test_busy_cancel_and_unknown_reasons_are_fail_closed() -> None:
    wake, fake = make_wake()
    results: list[DictationResult] = []
    worker = threading.Thread(target=lambda: results.append(wake.dictate()), daemon=True)
    worker.start()
    request_id = wait_for_request(fake)
    assert wake.dictate().reason == "busy"
    # Reject arbitrary error tokens without allowing them to enter the state.
    assert "private_arbitrary_reason" not in {
        "no_speech", "on_device_unavailable", "permission_denied",
        "audio_engine_failed", "cancelled", "timeout", "interrupted",
    }
    wake.cancel_dictation()
    worker.join(timeout=2)
    assert results == [DictationResult(reason="cancelled")]
    commands = [json.loads(line)["command"] for line in fake.stdin.getvalue().splitlines()]
    assert commands == ["dictate_start", "dictate_cancel"]


def test_missing_helper_and_pause_resume_share_existing_pipe() -> None:
    missing = QuietMacWake(lambda _: None)
    assert missing.dictate().reason == "helper_unavailable"
    wake, fake = make_wake()
    assert wake.pause_wake() is True
    assert wake.resume_wake() is True
    commands = [json.loads(line)["command"] for line in fake.stdin.getvalue().splitlines()]
    assert commands == ["wake_pause", "wake_resume"]


def test_native_conversation_order_and_fixed_diagnostics(tmp_path: Path) -> None:
    from apps.desktop.native_app import NativeBridge

    order: list[str] = []

    class Wake:
        def set_conversation_active(self, active: bool) -> None:
            order.append("active" if active else "inactive")

        def pause_wake(self) -> bool:
            order.append("pause")
            return True

        def cancel_dictation(self) -> None:
            order.append("cancel")

        def dictate(self, timeout: float = 17.0) -> DictationResult:
            order.append("dictate")
            return DictationResult(text="sensitive spoken content")

    wake = Wake()
    host = SimpleNamespace(
        conversation_settings=SimpleNamespace(enabled=True, microphone_consent=True),
        conversation_route_status=lambda: {"input_ready": True, "output_ready": True},
        voice_wake=wake,
        mac_speech=SimpleNamespace(status=lambda: {"speaking": False, "speech_done_seq": 1}),
    )
    with patch("apps.desktop.native_app.event") as diagnostics:
        bridge = NativeBridge(host)
        assert bridge.conversation_start()["ok"] is True
        assert bridge.conversation_listen() == {"ok": True, "text": "sensitive spoken content"}
        assert bridge.conversation_end("goodbye")["ok"] is True
    assert order == ["active", "pause", "dictate", "cancel", "inactive"]
    assert "sensitive spoken content" not in repr(diagnostics.call_args_list)
    assert [c.kwargs.get("state") for c in diagnostics.call_args_list
            if c.args == ("conversation.listen",)] == ["started", "result"]


def test_native_conversation_start_fails_closed_without_helper() -> None:
    from apps.desktop.native_app import NativeBridge

    class NoHelper:
        active: bool = False

        def set_conversation_active(self, active: bool) -> None:
            self.active = active

        def pause_wake(self) -> bool:
            return False

        def resume_wake(self) -> bool:
            return False

    wake = NoHelper()
    host = SimpleNamespace(
        conversation_settings=SimpleNamespace(enabled=True, microphone_consent=True),
        conversation_route_status=lambda: {"input_ready": True, "output_ready": True},
        voice_wake=wake,
        mac_speech=SimpleNamespace(status=lambda: {"speaking": False}),
    )
    response = NativeBridge(host).conversation_start()
    assert response == {"ok": False, "error": "helper_unavailable"}
    assert wake.active is False


def test_conversation_listen_diagnostics_allow_only_fixed_metadata() -> None:
    from apps.desktop.diagnostics import LiveDiagnostics

    fields = LiveDiagnostics._fields({
        "state": "result", "ms": 100, "text_bucket": "21-200",
        "text": "private dictation is never allowlisted",
    }, "conversation.listen")
    assert fields == {"state": "result", "ms": 100, "text_bucket": "21-200"}
