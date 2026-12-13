"""Independent foreground tasks with exclusive device/workspace ownership.

Runtime handles are memory-only. Nothing in a provider result can create a task,
change its grants, or authorize another work segment.
"""
from dataclasses import dataclass, field
import hashlib
import json
import threading
import time
import uuid

from chat import ChatError


class TaskDeadlineReached(Exception):
    pass


def resources_for(options):
    resources = {name for name in ("execute", "browser", "desktop", "images") if options.get(name)}
    if options.get("speak") or options.get("_voice_generation"):
        resources.add("speech")
    if options.get("_scheduled"):
        resources.add("scheduled")
    resources.update("extension:" + item for item in options.get("extensions", ()))
    resources.update("code_project:" + item for item in options.get("code_projects", ()))
    if options.get("analytics"):
        resources.add("analytics:" + options["analytics"])
    return frozenset(resources)


@dataclass
class RunningTask:
    owner: str
    chat_id: str
    resources: frozenset
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    started: float = field(default_factory=time.monotonic)
    activity: str = "Thinking…"
    cancelled: bool = False
    accepting_input: bool = True
    saved_chat: bool = False
    web_domains: tuple | None = None
    web_updates: dict = field(default_factory=dict)
    loop: object = None
    task: object = None


class TaskRegistry:
    def __init__(self, maximum=4):
        self.maximum = maximum
        self._running = {}
        self._recent = {}
        self._lock = threading.RLock()

    def active(self, owner=None, chat_id=None):
        with self._lock:
            return [row for row in self._running.values()
                    if (owner is None or row.owner == owner) and (chat_id is None or row.chat_id == chat_id)]

    def start(self, owner, chat_id, options):
        with self._lock:
            if any(row.chat_id == chat_id and row.owner == owner for row in self._running.values()):
                raise ChatError("This chat is already working. Stop it or use another chat.")
            if len(self._running) >= self.maximum:
                raise ChatError("Four tasks are already running. Wait for a result or stop one task.")
            resources = resources_for(options)
            for row in self._running.values():
                overlap = resources & row.resources
                if overlap:
                    label = sorted(overlap)[0].replace("execute", "coding workspace").replace("speech", "voice output")
                    raise ChatError("Another task is using the " + label + ". Wait, stop that task, or turn off this capability.")
            row = RunningTask(owner, chat_id, resources)
            self._running[row.id] = row
            self._recent.pop((owner, chat_id), None)
            return row

    def finish(self, row, status, error=""):
        with self._lock:
            if self._running.get(row.id) is row:
                del self._running[row.id]
            self._recent[(row.owner, row.chat_id)] = {"status": status, "error": error}
            while len(self._recent) > 40:
                self._recent.pop(next(iter(self._recent)))

    def view(self, owner, chat_id=None):
        with self._lock:
            active = self.active(owner, chat_id)
            recent = self._recent.get((owner, chat_id), {})
            return {"busy": bool(active), "activity": active[0].activity if active else "",
                    "error": recent.get("error", ""), "status": "running" if active else recent.get("status", "")}

    def list(self, owner):
        with self._lock:
            return [{"id": row.id, "chat_id": row.chat_id, "activity": row.activity,
                     "elapsed_seconds": max(0, int(time.monotonic()-row.started)),
                     "stopping": row.cancelled, "accepting_input": row.accepting_input,
                     "saved_chat":row.saved_chat, "web_domains":list(row.web_domains) if row.web_domains is not None else None,
                     "resources": sorted(row.resources)} for row in self.active(owner)]


def automatic_continuation(options, checkpoint, automation, *, cancelled=False, blocked=False, now=None):
    """Return a reason to pause, or None for an explicitly enabled next segment."""
    if not options.get("auto_continue"):
        return "Automatic continuation is off."
    if cancelled:
        return "Stopped by the owner."
    if blocked or checkpoint.get("reason")=="browser_handoff":
        return "This task needs review or additional input."
    now = time.monotonic() if now is None else now
    if now-automation["started"] >= options.get("max_minutes", 20)*60:
        return "The task reached its selected time limit."
    if options.get("_continuation_segment", 1) >= options.get("max_segments", 4):
        return "The task reached its selected segment limit."
    if any(item.get("outcome") == "uncertain" for item in checkpoint.get("stateful_calls", [])):
        return "An action has an uncertain outcome. Review its receipt before continuing."
    if not checkpoint.get("budget", {}).get("calls_executed", 0):
        return "No tool progress was recorded in this segment."
    evidence = options.get("_progress_fingerprints", [])
    digest = hashlib.sha256(json.dumps([sorted(set(evidence)), checkpoint.get("pending_tools", []),
        checkpoint.get("stateful_calls", [])], sort_keys=True).encode()).hexdigest()
    if digest in automation["segments"]:
        return "The task repeated the same evidence. Review its next step before continuing."
    automation["segments"].add(digest)
    return None


def remaining_seconds(options, automation, now=None):
    """The selected deadline covers all segments, including time in tool calls."""
    now=time.monotonic() if now is None else now
    return max(0,options.get("max_minutes",20)*60-(now-automation["started"]))
