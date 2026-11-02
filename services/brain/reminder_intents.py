"""Deterministic structured reminders in the user's configured London timezone."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

_LOCAL = ZoneInfo("Europe/London")
_TIME = r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<ampm>am|pm)?"
_WHEN = r"(?P<when>today|tomorrow|\d{4}-\d{2}-\d{2})"


def parse_reminder_intent(
    text: str, *, now: datetime | None = None,
) -> tuple[str, str] | None:
    """Only accept unambiguous anchored times; never invent a due date."""
    if not isinstance(text, str) or len(text) > 600:
        return None
    normalized = " ".join(text.strip().split())
    prefix = r"(?:remind\s+me|(?:create|set)\s+(?:a\s+)?reminder)"
    patterns = [
        prefix + r"\s+" + _WHEN + r"\s+at\s+" + _TIME
        + r"\s+(?:to|for|about)\s+(?P<content>.+)",
        prefix + r"\s+(?:to|for|about)\s+(?P<content>.+?)"
        + r"\s+" + _WHEN + r"\s+at\s+" + _TIME,
    ]
    match = next(
        (m for pattern in patterns if (m := re.fullmatch(pattern, normalized, re.I))),
        None,
    )
    if match is None:
        return None
    hour = int(match["hour"])
    minute = int(match["minute"] or "0")
    ampm = (match["ampm"] or "").lower()
    if not 0 <= minute < 60:
        return None
    if ampm and not 1 <= hour <= 12:
        return None
    if not ampm and not 0 <= hour <= 23:
        return None
    if ampm:
        hour = (hour % 12) + (12 if ampm == "pm" else 0)
    local_now = (now or datetime.now(tz=_LOCAL)).astimezone(_LOCAL)
    when = match["when"].lower()
    try:
        target_date = (
            local_now.date() if when == "today"
            else local_now.date() + timedelta(days=1) if when == "tomorrow"
            else date.fromisoformat(when)
        )
        target = datetime(
            target_date.year,target_date.month,target_date.day,hour,minute,
            tzinfo=_LOCAL,
        )
    except ValueError:
        return None
    content = match["content"].strip()
    if not content or len(content) > 500:
        return None
    if target <= local_now:
        return None
    return content,target.isoformat()
