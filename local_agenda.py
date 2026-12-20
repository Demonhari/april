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


def _reviews(store, owner, work, now):
    """Only local metadata, no inbox bodies, scheduled prompt or connector calls."""
    with store.lock:
        tables = {row[0] for row in store.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('responsibilities','monitor_events','schedules')")}
        candidates = []
        if "responsibilities" in tables:
            for ident, title, due, revision in store.db.execute(
                    """SELECT id,title,next_review,revision FROM responsibilities
                       WHERE owner=? AND state='active' AND next_review<=? ORDER BY next_review,id LIMIT 20""", (owner, now)):
                candidates.append(("responsibility", ident, (due, revision), "Review due", title))
        if {"monitor_events", "schedules"} <= tables:
            # Consider the latest observation per schedule only. A newer
            # no-change or failed check must not surface an older alert.
            rows = store.db.execute("""SELECT e.schedule_id,e.id,e.notified,e.state,s.title
                FROM monitor_events e JOIN schedules s ON e.schedule_id=s.id AND e.owner=s.owner
                WHERE e.owner=? AND e.created BETWEEN ? AND ?
                ORDER BY e.created DESC,e.rowid DESC LIMIT 500""", (owner, now - 86400, now))
            seen = set()
            for schedule, event, notified, state, title in rows:
                if schedule not in seen and notified and state in ("changed", "matched"):
                    candidates.append(("monitor", schedule, event, "Check changed" if state == "changed" else "Match found", title))
                seen.add(schedule)
    yield from candidates
    for task in work:
        label = {"awaiting_approval": "Approval requested", "awaiting_review": "Review results",
                 "failed": "Investigate failure", "paused": "Task paused"}.get(task["status"])
        if label:
            yield "task", task["id"], task["updated"], label, task["title"]


def _followups(store, owner, now):
    """Local titles and statuses only. No new background requests or actions."""
    rows = []
    with store.lock:
        db = store.db
        tables = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('action_receipts','draft_documents')")}
        if "action_receipts" in tables:
            receipts = db.execute("""SELECT a.id,a.created,c.title,c.id,a.status FROM action_receipts a
                JOIN chats c ON c.owner=a.owner AND c.id=a.chat_id
                WHERE a.owner=? AND c.archived=0 AND a.created BETWEEN ? AND ?
                AND (a.status='uncertain' OR (a.provider='browser' AND a.action='site_page_checks'
                    AND a.status='failed' AND NOT EXISTS (
                        SELECT 1 FROM action_receipts newer WHERE newer.owner=a.owner AND newer.chat_id=a.chat_id
                        AND newer.action=a.action AND newer.provider=a.provider AND newer.created>a.created)))
                ORDER BY a.created DESC LIMIT 10""", (owner, now - 7*86400, now))
            for ident, stamp, title, chat, status in receipts:
                label = "Verify external action" if status == "uncertain" else "Review failed site checks"
                rows.append(("conversation", chat, (ident, stamp), label, title))
        stalled = db.execute("""SELECT c.id,c.title,m.id,m.status FROM chats c
            JOIN messages m ON m.id=(SELECT id FROM messages WHERE chat_id=c.id ORDER BY id DESC LIMIT 1)
            WHERE c.owner=? AND c.archived=0 AND c.updated BETWEEN ? AND ?
                AND m.role='assistant' AND m.status IN ('failed','paused')
            ORDER BY c.updated DESC LIMIT 10""", (owner, now - 7*86400, now - 900))
        for chat, title, message, status in stalled:
            if not any(previous[1] == chat for previous in rows):
                label = "Revisit failed reply" if status == "failed" else "Continue paused chat"
                rows.append(("conversation", chat, (message, status), label, title))
        if "draft_documents" in tables:
            drafts = db.execute("""SELECT d.id,d.title,d.revision FROM draft_documents d
                JOIN chats c ON c.id=d.chat_id AND c.owner=d.owner
                WHERE d.owner=? AND c.archived=0 AND d.updated BETWEEN ? AND ?
                ORDER BY d.updated DESC LIMIT 8""", (owner, now - 14*86400, now - 2*86400))
            rows.extend(("document", ident, revision, "Revisit draft", title)
                        for ident, title, revision in drafts)
    return rows


def configure(store, owner, enabled, start, end, reviews=False, followups=False):
    if (type(followups) is not bool or type(reviews) is not bool or type(enabled) is not bool or type(start) is not int or type(end) is not int
            or not 0 <= start < end <= 24):
        raise ChatError("Choose a start and a later end hour between 0 and 24.")
    with store.lock, store.db as db:
        db.execute("INSERT OR REPLACE INTO agenda_preferences VALUES(?,?,?,?)",
                   (owner, int(enabled), start, end))
        db.execute("DELETE FROM agenda_reviews WHERE owner=?", (owner,))
        db.execute("DELETE FROM agenda_followups WHERE owner=?", (owner,))
        if enabled and followups:
            db.execute("INSERT INTO agenda_followups VALUES(?)", (owner,))
        if enabled and reviews:
            db.execute("INSERT INTO agenda_reviews VALUES(?)", (owner,))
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
        reviews = bool(enabled and store.db.execute("SELECT 1 FROM agenda_reviews WHERE owner=?", (owner,)).fetchone())
        followups = bool(enabled and store.db.execute(
            "SELECT 1 FROM agenda_followups WHERE owner=?", (owner,)).fetchone())
        state = {"enabled": bool(enabled), "reviews": reviews, "followups": followups, "start": start, "end": end, "item": None}
        if not enabled or not start <= local.hour < end:
            return state
        hidden = {r[0] for r in store.db.execute(
            "SELECT occurrence FROM agenda_hidden WHERE owner=? AND until>?", (owner, now))}
    from itertools import chain
    candidates = chain(_items(reminders, [], now, proactive=True),
                       _followups(store, owner, now) if followups else (),
                       _reviews(store, owner, work, now) if reviews else (),
                       _items([], work, now, proactive=True))
    for kind, ident, stamp, label, title in candidates:
        raw = repr((owner, kind, ident, stamp, local.date()))
        token = hashlib.sha256(raw.encode()).hexdigest()
        if token not in hidden:
            state["item"] = {"key": token, "kind": kind, "label": label, "title": title[:160]}
            if kind == "conversation":
                state["item"]["chat_id"] = ident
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
