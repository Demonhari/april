"""APRIL completed-reply logging: explicit consent, private logs and purging.

No network, real chat, microphone, stored owner credentials or AI provider
calls are needed. Ordinary diagnostics never receive raw reply text.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from apps.desktop.diagnostics import LiveDiagnostics
from apps.desktop.native_app import NativeBridge
from apps.desktop.reply_logging import MAX_REPLY_CHARS, ReplyLogging


def _events(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _setup(home: Path) -> tuple[ReplyLogging, LiveDiagnostics]:
    logger = LiveDiagnostics(home / "logs" / "live.log", echo=False)
    setting = ReplyLogging(home, logger=logger)
    return setting, logger


def test_reply_logging_is_off_until_owner_explicitly_enables(tmp_path: Path) -> None:
    capture, logger = _setup(tmp_path)
    assert capture.status()["enabled"] is False
    assert not capture.record("A complete private April response")
    # Generic telemetry must never be able to log reply text, even by mistake.
    assert not logger.emit("assistant.reply", text="Unconsented assistant reply")
    assert not logger.path.exists()
    assert not capture.path.exists()

    with patch("apps.desktop.reply_logging.event") as track:
        changed = capture.configure(True)
    assert changed["ok"] and changed["enabled"] is True
    assert track.call_args.kwargs == {"state": "enabled", "enabled": True}
    assert capture.path.is_file()
    assert stat.S_IMODE(capture.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(capture.path.parent.stat().st_mode) == 0o700

    assert capture.record("April's reply. No question was logged.")
    rows = _events(logger.path)
    assert rows == [{
        "ts": rows[0]["ts"],
        "event": "assistant.reply",
        "text": "April's reply. No question was logged.",
        "truncated": False,
    }]
    assert stat.S_IMODE(logger.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(logger.path.parent.stat().st_mode) == 0o700
    restarted = ReplyLogging(tmp_path, logger=logger)
    assert restarted.status()["enabled"] is True


def test_only_final_reply_is_accepted_with_bounded_length_and_redaction(
    tmp_path: Path,
) -> None:
    capture, logger = _setup(tmp_path)
    with patch("apps.desktop.reply_logging.event"):
        assert capture.configure(True)["ok"]
    assert not capture.record("")
    assert not capture.record(" \n")
    assert not capture.record(None)  # type: ignore[arg-type]
    assert capture.record(
        "Hello. sk-" + "X" * 15 + " password=supersecret "
        + "Bearer " + "Y" * 20 + " Access_Token=abc12345"
    )
    assert capture.record("A" * (MAX_REPLY_CHARS + 22))
    rows = _events(logger.path)
    assert len(rows) == 2
    first = rows[0]["text"]
    assert isinstance(first, str)
    assert "supersecret" not in first
    assert "password=" not in first
    assert "sk-" not in first
    assert "Bearer" not in first
    assert "abc12345" not in first
    assert first.count("[REDACTED]") >= 3
    assert rows[1]["truncated"] is True
    assert len(str(rows[1]["text"])) == MAX_REPLY_CHARS


def test_disable_preserves_prior_replies_but_prevents_new_ones(tmp_path: Path) -> None:
    capture, logger = _setup(tmp_path)
    with patch("apps.desktop.reply_logging.event"):
        assert capture.configure(True)["ok"]
        assert capture.record("Previous response")
        assert capture.configure(False)["ok"]
    assert not capture.record("A response after opting out")
    assert [r["text"] for r in _events(logger.path)] == ["Previous response"]
    restarted, _unused_logger = _setup(tmp_path)
    assert restarted.status()["enabled"] is False
    assert not restarted.record("Not allowed")


def test_purge_removes_reply_text_from_current_and_backup_logs_only(
    tmp_path: Path,
) -> None:
    capture, logger = _setup(tmp_path)
    assert logger.emit("ui.click", action="diagnostics")
    with patch("apps.desktop.reply_logging.event"):
        assert capture.configure(True)["ok"]
    assert capture.record("Old private answer")
    backup = logger.path.with_name("live.log.1")
    backup.write_bytes(logger.path.read_bytes())
    backup.chmod(0o600)
    assert capture.record("New private answer")
    with patch("apps.desktop.reply_logging.event"):
        cleared = capture.clear()
    assert cleared == {"ok": True}
    assert capture.status()["enabled"] is True
    for path in (logger.path, backup):
        events = _events(path)
        assert all(entry["event"] != "assistant.reply" for entry in events)
        assert any(entry["event"] == "ui.click" for entry in events)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_purge_refuses_untrusted_symlink_without_touching_target(
    tmp_path: Path,
) -> None:
    capture, logger = _setup(tmp_path)
    with patch("apps.desktop.reply_logging.event"):
        assert capture.configure(True)["ok"]
    assert capture.record("Private answer")
    destination = tmp_path / "unrelated.txt"
    destination.write_text("KEEP", encoding="utf-8")
    backup = logger.path.with_name("live.log.1")
    backup.symlink_to(destination)
    assert capture.clear() == {"ok": False, "error": "reply_log_clear_failed"}
    assert destination.read_text(encoding="utf-8") == "KEEP"


def test_native_bridge_exposes_reply_setting_not_bearer_or_prompts(
    tmp_path: Path,
) -> None:
    setting, logger = _setup(tmp_path)
    bridge = NativeBridge(SimpleNamespace(reply_logging=setting))
    assert bridge.reply_logging_status()["enabled"] is False
    assert not bridge.reply_logging_record("No consent")
    with patch("apps.desktop.reply_logging.event"):
        assert bridge.reply_logging_configure(True)["ok"]
    assert bridge.reply_logging_record("Completed AI answer.")
    assert _events(logger.path)[0]["text"] == "Completed AI answer."
    with patch("apps.desktop.reply_logging.event"):
        assert bridge.reply_logging_clear()["ok"]
    assert _events(logger.path) == []
    assert bridge.reply_logging_configure("yes") == {
        "ok": False, "error": "invalid_reply_logging_setting",
    }


def test_preferences_fail_closed_on_symlink_or_invalid_json(tmp_path: Path) -> None:
    first, _logger = _setup(tmp_path)
    first.path.parent.mkdir(parents=True)
    first.path.write_text("{ invalid json", encoding="utf-8")
    first = ReplyLogging(tmp_path)
    assert first.status()["enabled"] is False
    first.path.unlink()
    target = tmp_path / "unrelated.json"
    target.write_text("unchanged", encoding="utf-8")
    first.path.symlink_to(target)
    assert first.configure(True) == {
        "ok": False, "error": "reply_logging_settings_unavailable",
    }
    assert target.read_text(encoding="utf-8") == "unchanged"
