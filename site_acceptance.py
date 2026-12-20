"""Read-only, bounded observations of an exact deployment's public pages.

This records visible evidence, not a blanket claim that a site works. It uses
the existing approved browser and serializes the complete observation sequence
so another APRIL tool cannot change its active tab between checks.
"""
import asyncio
import hashlib
import json
import re
import time
from urllib.parse import urlsplit, urlunsplit

from chat import ChatError
from control_map import partial_controls

MAX_CHECKS = 12
MAX_SECONDS = 90
NOTE = ("These checks observe up to 24,000 visible characters, or the first 250 control candidates and 80 matching labels per page. "
        "They do not test forms, payments, sign-in, accessibility or hidden content. "
        "A matching phrase is evidence at the recorded time, not proof of every website behavior.")


def validate_checks(site_url, checks):
    from browser_tools import BrowserError, browser_url
    from connections import _redact
    try:
        base = urlsplit(browser_url(site_url, False))
    except BrowserError as exc:
        raise ChatError(str(exc)) from None
    origin = urlunsplit((base.scheme, base.netloc, "", "", ""))
    if not isinstance(checks, list) or not 1 <= len(checks) <= MAX_CHECKS:
        raise ChatError("Add one to twelve text or control checks for this website.")
    result = []
    for row in checks:
        if not isinstance(row, dict) or set(row) not in ({"path", "text"}, {"path", "text", "kind"}):
            raise ChatError("Each website check needs a path and expected visible text.")
        path, text = row["path"], row["text"]
        if (not isinstance(path, str) or not re.fullmatch(r"/[A-Za-z0-9/_~.\-]{0,300}", path)
                or "//" in path or any(part in {".", ".."} for part in path.split("/"))):
            raise ChatError("Use a plain site path such as / or /about. Queries, encoded paths and other origins are unavailable.")
        if (not isinstance(text, str) or not 1 <= len(text) <= 160 or not text.strip()
                or any(ord(char) < 32 or 127 <= ord(char) <= 159 or 0xD800 <= ord(char) <= 0xDFFF
                       or char in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069" for char in text)
                or _redact(text) != text):
            raise ChatError("Use 1 to 160 characters of ordinary visible text, without credentials or control characters.")
        selected = {"path": path, "text": text.strip(), "url": origin + path}
        kind = row.get("kind", "text")
        if kind not in ("text", "button", "link", "field"):
            raise ChatError("Choose text, button, link or field for each check.")
        if kind != "text":
            selected["kind"] = kind
        if selected in result:
            raise ChatError("Remove duplicate website checks.")
        result.append(selected)
    return result


def _page_matches(observed, expected):
    if not isinstance(observed, str):
        return False
    actual, target = urlsplit(observed), urlsplit(expected)
    return (actual.scheme, actual.netloc, actual.path.rstrip("/"), actual.query, actual.fragment) == (
        target.scheme, target.netloc, target.path.rstrip("/"), "", "")


def _snapshot(result, expected, tab=None):
    if not isinstance(result, dict):
        raise ChatError("The browser returned no usable website evidence.")
    snap = result.get("snapshot", result)
    if (result.get("error") or result.get("requires_user_input") or result.get("dialog")
            or not isinstance(snap, dict) or snap.get("dialog") or snap.get("requires_user_input")):
        raise ChatError("The website needs browser attention. Inspect its visible tab before checking again.")
    if (not _page_matches(snap.get("url"), expected)
            or not _page_matches(snap.get("frame_url", snap.get("url")), expected)
            or type(snap.get("tab")) is not int or (tab is not None and snap["tab"] != tab)):
        raise ChatError("The website navigated or changed its tab/frame. No check was accepted for a different page.")
    text = snap.get("text")
    if not isinstance(text, str) or len(text) > 24000:
        raise ChatError("The browser returned unbounded or unavailable page evidence.")
    return snap


def _control_match(snap, kind, label):
    """Only record unambiguous, enabled labels. Never retain controls or values."""
    # A match in the first window of a larger page may have an unseen twin.
    if partial_controls(snap) or len(snap.get("controls", [])) > 80:
        return False
    matches = []
    for control in snap.get("controls", [])[:80]:
        if not isinstance(control, dict) or not isinstance(control.get("label"), str):
            continue
        if " ".join(control["label"].casefold().split()) != " ".join(label.casefold().split()):
            continue
        tag, role, typ = control.get("tag"), control.get("role"), control.get("type")
        if typ in ("file", "password", "hidden"):
            continue
        button = tag == "button" or role == "button" or (tag == "input" and typ in ("submit", "button", "reset"))
        link = tag == "a" and bool(control.get("href")) and not button
        field = (tag in ("input", "textarea", "select") or control.get("editable")) and not button
        if {"button": button, "link": link, "field": field}[kind]:
            matches.append(control)
    return len(matches) == 1 and not any(matches[0].get(flag) for flag in ("ambiguous", "disabled", "readonly"))


async def observe_checks(run, checks, current):
    """The runner must hold the browser's operation lock for the entire call."""
    observations, tab = [], None
    for index, check in enumerate(checks):
        current()
        opened = await run("new_tab" if index == 0 else "open", {"url": check["url"]})
        current()
        snap = _snapshot(opened, check["url"], tab)
        tab = snap["tab"]
        kind = check.get("kind", "text")
        if kind == "text":
            waited = await run("wait_for_text", {"text": check["text"], "timeout_ms": 3000})
        else:
            waited = await run("find_controls", {"query": check["text"], "offset": 0})
        current()
        snap = _snapshot(waited, check["url"], tab)
        evidence = snap["text"]
        matched = " ".join(check["text"].casefold().split()) in " ".join(evidence.casefold().split())
        if kind != "text":
            matched = _control_match(snap, kind, check["text"])
        # Compute the result from the actual returned evidence. Never trust a
        # stale observation flag, model explanation, or hidden page field.
        observations.append({"path": check["path"], "text": check["text"], "url": snap["url"],
            "kind": kind, "matched": matched,
            "controls_incomplete": kind != "text" and (partial_controls(snap) or len(snap.get("controls", [])) > 80),
            "checked_at": time.time(), "tab": tab,
            "text_sha256": hashlib.sha256(evidence.encode("utf-8")).hexdigest(),
            "observed_characters": len(evidence),
            "text_truncated": bool(snap.get("coverage", {}).get("text_truncated"))})
    return {"checks": observations, "all_matched": all(row["matched"] for row in observations),
            "checked_at": time.time(), "note": NOTE}


async def check_browser(session, owner, checks, require_current):
    """Run only through the existing origin, dialog and network protections."""
    def current():
        require_current()
        if session._closed or session.owner != owner:
            raise ChatError("The browser session changed. Enable Browser for the current account.")
        status = session.status()
        if status.get("handoff") or status.get("dialog"):
            raise ChatError("Finish the browser handoff or website dialog before checking this site.")
    async def serial():
        async with session._operation_lock:
            from browser_dialogs import perform_observing_dialog
            current()
            async def run(name, arguments):
                current()
                result = await perform_observing_dialog(session, name, arguments)
                current()
                await session._persist()
                current()
                return result
            return await observe_checks(run, checks, current)
    current()
    future = asyncio.run_coroutine_threadsafe(serial(), session.loop)
    try:
        result = await asyncio.wait_for(asyncio.wrap_future(future), MAX_SECONDS)
        current()
        return result
    except TimeoutError:
        raise ChatError("Website observation reached its time limit. Inspect the visible tab; no site action was retried.") from None


def review_text(commit, checks):
    return ("Deployed commit: " + commit + "\n\n" + json.dumps(checks, ensure_ascii=False, indent=2) +
            "\n\nOpen these public pages in one new visible browser tab and observe their visible text or control labels. "
            "The browser may use this session's existing sign-ins. No forms are filled or submitted.\n\n" + NOTE)
