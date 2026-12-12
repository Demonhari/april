"""Explicit index-only edits for ordinary tracked text files in a local checkout."""
import difflib
import hashlib
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path

from chat import ChatError
from coding_paths import reviewable_path
from git_workspace import _read_source, _run

_LIMIT = 160000


def _git(folder, args, data=b"", index=None):
    executable = shutil.which("git")
    if not executable or Path(executable).resolve().is_relative_to(folder):
        raise ChatError("Install Git outside the workspace.")
    rc, body, cut = _run(executable, folder, args, data, limit=_LIMIT, index_file=index)
    if rc or cut:
        raise ChatError("Git could not process this selection. Check the index and refresh the diff.")
    return body


def _snapshot(workspace, owner, path, unstage):
    folder = workspace._require(owner)
    directory = folder / ".git"
    if (not reviewable_path(path) or not re.fullmatch(r"[A-Za-z0-9_./ -]+", path)
            or type(unstage) is not bool or directory.is_symlink() or not directory.is_dir()
            or (directory / "commondir").exists() or (directory / "objects").is_symlink()
            or (directory / "objects/info/alternates").exists()):
        raise ChatError("Choose ordinary tracked text in a standalone checkout.")
    index = directory / "index"
    if not stat.S_ISREG(index.lstat().st_mode) or index.stat().st_size > 16000000:
        raise ChatError("Unsupported Git index.")
    before = index.read_bytes()
    head = _git(folder, ["rev-parse", "--verify", "HEAD"]).strip()
    row = _git(folder, ["ls-files", "-s", "-z", "--", path])
    match = re.fullmatch(rb"(100(?:644|755)) ([0-9a-f]{40}) 0\t"+re.escape(path.encode())+rb"\0", row)
    if not match:
        raise ChatError("Choose one tracked, conflict-free text file.")
    mode, blob = match.groups()
    raw = _git(folder, ["cat-file", "blob", blob.decode()])
    if unstage:
        target = _git(folder, ["cat-file", "blob", head.decode()+":"+path])
    else:
        selected = _read_source(workspace, owner, path, _LIMIT)
        if not selected or selected[1].encode() != mode:
            raise ChatError("Select a modified file without mode changes.")
        target = selected[0]
    if any(b"\0" in data or data.count(b"\n") > 4000 or (data and not data.endswith(b"\n"))
           for data in (raw, target)):
        raise ChatError("Choose bounded UTF-8 source with a final newline.")
    try:
        left, right = (data.decode().splitlines(True) for data in (raw, target))
    except UnicodeError:
        raise ChatError("This file needs a UTF-8 text diff.") from None
    groups = list(difflib.SequenceMatcher(None, left, right).get_grouped_opcodes(3))
    digest = hashlib.sha256(b"\0".join([str(folder).encode(), str(workspace.identity).encode(),
        owner.encode(), path.encode(), str(unstage).encode(), head, hashlib.sha256(before).digest(), blob, target])).hexdigest()
    return index, before, digest, mode, left, right, groups


def _diff(path, left, right):
    return "".join(difflib.unified_diff(left, right, "index/"+path, "proposed/"+path))


def list_hunks(workspace, owner, path, unstage):
    _, _, digest, _, left, right, groups = _snapshot(workspace, owner, path, unstage)
    if not 1 <= len(groups) <= 100:
        raise ChatError("Select a file with 1–100 changed blocks.")
    diff = _diff(path, left, right)
    return {"digest": digest, "diff": diff, "count": len(groups)}


def change_index(workspace, owner, path, unstage, digest, selection, confirm):
    index, before, key, mode, left, right, groups = _snapshot(workspace, owner, path, unstage)
    if (digest != key or not isinstance(selection, list) or not 1 <= len(selection) <= len(groups) <= 100
            or any(type(x) is not int or not 0 <= x < len(groups) for x in selection)
            or sorted(set(selection)) != selection):
        raise ChatError("Refresh Git changes and select the blocks again.")
    updated = left[:]
    for i in reversed(selection):
        group = groups[i]
        updated[group[0][1]:group[-1][2]] = right[group[0][3]:group[-1][4]]
    diff = _diff(path, left, updated)
    if not diff or len(diff) > 18000:
        raise ChatError("Select fewer changed lines for a readable native review.")
    if not confirm("Unstage selected changes?" if unstage else "Stage selected changes?",
                   "Only the local Git index will change. Your files stay on disk.\n"+diff):
        return False
    folder = workspace._require(owner)
    if _snapshot(workspace, owner, path, unstage)[2] != digest:
        raise ChatError("The selected source or index changed during review.")
    data = "".join(updated).encode()
    expected = hashlib.sha1(b"blob %d\0" % len(data)+data).hexdigest().encode()
    # Prepare a private copy. Git's index.lock prevents concurrent writers
    # during the final comparison and atomic swap.
    with tempfile.TemporaryDirectory(dir=index.parent) as temp:
        copy = Path(temp) / "index"
        copy.write_bytes(before)
        actual = _git(folder, ["hash-object", "--no-filters", "-w", "--stdin"], data).strip()
        if actual != expected:
            raise ChatError("Unexpected Git object identity.")
        _git(folder, ["update-index", "-z", "--index-info"],
             mode+b" "+actual+b"\t"+path.encode()+b"\0", copy)
        lock = index.with_name("index.lock")
        try:
            with lock.open("xb") as out:
                try:
                    if workspace._require(owner) != folder or index.is_symlink() or index.read_bytes() != before:
                        raise ChatError("The Git index changed. Refresh the diff.")
                    out.write(copy.read_bytes())
                    out.flush()
                    os.fsync(out.fileno())
                    os.replace(lock, index)
                except BaseException:
                    lock.unlink(missing_ok=True)
                    raise
        except FileExistsError:
            raise ChatError("Git is busy. Refresh after the current operation finishes.") from None
    return True
