"""Live diagnostics are bounded, owner-only, redacted and testable offline."""

from __future__ import annotations

import json
import os
import stat
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

from apps.desktop.airpods_auto_voice import AirPodsAutoVoice, AudioDevice, AudioSnapshot
from apps.desktop.diagnostics import DEFAULT_LOG, LiveDiagnostics
from apps.desktop.native_app import NativeBridge


def _read(path: Path) -> list[dict[str, object]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_test_profile_uses_an_isolated_default_live_log() -> None:
    assert os.environ.get("APRIL_ENV") == "test"
    assert Path(os.environ["APRIL_LOG_PATH"]) == DEFAULT_LOG


def test_live_log_flushes_immediately_in_fixed_private_location(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "live.log"
    log = LiveDiagnostics(path, echo=False)
    assert log.emit("app.launch", state="started")
    assert path.is_file()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    records = _read(path)
    assert records[0]["event"] == "app.launch"
    assert records[0]["state"] == "started"
    assert records[0]["ts"].endswith("+00:00")


def test_airpods_scan_logs_mismatch_flags_without_device_identifiers(
    tmp_path: Path,
) -> None:
    log_path = tmp_path / "logs" / "live.log"
    log = LiveDiagnostics(log_path, echo=False)
    assert log.emit(
        "airpods.scan", active=True, count=2,
        enrolled_active=False, reenroll_needed=True,
        device_uid="private-device-uid",
    )
    record = _read(log_path)[0]
    assert record["active"] is True
    assert record["enrolled_active"] is False
    assert record["reenroll_needed"] is True
    assert "private-device-uid" not in log_path.read_text(encoding="utf-8")


def test_wake_route_diagnostics_keep_only_fixed_route_categories(
    tmp_path: Path,
) -> None:
    path = tmp_path / "logs" / "live.log"
    log = LiveDiagnostics(path, echo=False)
    assert log.emit(
        "wake.route", state="selected", input_route="built_in",
        output_route="built_in", input_supported=True,
        output_supported=True, alive_unknown_count=0, count=6,
        input_uid="private-input-uid", output_name="private-speaker-name",
    )
    record = _read(path)[0]
    assert record["input_route"] == "built_in"
    assert record["output_route"] == "built_in"
    assert record["count"] == 6
    assert "private-input-uid" not in path.read_text(encoding="utf-8")
    assert "private-speaker-name" not in path.read_text(encoding="utf-8")


def test_preexisting_world_readable_log_is_restricted_and_rotated(
    tmp_path: Path,
) -> None:
    from apps.desktop.diagnostics import MAX_LOG_BYTES

    path = tmp_path / "logs" / "live.log"
    path.parent.mkdir(mode=0o700)
    path.write_bytes(b" " * (MAX_LOG_BYTES + 1))
    path.chmod(0o644)
    log = LiveDiagnostics(path, echo=False)
    assert log.emit("app.launch", state="started")
    backup = path.parent / "live.log.1"
    assert backup.is_file()
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert len(_read(path)) == 1


def test_unknown_event_and_sensitive_values_are_never_logged(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "live.log"
    log = LiveDiagnostics(path, echo=False)
    assert not log.emit("secret:API_KEY=123", token="SECRET")
    assert log.emit(
        "airpods.enroll", state="success", active=True, mic_ready=False,
        output_uid="Bluetooth-UID-secret",
        device_name="Private AirPods",
        transcript="private spoken words",
        token="SECRET",
        action="user-email@example.com",
        reason="Bluetooth-UID-secret",
    )
    text = path.read_text(encoding="utf-8")
    for secret in (
        "SECRET", "Bluetooth-UID-secret", "Private AirPods",
        "private spoken words", "user-email@example.com",
    ):
        assert secret not in text
    assert _read(path)[0] == {
        "ts": _read(path)[0]["ts"],
        "event": "airpods.enroll",
        "state": "success",
        "active": True,
        "mic_ready": False,
    }


def test_chatgpt_signin_reason_is_allowlisted_and_unknown_reason_is_dropped(
    tmp_path: Path,
) -> None:
    path = tmp_path / "logs" / "live.log"
    log = LiveDiagnostics(path, echo=False)
    assert log.emit("chatgpt.signin", state="failed", reason="id_token_library_missing")
    assert log.emit("chatgpt.signin", state="failed", reason="private_exception")
    assert log.emit(
        "chatgpt.signin",
        state="failed",
        reason="internal_error",
        error_type="KeyError",
    )
    assert log.emit("wake.error", state="failed", error_type="KeyError")
    assert log.emit("chatgpt.signin", state="failed", error_type="Bad-Class!")
    records = _read(path)
    assert records[0]["reason"] == "id_token_library_missing"
    assert "reason" not in records[1]
    assert records[2]["error_type"] == "KeyError"
    assert "error_type" not in records[3]
    assert "error_type" not in records[4]
    assert "private_exception" not in path.read_text(encoding="utf-8")


def test_diagnostics_rejects_symlink_and_does_not_write_through_it(tmp_path: Path) -> None:
    destination = tmp_path / "secret.txt"
    destination.write_text("kept", encoding="utf-8")
    logs = tmp_path / "logs"
    logs.mkdir()
    link = logs / "live.log"
    link.symlink_to(destination)
    assert not LiveDiagnostics(link, echo=False).emit("app.launch")
    assert destination.read_text(encoding="utf-8") == "kept"


def test_concurrent_logs_remain_one_valid_json_record_per_line(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "live.log"
    log = LiveDiagnostics(path, echo=False)
    workers = [
        threading.Thread(
            target=lambda: [log.emit("ui.click", action="settings") for _ in range(30)]
        )
        for _ in range(4)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert len(_read(path)) == 120


def test_native_ui_bridge_accepts_only_fixed_event_codes() -> None:
    with patch("apps.desktop.native_app.event") as trace:
        bridge = NativeBridge(MagicMock())
        assert bridge.ui_event("click", "airpods_test")
        assert bridge.ui_event("change", "airpods_select")
        assert not bridge.ui_event("click", "sensitive-user-input")
        assert not bridge.ui_event("unexpected-kind", "airpods_test")
        calls = trace.call_args_list
        assert calls[0].args == ("ui.click",)
        assert calls[0].kwargs == {"action": "airpods_test"}
        assert calls[1].kwargs == {"action": "airpods_select"}


def test_workflow_run_diagnostics_are_fixed_metadata_only(tmp_path: Path) -> None:
    diagnostics = LiveDiagnostics(tmp_path / "workflow.log", echo=False)
    assert diagnostics.emit(
        "workflow.run",
        state="step",
        workflow_index=2,
        node_type="ai.ask_role",
        ms=14,
        input="private prompt",
        output="private answer",
        reason="provider_unavailable",
    )
    assert diagnostics.emit(
        "workflow.run", state="failed", reason="not-a-fixed-reason", node_type="secret.node"
    )
    lines = [json.loads(line) for line in diagnostics.path.read_text().splitlines()]
    assert lines[0]["node_type"] == "ai.ask_role"
    assert lines[0]["workflow_index"] == 2
    assert "input" not in lines[0] and "output" not in lines[0]
    assert "reason" not in lines[1] and "node_type" not in lines[1]
    assert "private prompt" not in diagnostics.path.read_text()


def test_airpods_route_and_enrollment_logs_never_expose_device_uid(
    tmp_path: Path,
) -> None:
    airpods = AudioDevice(10, "private-bluetooth-uid", "Private AirPods", "blue")
    microphone = AudioDevice(11, "private-mic-uid", "Private AirPods", "blue")
    laptop = AudioDevice(1, "laptop-speakers", "Internal", "bltn")

    class Reader:
        def __init__(self) -> None:
            self.active = False

        def snapshot(self) -> AudioSnapshot:
            return AudioSnapshot(
                (airpods, microphone, laptop),
                output_uid=airpods.uid if self.active else laptop.uid,
                input_uid=microphone.uid,
            )

    reader = Reader()
    monitor = AirPodsAutoVoice(tmp_path, reader=reader)
    captured: list[dict[str, object]] = []

    def trace(name: str, **fields: object) -> bool:
        captured.append({"event": name, **fields})
        return True

    with patch("apps.desktop.airpods_auto_voice.event", side_effect=trace):
        devices = monitor.available_devices()
        assert devices["supported"]
        reader.active = True
        assert monitor.configure(airpods.uid, True)["ok"]
        reader.active = False
        monitor._observe(reader.snapshot())
        reader.active = True
        with patch("apps.desktop.airpods_auto_voice.threading.Thread") as thread:
            monitor._observe(reader.snapshot())
            thread.assert_called_once()  # Auto-greeting was scheduled asynchronously.
    events = [r["event"] for r in captured]
    assert "airpods.scan" in events
    assert "airpods.enroll" in events
    assert "airpods.route" in events
    blob = json.dumps(captured)
    assert airpods.uid not in blob
    assert microphone.uid not in blob
    assert "Private AirPods" not in blob
