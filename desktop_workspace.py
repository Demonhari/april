"""A bounded set of explicitly granted native apps; each retains its own scope."""
import asyncio
import json
import threading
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
            if name not in {"applications", "find_applications", "select_application"}:
                return await self.sessions[self.active].run(owner, call)
            raw = call.get("arguments", "{}")
            if not isinstance(raw, str) or len(raw) > 2000:
                raise DesktopError("Invalid application selection.")
            args = json.loads(raw)
            allowed = {"applications": set(), "find_applications": {"query"}, "select_application": {"application"}}
            if not isinstance(args, dict) or set(args) != allowed[name]:
                raise DesktopError("Invalid application selection.")
            if name == "applications":
                return {"applications": self.status()["applications"]}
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

    def close(self):
        self._closed = True
        for session in self.sessions.values():
            session.close()
