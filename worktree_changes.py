"""Compare related checkouts. All destination changes require native review."""
import difflib
import hashlib
import os
import re
import shutil
import unicodedata
import uuid

from chat import ChatError
from git_workspace import capture_source, _read_source, _run
from code_workspace import MAX_FILE, OMIT
from coding_paths import reviewable_path


def branch(workspace, owner):
    code, raw, limited = _run(shutil.which("git"), workspace._require(owner),
                              ["symbolic-ref", "-q", "--short", "HEAD"], limit=512)
    if code == 1:
        return "(detached)"
    if code or limited:
        raise ChatError("Could not pin the current branch.")
    return raw.decode("utf8").strip()


def _committed(source, target, owner, left, right):
    if left == right:
        return left, {}, set()
    # A linked worktree shares objects. Separate clones need the commits
    # already available locally in at least one checkout. Never fetch here.
    git = shutil.which("git")
    for ws in (source, target):
        root = ws._require(owner)
        code, raw, limited = _run(git, root, ["merge-base", "--all", left, right], limit=256)
        if not code and not limited and re.fullmatch(rb"[0-9a-f]{40}\n", raw):
            break
    else:
        raise ChatError("Both commits and a unique common base must be available together. Fetch or resolve the history in Git first.")
    base = raw.decode().strip()

    def delta(head):
        if head == base:
            return {}
        code, raw, limited = _run(git, root, ["diff-tree", "-r", "--no-renames",
            "--no-textconv", "--no-ext-diff", "--raw", "-z", base, head, "--"], limit=2000000)
        if code or limited:
            raise ChatError("Could not compare the complete branch history.")
        parts = raw.split(b"\0")
        changes = {}
        for meta, name in zip(parts[::2], parts[1::2]):
            before, after = meta[1:].decode("ascii").split()[:2]
            path = name.decode("utf8")
            if not reviewable_path(path) or OMIT.intersection(path.split("/")):
                continue
            changes[path] = (before, after)
        return changes

    return base, delta(left), set(delta(right))


def compare(source, target, owner):
    if source.identity == target.identity:
        raise ChatError("Choose a separate worktree.")
    a, b = [capture_source(w, owner) for w in (source, target)]
    base, committed, modified = _committed(source, target, owner, a["head"], b["head"])
    modified.update(c["path"] for c in b["changes"])
    dirty = {c["path"]: c for c in a["changes"]}
    changes = []
    for path in sorted(set(dirty) | set(committed)):
        new, old = a["files"].get(path), b["files"].get(path)
        if old == new:
            continue
        modes = committed.get(path, ())
        blocked = (any(m not in {"000000", "100644", "100755"} for m in modes)
                   or dirty.get(path, {}).get("content_kind", "text") != "text"
                   or any(row and row["bytes"] > MAX_FILE for row in (old, new))
                   or bool(new and new["mode"] != (old["mode"] if old else "100644")))
        if not blocked:
            # Committed blobs don't have a content_kind in the source manifest.
            try:
                for ws, entry in ((source, new), (target, old)):
                    actual = _read(ws, owner, path)
                    if bool(actual) != bool(entry):
                        blocked = True  # Ignored or otherwise unlisted file on disk.
                    elif actual and actual[1:] != (entry["sha256"], entry["mode"]):
                        blocked = True
            except ChatError:
                blocked = True
        operation = "delete" if not new else "replace" if old else "create"
        changes.append(dict(path=path, operation=operation, conflict=path in modified,
                            committed=bool(modes), blocked=blocked))
    return dict(source=a["digest"], destination=b["digest"], base=base, changes=changes,
                source_head=a["head"], target_head=b["head"],
                source_branch=branch(source, owner), target_branch=branch(target, owner))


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


def describe(path, old, new, conflict=False):
    diff = []
    action = "Archive" if not new else ("Add" if not old else "Replace")
    diff.append(("\nCONFLICT — take source. " if conflict else "\n") +
                action + " " + path + "\n")
    # Keep missing final newlines visible in the approval diff.
    before, after = (item[0] if item else "" for item in (old, new))
    diff.extend(line if line.endswith("\n") else line + "\n\\ No final newline\n"
                for line in difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                               fromfile="old/"+path, tofile="new/"+path))
    return "".join(diff)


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
        actual = "delete" if not new else "replace" if old else "create"
        if choices[path]["operation"] != actual:
            raise ChatError("A file changed or was not listed at " + path)
        if not new and not old or new and new[2] == "100755" and not old:
            raise ChatError("The selected path or its permissions changed.")
        if old and new and old[2] != new[2]:
            raise ChatError("Resolve file mode differences in Git.")
        diff.append(describe(path, old, new, choices[path]["conflict"]))
        rows.append((path, old, new))
    diff = "".join(diff)
    if len(diff) > 39000 or sum(len(o[0].encode()) for _, o, _ in rows if o) > 8000000:
        raise ChatError("Choose fewer files for a complete review.")
    if not confirm(f"{source.folder} [{plan['source_branch']} @ {plan['source_head']}] → "
                   f"{target.folder} [{plan['target_branch']} @ {plan['target_head']}]\nBase {plan['base']}\n"
                   "Only selected paths change. Removed files move to hidden sibling backups. "
                   "The checkpoint restores previous text and keeps new files.\n" + diff):
        return False
    check()
    if compare(source, target, owner) != plan:
        raise ChatError("Source or destination changed. Refresh the comparison.")
    return apply_rows(target, owner, rows, check, source)


def apply_rows(target, owner, rows, check, source=None):
    paths = [p for p, old, _ in rows if old]
    cp = target.checkpoint(owner, "Before worktree transfer", paths)
    if cp["limited"] or cp["files"] != len(paths):
        raise ChatError("Could not checkpoint all destination files.")
    written, backups = [], []
    try:
        # Add and replace before retiring old names, including both sides of a rename.
        for path, old, new in sorted(rows, key=lambda row: row[2] is None):
            check()
            if (source is not None and _read(source, owner, path) != new) or _read(target, owner, path) != old:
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
