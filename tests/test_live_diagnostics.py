"""Live diagnostics are bounded, owner-only, redacted and testable offline."""

from __future__ import annotations

import json
import os
import stat
import threading
from pathlib import Path
from types import SimpleNamespace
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
        "airpods.scan",
        active=True,
        count=2,
        enrolled_active=False,
        reenroll_needed=True,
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
        "wake.route",
        state="selected",
        input_route="built_in",
        output_route="built_in",
        input_supported=True,
        output_supported=True,
        alive_unknown_count=0,
        count=6,
        input_uid="private-input-uid",
        output_name="private-speaker-name",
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
        "airpods.enroll",
        state="success",
        active=True,
        mic_ready=False,
        output_uid="Bluetooth-UID-secret",
        device_name="Private AirPods",
        transcript="private spoken words",
        token="SECRET",
        action="user-email@example.com",
        reason="Bluetooth-UID-secret",
    )
    text = path.read_text(encoding="utf-8")
    for secret in (
        "SECRET",
        "Bluetooth-UID-secret",
        "Private AirPods",
        "private spoken words",
        "user-email@example.com",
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
    assert "input" not in lines[0]
    assert "output" not in lines[0]
    assert "reason" not in lines[1]
    assert "node_type" not in lines[1]
    assert "private prompt" not in diagnostics.path.read_text()


def test_github_diagnostics_write_only_fixed_fields_and_allowlisted_codes(
    tmp_path: Path,
) -> None:
    diagnostics = LiveDiagnostics(tmp_path / "github.log", echo=False)
    assert diagnostics.emit("github.sync", state="success", count=40, ms=123, repo="private/repo")
    assert diagnostics.emit(
        "github.context",
        state="success",
        kind="single",
        size_bucket="5001+",
        content="private README content",
    )
    assert diagnostics.emit(
        "github.materialize",
        state="failed",
        reason="repo_archived",
        kind="managed",
        path="/private/repo",
    )
    assert diagnostics.emit(
        "verify.github", step="preview", state="skipped", reason="gh_not_logged_in"
    )
    records = _read(diagnostics.path)
    expected_keys = (
        {"ts", "event", "state", "count", "ms"},
        {"ts", "event", "state", "kind", "size_bucket"},
        {"ts", "event", "state", "reason", "kind"},
        {"ts", "event", "step", "state", "reason"},
    )
    assert [set(record) for record in records] == list(expected_keys)
    assert records[0]["event"] == "github.sync"
    assert {key: records[0][key] for key in ("state", "count", "ms")} == {
        "state": "success",
        "count": 40,
        "ms": 123,
    }
    assert records[1]["kind"] == "single"
    assert records[1]["size_bucket"] == "5001+"
    assert records[2]["reason"] == "repo_archived"
    assert records[2]["kind"] == "managed"
    assert records[3]["step"] == "preview"
    text = diagnostics.path.read_text()
    for secret in ("private/repo", "private README content", "/private/repo"):
        assert secret not in text


def test_in_app_github_self_test_requires_verify_profile_and_flag(
    monkeypatch, tmp_path: Path
) -> None:
    bridge = NativeBridge(MagicMock())
    monkeypatch.setenv("APRIL_PROFILE", "owner")
    monkeypatch.setenv("APRIL_VERIFY_GITHUB", "1")
    assert bridge._verification_github_checks() == {"enabled": False}
    monkeypatch.setenv("APRIL_PROFILE", "verify")
    monkeypatch.delenv("APRIL_VERIFY_GITHUB")
    assert bridge._verification_github_checks() == {"enabled": False}


def test_github_preview_outcome_uses_fixed_reasons() -> None:
    import apps.desktop.native_app as native_app

    assert native_app._verification_preview_outcome(False, "", "unavailable", "catalog") == (
        False,
        "repo_not_found",
    )
    assert native_app._verification_preview_outcome(
        True,
        "UNTRUSTED\nREADME:\nfacts\n[END UNTRUSTED REPOSITORY DATA]",
        "success",
        "single",
    ) == (True, None)
    assert native_app._verification_preview_outcome(True, "", "success", "multiple") == (
        False,
        "ambiguous",
    )


def test_in_app_github_self_test_uses_fake_catalog_off_thread_and_never_clones(
    monkeypatch, tmp_path: Path
) -> None:
    import apps.desktop.native_app as native_app

    bridge = NativeBridge(MagicMock())
    bridge._host.settings.home = str(tmp_path / "verify-home")
    monkeypatch.setenv("APRIL_PROFILE", "verify")
    monkeypatch.setenv("APRIL_VERIFY_GITHUB", "1")
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("APRIL_VERIFY_REPO_ROOT", str(tmp_path))
    monkeypatch.setattr(native_app, "_verification_home", lambda _home: tmp_path / "verify-home")
    caller_thread = threading.get_ident()
    observations: list[object] = []

    class Catalog:
        sync_state = "success"

        def configure(self, **_changes: object) -> None:
            observations.append(("configure", threading.get_ident()))

        def status(self, *, refresh: bool = False) -> dict[str, object]:
            observations.append(("status", refresh, threading.get_ident()))
            return {"logged_in": True}

        def sync(self) -> dict[str, object]:
            observations.append(("sync", threading.get_ident()))
            return {"state": "success", "count": 4}

        def cached(self) -> dict[str, object]:
            return {"repos": []}

        def rows(self) -> list[dict[str, object]]:
            return [{"full_name": "demonhari/april", "name": "april"}]

        def resolve_repos(self, _text: str) -> list[dict[str, object]]:
            return [{"full_name": "demonhari/april"}]

        def stop_sync_loop(self) -> None:
            observations.append(("stop", threading.get_ident()))

        def clone(self, *_args: object) -> None:
            raise AssertionError("verify self-test must never clone")

    class Context:
        def evaluate(self, _text: str, _mode: str) -> tuple[str, str, str]:
            return "UNTRUSTED\nREADME:\nabout\n[END UNTRUSTED REPOSITORY DATA]", "success", "single"

    emitted: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        native_app, "_verification_github_factory", lambda _home: (Catalog(), Context())
    )
    monkeypatch.setattr(native_app, "event", lambda name, **fields: emitted.append((name, fields)))
    monkeypatch.setattr(
        native_app.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout="git@github.com:Demonhari/april.git\n"
        ),
    )

    result = bridge._verification_github_checks()
    assert (
        result["status"] == result["sync"] == result["preview"] == result["auto_resolve"] == "pass"
    )
    assert all(item[-1] != caller_thread for item in observations if isinstance(item, tuple))
    assert [fields["step"] for name, fields in emitted if name == "verify.github"] == [
        "status",
        "sync",
        "preview",
        "auto_resolve",
    ]
    assert any(name == "github.context" for name, _fields in emitted)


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
