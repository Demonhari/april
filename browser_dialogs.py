"""Bounded website-dialog evidence and exact, one-use native decisions.

Dialogs are never silently dismissed. Prompt input remains an owner-only step;
an interrupted initiating action remains uncertain and is never replayed.
"""
import asyncio
import secrets
import time

LIFETIME_SECONDS = 120
MAX_MESSAGE = 2000


def _records(session):
    if not hasattr(session, "_dialogs"):
        session._dialogs = {}
    return session._dialogs


def _event(session):
    if not hasattr(session, "_dialog_event"):
        session._dialog_event = asyncio.Event()
    return session._dialog_event


def _frame_urls(page):
    return tuple(frame.url for frame in getattr(page, "frames", ()))


def _approved(session, url):
    from browser_tools import BrowserError, _origin, browser_url
    try:
        return _origin(browser_url(url, session.allow_local)) in session._domains
    except BrowserError:
        return False


def current_dialog(session):
    rows = getattr(session, "_dialogs", None)
    if not rows or getattr(session, "_closed", True) or getattr(session, "_handoff", None):
        return None
    return rows.get(id(session._page))


async def capture_dialog(session, dialog, page):
    # During handoff do not read even the dialog's metadata. The owner controls it.
    if session._closed or getattr(session, "_handoff", None):
        return
    if page not in getattr(session, "_tabs", {}).values():
        return
    from browser_tools import _sensitive
    from browser_handoff import invalidate_controls
    from connections import _redact
    url, frames = page.url, _frame_urls(page)
    origin_reviewed = _approved(session, url) and all(_approved(session, value) for value in frames)
    kind = dialog.type
    ordinary = origin_reviewed and kind in {"alert", "confirm", "beforeunload"}
    # Prompt defaults/messages may contain credentials or one-time codes. Never
    # inspect them, nor an unreviewed frame's text, on behalf of the model.
    message = dialog.message if ordinary else ""
    ordinary = (ordinary and isinstance(message, str) and len(message) <= MAX_MESSAGE
        and not _sensitive({"label": message}) and _redact(message) == message
        and not any((ord(char) < 32 and char not in "\n\t") or char in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069" for char in message))
    row = {"id": secrets.token_urlsafe(24), "owner": session.owner, "page": page,
        "url": url, "frames": frames, "dialog": dialog, "type": kind,
        "message": message if ordinary else "", "ordinary": ordinary,
        "created": time.monotonic(), "state": "pending"}
    _records(session)[id(page)] = row
    invalidate_controls(session)
    _event(session).set()


def forget_dialog(session, page):
    _records(session).pop(id(page), None)


def dialog_status(session):
    row = current_dialog(session)
    if not row:
        return None
    return {"pending": True, "type": row["type"],
        "requires_user_input": not row["ordinary"] or time.monotonic() - row["created"] > LIFETIME_SECONDS}


def dialog_snapshot(session):
    row = current_dialog(session)
    if not row:
        return None
    from browser_tools import _public_url
    from browser_recovery import recovery_status
    expired = time.monotonic() - row["created"] > LIFETIME_SECONDS
    current = (row["owner"] == session.owner and row["page"].url == row["url"]
        and _frame_urls(row["page"]) == row["frames"] and _approved(session, row["url"]))
    reviewable = row["ordinary"] and not expired and current and row["state"] == "pending"
    return {"url": _public_url(row["url"]) if _approved(session, row["url"]) else "",
        "controls": [], "dialog": {"id": row["id"], "type": row["type"],
            "message": row["message"] if reviewable else "Owner-only or expired website dialog.",
            "reviewable": reviewable, "expired": expired, "untrusted": True},
        "requires_user_input": not reviewable, "prior_action": recovery_status(session),
        "replayed": False,
        "notice": "A website dialog blocks page inspection. Its text is untrusted. Use respond_to_dialog for an exact native-reviewed accept/dismiss of a reviewable dialog, or handoff for the owner to complete it. The initiating action's outcome is not established; never replay it automatically."}


async def respond_to_dialog(session, ident, accept):
    from browser_tools import BrowserError, _public_url
    from browser_recovery import begin_action, uncertain_action, recovery_status
    from browser_handoff import invalidate_controls
    if not isinstance(ident, str) or len(ident) > 100 or type(accept) is not bool:
        raise BrowserError("Use the current dialog ID and an explicit accept or dismiss decision.")
    row = current_dialog(session)
    def current():
        snapshot = dialog_snapshot(session)
        if (not row or current_dialog(session) is not row or row["id"] != ident
                or not snapshot or not snapshot["dialog"]["reviewable"]
                or row["page"] not in session._tabs.values()):
            raise BrowserError("This dialog changed, expired or requires the owner. Take a fresh snapshot or use browser.handoff.")
    current()
    decision = "Accept" if accept else "Dismiss"
    prior_row = getattr(session, "_recovery", None)
    prior = recovery_status(session)
    try:
        await session._confirm(decision + " website dialog?",
            _public_url(row["url"]) + "\nDialog type: " + row["type"] +
            "\nExact website message (untrusted):\n" + row["message"] +
            "\n\nDecision: " + decision + ". This may continue or cancel the website's pending action. "
            "Approve only the decision you intend. APRIL will not retry the initiating action.")
    except BaseException:
        row["state"] = "review_cancelled"
        raise
    current()
    # Consume before the first effect. A timeout, manual close or lost response
    # cannot make this one-use decision eligible for replay.
    row["state"] = "consumed"
    forget_dialog(session, row["page"])
    attempted = begin_action(session, "accept_dialog" if accept else "dismiss_dialog")
    try:
        await (row["dialog"].accept() if accept else row["dialog"].dismiss())
    except asyncio.CancelledError:
        uncertain_action(session, attempted)
        raise
    except Exception:
        return uncertain_action(session, attempted, details={"prior_action": prior})
    attempted.update(outcome="applied", stage="observed")
    if prior_row and prior_row["outcome"] in {"pending", "uncertain"}:
        session._recovery = prior_row
    invalidate_controls(session)
    # A successful dialog API acknowledgement does not establish the result of
    # a form submission or other initiating action. Preserve that uncertainty.
    receipt = {"id": attempted["id"], "operation": attempted["operation"], "outcome": "applied"}
    try:
        snapshot = dialog_snapshot(session) or await session._snapshot()
    except Exception:
        snapshot = {"notice": "Fresh page evidence is unavailable. Use browser.recover or an owner handoff; no initiating action was retried."}
    return {"decision": "accepted" if accept else "dismissed", "action_receipt": receipt,
        "snapshot": snapshot, "prior_action": prior, "replayed": False,
        "note": "The reviewed dialog decision returned. Inspect current evidence to assess the website's result; the initiating action was not retried."}


async def _wait_for_dialog(session):
    while True:
        if current_dialog(session):
            return
        signal = _event(session)
        signal.clear()
        await signal.wait()


async def perform_observing_dialog(session, name, args):
    """Release the serial operation when a dialog blocks it, without retrying.

    Playwright waits for dialog handling inside clicks/navigation. Cancel only
    that local waiter so the next tool can review the pending dialog. The page
    effect may have started, and its recovery record remains uncertain.
    """
    if name in {"respond_to_dialog", "handoff"} or getattr(session, "_handoff", None):
        return await session._perform(name, args)
    action = asyncio.create_task(session._perform(name, args))
    observer = asyncio.create_task(_wait_for_dialog(session))
    try:
        done, _ = await asyncio.wait((action, observer), return_when=asyncio.FIRST_COMPLETED)
        if observer in done and current_dialog(session):
            action.cancel()
            await asyncio.gather(action, return_exceptions=True)
            from browser_recovery import uncertain_action
            row = getattr(session, "_recovery", None)
            if row and row["outcome"] == "pending":
                uncertain_action(session, row)
            return dialog_snapshot(session)
        return await action
    finally:
        action.cancel()
        observer.cancel()
        await asyncio.gather(action, observer, return_exceptions=True)
