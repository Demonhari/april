"""Last observed request status by model. No inference of subscription balances."""
from email.utils import parsedate_to_datetime
import re
import sqlite3
import time


def report(options, event, retry=None):
    callback=options.get("_on_plan_signal")
    if not callable(callback):
        return
    if isinstance(event, dict):
        response=event.get("response")
        detail=response if isinstance(response,dict) else event
        error=detail.get("error")
        code=(error if isinstance(error,dict) else detail).get("code")
        if code=="subscription_sharing_usage_limit_exceeded":
            event="limit"
        elif code=="subscription_sharing_usage_unavailable":
            event="unavailable"
        else:
            return
    if event in ("limit","unavailable","rate_limited","completed"):
        callback(event, retry)


def retry_time(value,now):
    if not isinstance(value,str) or len(value)>96:
        return None
    try:
        target = (now+int(value) if re.fullmatch("[0-9]{1,8}",value)
                  else int(parsedate_to_datetime(value).timestamp()))
    except (ValueError,TypeError,OverflowError,OSError,IndexError):
        return None
    return target if now < target <= now+31*86400 else None


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS request_signals(
        owner TEXT, model TEXT, status TEXT, observed INTEGER, retry_at INTEGER,
        PRIMARY KEY(owner, model))""")


def observe(store, owner, model, event, retry, now=None):
    now=int(time.time() if now is None else now)
    if event not in ("limit","unavailable","rate_limited","completed"):
        return
    try:
        with store.lock,store.db:
            _schema(store.db)
            store.db.execute("DELETE FROM request_signals WHERE owner=? AND observed<?",(owner,now-30*86400))
            store.db.execute("INSERT OR REPLACE INTO request_signals VALUES(?,?,?,?,?)",
                             (owner,model,event,now,retry_time(retry,now) if event!="completed" else None))
    except sqlite3.Error:
        # Diagnostics must not trigger resubmission of a completed request.
        return


def latest(store, owner, now=None):
    now=int(time.time() if now is None else now)
    with store.lock,store.db:
        _schema(store.db)
        rows=store.db.execute("""SELECT model,status,observed,retry_at FROM request_signals
            WHERE owner=? AND observed>=? ORDER BY observed DESC,model LIMIT 12""",(owner,now-30*86400))
        return [dict(row) for row in rows]


# Public API rate windows and plan balances have different units and lifetimes.
# Keep only documented numeric fields. Never save response headers or error text.
_DURATION = re.compile(r"(?:(\d{1,2})d)?(?:(\d{1,3})h)?(?:(\d{1,5})m)?(?:(\d{1,7}(?:\.\d{1,3})?)s)?(?:(\d{1,8})ms)?")


def rate_windows(headers):
    windows = []
    for kind in ("tokens", "requests"):
        limit, left, reset = (headers.get(f"x-ratelimit-{field}-{kind}") for field in ("limit", "remaining", "reset"))
        if not all(isinstance(x, str) and re.fullmatch("[0-9]{1,13}", x) for x in (limit, left)):
            continue
        match = _DURATION.fullmatch(reset) if isinstance(reset, str) and 0 < len(reset) <= 48 else None
        if not match or not 0 <= int(left) <= int(limit) or int(limit) == 0:
            continue
        days, hours, minutes, seconds, ms = (float(x or 0) for x in match.groups())
        duration = days*86400 + hours*3600 + minutes*60 + seconds + ms/1000
        if 0 < duration <= 86400:
            import math
            windows.append((kind, int(limit), int(left), math.ceil(duration)))
    return windows


def _rate_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS observed_rate_windows(
        owner TEXT, model TEXT, kind TEXT, capacity INTEGER, remaining INTEGER,
        observed INTEGER, reset INTEGER, PRIMARY KEY(owner, model, kind))""")


def observe_rates(store, owner, model, windows, now=None):
    now = int(time.time() if now is None else now)
    try:
        with store.lock, store.db:
            db = store.db
            _rate_schema(db)
            db.execute("DELETE FROM observed_rate_windows WHERE owner=? AND (model=? OR reset<=?)",
                       (owner, model, now))
            db.executemany("INSERT INTO observed_rate_windows VALUES(?,?,?,?,?,?,?)",
                           [(owner, model, kind, limit, left, now, now+duration)
                            for kind, limit, left, duration in windows])
    except sqlite3.Error:
        # A local metrics issue must never fail or replay an inference.
        return


def recent_rates(store, owner, now=None):
    now = int(time.time() if now is None else now)
    with store.lock, store.db:
        db = store.db
        _rate_schema(db)
        db.execute("DELETE FROM observed_rate_windows WHERE owner=? AND reset<=?", (owner, now))
        return [dict(row) for row in db.execute("""SELECT model,kind,capacity,remaining,observed,reset
                FROM observed_rate_windows WHERE owner=? AND observed<=?
                ORDER BY observed DESC,model,kind LIMIT 24""", (owner, now))]


async def http_failure(response, options):
    """Read the bounded envelope once for usage signals and caller-side error handling."""
    code = None
    payload = None
    try:
        data = bytearray()
        async for block in response.aiter_bytes():
            if len(data) + len(block) > 8192:
                break
            data.extend(block)
        else:
            import json
            payload = json.loads(data)
            if isinstance(payload, dict):
                detail = payload.get("error", payload)
                if isinstance(detail, dict):
                    code = detail.get("code")
    except (ValueError, UnicodeError, RecursionError):
        pass
    retry = response.headers.get("retry-after")
    if response.status_code == 429:
        report(options, "limit" if code == "subscription_sharing_usage_limit_exceeded" else "rate_limited", retry)
    elif code == "subscription_sharing_usage_unavailable":
        report(options, "unavailable", retry)
    return payload
