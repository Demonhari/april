"""On-device next steps from existing local records. No polling of providers."""
import datetime as dt
import hashlib
import time

from chat import ChatError


def _items(reminders, work, now, *, proactive=False):
    today = dt.datetime.fromtimestamp(now).date()
    for r in sorted(reminders, key=lambda v: v["due"]):
        due = r["due"]
        when = dt.datetime.fromtimestamp(due)
        if r["done"] or (due > now + 3600 if proactive else when.date() > today):
            continue
        prefix = "Overdue" if due < now else "Due"
        stamp = when.strftime("%H:%M" if when.date() == today else "%d %b %H:%M")
        yield "reminder", r["id"], due, prefix + " " + stamp, r["title"]
    for task in work:
        if task["ready"] and task["status"] == "queued":
            yield "task", task["id"], task["updated"], "Ready to start", task["title"]


def agenda(store, owner):
    rows = list(_items(store.reminders(owner), store.work_list(owner), time.time()))
    if not rows:
        return "No outstanding reminders for today or queued tasks ready to start."
    lines = [f"{label} · {title}" for _, _, _, label, title in rows[:6]]
    if len(rows) > 6:
        lines.append(f"Plus {len(rows) - 6} more in Reminders and Tasks.")
    return "\n".join(lines)


def configure(store, owner, enabled, start, end):
    if (type(enabled) is not bool or type(start) is not int or type(end) is not int
            or not 0 <= start < end <= 24):
        raise ChatError("Choose a start and a later end hour between 0 and 24.")
    with store.lock, store.db as db:
        db.execute("INSERT OR REPLACE INTO agenda_preferences VALUES(?,?,?,?)",
                   (owner, int(enabled), start, end))
        if not enabled:
            db.execute("DELETE FROM agenda_hidden WHERE owner=?", (owner,))
    return True


def next_step(store, owner, reminders, work, now=None):
    now = time.time() if now is None else now
    local = dt.datetime.fromtimestamp(now)
    with store.lock:
        row = store.db.execute("SELECT enabled,start_hour,end_hour FROM agenda_preferences WHERE owner=?",
                               (owner,)).fetchone()
        enabled, start, end = row or (0, 8, 21)
        state = {"enabled": bool(enabled), "start": start, "end": end, "item": None}
        if not enabled or not start <= local.hour < end:
            return state
        hidden = {r[0] for r in store.db.execute(
            "SELECT occurrence FROM agenda_hidden WHERE owner=? AND until>?", (owner, now))}
    for kind, ident, stamp, label, title in _items(reminders, work, now, proactive=True):
        raw = repr((owner, kind, ident, stamp, local.date()))
        token = hashlib.sha256(raw.encode()).hexdigest()
        if token not in hidden:
            state["item"] = {"key": token, "label": label, "title": title}
            break
    return state


def hide(store, owner, key, mode):
    if mode not in ("later", "today"):
        raise ChatError("Choose Later or Dismiss for today.")
    now = time.time()
    with store.lock, store.db as db:
        current = next_step(store, owner, store.reminders(owner), store.work_list(owner), now)["item"]
        if not current or current["key"] != key:
            raise ChatError("Your next step changed. Check the current suggestion.")
        midnight = dt.datetime.combine(dt.date.fromtimestamp(now) + dt.timedelta(days=1), dt.time()).timestamp()
        until = midnight if mode == "today" else min(now + 900, midnight)
        db.execute("DELETE FROM agenda_hidden WHERE owner=? AND until<=?", (owner, now))
        db.execute("INSERT OR REPLACE INTO agenda_hidden VALUES(?,?,?)", (owner, key, until))
    return True
