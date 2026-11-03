"""Explicitly enabled private APRIL reply logging for the native desktop.

Ordinary diagnostics remain metadata-only. Assistant reply text is written
ONLY when the owner enables this separate option in Settings > Diagnostics.
No prompts, audio, partial tokens, model traces or failed turns are recorded.
The local reply log uses the existing owner-only live.log and rotates with it.
"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from apps.desktop.diagnostics import MAX_LOG_BYTES, LiveDiagnostics, diagnostics, event

MAX_REPLY_CHARS = 8000
_MAX_READ_BYTES = MAX_LOG_BYTES + 64_000
# Best-effort scrubbing, not a guarantee that arbitrary private data is absent.
_REDACTIONS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{12,}\b"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{12,}"),
    re.compile(r"(?i)\b(?:api[_-]?key|access[_-]?token|password|secret)"
               r"\s*[:=]\s*[^\s,;]+"),
)


def _redact(text: str) -> str:
    for expression in _REDACTIONS:
        text = expression.sub("[REDACTED]", text)
    return text


class ReplyLogging:
    """Owner-selected logging of final assistant replies, off by default."""

    def __init__(
        self, home: Path, *, logger: LiveDiagnostics = diagnostics
    ) -> None:
        self.path = home / "data" / "reply_logging.json"
        self.logger = logger
        self._lock = threading.RLock()
        self._enabled = False
        self._load()

    def _load(self) -> None:
        try:
            if self.path.parent.is_symlink() or self.path.is_symlink():
                return
            if not self.path.is_file() or self.path.stat().st_size > 4096:
                return
            if self.path.stat().st_uid != os.getuid():
                return
            value = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(value, dict) and value.get("version") == 1:
                self._enabled = value.get("enabled") is True
        except (OSError, ValueError, TypeError):
            self._enabled = False

    def _save(self) -> None:
        folder = self.path.parent
        if folder.is_symlink() or self.path.is_symlink():
            raise OSError("Unsafe APRIL reply logging preferences")
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if folder.stat().st_uid != os.getuid():
            raise OSError("APRIL reply preferences have an unexpected owner")
        if self.path.exists() and self.path.stat().st_uid != os.getuid():
            raise OSError("APRIL reply preference file has an unexpected owner")
        folder.chmod(0o700)
        fd, staged = tempfile.mkstemp(prefix=".april-reply-optin-", dir=folder)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as target:
                json.dump({"version": 1, "enabled": self._enabled}, target)
                target.flush()
                os.fsync(target.fileno())
            os.replace(staged, self.path)
        finally:
            if os.path.exists(staged):
                os.unlink(staged)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True, "enabled": self._enabled,
                "max_reply_chars": MAX_REPLY_CHARS,
                "log_name": "live.log",
            }

    def configure(self, enabled: bool) -> dict[str, Any]:
        if type(enabled) is not bool:
            return {"ok": False, "error": "invalid_reply_logging_setting"}
        with self._lock:
            previous = self._enabled
            self._enabled = enabled
            try:
                self._save()
            except OSError:
                self._enabled = previous
                return {"ok": False, "error": "reply_logging_settings_unavailable"}
        event(
            "assistant.reply_logging",
            state="enabled" if enabled else "disabled",
            enabled=enabled,
        )
        return self.status()

    def record(self, reply: str) -> bool:
        """Write one finalized assistant message; never echo its text to stdout."""
        if not isinstance(reply, str) or not reply.strip():
            return False
        with self._lock:
            if not self._enabled:
                return False
            content = reply.strip()
            truncated = len(content) > MAX_REPLY_CHARS
            content = _redact(content[:MAX_REPLY_CHARS])
            payload = {
                "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "event": "assistant.reply",
                "text": content,
                "truncated": truncated,
            }
            line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            with self.logger._lock:
                try:
                    self.logger._write((line + "\n").encode("utf-8"))
                except (OSError, UnicodeError):
                    return False
            return True

    def clear(self) -> dict[str, Any]:
        """Purge reply text from current/rotated logs, keep technical events."""
        with self._lock:
            with self.logger._lock:
                try:
                    for name in ("live.log", "live.log.1"):
                        self._clear_file(self.logger.path.with_name(name))
                except (OSError, ValueError, UnicodeError):
                    return {"ok": False, "error": "reply_log_clear_failed"}
        event("assistant.reply_logging", state="success", action="reply_clear")
        return {"ok": True}

    @staticmethod
    def _clear_file(path: Path) -> None:
        if path.is_symlink():
            raise OSError("Unsafe APRIL log")
        if not path.exists():
            return
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid() or info.st_nlink != 1
                or info.st_size > _MAX_READ_BYTES
            ):
                raise OSError("Unsafe APRIL reply log")
            with os.fdopen(fd, "rb", closefd=False) as inp:
                original = inp.read(_MAX_READ_BYTES + 1)
        finally:
            os.close(fd)
        if len(original) > _MAX_READ_BYTES:
            raise OSError("APRIL reply log is too large to filter")
        kept: list[bytes] = []
        modified = False
        for raw in original.splitlines(keepends=True):
            try:
                item = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeError):
                kept.append(raw)
                continue
            if isinstance(item, dict) and item.get("event") == "assistant.reply":
                modified = True
            else:
                kept.append(raw)
        if not modified:
            return
        fd, staged = tempfile.mkstemp(prefix=".april-purge-", dir=path.parent)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as target:
                target.write(b"".join(kept))
                target.flush()
                os.fsync(target.fileno())
            os.replace(staged, path)
        finally:
            if os.path.exists(staged):
                os.unlink(staged)
