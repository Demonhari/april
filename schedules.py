"""Explicit recurring read-only work, with a user-installed macOS LaunchAgent."""
import hashlib
import json
import math
import os
import plistlib
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, time as wall_time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pathlib import Path

LABEL = "local.april.chat.scheduled-work"


class ScheduleError(RuntimeError):
    pass


def _owner(value):
    if not isinstance(value, str) or not value or len(value) > 512 or "\0" in value:
        raise ScheduleError("Sign in first.")
    return value


def _now(value=None):
    value = time.time() if value is None else value
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ScheduleError("The scheduled task time is invalid.")
    return value


def _providers(value):
    from connections import PROVIDERS
    if (not isinstance(value, (list, tuple)) or len(value) > len(PROVIDERS)
            or any(not isinstance(p, str) or p not in PROVIDERS for p in value)
            or len(set(value)) != len(value)):
        raise ScheduleError("Invalid scheduled app permissions.")
    return list(value)


def validate_schedule(owner, title, prompt, model, providers, web, when, interval_seconds=0):
    """Normalize a reviewable request without writing or scheduling anything."""
    _owner(owner)
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 160 or "\0" in title:
        raise ScheduleError("Enter a task title of at most 160 characters.")
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 16000 or "\0" in prompt:
        raise ScheduleError("Enter task instructions of at most 16,000 characters.")
    if (not isinstance(model, str) or not model or len(model) > 160
            or any(ord(c) < 33 for c in model)):
        raise ScheduleError("Choose an available model.")
    providers = _providers(providers)
    if not isinstance(web, bool):
        raise ScheduleError("Invalid scheduled web permission.")
    if type(interval_seconds) is not int or interval_seconds != 0 and not 300 <= interval_seconds <= 366*86400:
        raise ScheduleError("Choose a one-time task or an interval of at least five minutes.")
    try:
        if not isinstance(when, str) or len(when) > 100:
            raise ValueError()
        parsed = datetime.fromisoformat(when.removesuffix("Z")+"+00:00" if when.endswith("Z") else when)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError()
        due, now = parsed.timestamp(), time.time()
        if not math.isfinite(due) or not now-60 <= due <= now+366*86400:
            raise ValueError()
    except (ValueError, TypeError, OverflowError, OSError):
        raise ScheduleError("Choose a future time within one year, including its timezone.") from None
    return {"owner": owner, "title": title.strip(), "prompt": prompt.strip(), "model": model,
            "providers": providers, "web": web, "when": parsed.isoformat(),
            "next_due": due, "interval_seconds": interval_seconds}


def next_wall_clock_due(previous_due, now, timezone_name, local_time):
    """Next distinct local calendar occurrence after the previous due and now.

    A nonexistent spring-forward time shifts by the transition gap; an
    ambiguous fall-back time uses the earlier occurrence (fold=0). Missed
    occurrences are skipped, never replayed. All persisted due values are UTC
    timestamps. This is deliberately only used for reviewed wall-clock rules.
    """
    zone = ZoneInfo(timezone_name)
    clock = wall_time.fromisoformat(local_time)
    if clock.tzinfo is not None:
        raise ValueError("Wall clock must not include an offset.")
    day = max(datetime.fromtimestamp(previous_due, zone).date() + timedelta(days=1),
              datetime.fromtimestamp(now, zone).date())
    for _ in range(4):
        candidate = datetime.combine(day, clock, tzinfo=zone).replace(fold=0).timestamp()
        if candidate > max(previous_due, now):
            return candidate
        day += timedelta(days=1)
    raise ValueError("No next daily occurrence within the calendar bound.")


def check_watch(interval, limit, match):
    if (type(limit) is not int or not 0 <= limit <= 100 or not isinstance(match, str)
            or len(match) > 300 or "\0" in match or (limit and not interval) or (match.strip() and not limit)):
        raise ScheduleError("For a finite watch, choose a repeat interval and 1–100 checks. Optional match text can be up to 300 characters.")
    return match.strip()


class Schedules:
    def __init__(self, store):
        self.store = store
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS schedules(
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL, prompt TEXT NOT NULL,
                model TEXT NOT NULL, providers TEXT NOT NULL, web INTEGER NOT NULL,
                next_due REAL NOT NULL, interval_seconds INTEGER NOT NULL,
                enabled INTEGER NOT NULL, state TEXT NOT NULL, last_run REAL, chat_id TEXT,
                last_error TEXT NOT NULL DEFAULT '')""")
            columns = {r[1] for r in store.db.execute("PRAGMA table_info(schedules)")}
            for name, declaration in (("notify_mode", "TEXT NOT NULL DEFAULT 'always'"),
                                      ("match_text", "TEXT NOT NULL DEFAULT ''"),
                                      ("evidence_digest", "TEXT NOT NULL DEFAULT ''"),
                                      ("last_matched", "INTEGER NOT NULL DEFAULT 0"),
                                      ("monitor_state", "TEXT NOT NULL DEFAULT 'off'"),
                                      ("watch_limit", "INTEGER NOT NULL DEFAULT 0"),
                                      ("watch_count", "INTEGER NOT NULL DEFAULT 0"),
                                      ("watch_stop", "TEXT NOT NULL DEFAULT ''")):
                if name not in columns:
                    store.db.execute("ALTER TABLE schedules ADD COLUMN "+name+" "+declaration)
            import responsibility_rules
            responsibility_rules.schema(store.db)
            store.db.execute("""CREATE TABLE IF NOT EXISTS monitor_events(
                id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                schedule_id TEXT NOT NULL REFERENCES schedules(id) ON DELETE CASCADE,
                state TEXT NOT NULL, description TEXT NOT NULL, chat_id TEXT,
                evidence_digest TEXT NOT NULL, notified INTEGER NOT NULL, created REAL NOT NULL)""")

    def recover(self, owner=None):
        """Pause unfinished runs on startup; never automatically repeat an uncertain run."""
        if owner is not None:
            _owner(owner)
        with self.store.lock, self.store.db:
            self.store.db.execute("""DELETE FROM responsibility_rules WHERE (? IS NULL OR owner=?) AND
                schedule_id IN (SELECT id FROM schedules WHERE state='running')""", (owner, owner))
            query = "UPDATE schedules SET state='interrupted',enabled=0,last_error='Previous run was interrupted. Review its chat before enabling again.' WHERE state='running'"
            self.store.db.execute(query+(" AND owner=?" if owner is not None else ""), (owner,) if owner is not None else ())

    def list(self, owner):
        with self.store.lock:
            return [{**dict(r), "providers": json.loads(r["providers"])} for r in self.store.db.execute("SELECT * FROM schedules WHERE owner=? ORDER BY next_due", (owner,))]

    def add(self, owner, title, prompt, model, providers, web, when, interval_seconds=0, *, limit=0, match=""):
        match = check_watch(interval_seconds, limit, match)
        value = validate_schedule(owner, title, prompt, model, providers, web, when, interval_seconds)
        ident = str(uuid.uuid4())
        with self.store.lock, self.store.db:
            count = self.store.db.execute("SELECT COUNT(*) FROM schedules WHERE owner=?", (owner,)).fetchone()[0]
            if count >= 50:
                raise ScheduleError("Remove an old schedule before adding another (limit 50).")
            self.store.db.execute("INSERT INTO schedules(id,owner,title,prompt,model,providers,web,next_due,interval_seconds,enabled,state) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (ident, owner, value["title"], value["prompt"], value["model"], json.dumps(value["providers"]),
                 int(value["web"]), value["next_due"], value["interval_seconds"], 1, "queued"))
            if limit:
                self.store.db.execute("""UPDATE schedules SET watch_limit=?, notify_mode=?, match_text=?,
                    monitor_state='waiting_for_baseline' WHERE owner=? AND id=?""",
                    (limit, "match" if match else "change", match, owner, ident))
        return ident

    def update(self, owner, ident, enabled=None, delete=False):
        _owner(owner)
        if (not isinstance(ident, str) or not isinstance(delete, bool)
                or delete and enabled is not None or not delete and not isinstance(enabled, bool)):
            raise ScheduleError("Choose pause, enable or remove.")
        with self.store.lock, self.store.db:
            row = self.store.db.execute("SELECT * FROM schedules WHERE owner=? AND id=?", (owner, ident)).fetchone()
            if not row:
                raise ScheduleError("Scheduled task not found.")
            if row["state"] == "running":
                raise ScheduleError("Wait for the running scheduled task to finish.")
            self.store.db.execute("DELETE FROM responsibility_rules WHERE schedule_id=? AND owner=?", (ident, owner))
            if delete:
                self.store.db.execute("DELETE FROM schedules WHERE owner=? AND id=?", (owner, ident))
            elif enabled and row["watch_stop"]:
                raise ScheduleError("This watch has ended. Create a new watch to authorize more checks.")
            elif isinstance(enabled, bool):
                self.store.db.execute("UPDATE schedules SET enabled=?,state=?,last_error='' WHERE owner=? AND id=?",
                                      (int(enabled), "queued" if enabled else "paused", owner, ident))
            else:
                raise ScheduleError("Choose pause, enable or remove.")

    def claim(self, owner, now=None):
        _owner(owner)
        now = _now(now)
        with self.store.lock, self.store.db:
            row = self.store.db.execute("SELECT * FROM schedules WHERE owner=? AND enabled=1 AND state='queued' AND next_due<=? ORDER BY next_due LIMIT 1", (owner, now)).fetchone()
            if not row:
                return None
            providers = _providers(json.loads(row["providers"]))
            if row["watch_limit"] and row["watch_count"] >= row["watch_limit"]:
                self.store.db.execute("UPDATE schedules SET enabled=0,state='paused',watch_stop='limit reached' WHERE id=? AND owner=?", (row["id"],owner))
                return None
            changed = self.store.db.execute("""UPDATE schedules SET state='running',last_run=?,
                watch_count=watch_count+(watch_limit>0) WHERE owner=? AND id=? AND enabled=1 AND state='queued'""",
                (now, owner, row["id"])).rowcount
            return {**dict(row), "state": "running", "last_run": now, "providers": providers} if changed else None

    def attach_result(self, owner, ident, chat_id):
        """Link the current partial conversation before any provider work begins."""
        with self.store.lock, self.store.db:
            self.store._require(owner, chat_id)
            changed = self.store.db.execute("UPDATE schedules SET chat_id=? WHERE owner=? AND id=? AND state='running'",
                                           (chat_id, owner, ident)).rowcount
            if not changed:
                raise ScheduleError("Scheduled task is not running.")

    def finish(self, owner, ident, chat_id, error="", now=None, *, pause=False, keep_previous_chat=False):
        _owner(owner)
        now = _now(now)
        if not isinstance(error, str):
            raise ScheduleError("Invalid scheduled result.")
        with self.store.lock, self.store.db:
            row = self.store.db.execute("SELECT * FROM schedules WHERE owner=? AND id=? AND state='running'", (owner, ident)).fetchone()
            if not row:
                raise ScheduleError("Scheduled task is not running.")
            if chat_id is not None:
                self.store._require(owner, chat_id)
            elif keep_previous_chat and not error:
                # A successful inbox poll with no arrival has no new chat.
                chat_id = row["chat_id"]
            interval = row["interval_seconds"]
            # Failed/uncertain runs pause instead of silently spending allowance on retries.
            enabled = bool(interval and not error and not pause)
            if pause or error:
                self.store.db.execute("DELETE FROM responsibility_rules WHERE schedule_id=? AND owner=?", (ident, owner))
            if row["watch_limit"]:
                stop = ""
                if not error and row["monitor_state"] in {"matched", "changed"}:
                    stop = row["monitor_state"]
                elif row["watch_count"] >= row["watch_limit"]:
                    stop = "limit reached"
                if stop:
                    self.store.db.execute("UPDATE schedules SET watch_stop=? WHERE owner=? AND id=?", (stop, owner, ident))
                    enabled = False
            due = row["next_due"]
            if enabled:
                # Existing interval schedules remain elapsed-time schedules.
                # Only newly reviewed briefings have a separate civil-time rule.
                rule = None
                if self.store.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily_briefing_wall_clocks'").fetchone():
                    rule = self.store.db.execute(
                        "SELECT timezone,local_time FROM daily_briefing_wall_clocks WHERE owner=? AND schedule_id=?",
                        (owner, ident)).fetchone()
                if rule:
                    try:
                        due = next_wall_clock_due(due, now, rule["timezone"], rule["local_time"])
                    except (ValueError, OverflowError, OSError, ZoneInfoNotFoundError):
                        enabled = False
                        error = "The reviewed daily timezone is unavailable. Review a new briefing schedule."
                else:
                    due += (max(0, int((now-due)//interval))+1)*interval
            self.store.db.execute("UPDATE schedules SET enabled=?,state=?,next_due=?,chat_id=?,last_error=? WHERE owner=? AND id=?",
                (int(enabled), "queued" if enabled else "failed" if error else "paused" if pause else "complete", due, chat_id, str(error)[:500], owner, ident))

    def configure_monitor(self, owner, ident, mode="change", match_text=""):
        """Monitor the actual selected read-tool evidence, not variable model prose."""
        _owner(owner)
        if mode not in {"always", "change", "match"} or not isinstance(match_text, str) or len(match_text)>300 or "\0" in match_text:
            raise ScheduleError("Choose every run, evidence changes or a literal text match (at most 300 characters).")
        match_text=match_text.strip()
        if mode=="match" and not match_text:
            raise ScheduleError("Enter the text that should trigger a notification.")
        if mode!="match":match_text=""
        with self.store.lock,self.store.db:
            row=self.store.db.execute("SELECT * FROM schedules WHERE owner=? AND id=?",(owner,ident)).fetchone()
            if not row:raise ScheduleError("Scheduled task not found.")
            if row["state"]=="running":raise ScheduleError("Wait for this scheduled run to finish before changing its monitor.")
            if row["watch_limit"]:
                raise ScheduleError("Create a new watch to change its reviewed stop condition.")
            self.store.db.execute("DELETE FROM responsibility_rules WHERE schedule_id=? AND owner=?", (ident,owner))
            self.store.db.execute("UPDATE schedules SET notify_mode=?,match_text=?,evidence_digest='',last_matched=0,monitor_state=? WHERE owner=? AND id=?",
                (mode,match_text,"off" if mode=="always" else "waiting_for_baseline",owner,ident))
            return True

    def monitor_events(self,owner,ident=None):
        _owner(owner)
        if ident is not None:
            with self.store.lock:
                if not self.store.db.execute("SELECT 1 FROM schedules WHERE owner=? AND id=?",(owner,ident)).fetchone():
                    raise ScheduleError("Scheduled task not found.")
        with self.store.lock:
            return [dict(r) for r in self.store.db.execute("""SELECT e.*,s.title FROM monitor_events e
                JOIN schedules s ON s.id=e.schedule_id AND s.owner=e.owner
                WHERE e.owner=? AND (? IS NULL OR e.schedule_id=?) ORDER BY e.created DESC LIMIT 100""",(owner,ident,ident))]

    def observe(self,owner,ident,observations,chat_id):
        """Record one successful run. A new monitor's first read is its baseline."""
        _owner(owner)
        if not isinstance(observations,list) or len(observations)>100:
            raise ScheduleError("Invalid monitored evidence.")
        with self.store.lock,self.store.db:
            row=self.store.db.execute("SELECT * FROM schedules WHERE owner=? AND id=? AND state='running'",(owner,ident)).fetchone()
            if not row:raise ScheduleError("Scheduled task is not running.")
            if chat_id is not None:self.store._require(owner,chat_id)
            if row["notify_mode"]=="always":return {"notify":True,"state":"off"}
            # Redaction happens before hashing or storing; secrets never become comparison data.
            from work_engine import bounded
            def clean(value):
                if isinstance(value,dict):
                    return {key:clean(item) for key,item in sorted(value.items())
                            if key not in {"fetched_at","retrieved_at","request_id","rate_limit"}}
                if isinstance(value,list):return [clean(item) for item in value]
                return value
            encoded=[]
            result_text=[]
            for observation in observations:
                if not isinstance(observation,dict) or not isinstance(observation.get("result"),dict) or "error" in observation["result"]:
                    continue
                record=json.loads(bounded(observation,12000))
                if record.get("truncated"):continue
                encoded.append(json.dumps(clean(record),sort_keys=True,ensure_ascii=False,separators=(",",":")))
                result_text.append(json.dumps(clean(record["result"]),sort_keys=True,ensure_ascii=False))
            snapshot="\n".join(sorted(set(encoded)))[:120000]
            digest=hashlib.sha256(snapshot.encode()).hexdigest() if snapshot else ""
            matched=bool(row["match_text"] and row["match_text"].casefold() in "\n".join(result_text).casefold())
            if not digest:
                state,notify,description="no_evidence",False,"No complete structured read-tool evidence was captured; no change was inferred."
            elif row["notify_mode"]=="match":
                notify=matched and not bool(row["last_matched"])
                state="matched" if matched else "not_matched"
                description="The selected evidence contains the configured text." if matched else "The configured text was absent from the selected evidence."
            elif not row["evidence_digest"]:
                state,notify,description="baseline",False,"First structured evidence saved as the comparison baseline."
            elif digest!=row["evidence_digest"]:
                state,notify,description="changed",True,"Structured evidence changed since the previous successful observation."
            else:
                state,notify,description="unchanged",False,"Structured evidence matches the previous successful observation."
            if row["watch_limit"] and row["watch_count"] >= row["watch_limit"]:
                notify = True
                description += " This was the last approved check."
            # No-evidence runs do not replace a valid baseline or reset a match transition.
            if digest:
                self.store.db.execute("UPDATE schedules SET evidence_digest=?,last_matched=?,monitor_state=? WHERE owner=? AND id=?",
                    (digest,int(matched),state,owner,ident))
            else:
                self.store.db.execute("UPDATE schedules SET monitor_state=? WHERE owner=? AND id=?",(state,owner,ident))
            self.store.db.execute("INSERT INTO monitor_events VALUES(?,?,?,?,?,?,?,?,?)",
                (str(uuid.uuid4()),owner,ident,state,description,chat_id,digest,int(notify),time.time()))
            self.store.db.execute("DELETE FROM monitor_events WHERE owner=? AND id NOT IN (SELECT id FROM monitor_events WHERE owner=? ORDER BY created DESC LIMIT 500)",(owner,owner))
            return {"notify":notify,"state":state,"description":description}


def launch_agent_path():
    return Path.home()/"Library"/"LaunchAgents"/(LABEL+".plist")


def background_installed():
    path = launch_agent_path()
    return sys.platform == "darwin" and not path.is_symlink() and path.is_file()


def _launchctl(*arguments):
    try:
        return subprocess.run(["/bin/launchctl", *arguments], capture_output=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise ScheduleError("macOS could not update the APRIL background agent. Check Login Items permissions and try again.") from None


def _write_agent(path, content):
    # A random exclusive temporary file permits retries after an interrupted
    # install, without following a pre-existing fixed .tmp path or symlink.
    descriptor, temporary = tempfile.mkstemp(prefix=".april-agent-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _stop_agent(domain):
    result = _launchctl("bootout", domain+"/"+LABEL)
    if result.returncode and _launchctl("print", domain+"/"+LABEL).returncode == 0:
        raise ScheduleError("macOS could not stop APRIL's background agent. It remains enabled; check Login Items permissions.")


def install_background(entrypoint):
    if sys.platform != "darwin":
        raise ScheduleError("Background scheduling requires macOS.")
    executable = str(Path(sys.executable).resolve())
    args = [executable, "--background-once"] if getattr(sys, "frozen", False) else [executable, str(Path(entrypoint).resolve()), "--background-once"]
    target = launch_agent_path()
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    document = {"Label": LABEL, "ProgramArguments": args, "StartInterval": 60, "RunAtLoad": True,
                "ProcessType": "Background", "StandardOutPath": "/dev/null", "StandardErrorPath": "/dev/null"}
    if target.is_symlink() or target.exists() and not target.is_file():
        raise ScheduleError("The background agent path must be a regular file, not a symlink.")
    previous = None
    if target.is_file():
        try:
            if target.stat().st_size > 16000:
                raise ValueError()
            previous = target.read_bytes()
            parsed = plistlib.loads(previous)
            if not isinstance(parsed, dict) or parsed.get("Label") != LABEL:
                raise ValueError()
        except (ValueError, TypeError, plistlib.InvalidFileException):
            raise ScheduleError("The background agent path is used by another configuration.") from None
    domain = "gui/"+str(os.getuid())
    was_loaded = _launchctl("print", domain+"/"+LABEL).returncode == 0
    if was_loaded:
        _stop_agent(domain)
    attempted_bootstrap = False
    try:
        _write_agent(target, plistlib.dumps(document))
        attempted_bootstrap = True
        result = _launchctl("bootstrap", domain, str(target))
        if result.returncode:
            raise ScheduleError("macOS did not enable the APRIL background agent. Check Login Items permissions.")
    except Exception:
        # A failed first install must not advertise a working scheduled agent.
        # Restore an existing configuration instead of deleting the owner's job.
        if attempted_bootstrap:
            # A timeout may have loaded the new job despite an uncertain reply.
            # If stopping it cannot be verified, retain its installed marker and
            # surface the error instead of advertising a disabled agent.
            _stop_agent(domain)
        if previous is None:
            if target.is_file() and not target.is_symlink():
                target.unlink()
        else:
            _write_agent(target, previous)
            if was_loaded:
                _launchctl("bootstrap", domain, str(target))
        raise
    return True


def uninstall_background():
    if sys.platform != "darwin":
        raise ScheduleError("Background scheduling requires macOS.")
    path = launch_agent_path()
    if path.is_symlink() or path.exists() and not path.is_file():
        raise ScheduleError("The background agent path must be a regular file, not a symlink.")
    _stop_agent("gui/"+str(os.getuid()))
    if path.is_file():
        path.unlink()
    return True


def notify_finished(title):
    if sys.platform != "darwin":
        return
    try:
        from Foundation import NSUserNotification, NSUserNotificationCenter
        notification = NSUserNotification.alloc().init()
        notification.setTitle_("APRIL scheduled work")
        notification.setInformativeText_(str(title)[:160]+" finished. Open APRIL to review the result.")
        NSUserNotificationCenter.defaultUserNotificationCenter().deliverNotification_(notification)
    except Exception:
        pass
