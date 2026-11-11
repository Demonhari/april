"""Owner-private usage counter tests."""

from __future__ import annotations

import stat
from datetime import date, timedelta
from pathlib import Path

from services.brain.usage import UsageStore


def test_provider_daily_counts_and_30_day_retention(tmp_path: Path) -> None:
    store = UsageStore(tmp_path / "data" / "brain" / "usage.json")
    today = date(2026, 11, 10)
    store.record(
        "claude_code_cli", "reviewer", success=True, rate_limited=False, ms=100, today=today
    )
    store.record(
        "claude_code_cli", "reviewer", success=False, rate_limited=True, ms=300, today=today
    )
    store.record(
        "openai_chatgpt_plan",
        "everyday",
        success=True,
        rate_limited=False,
        ms=50,
        today=today - timedelta(days=31),
    )
    summary = store.summary(today=today)
    providers = summary["providers"]
    assert providers["claude_code_cli"] == {
        "calls": 2,
        "failures": 1,
        "rate_limited": 1,
        "avg_ms": 200,
        "reviewer_calls": 2,
        "fallbacks": 0,
        "last_fallback": False,
    }
    assert providers["openai_chatgpt_plan"]["calls"] == 0
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.path.parent.stat().st_mode) == 0o700
