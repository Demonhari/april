"""Owner-private, bounded daily counters for Brain provider calls."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

_LOCK = threading.RLock()
_LANES = frozenset(
    {
        "openai_chatgpt_plan",
        "codex_cli",
        "claude_code_cli",
        "claude_api",
        "openai_api",
    }
)


class UsageStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict[str, Any]:
        if self.path.is_symlink():
            return {}
        try:
            info = self.path.stat()
            if info.st_mode & 0o077:
                return {}
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return {}
        return value if isinstance(value, dict) else {}

    def _write(self, value: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.path.parent, 0o700)
        fd, temporary = tempfile.mkstemp(prefix=".brain-usage-", dir=self.path.parent)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(value, stream, sort_keys=True, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def record(
        self,
        provider: str,
        role: str,
        *,
        success: bool,
        rate_limited: bool,
        ms: int,
        fallback: bool = False,
        today: date | None = None,
    ) -> None:
        if provider not in _LANES or role not in {"everyday", "deep_thinker", "coder", "reviewer"}:
            return
        day = (today or datetime.now(UTC).date()).isoformat()
        with _LOCK:
            data = self._read()
            days = data.setdefault("days", {})
            row = days.setdefault(day, {})
            item = row.setdefault(
                provider,
                {
                    "calls": 0,
                    "failures": 0,
                    "rate_limited": 0,
                    "total_ms": 0,
                    "reviewer_calls": 0,
                    "fallbacks": 0,
                    "last_fallback": False,
                },
            )
            item["calls"] = int(item.get("calls", 0)) + 1
            item["failures"] = int(item.get("failures", 0)) + (0 if success else 1)
            item["rate_limited"] = int(item.get("rate_limited", 0)) + int(rate_limited)
            item["total_ms"] = int(item.get("total_ms", 0)) + max(0, int(ms))
            item["reviewer_calls"] = int(item.get("reviewer_calls", 0)) + int(role == "reviewer")
            item["fallbacks"] = int(item.get("fallbacks", 0)) + int(fallback)
            item["last_fallback"] = bool(fallback)
            cutoff = (today or datetime.now(UTC).date()) - timedelta(days=29)
            data["days"] = {
                key: value
                for key, value in days.items()
                if isinstance(key, str) and key >= cutoff.isoformat()
            }
            self._write(data)

    def summary(self, *, today: date | None = None) -> dict[str, object]:
        day = (today or datetime.now(UTC).date()).isoformat()
        with _LOCK:
            data = self._read()
        rows = data.get("days", {}).get(day, {})
        if not isinstance(rows, dict):
            rows = {}
        providers: dict[str, object] = {}
        for provider in sorted(_LANES):
            row = rows.get(provider, {})
            if not isinstance(row, dict):
                row = {}
            calls = int(row.get("calls", 0))
            providers[provider] = {
                "calls": calls,
                "failures": int(row.get("failures", 0)),
                "rate_limited": int(row.get("rate_limited", 0)),
                "avg_ms": round(int(row.get("total_ms", 0)) / calls) if calls else 0,
                "reviewer_calls": int(row.get("reviewer_calls", 0)),
                "fallbacks": int(row.get("fallbacks", 0)),
                "last_fallback": bool(row.get("last_fallback", False)),
            }
        return {"date": day, "providers": providers}
