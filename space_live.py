"""Short-lived collaboration sessions for native Space pages, workbooks and slides.

The WebView only gets a local handle. A session permits conditional reads.
Each upload requires separate native confirmation of the exact replacement or note.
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
    commenter: str = ""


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
            "blocks" in row["content"] or row["content"].get("assets")):
        raise ChatError("Open a saved Markdown page, workbook or presentation without embedded images.")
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
    name = remote.get("member")
    if (remote.get("can_comment") is True and isinstance(name, str)
            and name.isprintable() and 1 <= len(name.strip()) <= len(name) <= 64):
        result["commenter"] = name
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
    link = secret_prompt("Join a shared Space item", "Enter the HTTPS invitation for this page, workbook or deck.")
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
    session.commenter = result.get("commenter","")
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


def _publish_note(bridge, session, scope, data):
    """A note posts only to the exact named invitation, version and host."""
    note = data.get("note")
    version = data.get("version")
    if (not session.commenter or set(data) != {"action","handle","version","note"}
            or type(version) is not int or not isinstance(note,str)
            or not 1 <= len(note.strip()) <= len(note) <= 1000
            or any(not c.isprintable() and c not in "\n\t" for c in note)):
        raise ChatError("Use a named comment or edit invitation and up to 1,000 characters.")
    item = _current(bridge, scope)
    latest = _view(item, _read(session, {}))
    if latest["version"]!=version or latest.get("commenter")!=session.commenter:
        raise ChatError("The invitation or revision changed. Check the shared copy before commenting.")
    payload = {"version":version,"note":note.strip()}
    if not bridge._confirm_native("Post this shared comment?",
            session.origin+"\nShared revision "+str(version)+" · invitation label "+session.commenter+
            "\nThis comment will be visible to readers with discussion access. It can contain private information."+
            "\n\n"+payload["note"]):
        return False
    _active(bridge,scope,session.handle)
    try:
        asyncio.run(exchange(session.origin,session.key,"comment",payload,account_key=session.account_key))
        _active(bridge,scope,session.handle)
        return {"posted":True,"version":version}
    except Exception:
        _close(bridge,session.handle)
        raise ChatError("Posting was not confirmed. Check the discussion before trying again.") from None


def live_action(bridge, chat, ident, revision, data):
    scope = (bridge._require(), chat, ident, revision)
    if data == {"action": "join"}:
        return _join(bridge, scope)
    handle = data.get("handle")
    if data.get("action") == "leave":
        _close(bridge, handle)
        return True
    session = _active(bridge, scope, handle)
    if data.get("action") == "comment":
        return _publish_note(bridge,session,scope,data)
    if (data.get("action") != "publish" or set(data) != {"action", "handle", "version", "content"}
            or type(data["version"]) is not int or not session.editor):
        raise ChatError("Use an edit invitation to publish a reviewed draft.")
    row = _current(bridge, scope)
    content = validate_content(row["kind"], row["title"], data["content"])
    if row["kind"] == "page" and set(content) != {"body"}:
        raise ChatError("Use a Markdown page.")
    text = content["body"] if row["kind"] == "page" else json.dumps(content, ensure_ascii=False, indent=2)
    if content.get("assets") or not text or len(text) > 120000 or len(text.encode()) > 480000:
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


def _merge_page(title, base, mine, remote):
    """Merge disjoint line edits. An ambiguous overlap stays in review."""
    from difflib import SequenceMatcher
    original = base["body"].splitlines(keepends=True)

    def edits(doc):
        lines = doc["body"].splitlines(keepends=True)
        if max(len(original), len(lines)) > 2000:
            raise ChatError("Compare concurrent edits manually for pages over 2,000 lines.")
        matcher = SequenceMatcher(None, original, lines, autojunk=False)
        return [(i, j, lines[x:y]) for tag, i, j, x, y in matcher.get_opcodes() if tag != "equal"]

    local = edits(mine)
    combined = list(local)
    conflicts = []
    for start, stop, replacement in edits(remote):
        if (start, stop, replacement) in local:
            continue
        # Distinct replacements can touch, while two insertions at one
        # boundary have no unambiguous order.
        overlaps = [(a,b,lines) for a,b,lines in local
                    if (a < stop and start < b) or a == start]
        if overlaps:
            if len(conflicts)>=50:
                raise ChatError("Compare the shared page manually when more than 50 edits overlap.")
            def excerpt(lines):
                text = "".join(lines)
                return text if len(text)<=2000 else text[:2000]+"… [excerpt]"
            conflicts.append({"target":f"Page · shared edit at line {start+1}",
                              "mine":excerpt(line for _,_,lines in overlaps for line in lines),
                              "shared":excerpt(replacement)})
        else:
            combined.append((start, stop, replacement))
    for start, stop, replacement in sorted(combined,reverse=True):
        original[start:stop] = replacement
    return {"content":validate_content("page",title,{"body":"".join(original)}),
            "saved":False, "conflicts":conflicts}


def _slide_values(group, prefix, output):
    """Record individual validated data fields, leaving types and counts fixed."""
    for key in list(group) if isinstance(group,dict) else range(len(group)):
        if key in ("type","shape","layout"):
            continue
        value = group[key]
        path = (*prefix,key)
        if isinstance(value,(dict,list)):
            _slide_values(value,path,output)
        else:
            output[path] = value
            group[key] = None


def merge_draft(kind, title, draft, operation):
    """Three-way merge by Markdown line, workbook cell or validated slide field."""
    from copy import deepcopy
    from space_editing import _workbook
    from space_workspace import encoded
    if not isinstance(operation,dict):
        raise ChatError("Choose a shared page, workbook or deck.")
    chosen = operation.get("shared_conflicts", [])
    if (kind not in ("page", "workbook", "presentation") or set(operation)-{"shared_conflicts"} != {"type","base","incoming"}
            or not isinstance(chosen, list) or len(chosen)>50 or kind=="page" and chosen
            or any(type(n) is not int or not 0<=n<50 for n in chosen) or len(chosen)!=len(set(chosen))):
        raise ChatError("Choose a shared page, workbook or deck and valid conflict decisions.")

    def checked(data):
        doc = validate_content(kind, title, data)
        if doc.get("assets") or "blocks" in doc:
            raise ChatError("Live sessions do not include embedded images or structured documents.")
        return _workbook(doc) if kind == "workbook" else doc

    base, mine, incoming = map(checked, (operation["base"], draft, operation["incoming"]))
    same = lambda a, b: encoded(a) == encoded(b)
    if chosen and (same(base,mine) or same(mine,incoming) or same(base,incoming)):
        raise ChatError("Check the conflicting fields again.")
    if same(base, mine) or same(mine, incoming):
        return {"content": incoming, "saved": False}
    if same(base, incoming):
        return {"content": mine, "saved": False}

    if kind == "page":
        return _merge_page(title,base,mine,incoming)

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
                slide.setdefault("notes","")
                _slide_values(slide,("slides",index),fields)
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
                # A moved element could receive an edit meant for its old
                # position. Reject recognizable reorders rather than guessing.
                other = candidate["slides"][i]
                for key in ("elements","metrics","headers","rows"):
                    if key in slide:
                        before = {encoded(value):n for n,value in enumerate(slide[key])}
                        if any(old != new and before.get(encoded(new),n) != n
                               for n,(old,new) in enumerate(zip(slide[key],other[key]))):
                            raise ChatError("The order of slide data may have changed. Compare the shared copy.")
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
                label = f"Slide {path[1]+1} · " + " ".join(str(part+1) if type(part) is int else part for part in path[2:])
            conflicts.append({"target":label, "mine":local[path], "shared":remote[path]})
            if len(conflicts)-1 not in chosen:
                continue
        target = draft
        for step in path[:-1]:
            target = target[step]
        target[path[-1]] = remote[path]
    if chosen and max(chosen) >= len(conflicts):
        raise ChatError("Check the conflicting fields again.")
    # Even disjoint edits might jointly create a formula cycle.
    return {"content": checked(draft), "conflicts": conflicts, "saved": False}
