"""Explicit recurring read-only work, with a user-installed macOS LaunchAgent."""
import json
import math
import os
import plistlib
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime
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

    def recover(self, owner=None):
        """Pause unfinished runs on startup; never automatically repeat an uncertain run."""
        if owner is not None:
            _owner(owner)
        with self.store.lock, self.store.db:
            query = "UPDATE schedules SET state='interrupted',enabled=0,last_error='Previous run was interrupted. Review its chat before enabling again.' WHERE state='running'"
            self.store.db.execute(query+(" AND owner=?" if owner is not None else ""), (owner,) if owner is not None else ())

    def list(self, owner):
        with self.store.lock:
            return [{**dict(r), "providers": json.loads(r["providers"])} for r in self.store.db.execute("SELECT * FROM schedules WHERE owner=? ORDER BY next_due", (owner,))]

    def add(self, owner, title, prompt, model, providers, web, when, interval_seconds=0):
        value = validate_schedule(owner, title, prompt, model, providers, web, when, interval_seconds)
        ident = str(uuid.uuid4())
        with self.store.lock, self.store.db:
            count = self.store.db.execute("SELECT COUNT(*) FROM schedules WHERE owner=?", (owner,)).fetchone()[0]
            if count >= 50:
                raise ScheduleError("Remove an old schedule before adding another (limit 50).")
            self.store.db.execute("INSERT INTO schedules(id,owner,title,prompt,model,providers,web,next_due,interval_seconds,enabled,state) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (ident, owner, value["title"], value["prompt"], value["model"], json.dumps(value["providers"]),
                 int(value["web"]), value["next_due"], value["interval_seconds"], 1, "queued"))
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
            if delete:
                self.store.db.execute("DELETE FROM schedules WHERE owner=? AND id=?", (owner, ident))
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
            changed = self.store.db.execute("UPDATE schedules SET state='running',last_run=? WHERE owner=? AND id=? AND enabled=1 AND state='queued'", (now, owner, row["id"])).rowcount
            return {**dict(row), "state": "running", "last_run": now, "providers": providers} if changed else None

    def attach_result(self, owner, ident, chat_id):
        """Link the current partial conversation before any provider work begins."""
        with self.store.lock, self.store.db:
            self.store._require(owner, chat_id)
            changed = self.store.db.execute("UPDATE schedules SET chat_id=? WHERE owner=? AND id=? AND state='running'",
                                           (chat_id, owner, ident)).rowcount
            if not changed:
                raise ScheduleError("Scheduled task is not running.")

    def finish(self, owner, ident, chat_id, error="", now=None):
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
            interval = row["interval_seconds"]
            # Failed/uncertain runs pause instead of silently spending allowance on retries.
            enabled = bool(interval and not error)
            due = row["next_due"]
            if enabled:
                due += (max(0, int((now-due)//interval))+1)*interval
            self.store.db.execute("UPDATE schedules SET enabled=?,state=?,next_due=?,chat_id=?,last_error=? WHERE owner=? AND id=?",
                (int(enabled), "queued" if enabled else "failed" if error else "complete", due, chat_id, str(error)[:500], owner, ident))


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
