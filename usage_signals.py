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
