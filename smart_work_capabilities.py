"""Opt-in Auto assistance and account-scoped local usage counters."""
import re
import sqlite3
import time

from chat import ChatError
from connections import PROVIDERS
from turn_assistance import suggestions

_DAY = 86400
_NO_EXTRA = re.compile(
    r"\b(?:no|not|without|never|skip|avoid|stop|disable|exclude|only|private|offline|"
    r"don['’]?t|cannot|can['’]?t|mustn['’]?t|local[ -]only)\b|വേണ്ട|வேண்டாம்|मत खोज", re.I)
_BROWSER = re.compile(r"\b(?:open|inspect|visit|navigate to|browse|interact with)\s+"
                      r"(?:(?:this|a|the|my)\s+)?(?:https://|webpage\b|website\b|browser\b|page\b)", re.I)
_IMAGE = re.compile(r"\b(?:create|generate|draw|design|edit|render)\s+(?:[\w-]+\s+){0,4}"
                    r"(?:image|picture|illustration|logo|poster|photo)\b", re.I)
_RUN = re.compile(r"\b(?:execute|run)\s+(?:(?:the|my|this|local|unit|all)\s+){0,3}"
                  r"(?:tests?|code|script|build|pytest|python)\b", re.I)


def proposed_tools(text, options, connected):
    """Return candidates, never permissions. Only inspect this turn's typed request."""
    if not text or len(text) > 16000 or _NO_EXTRA.search(text):
        return {}
    hint = suggestions(text)
    result = {}
    if hint["web"] and not (options.get("web") or options.get("smart_web") or hint["apps"]):
        result["web"] = True
    if not options.get("connector") and len(hint["apps"]) == 1:
        app = hint["apps"][0]
        if connected.get(app) and app in PROVIDERS:
            result["connector"] = app
    for key, match in (("browser", _BROWSER), ("images", _IMAGE), ("execute", _RUN)):
        if not options.get(key) and match.search(text):
            result[key] = True
    if options.get("code_projects"):
        result.pop("execute", None)
    return result


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS model_usage_daily(
        owner TEXT, day INTEGER, model TEXT, rounds INTEGER, measured INTEGER,
        tokens_in INTEGER, tokens_out INTEGER, PRIMARY KEY(owner,day,model))""")
    db.execute("""CREATE TABLE IF NOT EXISTS local_usage_settings(
        owner TEXT PRIMARY KEY, budget INTEGER, remaining INTEGER, reset INTEGER, recorded INTEGER)""")


def record_usage(store, owner, model, usage, now=None):
    """Count completed saved-chat model rounds even when token fields are absent."""
    day = int(time.time() if now is None else now) // _DAY
    values = [usage.get(k) if isinstance(usage, dict) else None for k in ("input_tokens", "output_tokens")]
    measured = all(type(v) is int and 0 <= v <= 1_000_000_000 for v in values)
    try:
        with store.lock, store.db:
            _schema(store.db)
            store.db.execute("DELETE FROM model_usage_daily WHERE owner=? AND day<?", (owner, day-29))
            store.db.execute("""INSERT INTO model_usage_daily VALUES(?,?,?,1,?,?,?)
                ON CONFLICT(owner,day,model) DO UPDATE SET rounds=rounds+1,
                measured=measured+excluded.measured, tokens_in=tokens_in+excluded.tokens_in,
                tokens_out=tokens_out+excluded.tokens_out""",
                (owner, day, model, int(measured), *(values if measured else [0, 0])))
    except sqlite3.Error:
        # A reporting failure must never retry a completed model request.
        return


def overview(store, owner, settings=None, now=None):
    now = int(time.time() if now is None else now)
    day = now // _DAY
    with store.lock, store.db:
        db = store.db
        _schema(db)
        if settings is not None:
            if not isinstance(settings, dict) or set(settings) != {"budget", "remaining", "reset"}:
                raise ChatError("Review the usage settings.")
            budget, remaining, reset = (settings[k] for k in ("budget", "remaining", "reset"))
            if type(budget) is not int or not 0 <= budget <= 1_000_000_000:
                raise ChatError("Choose a daily token target between 0 and 1 billion.")
            if remaining is not None or reset is not None:
                if (type(remaining) is not int or not 0 <= remaining <= 100
                        or type(reset) is not int or not now < reset <= now + 366*_DAY):
                    raise ChatError("Enter a remaining percentage and a future reset time within a year.")
            previous = db.execute("SELECT remaining, reset, recorded FROM local_usage_settings WHERE owner=?", (owner,)).fetchone()
            recorded = previous[2] if previous and tuple(previous)[:2] == (remaining, reset) else now
            db.execute("INSERT OR REPLACE INTO local_usage_settings VALUES(?,?,?,?,?)",
                       (owner, budget, remaining, reset, recorded))
        db.execute("DELETE FROM model_usage_daily WHERE owner=? AND day<?", (owner, day-29))
        db.execute("""UPDATE local_usage_settings SET remaining=NULL, reset=NULL, recorded=NULL
                   WHERE owner=? AND reset<=?""", (owner, now))
        config = db.execute("SELECT budget, remaining, reset, recorded FROM local_usage_settings WHERE owner=?",
                            (owner,)).fetchone()
        budget, remaining, reset, recorded = tuple(config) if config else (0, None, None, None)
        rows = db.execute("""SELECT day, model, rounds, measured, tokens_in, tokens_out FROM model_usage_daily
                          WHERE owner=? AND day BETWEEN ? AND ? ORDER BY day DESC, model""", (owner, day-29, day)).fetchall()
    periods = []
    for days in (1, 7, 30):
        current = [r for r in rows if r[0] > day-days]
        periods.append(dict(days=days, rounds=sum(r[2] for r in current), measured=sum(r[3] for r in current),
                            input=sum(r[4] for r in current), output=sum(r[5] for r in current)))
    today = periods[0]
    return dict(periods=periods, budget=budget, left=max(0, budget-today["input"]-today["output"]) if budget else None,
                reset_at=(day+1)*_DAY, models=[dict(model=r[1], rounds=r[2], tokens=r[4]+r[5]) for r in rows if r[0]==day],
                snapshot=dict(remaining=remaining, reset=reset, recorded=recorded) if reset else None)


class SmartWorkMixin:
    def set_model_pair(self, everyday, complex_model):
        from model_routing import configure
        return self._action(lambda: configure(self.store, self._require(), self.models,
                            everyday, complex_model, self._confirm_native, self._require))

    def _guided_default(self):
        if not self.owner:
            return False
        with self.store.lock:
            db=self.store.db
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='guided_defaults'").fetchone():
                return False
            return bool(db.execute("SELECT 1 FROM guided_defaults WHERE owner=?",(self.owner,)).fetchone())

    def set_guided_default(self, enabled):
        def action():
            owner=self._require()
            if type(enabled) is not bool:
                raise ChatError("Choose whether to use Guided Auto by default.")
            if enabled and not self._confirm_native("Use Guided Auto in saved conversations?",
                    "When you open a regular chat in Auto, APRIL can adjust reasoning through High during "
                    "a task. Higher levels can use more plan allowance. Manual settings still apply. "
                    "Each new request requires separate approval before adding any suggested tools or apps."):
                return False
            if self._require()!=owner:
                return False
            with self.store.lock, self.store.db:
                self.store.db.execute("CREATE TABLE IF NOT EXISTS guided_defaults(owner TEXT PRIMARY KEY)")
                if enabled:
                    self.store.db.execute("INSERT OR IGNORE INTO guided_defaults VALUES(?)",(owner,))
                else:
                    self.store.db.execute("DELETE FROM guided_defaults WHERE owner=?",(owner,))
            return True
        return self._action(action)

    def usage_overview(self, settings=None):
        from usage_signals import latest, recent_rates
        def read():
            owner = self._require()
            return {**overview(self.store,owner,settings), "signals":latest(self.store,owner),
                    "rates":recent_rates(self.store,owner)}
        return self._action(read)

    def _guided_request(self, owner, text, options):
        from connections import turn_subset
        extra = proposed_tools(text, options, self.connection_state)
        # Multi-app hints use the current typed message only. Never silently
        # fall back to "all", or select a partial set if one account is missing.
        if not options.get("connector") and text and len(text)<=16000 and not _NO_EXTRA.search(text):
            names = sorted(set(suggestions(text)["apps"]))
            if len(names)>1 and all(self.connection_state.get(p) for p in names):
                proposal = "apps:"+",".join(names)
                if turn_subset(proposal):
                    extra["connector"] = proposal
        selection=extra.get("connector","")
        apps=turn_subset(selection) or ((selection,) if selection else ())
        def identities():
            return tuple((self.connections.get(owner,p) or {}).get("connection_id") for p in apps)
        initial=identities()
        if extra.get("browser") and (not self.browser or self.browser.owner != owner):
            extra.pop("browser")
        if extra.get("execute") and not self.execution.status()["enabled"]:
            extra.pop("execute")
        if extra.get("images") and not self.images.connected(owner):
            extra.pop("images")
        if extra:
            descriptions = {
                "web": "Search the public web using model-generated queries.",
                "connector": "Read from " + ", ".join(PROVIDERS[app] for app in apps) + " and share results with the model. Opted-in context may include earlier reads.",
                "images": "Use the separately connected image service. Its charges may apply.",
                "browser": "Use the enabled browser session. Page contents may reach the model.",
                "execute": "Allow restricted edits and commands in the selected local folder, including running tests.",
            }
            detail = "\n".join("• "+descriptions[key] for key in extra)
            if not self._confirm_native("Allow these tools for this request?",
                    detail + "\n\nThis includes follow-up steps of the same task. Existing action approvals still apply. "
                    "Cancel to keep your draft and select tools yourself.") or self._require() != owner:
                raise ChatError("Guided Auto cancelled. Your draft is still available.")
            if identities()!=initial or not all(self.connection_state.get(p) for p in apps):
                raise ChatError("A connection changed. Review the apps again before sending.")
        return {**options, **extra, "adaptive_effort": True}
