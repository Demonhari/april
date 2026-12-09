"""Fresh browser evidence after an action; never retry an uncertain effect."""
import asyncio
import uuid


async def wait_for_text(session, text, timeout_ms):
    """Bounded read-only observation of one unchanged approved page/frame."""
    from browser_tools import BrowserError, _origin, browser_url
    from browser_interactions import frame_scope
    from connections import _redact
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 160:
        raise BrowserError("Observe 1 to 160 characters of ordinary visible page text.")
    if type(timeout_ms) is not int or not 0 <= timeout_ms <= 8000:
        raise BrowserError("Choose an observation limit from zero to 8,000 milliseconds.")
    page, owner = session._page, session.owner
    scope = frame_scope(session)
    page_url, scope_url = page.url, scope.url
    def current():
        if (session._closed or session.owner != owner or getattr(session, "_handoff", None)
                or session._page is not page or frame_scope(session) is not scope
                or page.url != page_url or scope.url != scope_url):
            raise BrowserError("The page, frame or account changed during observation. Take a fresh snapshot.")
        for url in (page_url, scope_url):
            browser_url(url, session.allow_local)
            if _origin(url) not in session._domains:
                raise BrowserError("Review the current website origin before observing its content.")
    def invalidate():
        session._elements = {}
        session._snapshot_url = None
        session._visual_snapshot = None
    current()
    invalidate()
    phrase = " ".join(text.casefold().split())
    started = asyncio.get_running_loop().time()
    deadline = started + timeout_ms / 1000
    observations, matched = 0, False
    try:
        while True:
            current()
            body = await scope.locator("body").inner_text(timeout=1000)
            current()
            observations += 1
            # Search only the same bounded, redacted evidence returned to the
            # model by a normal snapshot; never inspect hidden DOM or fields.
            matched = phrase in " ".join(_redact(body[:24000]).casefold().split())
            remaining = deadline - asyncio.get_running_loop().time()
            if matched or remaining <= 0:
                break
            await asyncio.sleep(min(.2, remaining))
        current()
        snapshot = await session._snapshot()
        current()
        # A fleeting match that disappeared before the fresh evidence is not
        # reported as currently present.
        present = phrase in " ".join(snapshot.get("text", "").casefold().split())
        return {"observation": "matched" if present else "not_observed", "text": text,
            "seen_during_wait": matched, "observations": observations,
            "snapshot": snapshot, "prior_action": recovery_status(session),
            "replayed": False, "retry_authorized": False,
            "note": "Only current bounded page text was observed. A phrase may be pre-existing or unrelated to an action; it does not establish success. No website action was performed or retried."}
    except BaseException:
        invalidate()
        raise


def recovery_status(session):
    """Content-free status; safe to poll even during an owner-only handoff."""
    row = getattr(session, "_recovery", None)
    blocked = getattr(session, "_blocked_popups", 0)
    if not row and not blocked:
        return None
    return {**({key: row[key] for key in ("id", "operation", "outcome", "stage")} if row else {}),
            "requires_inspection": bool(row and row["outcome"] in {"pending", "uncertain"}),
            "blocked_popups": blocked}


def prior_action_warning(session):
    row = getattr(session, "_recovery", None)
    if row and row["outcome"] in {"pending", "uncertain"}:
        return ("\n\nA previous browser " + row["operation"] + " may already have changed the website. "
                "Inspect the current page before approving this new action. This approval does not retry or undo the previous action.")
    return ""


def begin_action(session, operation):
    """Consume public control IDs before the first effect can occur."""
    row = {"id": uuid.uuid4().hex, "operation": operation, "outcome": "pending", "stage": "action"}
    session._recovery = row
    session._elements = {}
    session._visual_snapshot = None
    return row


def uncertain_action(session, row, *, details=None, partial=False):
    row.update(outcome="uncertain")
    session._elements = {}
    session._visual_snapshot = None
    return {"error": "The browser action may have changed the website. Use browser.recover to inspect current evidence before proposing another action. No action was retried.",
            "status": "uncertain", "outcome": "partial_or_uncertain" if partial else "uncertain",
            "operation": row["operation"], "action_id": row["id"],
            "recovery": recovery_status(session), **(details or {})}


async def action_snapshot(session, row, *, details=None, nested=False):
    row["stage"] = "verification"
    try:
        snapshot = await session._snapshot()
    except asyncio.CancelledError:
        uncertain_action(session, row)
        raise
    except Exception:
        return uncertain_action(session, row, details=details)
    if snapshot.get("dialog"):
        # An interaction can return just before the website opens a dialog.
        # Keep the initiating effect uncertain until its result is inspected.
        row["stage"] = "dialog"
        return {**({"snapshot": snapshot} if nested else snapshot),
            **uncertain_action(session, row, details=details)}
    row.update(outcome="applied", stage="observed")
    receipt = {"id": row["id"], "operation": row["operation"], "outcome": "applied",
               "note": "The reviewed browser interaction returned. Inspect this fresh snapshot to assess the website's result."}
    return {**({"snapshot": snapshot} if nested else snapshot), **(details or {}), "action_receipt": receipt}


async def recover(session):
    """Inspect the current approved main tab without navigation or any effect."""
    from browser_tools import BrowserError, _origin, _public_url, browser_url
    from browser_handoff import invalidate_controls
    if session._closed or getattr(session, "_handoff", None):
        raise BrowserError("Browser recovery is unavailable while the session is closed or handed to the owner.")
    page = session._page
    url = browser_url(page.url, session.allow_local)
    if _origin(url) not in session._domains:
        raise BrowserError("Review the current website origin before recovering browser evidence.")
    prior = recovery_status(session)
    # A detached/navigated embedded frame cannot be reused as a recovery target.
    # The owner-selected main tab remains selected; frames must be listed again.
    invalidate_controls(session)
    try:
        snapshot = await session._snapshot()
    except asyncio.CancelledError:
        invalidate_controls(session)
        raise
    except Exception:
        invalidate_controls(session)
        return {"error": "A fresh browser snapshot is unavailable. Inspect the visible browser or request an owner handoff. No action was replayed or reloaded.",
                "recovery": prior, "replayed": False}
    if session._closed or session._page is not page or page.url != url or getattr(session, "_handoff", None):
        invalidate_controls(session)
        raise BrowserError("The browser changed during recovery. Inspect the current page again.")
    tabs = []
    for ident, candidate in list(getattr(session, "_tabs", {}).items())[:8]:
        current_url = candidate.url
        try:
            browser_url(current_url, session.allow_local)
            approved = _origin(current_url) in session._domains
        except BrowserError:
            approved = False
        tabs.append({"id": ident, "active": candidate is page,
                     **({"url": _public_url(current_url)} if approved else {"requires_origin_review": True})})
    return {"snapshot": snapshot, "tabs": tabs, "prior_action": prior,
            "replayed": False, "reloaded": False, "retry_authorized": False,
            "note": "Fresh evidence from the current approved main tab. Previous control IDs are invalid. An uncertain action remains uncertain; inspect the result before proposing a new owner-reviewed action. Blocked popups were not opened or followed."}
