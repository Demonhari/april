"""Short-lived collaboration sessions for native Space workbooks and slides.

The WebView only gets a local handle. A session permits conditional reads.
Each upload requires separate native confirmation of the exact replacement.
"""
import asyncio
from dataclasses import dataclass
import json
import secrets
import threading
import time

from chat import ChatError
from native_secrets import secret_prompt
from space_collaboration import exchange, invitation, parse_copy
from space_workspace import validate_content


@dataclass(repr=False)
class _Session:
    handle: str
    scope: tuple
    origin: str
    key: str
    account_key: str | None
    deadline: float
    editor: bool
    presence: str
    reads: int = 0


def _close(bridge, handle):
    active = getattr(bridge, "_space_live", None)
    if active and active.handle == handle:
        bridge._space_live = None


def _current(bridge, scope):
    owner, chat, ident, revision = scope
    if bridge._require() != owner or bridge._chat_store(owner, chat) is not bridge.store:
        raise ChatError("Use the original saved conversation.")
    space = bridge.space_workspace
    row = space.get(owner, ident)
    space._context(owner, row, chat)
    if (type(revision) is not int or revision != row["revision"] or
            row["kind"] not in ("workbook", "presentation") or row["content"].get("assets")):
        raise ChatError("Open a current saved workbook or presentation without embedded images.")
    return row


def _active(bridge, scope, handle):
    session = getattr(bridge, "_space_live", None)
    if not session or session.handle != handle or session.scope != scope:
        raise ChatError("Join the shared item again.")
    if time.monotonic() >= session.deadline:
        _close(bridge, handle)
        raise ChatError("The live session ended. Join again to refresh this draft.")
    _current(bridge, scope)
    return session


def _read(session, data):
    return asyncio.run(exchange(session.origin, session.key, "read", data, account_key=session.account_key))


def _view(row, remote, previous=0):
    version = remote["version"]
    if version < previous or version > 2**53-1:
        raise ChatError("The shared version changed unexpectedly. Reopen the invitation.")
    result = {"version": version, "editable": remote.get("editable") is True, "notes": []}
    if version != previous:
        result["content"] = parse_copy(row, remote.get("body"))
    count = remote.get("editors")
    if type(count) is int and 0 <= count <= 64:
        result["editors"] = count
    comments = remote.get("comments")
    for entry in comments[:50] if isinstance(comments, list) else ():
        if (isinstance(entry, dict) and type(entry.get("version")) is int
                and isinstance(entry.get("note"), str) and isinstance(entry.get("name"), str)):
            result["notes"].append({"version": entry["version"], "name": entry["name"][:64],
                                    "text": entry["note"][:1000]})
    return result


def _join(bridge, scope):
    row = _current(bridge, scope)
    link = secret_prompt("Join a shared Space item", "Enter the HTTPS invitation for this workbook or deck.")
    if not link:
        return False
    origin, key = invitation(link)
    if not bridge._confirm_native("Read live changes for 15 minutes?",
            origin + "\nLoad the shared copy into the open draft for “" + row["title"] +
            "”. Check for edits and comments every three seconds while Space is visible. "
            "The host can count active editors. Invitation keys stay in native memory for this session. "
            "Nothing is saved locally or published automatically."):
        return False
    account_key = None
    if key.startswith("team."):
        key = key[5:]
        account_key = secret_prompt("Team invitation", "Enter only a team key issued by " + origin + ".")
        if not account_key:
            return False
    _current(bridge, scope)
    handle = secrets.token_hex(16)
    session = _Session(handle, scope, origin, key, account_key, time.monotonic()+900,
                       False, secrets.token_hex(16))
    result = _view(row, _read(session, {}))
    _current(bridge, scope)
    session.editor = result["editable"]
    bridge._space_live = session

    def expire():
        with bridge.guard:
            _close(bridge, handle)
    timer = threading.Timer(max(0, session.deadline-time.monotonic()), expire)
    timer.daemon = True
    timer.start()
    return {**result, "handle": handle, "origin": origin}


def poll(bridge, chat, ident, revision, data):
    """Release the application lock during network reads. Reject stale completions."""
    handle = data.get("handle")
    try:
        with bridge.guard:
            scope = (bridge._require(), chat, ident, revision)
            session = _active(bridge, scope, handle)
            version = data.get("version")
            if (set(data) != {"action", "handle", "version"} or type(version) is not int or
                    version < 1 or session.reads >= 320):
                raise ChatError("Reopen the live session.")
            session.reads += 1
            request = {"version": version}
            if session.editor:
                request["session"] = session.presence
        remote = _read(session, request)
        with bridge.guard:
            _active(bridge, scope, handle)
            return {"value": _view(_current(bridge, scope), remote, version)}
    except Exception:
        with bridge.guard:
            _close(bridge, handle)
        return {"error": "Live checks stopped. Check access and reopen the invitation. Your draft stays here."}


def live_action(bridge, chat, ident, revision, data):
    scope = (bridge._require(), chat, ident, revision)
    if data == {"action": "join"}:
        return _join(bridge, scope)
    handle = data.get("handle")
    if data.get("action") == "leave":
        _close(bridge, handle)
        return True
    session = _active(bridge, scope, handle)
    if (data.get("action") != "publish" or set(data) != {"action", "handle", "version", "content"}
            or type(data["version"]) is not int or not session.editor):
        raise ChatError("Use an edit invitation to publish a reviewed draft.")
    row = _current(bridge, scope)
    content = validate_content(row["kind"], row["title"], data["content"])
    text = json.dumps(content, ensure_ascii=False, indent=2)
    if content.get("assets") or len(text) > 120000 or len(text.encode()) > 480000:
        raise ChatError("Choose a draft without images within the sharing limit.")
    current = _read(session, {})
    prior = _view(row, current)
    if not prior["editable"] or data["version"] != prior["version"]:
        raise ChatError("Wait for incoming changes before publishing. Nothing was sent.")
    if not bridge._confirm_native("Publish to shared revision " + str(prior["version"]) + "?",
            session.origin + "\nReplace the shared copy for all readers. The local saved item stays unchanged."
            "\n\nPrevious text\n" + current["body"] + "\n\nReplacement\n" + text):
        return False
    _active(bridge, scope, handle)
    try:
        saved = asyncio.run(exchange(session.origin, session.key, "update",
                                     {"body": text, "version": prior["version"]},
                                     account_key=session.account_key))
        if saved["version"] != prior["version"]+1:
            raise ChatError("The resulting revision was not confirmed.")
        _active(bridge, scope, handle)
        return {"version": saved["version"], "content": content}
    except Exception:
        _close(bridge, handle)
        raise ChatError("Publication was not confirmed. Inspect the shared copy before trying again.") from None


def merge_draft(kind, title, draft, operation):
    """Three-way merge by literal cell or slide field, never by byte offset."""
    from copy import deepcopy
    from space_editing import _workbook
    from space_workspace import encoded
    if kind not in ("workbook", "presentation") or set(operation) != {"type", "base", "incoming"}:
        raise ChatError("Choose a shared workbook or deck.")

    def checked(data):
        doc = validate_content(kind, title, data)
        if doc.get("assets"):
            raise ChatError("Live sessions do not include images.")
        return _workbook(doc) if kind == "workbook" else doc

    base, mine, incoming = map(checked, (operation["base"], draft, operation["incoming"]))
    same = lambda a, b: encoded(a) == encoded(b)
    if same(base, mine) or same(mine, incoming):
        return {"content": incoming, "saved": False}
    if same(base, incoming):
        return {"content": mine, "saved": False}

    # Only stable rows/sheets and fixed slide layouts can be merged by field.
    def split(doc):
        skeleton = deepcopy(doc)
        fields = {}
        if kind == "workbook":
            for tab, sheet in enumerate(skeleton["sheets"]):
                for row_index, row in enumerate(sheet["rows"]):
                    for col, value in enumerate(row):
                        fields[("sheets", tab, "rows", row_index, col)] = value
                        row[col] = None
        else:
            for index, slide in enumerate(skeleton["slides"]):
                for key in ("title", "subtitle", "notes", "insight"):
                    if key in slide or key == "notes":
                        fields[("slides", index, key)] = slide.get(key, "")
                        slide[key] = ""
                for key in ("bullets", "left", "right"):
                    for slot, value in enumerate(slide.get(key, ())):
                        fields[("slides", index, key, slot)] = value
                        slide[key][slot] = ""
        return skeleton, fields

    layout, old = split(base)
    local_layout, local = split(mine)
    next_layout, remote = split(incoming)
    if not same(layout, local_layout) or not same(layout, next_layout):
        raise ChatError("The layout or sheet structure changed. Compare the new shared copy.")
    if kind == "presentation":
        for i, slide in enumerate(base["slides"]):
            for candidate in (mine, incoming):
                if slide["title"] != candidate["slides"][i]["title"] and any(
                        other["title"] == slide["title"] for other in candidate["slides"]):
                    raise ChatError("The slide order may have changed. Compare the new shared copy.")
    draft = deepcopy(mine)
    conflicts = []
    for path, value in old.items():
        if same(value, remote[path]) or same(local[path], remote[path]):
            continue
        if not same(value, local[path]):
            if kind == "workbook":
                _, tab, _, r, c = path
                label = f"{base['sheets'][tab]['name']} · row {r+1}, column {c+1}"
            else:
                label = f"Slide {path[1]+1} · {path[2]}" + (f" {path[3]+1}" if len(path)>3 else "")
            conflicts.append({"target":label, "mine":local[path], "shared":remote[path]})
            continue
        target = draft
        for step in path[:-1]:
            target = target[step]
        target[path[-1]] = remote[path]
    # Even disjoint edits might jointly create a formula cycle.
    return {"content": checked(draft), "conflicts": conflicts, "saved": False}
