"""Per-message source selection before history, retrieval or tool construction."""
import datetime as dt
import re
import threading

from chat import ChatError, Store
from generation import generation_options
from intelligence_budget import FULL, MINI, NANO, configure, overview, dollars
from local_tools import calculate
from native_secrets import secret_prompt
from project_access import PROJECTS, MODELS, ProjectSession, read_key, save_key

PROTECTED = re.compile(
    r"\b(?:my|mine|me|our|we|us|I|gmail|inbox|calendar|contacts?|emails?|password|credential|"
    r"secret|api[ _-]?key|access[ _-]?token|bearer|private|confidential|proprietary|salary|"
    r"bank|medical|patient|customer|client|repository|repo|attached|attachment|screen|"
    r"previous|remember|history|above|earlier|continue|localhost|internal)\b|"
    r"[/~]Users/|/home/|@|https?://|[0-9][\d .()+-]{7,}\d|[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]",
    re.I)
CREDENTIAL = re.compile(r"sk-(?:proj-|admin-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[\w-]{16,}|"
                        r"github_pat_|-----BEGIN [\w ]*PRIVATE KEY|Bearer\s+[^\s]{12,}", re.I)
PUBLIC = re.compile(r"^(?:what (?:is|are|does)|explain|define|how (?:does|do|many)|"
                    r"why (?:is|are|do)|compare|who (?:is|was)|translate|give an example of)\b", re.I)
RICH = ("connector", "execute", "web", "browser", "images", "desktop", "extensions",
        "skills", "datasets", "code_projects", "analytics", "parallel", "assistant",
        "study", "research_plan", "research_domains", "speak")
PLAN_ONLY = ("execute", "web", "images", "parallel", "browser", "desktop", "code_projects")
REMINDER = re.compile(r"remind me in (\d{1,4}) (minutes?|hours?|days?) to (.{1,200})", re.I)


def local_kind(text):
    cleaned = text.strip().lower().rstrip("?")
    if cleaned in ("time", "what time is it", "current time"):
        return "time"
    if cleaned in ("date", "today's date", "what is today's date", "what day is it"):
        return "date"
    if cleaned in ("list reminders", "show my reminders", "my reminders"):
        return "reminders"
    if REMINDER.fullmatch(text):
        return "add"
    if re.fullmatch(r"(?:calculate\s+)?[-+()*/%.\d ]{1,256}", cleaned) and re.search(r"\d", cleaned):
        return "math"
    return None


def pick_model(route, quality, text, options, materials):
    if quality in MODELS:
        return MODELS[quality]
    if quality != "auto":
        raise ChatError("Choose an available API model.")
    if (len(text) > 800 or materials or options.get("mode") in ("code", "work", "research")
            or re.search(r"\b(?:design|architecture|debug|proof|prove|compare|analyse|analyze|algorithm)\b", text, re.I)):
        return FULL
    if route == "free" and len(text) < 96 and re.match(r"^(define|what is|translate)\b", text, re.I):
        return NANO
    return MINI


def mark_turn(store, owner, chat_id, mid, project):
    with store.lock, store.db as db:
        db.execute("""CREATE TABLE IF NOT EXISTS intel_turns(
            mid INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
            owner TEXT, chat_id TEXT, route TEXT, model TEXT, turn TEXT)""")
        db.execute("CREATE INDEX IF NOT EXISTS intel_chat ON intel_turns(owner,chat_id)")
        db.execute("INSERT INTO intel_turns VALUES (?,?,?,?,?,?)",
                   (mid, owner, chat_id, project.route, project.model, project.turn))


def turn_labels(store, owner, chat_id):
    with store.lock:
        db = store.db
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='intel_turns'").fetchone():
            return {}
        rows = db.execute("""SELECT t.mid, t.route, t.model, COUNT(r.id) AS calls,
                    COALESCE(SUM(r.cost),0) AS cost, COALESCE(SUM(r.input+r.output),0) AS tokens,
                    COALESCE(SUM(r.held),0) AS held
                FROM intel_turns t LEFT JOIN intel_requests r ON t.owner=r.owner AND t.turn=r.turn
                WHERE t.owner=? AND t.chat_id=? GROUP BY t.mid""", (owner, chat_id))
        return {r["mid"]: {"route": r["route"], "model": r["model"], "calls": r["calls"],
                "cost": dollars(r["cost"]), "tokens": r["tokens"], "held": bool(r["held"])} for r in rows}


class ProjectIntelligenceMixin:
    def intelligence_usage(self):
        def action():
            owner = self._require()
            return {**overview(self.store, owner), "connected": {
                r: bool(read_key(self.connections.backend, owner, r)) for r in PROJECTS}}
        return self._action(action, allow_during_work=True)

    def intelligence_key(self, route, remove=False):
        def action():
            owner = self._require()
            if route not in PROJECTS or type(remove) is not bool:
                raise ChatError("Choose an APRIL API project.")
            name = PROJECTS[route]
            if remove:
                if not self._confirm_native("Remove " + name + " key?",
                                            "Remove this account’s local Keychain entry. The provider key remains active."):
                    return False
                secret = None
            else:
                secret = secret_prompt("Connect " + name,
                    "Paste the " + name + "-MAC project key. Check the project name in the API dashboard. "
                    + ("Only use a project opted into input and output sharing." if route == "free" else
                       "Make sure this project is excluded from voluntary sharing.") +
                    " APRIL cannot inspect the project’s sharing settings.", "Save to Keychain")
                if not secret:
                    return False
                secret = secret.strip()
            if self.owner != owner:
                raise ChatError("Account changed. Reopen Intelligence & Usage.")
            save_key(self.connections.backend, owner, route, secret)
            return True
        return self._action(action)

    def intelligence_budget(self, cents, expiry, use_auto):
        def action():
            owner = self._require()
            if type(cents) is not int or type(use_auto) is not bool or not isinstance(expiry, str):
                raise ChatError("Invalid API budget.")
            if not self._confirm_native("Confirm local API limits?",
                    f"Allow up to 90% of ${cents/100:.2f} through the start of {expiry} UTC. "
                    "This Mac estimates usage. Other apps, non-eligible calls and provider charges may differ. "
                    + ("Auto can propose Free or Private. Each API turn requires confirmation." if use_auto else
                       "Auto will keep using local commands and your ChatGPT plan.")):
                return False
            if owner != self.owner:
                raise ChatError("Account changed.")
            configure(self.store, owner, cents, expiry, use_auto)
            return True
        return self._action(action)

    def _local_result(self, owner, text, kind):
        now = dt.datetime.now().astimezone()
        if kind == "date":
            return now.strftime("%A, %d %B %Y")
        if kind == "time":
            return now.strftime("%H:%M %Z")
        if kind == "math":
            return str(calculate(re.sub(r"^calculate\s+", "", text, flags=re.I).rstrip("?")))
        if kind == "reminders":
            return "\n".join(dt.datetime.fromtimestamp(r["due"]).strftime("%d %b %H:%M") + " · " + r["title"]
                             for r in self.store.reminders(owner) if not r["done"]) or "No pending reminders."
        if kind == "add":
            n, unit, title = REMINDER.fullmatch(text).groups()
            unit = unit.lower().rstrip("s") + "s"
            when = (now + dt.timedelta(**{unit: int(n)})).astimezone()
            label = when.strftime("%d %b %H:%M %Z")
            if not self._confirm_native("Add local reminder?", f"{title}\n{label}\nAPRIL must be open."):
                raise ChatError("Reminder cancelled.")
            if owner != self.owner:
                raise ChatError("Account changed.")
            self.store.add_reminder(owner, title, when.isoformat())
            return "Reminder set for " + label
        raise ChatError("Local supports arithmetic, time, date, list reminders and ‘Remind me in 10 minutes to …’.")

    def _choose_intelligence(self, chat_id, text, model, raw):
        owner = self._require()
        raw = dict(raw)
        route = raw.pop("intelligence")
        quality = raw.pop("api_model", "auto")
        if route not in ("free", "private", "local", "auto", "chatgpt") or not isinstance(text, str):
            raise ChatError("Invalid intelligence selection.")
        options = generation_options(raw)
        text = text.strip()
        if CREDENTIAL.search(text):
            raise ChatError("Remove credentials from your message. Use the native Keychain prompt for API keys.")
        selected = self._chat_store(owner, chat_id)
        normal = selected is self.store and not self._voice_context
        materials = bool(self.pending_files or self.pending_workspace or any(options.get(k) for k in RICH))
        plain = normal and not materials and options.get("mode", "chat") == "chat"
        kind = local_kind(text)
        if route == "local" or (route == "auto" and plain and kind):
            if not plain:
                raise ChatError("Use Local in a regular text chat without selected tools or attachments.")
            return {"value": True, "local_result": self._local_result(owner, text, kind)}
        if route == "auto":
            if (not normal or any(options.get(k) for k in PLAN_ONLY) or options.get("guided_auto")
                    or options.get("smart_web") or options.get("route_skills") or options.get("effort", "auto") != "auto"
                    or not options.get("auto_route") or not overview(self.store, owner)["auto"]):
                route = "chatgpt"
            else:
                with selected.lock:
                    project = selected._require(owner, chat_id)["project"]
                    fresh = not project and not selected.messages(owner, chat_id)
                route = ("free" if plain and fresh and PUBLIC.match(text) and len(text) <= 1200
                         and not PROTECTED.search(text) else "private")
        if route == "chatgpt":
            return self._start(chat_id, text, model, raw)
        if not normal:
            raise ChatError("API projects are for standard saved chats only. Keep voice and vault chats on ChatGPT.")
        if route == "free" and (not plain or not text or len(text) > 2400 or PROTECTED.search(text)):
            raise ChatError("Free accepts one public text question up to 2,400 characters. Remove sensitive data and tools or choose Private.")
        if route == "private" and any(options.get(k) for k in PLAN_ONLY):
            raise ChatError("Use ChatGPT for web, desktop, browser, image generation, parallel work or local coding execution.")
        selected_model = pick_model(route, quality, text, options, materials)
        if not read_key(self.connections.backend, owner, route):
            raise ChatError("Connect " + PROJECTS[route] + " in Intelligence & Usage.")
        limits = overview(self.store, owner)
        if not limits["active"]:
            raise ChatError("Confirm your API grant and renewal in Intelligence & Usage first.")
        if route == "free":
            question = ("OpenAI may use this text and its reply for training. Share only public material you can authorise. "
                        "No history, tools or memory. Non-eligible requests may cost credits.\n\n" + text)
        else:
            question = ("This uses API credits. Includes this chat, relevant memory and selected files and tools. "
                        "Up to 12 Responses API requests. No automatic continuations or hosted web search. "
                        f"Estimated API budget left on this Mac: ${limits['left']:.2f}.")
        if limits["warnings"]:
            question = " ".join(limits["warnings"]) + "\n\n" + question
        if not self._confirm_native("Send via " + PROJECTS[route] + " · " + selected_model + "?", question):
            raise ChatError("Cancelled. Nothing was sent.")
        if owner != self.owner or self._chat_busy(chat_id):
            raise ChatError("Account or chat changed. Review again.")
        project = ProjectSession(self.store, self.connections.backend, owner, route, selected_model,
                                 lambda: self.owner, text if route == "free" else None)
        if route == "free":
            return self._shared_text_turn(owner, chat_id, text, project)
        # The user approved one bounded key-backed task. Never let extra
        # model-based features, auto-resume or automatic tool selection expand it.
        for key in ("long_session", "auto_continue", "guided_auto", "smart_web", "route_skills"):
            options.pop(key, None)
        options["effort"] = "auto"
        return self._start(chat_id, text, selected_model, options, _project=project)

    def _shared_text_turn(self, owner, chat_id, text, project):
        # No WorkspaceStore.begin_turn: it performs retrieval and memory extraction.
        options = {"mode": "chat", "_project": project}
        running = self.tasks.start(owner, chat_id, options)
        running.accepting_input = False
        running.saved_chat = True
        mid = run_id = None
        ledger = self._ledger_for(self.store)
        try:
            mid, _ = Store.start(self.store, owner, chat_id, text, isolated=True)
            mark_turn(self.store, owner, chat_id, mid, project)
            run_id = ledger.begin(owner, chat_id, None)
            options.update(_run_id=run_id, _task_state=running)
            self.busy = True
            threading.Thread(target=self._worker, args=(self.store, owner, chat_id, mid, project.model,
                             [{"role": "user", "content": text}], options), daemon=True).start()
            return {"value": True}
        except Exception:
            self.tasks.finish(running, "failed", "Could not start Free.")
            self.busy = bool(self.tasks.active())
            if mid is not None:
                self.store.save(owner, chat_id, mid, "", "failed")
            if run_id:
                ledger.finish(owner, run_id, "failed")
            raise
