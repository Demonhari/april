"""Ephemeral, content-free telemetry for the owner-selected local development page."""
import asyncio
import json
from collections import deque
import re
import time
from urllib.parse import urlsplit

from chat import ChatError

METRICS = {"ScriptDuration", "LayoutDuration", "TaskDuration", "RecalcStyleDuration",
           "JSHeapUsedSize", "Nodes", "Documents", "LayoutCount"}


# Execute this fixed probe only in an isolated world. Return a bounded numeric
# sample. Page globals, node text, attributes and CSS strings never cross CDP.
_LAYOUT = """(() => {
  const tags = ['body','main','nav','header','footer','article','section','aside',
                'div','p','h1','h2','h3','ul','ol','li','img','canvas','table','button'];
  const displays = ['block','inline','inline-block','flex','grid','inline-flex','table'];
  const positions = ['static','relative','absolute','fixed','sticky'];
  const nodes = document.getElementsByTagName('*'), result = [];
  for(let i=0; i<Math.min(nodes.length,500) && result.length<35; i++){
    const node=nodes[i], tag=tags.indexOf(node.localName);
    if(tag<0 || node.closest('form,[contenteditable],[role=textbox],[hidden],[aria-hidden=true]'))continue;
    const rect=node.getBoundingClientRect(), css=getComputedStyle(node);
    if(!rect.width || !rect.height || rect.bottom<=0 || rect.right<=0 ||
       rect.x>=innerWidth || rect.y>=innerHeight || css.visibility!=='visible')continue;
    let depth=0, parent=node;
    while(depth<12 && (parent=parent.parentElement))depth++;
    result.push([tag,depth,rect.x,rect.y,rect.width,rect.height,displays.indexOf(css.display),
      positions.indexOf(css.position),parseFloat(css.fontSize),parseFloat(css.paddingTop),
      parseFloat(css.paddingRight),parseFloat(css.paddingBottom),parseFloat(css.paddingLeft),
      Math.max(0,node.scrollWidth-node.clientWidth)].map(Math.round));
  }
  return result;
})()"""
_TAGS = "body main nav header footer article section aside div p h1 h2 h3 ul ol li img canvas table button".split()
_DISPLAYS = "block inline inline-block flex grid inline-flex table".split()
_POSITIONS = "static relative absolute fixed sticky".split()


def _probe(context):
    return {"contextId":context["executionContextId"], "expression":_LAYOUT,
            "returnByValue":True, "timeout":500, "silent":True}


def _layout(response):
    rows = []
    for row in response.get("result",{}).get("value",[])[:35]:
        if (not isinstance(row,list) or len(row)!=14
                or any(type(x) is not int or abs(x)>1_000_000 for x in row)):
            continue
        tag, depth, x, y, w, h, display, position, font, *padding, overflow = row
        if not (0 <= tag < len(_TAGS) and 0 <= depth <= 12):
            continue
        mode = _DISPLAYS[display] if 0 <= display < len(_DISPLAYS) else "other"
        pos = _POSITIONS[position] if 0 <= position < len(_POSITIONS) else "other"
        rows.append("  "*depth + f"{_TAGS[tag]}  {w}×{h} at {x},{y} · {mode} {pos} · "
                    f"font {font}px · padding {' '.join(map(str,padding))}px"
                    + (f" · horizontal overflow {overflow}px" if overflow else ""))
    return rows


def _child_layout(send, frame, parent):
    if (frame.get("url") != "about:srcdoc" or frame.get("parentId") != parent
            or frame.get("securityOrigin") not in ("://", "null")):
        return []
    context = send("Page.createIsolatedWorld", {"frameId":frame["id"], "worldName":"april-layout"})
    return _layout(send("Runtime.evaluate", _probe(context)))


def _separate_frame_layout(cdp, parent):
    # Chromium site isolation can put the sandbox in another renderer.
    # Enumerate only frame targets and attach only to the single direct
    # srcdoc child, never to an arbitrary page or nested frame.
    targets = cdp.send("Target.getTargets", {"filter":[{"type":"iframe"}]})["targetInfos"]
    target, = (t for t in targets if t.get("type")=="iframe" and t.get("parentFrameId")==parent)
    if target.get("url") != "about:srcdoc":
        return []
    ident = target["targetId"]
    session = cdp.send("Target.attachToTarget", {"targetId":ident,"flatten":False})["sessionId"]
    replies = {}
    sequence = 0

    def received(event):
        if event.get("sessionId")==session:
            message = json.loads(event["message"])
            if message.get("id")==sequence:
                replies[sequence] = message

    def send(method, params):
        nonlocal sequence
        sequence += 1
        message = json.dumps({"id":sequence,"method":method,"params":params})
        cdp.send("Target.sendMessageToTarget", {"sessionId":session,"message":message})
        # Playwright delivers nested CDP events while servicing a command.
        # A bounded parent round trip drains an outstanding child response.
        deadline = time.monotonic()+0.6
        while sequence not in replies:
            if time.monotonic()>=deadline:
                raise TimeoutError()
            if cdp.send("Page.getFrameTree")["frameTree"]["frame"]["id"] != parent:
                return {}
        return replies.pop(sequence)["result"]

    event = "Target.receivedMessageFromTarget"
    cdp.on(event,received)
    try:
        frame = send("Page.getFrameTree", {})["frameTree"]["frame"]
        if frame["id"] != ident:
            return []
        return _child_layout(send, frame, parent)
    finally:
        cdp.remove_listener(event,received)
        cdp.send("Target.detachFromTarget", {"sessionId":session})


def preview_layout(cdp):
    """Probe only the opaque srcdoc child of the local preview shell."""
    try:
        tree = cdp.send("Page.getFrameTree")["frameTree"]
        parent = tree["frame"]["id"]
        if not tree.get("childFrames"):
            return _separate_frame_layout(cdp, parent)
        child, = tree["childFrames"]
        return _child_layout(cdp.send, child["frame"], parent)
    except Exception:
        # Layout can disappear mid-refresh. Keep the other measurements.
        return []


def _hotspots(profile):
    samples = []
    for node in profile.get("nodes",[])[:10000]:
        hits = node.get("hitCount")
        frame = node.get("callFrame",{})
        line, column = frame.get("lineNumber"), frame.get("columnNumber")
        script = frame.get("scriptId")
        if (type(hits) is int and 0 < hits <= 100000 and type(line) is int and 0 <= line <= 10**8
                and type(column) is int and 0 <= column <= 10**8
                and isinstance(script,str) and re.fullmatch("[0-9]{1,12}",script)):
            samples.append((hits,script,line+1,column+1))
    return [f"{hits} samples · script {script} · line {line} · column {column}"
            for hits,script,line,column in sorted(samples,reverse=True)[:10]]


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
        if type(status) is not int or not 100 <= status <= 599:
            status = "failed"
        timing = getattr(request, "timing", None) or {}
        first = timing.get("responseStart")
        wait = f" · first byte {first:.1f} ms" if type(first) in (int,float) and 0 <= first <= 3600000 else ""
        self.event("request", f"{method} {kind} · {status}{wait}")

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
                frame = (await cdp.send("Page.getFrameTree"))["frameTree"]["frame"]
                if not allowed() or _origin(frame["url"]) != inspector.origin:
                    raise ChatError("This tab changed. Discarded measurements.")
                context = await cdp.send("Page.createIsolatedWorld", {"frameId":frame["id"], "worldName":"april-layout"})
                layout = _layout(await cdp.send("Runtime.evaluate", _probe(context)))
                await cdp.send("Profiler.enable")
                await cdp.send("Profiler.start")
                await asyncio.sleep(0.5)
                profile = (await cdp.send("Profiler.stop"))["profile"]
                after = (await cdp.send("Page.getFrameTree"))["frameTree"]["frame"]
                if (not allowed() or inspector.origin!=_origin(page.url)
                        or after["loaderId"] != frame["loaderId"] or after["url"] != frame["url"]):
                    raise ChatError("This tab changed. Discarded measurements.")
                return dict(inspector.report(metrics), layout=layout, profile=_hotspots(profile))
            finally:
                await cdp.detach()
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(collect(), session.loop))
