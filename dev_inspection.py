"""Ephemeral, content-free telemetry for the owner-selected local development page."""
import asyncio
from collections import deque
import re
import time
from urllib.parse import urlsplit

from chat import ChatError

METRICS = {"ScriptDuration", "LayoutDuration", "TaskDuration", "RecalcStyleDuration",
           "JSHeapUsedSize", "Nodes", "Documents", "LayoutCount"}


class Inspector:
    def __init__(self):
        self.events = deque(maxlen=80)
        self.started = time.monotonic()

    def event(self, kind, value):
        self.events.append({"ms": int((time.monotonic()-self.started)*1000),
                            "kind": kind, "detail": value})

    def console(self, message):
        kind = message.type
        if kind not in ("log", "debug", "warning", "error", "info", "assert"):
            return
        loc = message.location or {}
        # Never keep page log arguments, stack traces, request bodies, headers or raw URLs.
        self.event("console", f"{kind} · line {int(loc.get('lineNumber') or 0)+1} · column {int(loc.get('columnNumber') or 0)+1}")

    def exception(self, error):
        name = getattr(error, "name", "")
        self.event("exception", name if name in ("TypeError","SyntaxError","ReferenceError","RangeError","URIError") else "Error")

    def network(self, request, status):
        method = request.method
        kind = request.resource_type
        if method not in ("GET","HEAD","POST","PUT","DELETE","PATCH","OPTIONS"):
            method = "other"
        if kind not in ("document","stylesheet","script","image","fetch","xhr","font","media"):
            kind = "other"
        self.event("request", f"{method} {kind} · {status}")

    def attach(self, page, enabled=lambda:True):
        page.on("console", lambda m: enabled() and self.console(m))
        page.on("pageerror", lambda e: enabled() and self.exception(e))
        page.on("response", lambda r: enabled() and self.network(r.request, r.status))
        page.on("requestfailed", lambda r: enabled() and self.network(r, "failed"))

    def report(self, raw):
        values = {}
        for metric in raw.get("metrics", []):
            name, value = metric.get("name"), metric.get("value")
            if name not in METRICS or type(value) not in (int,float) or not 0 <= value < 10**14:
                continue
            if name.endswith("Duration"):
                values[name+" (ms)"] = round(value*1000,2)
            else:
                values[name] = int(value)
        return {"metrics": values, "events":list(self.events)}


async def inspect_local(session, owner, url):
    """Use the ordinary session navigation and site approvals. No DevTools endpoint or eval bridge."""
    from browser_tools import browser_url, _origin, BrowserError
    if not session or session.owner != owner or not session.allow_local or getattr(session,"_host_key",None):
        raise ChatError("Enable the local Browser with localhost access first.")
    if url:
        parts = urlsplit(browser_url(url,True))
        if parts.hostname not in ("localhost","127.0.0.1","::1") or parts.query or parts.fragment:
            raise ChatError("Enter an approved local development URL without query parameters.")

        async def launch():
            if session._closed or session.owner!=owner or session._handoff or session._dialogs:
                raise ChatError("Finish any handoff or dialog in the local browser first.")
            # Only this reviewed native control can supply the internal inspector flag.
            result=await session._perform_serial("new_tab", {"url":url, "_inspect":True})
            if "error" in result:
                raise ChatError("Check the development server and site approval.")
            return session._page
        try:
            opened=await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(launch(),session.loop))
        except BrowserError:
            raise ChatError("Cannot open this local app. Check the development server and site approval.") from None

    async def collect():
        async with session._operation_lock:
            page = session._page
            def allowed():
                return (not session._closed and session.owner==owner and page is not None and page is session._page
                        and not session._handoff and not session._dialogs
                        and urlsplit(page.url).hostname in ("localhost","127.0.0.1","::1")
                        and _origin(page.url) in session._domains)
            if not allowed() or url and (page is not opened or _origin(page.url)!=_origin(url)):
                raise ChatError("Open an approved localhost tab and finish any handoff first.")
            inspector = getattr(page, "_april_inspector", None)
            if not inspector:
                inspector = Inspector()
                page._april_inspector = inspector
                inspector.origin = _origin(page.url)
                inspector.attach(page,lambda: allowed() and _origin(page.url)==inspector.origin)
            if inspector.origin != _origin(page.url):
                raise ChatError("The development origin changed. Reopen the page.")
            cdp = await page.context.new_cdp_session(page)
            try:
                await cdp.send("Performance.enable")
                metrics = await cdp.send("Performance.getMetrics")
                if not allowed() or inspector.origin!=_origin(page.url):
                    raise ChatError("This tab changed. Discarded measurements.")
                return inspector.report(metrics)
            finally:
                await cdp.detach()
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(collect(), session.loop))
