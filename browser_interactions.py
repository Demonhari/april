"""Reviewed semantic browser interactions, confined to current controls and frames."""
from urllib.parse import urlsplit


def frame_scope(session):
    from browser_tools import BrowserError, _origin
    frame = getattr(session, "_selected_frame", None)
    if frame is None:
        return session._page
    if frame.is_detached() or frame.page is not session._page:
        session._selected_frame = None
        session._elements = {}
        raise BrowserError("The selected frame closed. List frames and select it again.")
    if _origin(frame.url) not in session._domains:
        session._selected_frame = None
        session._elements = {}
        raise BrowserError("The embedded frame changed to an unapproved origin. List frames and approve its new origin before reading it.")
    return frame


def interaction_location(session):
    scope=frame_scope(session)
    return session._page.url+("\nEmbedded frame: "+scope.url if scope is not session._page else "")


def check_scope(session):
    from browser_tools import BrowserError
    if getattr(session, "_selected_frame", None) is not None:
        scope = frame_scope(session)
        if scope.url != getattr(session, "_snapshot_frame_url", None):
            session._elements = {}
            raise BrowserError("The selected frame navigated. Take a fresh snapshot before acting.")


async def enhanced_action(session, name, args):
    from browser_tools import BrowserError, _origin, _public_url, _sensitive, browser_url, network_url
    if name == "frames":
        session._frames = {}
        rows = []
        for frame in session._page.frames[:24]:
            if frame.is_detached():
                continue
            try:
                browser_url(frame.url, session.allow_local)
            except BrowserError:
                continue
            ident = len(rows) + 1
            session._frames[ident] = (frame, frame.url)
            rows.append({"id": ident, "url": _public_url(frame.url), "name": frame.name[:120],
                         "main": frame is session._page.main_frame})
        return {"frames": rows, "notice": "Select a frame before using its controls. New origins require review."}
    if name == "select_frame":
        ident = args.get("frame")
        if type(ident) is not int or ident not in getattr(session, "_frames", {}):
            raise BrowserError("List frames and choose a current frame ID.")
        frame, url = session._frames[ident]
        if frame.is_detached() or frame.page is not session._page or frame.url != url:
            raise BrowserError("The frame changed. List frames again.")
        await network_url(url, session.allow_local)
        origin = _origin(url)
        if origin not in session._domains:
            await session._confirm("Allow embedded website?", url + "\nRead and interact with this embedded origin.")
            if frame.is_detached() or frame.url != url or frame.page is not session._page:
                raise BrowserError("The frame changed during approval.")
            session._domains.add(origin)
        session._selected_frame = None if frame is session._page.main_frame else frame
        session._elements = {}
        return await session._snapshot()
    if name not in {"press_key", "drag", "fill_fields", "fill_and_click"}:
        return None

    async def target(ident):
        if session._closed:raise BrowserError("Browser session has ended.")
        check_scope(session)
        if type(ident) is not int or ident not in session._elements:
            raise BrowserError("Take a fresh snapshot and use a current control ID.")
        handle, info = session._elements[ident]
        if session._snapshot_url != session._page.url or await session._control_info(handle) != info or _sensitive(info):
            raise BrowserError("A selected control changed or is sensitive. Take a fresh snapshot.")
        return handle, info

    if name in {"fill_fields","fill_and_click"}:
        operations = args.get("operations")
        if not isinstance(operations, list) or not 1 <= len(operations) <= 10:
            raise BrowserError("Review one to ten field changes together.")
        reviewed, seen = [], set()
        for operation in operations:
            if not isinstance(operation, dict) or set(operation) != {"element", "kind", "value"}:
                raise BrowserError("Each field change needs element, kind and value.")
            ident, kind, value = (operation[k] for k in ("element", "kind", "value"))
            handle, info = await target(ident)
            if ident in seen or kind not in {"type", "select"} or not isinstance(value, str) or len(value) > 8000:
                raise BrowserError("Use distinct editable controls and bounded ordinary text.")
            seen.add(ident)
            if kind == "type" and info.get("tag") not in {"input", "textarea"} and not info.get("editable"):
                raise BrowserError("This control is not a text editor.")
            if kind == "select" and (info.get("tag") != "select" or value not in {v["value"] for v in info.get("options", [])}):
                raise BrowserError("Choose an option exposed in the latest snapshot.")
            reviewed.append((ident, handle, info, kind, value))
        if sum(len(row[-1]) for row in reviewed)>16000:
            raise BrowserError("Split large field changes into reviewable batches of at most 16,000 characters.")
        activation=None
        if name=="fill_and_click":
            activation=await target(args.get("element"))
            if activation[1].get("tag")!="button" and not (activation[1].get("tag") in {"div","span"} and activation[1].get("role")=="button"):
                raise BrowserError("Finish a reviewed form batch with a current ordinary button.")
        final_note=("\n\nThen click: "+(activation[1].get("label") or "Selected button")+
                    "\nThis button may submit the exact values shown above or perform an external action." if activation else
                    "\n\nThese field edits do not click a submit button. A website may save edits automatically.")
        await session._confirm("Fill and activate reviewed form?" if activation else "Fill reviewed fields?", interaction_location(session) + "\n\n" + "\n\n".join(
            str(ident) + " · " + (info.get("label") or info["tag"]) + "\n" + value
            for ident, _, info, _, value in reviewed) + final_note)
        # Validate the entire review before the first edit, and again before each
        # edit. Partial outcomes are reported and are never silently retried.
        for ident, *_ in reviewed:
            await target(ident)
        if activation:await target(args["element"])
        applied = []
        activated=False
        try:
            for ident, handle, _, kind, value in reviewed:
                await target(ident)
                if kind == "type":
                    await handle.fill(value)
                else:
                    await handle.select_option(value=value)
                applied.append(ident)
            if activation:
                button,_=await target(args["element"])
                await button.click()
                activated=True
        except Exception:
            session._elements = {}
            return {"error": "Field sequence stopped. Inspect the page before another action; no automatic retry.",
                    "applied_controls": applied, "activated":activated,"outcome": "partial_or_uncertain"}
        session._elements = {}
        return {"applied_controls": applied, **({"activated":True} if activation else {}),"snapshot": await session._snapshot()}

    ident = args.get("element")
    handle, info = await target(ident)
    if name == "press_key":
        key = args.get("key")
        allowed = {"Enter", "Tab", "Escape", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown",
                   "Home", "End", "PageUp", "PageDown", "Backspace", "Delete", "ControlOrMeta+A", "Space"}
        if not isinstance(key,str) or key not in allowed:
            raise BrowserError("Use an allowed control-local navigation or editing key.")
        await session._confirm("Press key in selected control?", interaction_location(session) + "\n" + info.get("label", "") +
            "\nKey: " + key + "\nEnter or Space may activate or submit this control.")
        await target(ident)
        await handle.press(key)
    else:
        destination = args.get("target")
        other, other_info = await target(destination)
        if destination == ident:
            raise BrowserError("Choose two different controls.")
        await session._confirm("Drag between selected controls?", interaction_location(session) + "\nFrom: " + info.get("label", "") +
                              "\nTo: " + other_info.get("label", ""))
        await target(ident)
        await target(destination)
        await handle.drag_to(other, timeout=10000)
    session._elements = {}
    return await session._snapshot()
