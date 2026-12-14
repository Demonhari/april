"""Transfer editable task instructions only. A template never grants access."""
import json
import re
import unicodedata

from chat import ChatError
from schedules import check_watch
from work_engine import _redact_text

FORMAT = "april.schedule.v1"
FIELDS = {"format", "title", "prompt", "interval_seconds", "watch_limit"}


def _sanitize(text):
    value = _redact_text(text)
    # Drop links, email addresses and long opaque strings (such as signed IDs).
    value = re.sub(r"(?i)(?:\b(?:https?|file|ssh)://|(?:^|\s)(?:/Users/|/home/|~/))\S+", " [location]", value)
    value = re.sub(r"[^\s@]+@[^\s@]+", "[email]", value)
    return re.sub(r"[\w.+=/-]{32,}", "[identifier]", value, flags=re.ASCII)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError()
    return result


def parse(text):
    """Validate imports before showing an editable copy in the ordinary scheduler."""
    try:
        if not isinstance(text, str) or len(text) > 50000:
            raise ValueError()
        value = json.loads(text, object_pairs_hook=_unique)
        if not isinstance(value, dict) or set(value) != FIELDS or value["format"] != FORMAT:
            raise ValueError()
        for field, limit in (("title", 160), ("prompt", 16000)):
            item = value[field]
            if (not isinstance(item, str) or not item.strip() or len(item) > limit
                    or any(unicodedata.category(c) in ("Cf", "Cs", "Cc") and c not in "\n\t\r" for c in item)
                    or item != _sanitize(item)):
                raise ValueError()
        interval = value["interval_seconds"]
        if type(interval) is not int or interval and not 300 <= interval <= 366*86400:
            raise ValueError()
        check_watch(interval, value["watch_limit"], "")
        return value
    except (ValueError, RecursionError, TypeError):
        raise ChatError("Check the template format and remove private details, links or unsupported fields.") from None


def export(store, owner, ident):
    if not isinstance(ident, str):
        raise ChatError("Choose a saved schedule.")
    with store.lock:
        # Use an allowlist for the SQL projection and the serialized object.
        row = store.db.execute("""SELECT title,prompt,interval_seconds,watch_limit
            FROM schedules WHERE owner=? AND id=?""", (owner, ident)).fetchone()
        if row is None:
            raise ChatError("This schedule is unavailable in the current account.")
        for table in ("responsibility_monitors", "daily_briefing_schedules", "memory_profile_schedules"):
            if (store.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
                    and store.db.execute(f"SELECT 1 FROM {table} WHERE owner=? AND schedule_id=?", (owner, ident)).fetchone()):
                raise ChatError("Share ordinary schedules only. This one depends on private linked sources.")
    value = dict(row)
    for field in ("title", "prompt"):
        value[field] = _sanitize(value[field])
    text = json.dumps({"format": FORMAT, **value}, indent=2, ensure_ascii=False)
    parse(text)
    return text
