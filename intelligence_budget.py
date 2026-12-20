"""Per-owner local estimates. All reservations commit before any network call.

A request with no trustworthy final usage keeps its reservation, including on
cancellation or a crash. No request bodies, credentials or provider IDs here.
"""
import datetime as dt
import time
import uuid

from chat import ChatError


# Standard USD per million tokens, represented in nanodollars per token.
# https://developers.openai.com/api/docs/models/gpt-5.4[-mini|-nano]
# Snapshots from the shared-traffic eligibility list, reviewed 2026-12-15.
NANO = "gpt-5.4-nano-2026-03-17"
MINI = "gpt-5.4-mini-2026-03-17"
FULL = "gpt-5.4-2026-03-05"
PRICES = {NANO: (200, 1250), MINI: (750, 4500), FULL: (2500, 15000)}
CAPS = {"light": 2_250_000, "advanced": 225_000}
CENT = 10_000_000
DAY = 86400


def dollars(value):
    return round(value / (100 * CENT), 6)


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS intel_config(
        owner TEXT PRIMARY KEY, cycle_start INTEGER, expires INTEGER,
        grant_cents INTEGER, use_auto INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS intel_requests(
        id TEXT PRIMARY KEY, owner TEXT, started INTEGER, turn TEXT,
        route TEXT, model TEXT, pool TEXT, input INTEGER, output INTEGER,
        reasoning INTEGER, cost INTEGER, held INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS intel_time ON intel_requests(owner,started)")
    db.execute("CREATE INDEX IF NOT EXISTS intel_by_turn ON intel_requests(owner,turn)")


def _config(db, owner):
    row = db.execute("SELECT * FROM intel_config WHERE owner=?", (owner,)).fetchone()
    return dict(row) if row else None


def _configured(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='intel_config'").fetchone()


def auto_enabled(store, owner):
    """Read the Auto preference without creating tables during UI polling."""
    if not owner:
        return False
    with store.lock:
        db = store.db
        if not _configured(db):
            return False
        cfg = _config(db, owner)
        return bool(cfg and cfg["use_auto"])


def configure(store, owner, cents, expiry, use_auto, now=None):
    now = int(time.time() if now is None else now)
    try:
        end = int(dt.datetime.strptime(expiry, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp())
    except (ValueError, TypeError, OverflowError):
        raise ChatError("Choose the next credit renewal date.") from None
    if not now < end <= now + 32 * DAY or type(cents) is not int or not 1 <= cents <= 10_000 or type(use_auto) is not bool:
        raise ChatError("Enter a grant of $0.01–$100 and a renewal date in the next 32 days.")
    with store.lock, store.db as db:
        _schema(db)
        db.execute("UPDATE intel_config SET owner=owner WHERE owner=?", (owner,))
        old = _config(db, owner)
        # Editing the allowance, date or Auto preference never restores spent funds.
        start = old["cycle_start"] if old and old["expires"] > now else now
        db.execute("INSERT OR REPLACE INTO intel_config VALUES (?,?,?,?,?)",
                   (owner, start, end, cents, int(use_auto)))


def _snapshot(db, owner, now):
    cfg = _config(db, owner)
    day = now // DAY * DAY
    start = cfg["cycle_start"] if cfg else day
    valid = bool(cfg and start <= now < cfg["expires"])
    limit = cfg["grant_cents"] * CENT * 9 // 10 if cfg else 0
    daily = {name: 0 for name in CAPS}
    for row in db.execute("""SELECT pool, SUM(input+output) AS tokens FROM intel_requests
                            WHERE owner=? AND started>=? GROUP BY pool""", (owner, day)):
        if row["pool"] in CAPS:
            daily[row["pool"]] += row["tokens"]
    spent = db.execute("""SELECT COALESCE(SUM(cost),0) FROM intel_requests
                          WHERE owner=? AND started>=?""", (owner, start)).fetchone()[0]
    return cfg, valid, daily, spent, limit


def _limits(valid, daily, spent, limit):
    warnings = []
    for name, used in daily.items():
        if used * 5 >= CAPS[name] * 4:
            warnings.append(("Mini + Nano" if name == "light" else "Advanced") + " is near its daily limit.")
    if limit and spent * 5 >= limit * 4:
        warnings.append("At least 80% of this Mac’s credit budget is reserved or spent.")
    return {"active": valid, "warnings": warnings,
            "left": dollars(max(0, limit - spent)) if valid else 0}


def preview_limits(store, owner):
    """Draft previews do not create tables, reserve funds or load past activity."""
    with store.lock:
        if not _configured(store.db):
            return {"active": False}
        _, valid, daily, spent, limit = _snapshot(store.db, owner, int(time.time()))
        return {**_limits(valid, daily, spent, limit),
                "remaining_tokens": {key: max(0, CAPS[key] - consumed) for key, consumed in daily.items()}}


def overview(store, owner, now=None):
    now = int(time.time() if now is None else now)
    with store.lock, store.db as db:
        _schema(db)
        cfg, valid, daily, spent, limit = _snapshot(db, owner, now)
        since = cfg["cycle_start"] if cfg else now // DAY * DAY
        rows = [dict(row) for row in db.execute("""SELECT route,model,COUNT(*) AS calls,
                SUM(input) AS input,SUM(output) AS output,SUM(reasoning) AS reasoning,
                SUM(held) AS held,SUM(cost) AS cost FROM intel_requests WHERE owner=? AND
                started>=? GROUP BY route,model""", (owner, since))]
        recent = [dict(row) for row in db.execute("""SELECT turn,route,model,MAX(started) AS at,
                COUNT(*) AS calls,SUM(input+output) AS tokens,SUM(cost) AS cost,SUM(held) AS held
                FROM intel_requests WHERE owner=? AND started>=? GROUP BY turn,route,model
                ORDER BY at DESC,rowid DESC LIMIT 12""", (owner, since))]
        # Long-context rates are per request. A hold is never a saving.
        calls = db.execute("""SELECT route,model,input,output,cost,held FROM intel_requests
            WHERE owner=? AND started>=?""", (owner, since))
        free_value = paid = exposure = 0
        for item in calls:
            if item["route"] == "free":
                amount = _cost(item["model"], item["input"], item["output"])
                exposure += amount
                if not item["held"]:
                    free_value += amount
            elif not item["held"]:
                paid += item["cost"]
        for row in rows + recent:
            row.pop("turn", None)
            row["cost"] = dollars(row["cost"])
    return {"if_billed": dollars(exposure), "eligible_value": dollars(free_value),
            "settled_private": dollars(paid), "pending_private": dollars(max(0, spent - paid)),
            **_limits(valid, daily, spent, limit), "grant": cfg["grant_cents"] if cfg else 0,
            "expires": cfg["expires"] if cfg else 0, "auto": bool(cfg and cfg["use_auto"]),
            "cap": dollars(limit), "spent": dollars(spent),
            "pools": {k: {"used": daily[k], "limit": n} for k, n in CAPS.items()},
            "reset": now // DAY * DAY + DAY, "models": rows, "recent": recent}


def _cost(model, incoming, outgoing):
    rate_in, rate_out = PRICES[model]
    if model == FULL and incoming > 272_000:
        rate_in *= 2
        rate_out = rate_out * 3 // 2
    return incoming * rate_in + outgoing * rate_out


def reserve(store, owner, turn, route, model, input_bound, output_bound, now=None):
    if model not in PRICES or route not in ("free", "private"):
        raise ChatError("Unsupported API route.")
    pool = ("advanced" if model == FULL else "light") if route == "free" else ""
    if any(type(n) is not int or n <= 0 for n in (input_bound, output_bound)):
        raise ChatError("Invalid API request size.")
    hold = _cost(model, input_bound, output_bound)
    ident = uuid.uuid4().hex
    with store.lock, store.db as db:
        _schema(db)
        # Acquire the SQLite write lock before summing, also across processes.
        db.execute("UPDATE intel_config SET owner=owner WHERE owner=?", (owner,))
        now = int(time.time() if now is None else now)
        cfg, valid, daily, spent, limit = _snapshot(db, owner, now)
        if not valid:
            raise ChatError("Confirm your API grant and renewal in Intelligence & Usage first.")
        if pool and daily[pool] + input_bound + output_bound > CAPS[pool]:
            raise ChatError("Daily Free safety limit reached. Wait for midnight UTC or choose another route.")
        if spent + hold > limit:
            raise ChatError("API credit safety limit reached. Review Intelligence & Usage.")
        db.execute("INSERT INTO intel_requests VALUES (?,?,?,?,?,?,?,?,?,?,?,1)",
                   (ident, owner, now, turn, route, model, pool, input_bound, output_bound, 0, hold))
    return ident


def settle(store, owner, ident, usage):
    if not isinstance(usage, dict):
        return False
    details = usage.get("output_tokens_details") or {}
    reasoning = details.get("reasoning_tokens", 0) if isinstance(details, dict) else 0
    incoming, outgoing = usage.get("input_tokens"), usage.get("output_tokens")
    if (any(type(n) is not int or not 0 <= n <= 10_000_000 for n in (incoming, outgoing, reasoning))
            or incoming < 1 or reasoning > outgoing):
        return False
    with store.lock, store.db as db:
        row = db.execute("SELECT * FROM intel_requests WHERE owner=? AND id=? AND held=1",
                         (owner, ident)).fetchone()
        if not row:
            return False
        # Reasoning tokens are already part of output_tokens. Ignore cache discounts
        # for a conservative local estimate. The dashboard is authoritative.
        cost = 0 if row["pool"] else _cost(row["model"], incoming, outgoing)
        return bool(db.execute("""UPDATE intel_requests SET input=?,output=?,reasoning=?,cost=?,held=0
                   WHERE owner=? AND id=? AND held=1""",
                   (incoming, outgoing, reasoning, cost, owner, ident)).rowcount)
