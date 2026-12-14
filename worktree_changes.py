"""Compare two checkouts on one base. All destination changes require native review."""
import difflib
import hashlib
import os
import unicodedata
import uuid

from chat import ChatError
from git_workspace import capture_source, _read_source
from code_workspace import MAX_FILE


def compare(source, target, owner):
    if source.identity == target.identity:
        raise ChatError("Choose a separate worktree.")
    a, b = [capture_source(w, owner) for w in (source, target)]
    if a["head"] != b["head"]:
        raise ChatError("Choose checkouts at the same commit. Merge different commits in Git.")
    modified = {c["path"] for c in b["changes"]}
    changes = []
    for c in a["changes"]:
        path = c["path"]
        if a["files"].get(path) == b["files"].get(path):
            continue
        blocked = (c.get("content_kind", "text") != "text" or
                   c.get("mode") == "100755" and c.get("base_mode") != "100755" or
                   c.get("mode") and c.get("base_mode") and c["mode"] != c["base_mode"])
        changes.append(dict(path=path, operation=c["operation"], conflict=path in modified,
                            blocked=bool(blocked)))
    return dict(source=a["digest"], destination=b["digest"], base=a["head"], changes=changes)


def _read(ws, owner, path):
    pair = _read_source(ws, owner, path, MAX_FILE)
    if pair is None:
        return None
    if b"\0" in pair[0]:
        raise ChatError("Choose only text paths.")
    try:
        return pair[0].decode(), hashlib.sha256(pair[0]).hexdigest(), pair[1]
    except UnicodeError:
        raise ChatError("Choose UTF-8 text.") from None


def _folders(ws, owner, path):
    # Validate each ancestor again via the workspace's pinned root descriptor.
    pieces = path.split("/")
    for n in range(1, len(pieces)):
        with ws._parent(owner, "/".join(pieces[:n])) as (fd, name):
            try:
                os.mkdir(name, mode=0o700, dir_fd=fd)
            except FileExistsError:
                pass


def transfer(source, target, owner, selection, confirm, check):
    plan = compare(source, target, owner)
    choices = {r["path"]: r for r in plan["changes"]}
    if (not isinstance(selection, dict) or set(selection) != {"source", "destination", "paths"}
            or any(selection[k] != plan[k] for k in ("source", "destination"))
            or not isinstance(selection["paths"], list) or not 1 <= len(selection["paths"]) <= 100):
        raise ChatError("Refresh both folders and select 1–100 changes.")
    seen, rows, diff = set(), [], []
    for path in selection["paths"]:
        if not isinstance(path, str) or path not in choices or choices[path]["blocked"]:
            raise ChatError("Refresh the list and choose supported text changes.")
        key = unicodedata.normalize("NFC", path).casefold()
        if key in seen:
            raise ChatError("Duplicate or case-conflicting paths need manual review.")
        seen.add(key)
        old, new = _read(target, owner, path), _read(source, owner, path)
        if not choices[path]["conflict"] and choices[path]["operation"] == "create" and old:
            raise ChatError("The destination already has an unlisted file at " + path)
        if not new and not old or new and new[2] == "100755" and not old:
            raise ChatError("The selected path or its permissions changed.")
        if old and new and old[2] != new[2]:
            raise ChatError("Resolve file mode differences in Git.")
        action = "Archive" if not new else ("Add" if not old else "Replace")
        diff.append(("\nCONFLICT — take source. " if choices[path]["conflict"] else "\n") +
                    action + " " + path + "\n")
        # Keep missing final newlines visible in the approval diff.
        before, after = (item[0] if item else "" for item in (old, new))
        diff.extend(line if line.endswith("\n") else line + "\n\\ No final newline\n"
                    for line in difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                                   fromfile="old/"+path, tofile="new/"+path))
        rows.append((path, old, new))
    diff = "".join(diff)
    if len(diff) > 39000 or sum(len(o[0].encode()) for _, o, _ in rows if o) > 8000000:
        raise ChatError("Choose fewer files for a complete review.")
    if not confirm(f"{source.folder} → {target.folder}\nBase {plan['base']}\n"
                   "Only selected paths change. Removed files move to hidden sibling backups. "
                   "The checkpoint restores previous text and keeps new files.\n" + diff):
        return False
    check()
    if compare(source, target, owner) != plan:
        raise ChatError("Source or destination changed. Refresh the comparison.")
    paths = [p for p, old, _ in rows if old]
    cp = target.checkpoint(owner, "Before worktree transfer", paths)
    if cp["limited"] or cp["files"] != len(paths):
        raise ChatError("Could not checkpoint all destination files.")
    written, backups = [], []
    try:
        # Add and replace before retiring old names, including both sides of a rename.
        for path, old, new in sorted(rows, key=lambda row: row[2] is None):
            check()
            if _read(source, owner, path) != new or _read(target, owner, path) != old:
                raise ChatError("Files changed during transfer.")
            if new:
                _folders(target, owner, path)
                target._write(owner, path, new[0], old[1] if old else None)
            else:
                with target._parent(owner, path) as (fd, name):
                    backup = ".april-recovered-" + uuid.uuid4().hex
                    if hashlib.sha256(target._read_at(fd, name)).hexdigest() != old[1]:
                        raise ChatError("Destination changed.")
                    os.rename(name, backup, src_dir_fd=fd, dst_dir_fd=fd)
                    backups.append(path.removesuffix(name) + backup)
            written.append(path)
    except (OSError, ChatError) as exc:
        raise ChatError(f"Stopped after {len(written)} paths. Check the destination and checkpoint {cp['id']}. {exc}") from None
    finally:
        target.seal(owner, cp["id"])
    return {"count": len(written), "checkpoint": cp["id"], "backups": backups}
