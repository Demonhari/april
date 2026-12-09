"""Owner-only browser handoff, with no page reads until explicit resumption."""
import secrets
from urllib.parse import urlsplit, urlunsplit


def handoff_status(session):
    row = getattr(session, "_handoff", None)
    if not row:
        return None
    # Do not inspect page state while the owner is completing a sensitive step.
    return {key: row[key] for key in ("handoff_id", "reason", "origin", "status")}


def invalidate_controls(session):
    session._elements = {}
    session._frames = {}
    session._selected_frame = None
    session._snapshot_url = None
    session._snapshot_frame_url = None
    session._visual_snapshot = None


async def begin_handoff(session, reason):
    from browser_tools import BrowserError, _origin, browser_url
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
        raise BrowserError("Explain the manual browser step in at most 1,000 characters.")
    if session._closed:
        raise BrowserError("Browser session has ended.")
    if getattr(session, "_handoff", None):
        return {**handoff_status(session), "requires_user_input": True}
    page = session._page
    url = browser_url(page.url, session.allow_local)
    if _origin(url) not in session._domains:
        raise BrowserError("Open an approved page before handing it to the owner.")
    parts = urlsplit(url)
    origin = urlunsplit((parts.scheme, parts.netloc, "", "", ""))
    row = {"handoff_id": secrets.token_urlsafe(24), "owner": session.owner, "page": page,
           "origin": origin, "reason": reason.strip(), "status": "awaiting_user"}
    session._handoff = row
    invalidate_controls(session)
    try:
        await page.bring_to_front()
    except Exception:
        if session._handoff is row:
            session._handoff = None
        raise BrowserError("The browser tab could not be shown. Reopen Browser before trying again.") from None
    if session._closed or session._handoff is not row:
        raise BrowserError("The browser handoff was cancelled.")
    return {**handoff_status(session), "requires_user_input": True,
            "note": "Browser tools are paused. Complete the manual step in the visible browser, then choose Resume browser in APRIL. Do not send passwords or one-time codes in chat."}


async def resume_handoff(session, owner, ident):
    """Called only by the native owner UI, never registered as a model tool."""
    from browser_tools import BrowserError, _origin, browser_url, network_url
    row = getattr(session, "_handoff", None)
    if session._closed or owner != session.owner or not row or row["owner"] != owner or row["handoff_id"] != ident:
        raise BrowserError("This browser handoff ended or belongs to another account. Start a new browser session.")
    page = row["page"]
    if page.is_closed() or page not in getattr(session, "_tabs", {}).values():
        raise BrowserError("The handed-off tab closed. Close this browser session and enable it again.")
    url = browser_url(page.url, session.allow_local)
    await network_url(url, session.allow_local)
    # Resuming is one explicit review of the current page, even if the owner
    # navigated within the original site. Never infer that login succeeded.
    await session._confirm("Resume browser assistance?", "Allow APRIL to inspect the current page again?\n" + urlsplit(url).netloc +
                           "\nFinish or close website dialogs and check that passwords, one-time codes and sensitive details are no longer visible. Previous controls will not be reused.")
    if session._closed or session.owner != owner or session._handoff is not row or page.is_closed() or page.url != url or page not in session._tabs.values():
        raise BrowserError("The browser changed during resumption. Review the current page again.")
    session._domains.add(_origin(url))
    session._page = page
    from browser_dialogs import forget_dialog
    forget_dialog(session, page)
    invalidate_controls(session)
    session._handoff = None
    return {"status": "resumed", "origin": urlunsplit((urlsplit(url).scheme, urlsplit(url).netloc, "", "", "")),
            "note": "Browser assistance is enabled again. Submit a follow-up to continue; APRIL will take a fresh snapshot. No action was replayed and sign-in success has not been inferred."}
