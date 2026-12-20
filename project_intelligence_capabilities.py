"""Per-message source selection before history, retrieval or tool construction."""
import datetime as dt
import re
import threading

import local_agenda
import memory_commands

from chat import ChatError, Store
from focused_chat import focused_question, standalone_public
from generation import generation_options
from intelligence_budget import FULL, MINI, NANO, auto_enabled, configure, overview, preview_limits, dollars
from local_tools import calculate
from native_secrets import secret_prompt
from project_access import PROJECTS, MODELS, ProjectSession, shared_estimate

PROTECTED = re.compile(
    r"\b(?:my|mine|me|our|we|us|I|gmail|inbox|calendar|contacts?|emails?|password|credential|"
    r"secret|api[ _-]?key|access[ _-]?token|bearer|private|confidential|proprietary|salary|"
    r"bank|medical|patient|customer|client|repository|repo|attached|attachment|screen|"
    r"previous|remember|forget|history|above|earlier|continue|localhost|internal|address|passport|phone|invoice|ssn|pin|diagnosis|patient|account)\b|"
    r"[/~]Users/|/home/|@|https?://|[0-9][\d .()+-]{7,}\d|[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]",
    re.I)
CREDENTIAL = re.compile(r"sk-(?:proj-|admin-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[\w-]{16,}|"
                        r"github_pat_|-----BEGIN [\w ]*PRIVATE KEY|Bearer\s+[^\s]{12,}", re.I)
RICH = ("connector", "execute", "web", "browser", "images", "desktop", "extensions",
        "skills", "datasets", "code_projects", "analytics", "parallel", "assistant",
        "study", "research_plan", "research_domains", "speak")
PLAN_ONLY = ("execute", "web", "images", "parallel", "browser", "desktop", "code_projects")
REMINDER = re.compile(r"remind me in (\d{1,4}) (minutes?|hours?|days?) to (.{1,200})", re.I)


def local_kind(text):
    cleaned = text.strip().lower().rstrip("?!").replace("’", "'")
    if memory_commands.command(text):
        return "memory"
    if cleaned.rstrip(".") in ("my agenda", "show my agenda", "what's on my agenda", "what is on my agenda",
                                "what's on my agenda today", "what's next today", "plan my day", "today's agenda"):
        return "agenda"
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
            or re.search(r"\b(?:design|architecture|debug|proof|prove|analyse|analyze|optimi[sz]e|trade-?offs)\b", text, re.I)):
        return FULL
    if route == "free" and len(text) < 96 and re.fullmatch(
            r"(?:(?:can|could|would) you )?(?:please )?(?:define|what is|translate) [^?!.;]+[?!.]?", text, re.I
    ) and not re.search(r"\b(?:compare|and|then|why)\b", text, re.I):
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
    def ask_ai_pc(self, account_scope, text):
        """Independent scratch question. Never consume the composer, stored context or tools."""
        import asyncio
        import hashlib
        import pc_inference

        with self.guard:
            owner = self.owner
            if (not owner or self._private_view_chat or self._voice_context
                    or account_scope != hashlib.sha256(owner.encode()).hexdigest()):
                return {"error": "Open the AI PC panel from your current signed-in account."}
            if not isinstance(text, str) or CREDENTIAL.search(text):
                return {"error": "Remove credentials from the AI PC question."}
            if self._pc_request_active:
                return {"error": "An AI PC question is already running."}
            self._pc_request_active = True
            generation = self._project_keys.generation
        try:
            answer = asyncio.run(pc_inference.ask(text))
            with self.guard:
                if owner != self.owner or self._private_view_chat or generation != self._project_keys.generation:
                    return {"error": "The account or session changed. The response was discarded."}
                return {"value": answer}
        except ChatError as exc:
            return {"error": str(exc)}
        except Exception:
            return {"error": "The AI PC request could not finish."}
        finally:
            with self.guard:
                self._pc_request_active = False

    def intelligence_usage(self):
        def action():
            owner = self._require()
            return {**overview(self.store, owner), "connected": self._project_keys.status(owner)}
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
            self._project_keys.save(owner, route, secret)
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
                    + ("Auto sends standalone public questions, including in existing chats, through Free, which shares data for training. "
                       "Other eligible messages use Private credits. Check the destination above the composer before sending." if use_auto else
                       "Auto will keep using local commands and your ChatGPT plan.")):
                return False
            if owner != self.owner:
                raise ChatError("Account changed.")
            configure(self.store, owner, cents, expiry, use_auto)
            return True
        return self._action(action)

    def configure_next_steps(self, enabled, start, end, reviews=False, followups=False):
        return self._action(lambda: local_agenda.configure(self.store, self._require(), enabled, start, end, reviews, followups))

    def hide_next_step(self, key, mode):
        return self._action(lambda: local_agenda.hide(self.store, self._require(), key, mode))

    def _local_result(self, owner, text, kind, chat_id=None):
        if kind == "agenda":
            return local_agenda.agenda(self.store, owner)
        if kind == "memory":
            return memory_commands.run(self, owner, chat_id, text)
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
        raise ChatError("Local supports personal memory, my agenda, arithmetic, time, date, list reminders and ‘Remind me in 10 minutes to …’.")

    def _review_reminder(self, owner, chat_id, text, context):
        n, unit, title = REMINDER.fullmatch(text).groups()
        unit = unit.lower().rstrip("s") + "s"
        when = (dt.datetime.now().astimezone() + dt.timedelta(**{unit: int(n)})).astimezone()
        label = when.strftime("%d %b %H:%M %Z")
        if not self._confirm_native("Add local reminder?", f"{title}\n{label}\nAPRIL must be open."):
            raise ChatError("Reminder cancelled.")
        with self.guard:
            if self._exclusive_busy() or self._project_context(owner, chat_id) != context:
                raise ChatError("Session or chat changed. Check your reminder again.")
            self.store.add_reminder(owner, title, when.isoformat())
            return {"value": True, "local_result": "Reminder set for " + label}

    def intelligence_preview(self, chat_id, new_project, text, settings):
        """Local destination only. Never unlock, reserve, retrieve history or send."""
        # Draft updates must not reset errors or change the active chat.
        with self.guard:
            if self._exclusive_busy():
                return {"error": "Wait for the current action to finish."}
            if not isinstance(settings, dict) or not isinstance(new_project, str):
                return {"error": "Invalid message settings."}
            try:
                preview, _ = self._destination(self._require(), chat_id, new_project, text, dict(settings))
                return {"value": preview}
            except ChatError as exc:
                return {"error": str(exc)}

    def _destination(self, owner, chat_id, new_project, text, raw):
        route = raw.pop("intelligence", None)
        quality = raw.pop("api_model", "auto")
        if route not in ("free", "private", "local", "auto", "chatgpt") or not isinstance(text, str):
            raise ChatError("Invalid intelligence selection.")
        options = generation_options(raw)
        text = text.strip()
        if CREDENTIAL.search(text):
            raise ChatError("Remove credentials from your message. Use the native Keychain prompt for API keys.")
        selected = self.store if chat_id is None else self._chat_store(owner, chat_id)
        normal = selected is self.store and not self._voice_context
        materials = bool(self.pending_files or self.pending_workspace or any(options.get(k) for k in RICH))
        plain = normal and not materials and options.get("mode", "chat") == "chat"
        if route == "auto" and normal and memory_commands.command(text) and not plain:
            raise ChatError("Use a regular chat without tools or attachments to manage memory locally.")
        if route == "local" or (route == "auto" and plain and local_kind(text)):
            if not plain:
                raise ChatError("Use Local in a regular text chat without selected tools or attachments.")
            return {"route": "local"}, options
        in_project = bool(new_project)
        if normal and chat_id is not None:
            with selected.lock:
                in_project = in_project or bool(selected._require(owner, chat_id)["project"])
        if route == "auto":
            if (not normal or any(options.get(k) for k in PLAN_ONLY) or options.get("guided_auto")
                    or options.get("smart_web") or options.get("route_skills") or options.get("effort", "auto") != "auto"
                    or not options.get("auto_route") or not auto_enabled(self.store, owner)):
                route = "chatgpt"
            else:
                route = "free" if plain and not in_project and not PROTECTED.search(text) and standalone_public(text) else "private"
        if route == "chatgpt":
            return {"route": route}, options
        if not normal:
            raise ChatError("API projects are for standard saved chats only. Keep voice and vault chats on ChatGPT.")
        if route == "free" and (not plain or not text or len(text) > 2400 or PROTECTED.search(text)):
            raise ChatError("Free accepts one public text question up to 2,400 characters. Remove sensitive data and tools or choose Private.")
        if route == "private" and any(options.get(k) for k in PLAN_ONLY):
            raise ChatError("Use ChatGPT for web, desktop, browser, image generation, parallel work or local coding execution.")
        selected_model = pick_model(route, quality, text, options, materials)
        limits = preview_limits(self.store, owner)
        if not limits["active"]:
            raise ChatError("Confirm your API grant and renewal in Intelligence & Usage first.")
        estimate = None
        if route == "free":
            estimate = shared_estimate(selected_model, text)
            remaining = limits["remaining_tokens"][estimate["pool"]]
            if estimate["tokens"] > remaining or estimate["hold"] > limits["left"]:
                limits["warnings"].append("This request exceeds a safety limit. Reduce the message or review your route.")
        return {"route": route, "model": selected_model, "estimate": estimate,
                "focused": route == "private" and plain and not in_project and focused_question(text),
                "warnings": limits["warnings"], "left": limits["left"]}, options

    def _project_context(self, owner, chat_id):
        # The app must remain responsive during a system password prompt. Check
        # the session, conversation and selected materials again after it ends.
        if (self.owner != owner or self._voice_context or self._private_view_chat or
                self._private_closed or self._chat_busy(chat_id) or self._chat_store(owner, chat_id) is not self.store):
            raise ChatError("Account or chat changed. Check the draft again.")
        with self.store.lock:
            chat = tuple(self.store._require(owner, chat_id))
        return (self._project_keys.generation, chat, tuple(map(id, self.pending_files)), id(self.pending_workspace))

    def _send_intelligence(self, chat_id, text, model, settings):
        with self.guard:
            if self._exclusive_busy() or self._chat_busy(chat_id):
                raise ChatError("Wait for the current task to finish.")
            self.error = ""
            owner = self._require()
            raw = dict(settings)
            displayed = raw.pop("displayed_destination", None)
            destination, options = self._destination(owner, chat_id, "", text, raw)
            route = destination["route"]
            # Send is the approval. Never silently switch a displayed Free
            # message to Private credits (or the reverse) after an edit.
            if (route in PROJECTS or displayed is not None) and displayed != [route, destination.get("model")]:
                raise ChatError("The destination changed. Check the label above your message and send again.")
            text = text.strip()
            if route == "local":
                kind = local_kind(text)
                if kind != "add":
                    return {"value": True, "local_result": self._local_result(owner, text, kind, chat_id)}
            if route == "chatgpt":
                return self._start(chat_id, text, model, raw)
            context = self._project_context(owner, chat_id)
            if route != "local":
                self._project_wait = route
        if route == "local":
            return self._review_reminder(owner, chat_id, text, context)
        try:
            project = ProjectSession(self.store, self._project_keys, owner, route, destination["model"],
                                     lambda: self.owner, text if route == "free" else None)
        except BaseException:
            with self.guard:
                self._project_wait = ""
            raise
        with self.guard:
            self._project_wait = ""
            if self._project_context(owner, chat_id) != context:
                raise ChatError("Session locked or chat changed. Check your draft and send again.")
            if route == "free":
                return self._shared_text_turn(owner, chat_id, text, project)
            project.focused = destination["focused"]
            # One bounded API turn. Never auto-resume or expand tool selection.
            for key in ("long_session", "auto_continue", "guided_auto", "smart_web", "route_skills"):
                options.pop(key, None)
            options["effort"] = "auto"
            return self._start(chat_id, text, project.model, options, _project=project)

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
