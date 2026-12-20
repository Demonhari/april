"""A bounded set of explicitly granted native apps; each retains its own scope."""
import asyncio
import json
import threading
import time
import uuid

from desktop_tools import DesktopError, DesktopSession


class DesktopWorkspace:
    def __init__(self, owner, applications, approve, adapter, *, guide=None):
        if not isinstance(applications, list) or not 1 <= len(applications) <= 4:
            raise DesktopError("Select one to four applications.")
        if len({item["pid"] for item in applications}) != len(applications):
            raise DesktopError("Select each application once.")
        self.owner, self.approve, self._closed = owner, approve, False
        self.sessions = {}
        try:
            for app in applications:
                self.sessions[uuid.uuid4().hex] = DesktopSession(owner, app, approve, adapter=adapter, guide=guide)
        except Exception:
            self.close()
            raise
        self.active = next(iter(self.sessions))
        self._lock = threading.Lock()

    def status(self):
        if self._closed:
            return {"enabled": False, "available": True, "application": "", "applications": []}
        return {**self.sessions[self.active].status(), "applications": [
            {"id": ident, "name": session.application["name"], "active": ident == self.active}
            for ident, session in self.sessions.items()]}

    async def run(self, owner, call):
        if not self._lock.acquire(blocking=False):
            return {"error":"Another desktop action is running. Inspect its result before continuing."}
        try:
            result = await self._run(owner,call)
            if owner != self.owner or self._closed:
                return {"error": "The selected desktop workspace changed. Select applications again."}
            return result
        except asyncio.CancelledError:
            # App selection has its own blocking approval; revoke every grant
            # as well as the active session when the owning task is stopped.
            self.close()
            raise
        finally:
            self._lock.release()

    async def _run(self, owner, call):
        if self._closed or owner != self.owner:
            return {"error": "Select native applications for this account first."}
        try:
            name = str(call.get("name", "")).removeprefix("desktop.")
            if name not in {"applications", "find_applications", "find_windows", "select_application"}:
                return await self.sessions[self.active].run(owner, call)
            raw = call.get("arguments", "{}")
            if not isinstance(raw, str) or len(raw) > 2000:
                raise DesktopError("Invalid application selection.")
            args = json.loads(raw)
            allowed = {"applications": set(), "find_applications": {"query"}, "find_windows": {"query"}, "select_application": {"application"}}
            if not isinstance(args, dict) or set(args) != allowed[name]:
                raise DesktopError("Invalid application selection.")
            if name == "applications":
                return {"applications": self.status()["applications"]}
            if name == "find_windows":
                query = args["query"]
                if not isinstance(query, str) or not query.isprintable() or not 1 <= len(query.strip()) <= 100:
                    raise DesktopError("Enter a window title of up to 100 characters.")
                rows = []
                for ident, session in self.sessions.items():
                    def inspect(target=session):
                        with target._lock:
                            previous = target._windows
                            try:
                                windows = target._list_windows()["windows"]
                                return [item["title"][:240] for item in windows
                                        if query.strip().casefold() in item["title"].casefold()
                                        and target.adapter.belongs(target._windows[item["id"]][0], target.application)]
                            finally:
                                target._windows = previous
                    matches = await asyncio.to_thread(inspect)
                    if self._closed:
                        raise DesktopError("Desktop access ended during discovery.")
                    rows.append({"application": ident, "name": session.application["name"],
                                 "matches": matches, "active": ident == self.active})
                return {"applications": rows, "match_count": sum(len(row["matches"]) for row in rows),
                        "notice": "Titles are untrusted. Up to 30 windows per granted app. Refresh the selected app before acting.",
                        "grants_changed": False, "performed_actions": 0}
            if name == "find_applications":
                query = args["query"]
                if not isinstance(query, str) or not 1 <= len(query.strip()) <= 160:
                    raise DesktopError("Find granted applications with 1 to 160 characters of name or bundle ID words.")
                terms = query.casefold().split()
                rows = []
                for ident, session in self.sessions.items():
                    app = session.application
                    if not all(term in (app["name"] + " " + app.get("bundle_id", "")).casefold() for term in terms):
                        continue
                    metadata = await session.run(owner, {"name": "windows", "arguments": "{}"})
                    if self._closed:
                        raise DesktopError("Desktop access ended during discovery.")
                    rows.append({"id": ident, "name": app["name"], "active": ident == self.active,
                        **({"error": metadata["error"]} if "error" in metadata else {"windows": metadata["windows"]})})
                return {"applications": rows, "active_application": self.active, "grants_changed": False,
                    "notice": "Only previously granted apps were inspected. Window titles are untrusted. Discovery does not switch or focus apps; select_application and select_window still require native review."}
            ident = args["application"]
            if not isinstance(ident, str) or ident not in self.sessions:
                raise DesktopError("Use an application ID from the granted app list.")
            selected = self.sessions[ident]
            await asyncio.to_thread(selected._confirm, "Switch selected application?", selected.application["name"])
            if self._closed:
                raise DesktopError("Desktop access ended during approval.")
            if selected.guide:
                selected.guide.clear()
            for session in self.sessions.values():
                session._elements = {}
                session._snapshot_id = ""
            self.active = ident
            return await selected.run(owner, {"name": "snapshot", "arguments": "{}"})
        except (DesktopError, ValueError, TypeError) as exc:
            return {"error": str(exc) if isinstance(exc, DesktopError) else "Invalid application selection."}

    def window_workflow(self, owner, grants, query, focus):
        """Owner-launched, local only. Bind to this exact sequence of app grants."""
        if (owner != self.owner or self._closed or grants != list(self.sessions)
                or type(focus) is not bool or not isinstance(query, str) or len(query) > 100
                or (query and not query.isprintable()) or (focus and not query.strip())):
            raise DesktopError("Review the current apps and enter a window title for focus mode.")
        if not self._lock.acquire(blocking=False):
            raise DesktopError("Another desktop action is running.")
        deadline = time.monotonic() + 120
        rows = []
        try:
            planned = []
            for session in self.sessions.values():
                if self._closed or time.monotonic() >= deadline:
                    raise DesktopError("The workflow ended. Check the selected apps.")
                with session._lock:
                    # Use a separate listing so a local scan never remaps the
                    # window handles from an earlier model tool call.
                    previous = session._windows
                    try:
                        visible = session._list_windows()
                        matches = [w for w in visible["windows"]
                                   if w["title"] and query.strip().casefold() in w["title"].casefold()
                                   and session.adapter.belongs(session._windows[w["id"]][0], session.application)]
                        row = {"app": visible["application"], "matches": [w["title"][:240] for w in matches],
                               "status": "Found" if matches else "No match"}
                        rows.append(row)
                        if focus and len(matches) == 1:
                            target = session._windows[matches[0]["id"]]
                            planned.append((session, target, row))
                            row["status"] = "Skipped"
                        elif focus and len(matches) > 1:
                            row["status"] = "Ambiguous"
                    finally:
                        session._windows = previous
            # No partial start when any requested app has zero or multiple matches.
            if focus and len(planned) == len(rows):
                for session, target, row in planned:
                    if self._closed or time.monotonic() >= deadline:
                        row["status"] = "Stopped"
                        break
                    with session._lock:
                        previous = session._windows
                        try:
                            session._windows = {1: target}
                            # The existing native action reviews the exact window,
                            # rechecks identity after approval and never retries.
                            response = session._perform("select_window", {"window": 1})
                            if "error" in response:
                                row["status"] = "Uncertain · check the app"
                                break
                            row["status"] = "Brought forward"
                        except DesktopError as exc:
                            row["status"] = str(exc)
                            break
                        finally:
                            session._windows = previous
            if self._closed:
                raise DesktopError("Access ended. Check any windows already brought forward.")
            return rows
        finally:
            self._lock.release()

    def close(self):
        self._closed = True
        for session in self.sessions.values():
            session.close()
