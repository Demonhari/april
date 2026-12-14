"""Plan a pinned local worktree for native review or standalone export.

The program uses no-checkout plus raw Git blobs so repository smudge/process
filters, hooks and submodules cannot execute while materializing the worktree.
"""
import os
from pathlib import Path
import re
import shutil
import stat
import time
import uuid

from chat import ChatError
from coding_paths import reviewable_path
from code_workspace import OMIT
from git_workspace import _run, capture_source


def _directory(path):
    path = Path(path)
    if not path.is_absolute() or path != path.resolve(strict=True) or any(part.is_symlink() for part in (path, *path.parents)):
        raise ChatError("Choose a real folder without symbolic links.")
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise ChatError("Choose a real folder.")
    return path, [info.st_dev, info.st_ino]


def _metadata_root(git_dir):
    # The original checkout must own its administrative directory. Git's
    # commondir indirection and a symlinked worktrees directory would otherwise
    # let `worktree add` mutate a path outside the reviewed repository.
    common = git_dir / "commondir"
    if common.exists() or common.is_symlink():
        raise ChatError("Git common-directory indirection is not supported by worktree setup. Select an ordinary original checkout.")
    worktrees = git_dir / "worktrees"
    if worktrees.exists() or worktrees.is_symlink():
        return _directory(worktrees)[1]
    return None


def worktree_plan(workspace, owner, parent, name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", name) or name in {".", ".."}:
        raise ChatError("Use a worktree folder name of 1–80 letters, numbers, dots, underscores or hyphens.")
    folder, identity = _directory(workspace._require(owner))
    git_dir = folder / ".git"
    if not git_dir.is_dir() or git_dir.is_symlink():
        raise ChatError("Select the original Git checkout when exporting an isolated worktree.")
    git_dir, git_identity = _directory(git_dir)
    worktrees_identity = _metadata_root(git_dir)
    parent, parent_identity = _directory(parent)
    if parent == folder or folder in parent.parents or parent == git_dir or git_dir in parent.parents:
        raise ChatError("Choose a worktree destination outside the current repository.")
    destination = parent / name
    if destination.exists() or destination.is_symlink():
        raise ChatError("The worktree destination already exists. Choose a different name or parent; existing files are never replaced.")
    source = capture_source(workspace, owner)
    executable = shutil.which("git")
    if not executable or Path(executable).resolve().is_relative_to(folder):
        raise ChatError("Install Git outside the selected workspace first.")
    def read(args, input_bytes=b"", limit=2_000_000):
        workspace._require(owner)
        code, raw, limited = _run(executable, folder, args, input_bytes, limit)
        if code or limited:
            raise ChatError("Git worktree inspection failed or exceeded its bound.")
        return raw
    entries = []
    for record in read(["ls-tree", "-rz", "--full-tree", source["head"]]).split(b"\0"):
        if not record:
            continue
        try:
            meta, path = record.split(b"\t", 1)
            mode, kind, blob = meta.decode("ascii").split()
            path = path.decode("utf-8", "strict")
        except (UnicodeError, ValueError):
            raise ChatError("A tracked Git path cannot be represented safely.") from None
        if (not reviewable_path(path) or any(part in OMIT for part in path.split("/"))
                or kind != "blob" or mode not in {"100644", "100755"}):
            raise ChatError("This checkout contains protected, generated, symlink or submodule tracked paths. Review its worktree setup locally first.")
        entries.append({"path": path, "mode": mode, "blob": blob})
        if len(entries) > 1500:
            raise ChatError("Worktree setup supports at most 1,500 ordinary tracked files.")
    ids = sorted({entry["blob"] for entry in entries})
    sizes = {}
    if ids:
        raw = read(["cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)"], ("\n".join(ids) + "\n").encode("ascii"))
        for line in raw.decode("ascii", "strict").splitlines():
            fields = line.split()
            if len(fields) != 3 or fields[0] not in ids or fields[1] != "blob" or not fields[2].isdigit() or int(fields[2]) > 8 * 1024 * 1024:
                raise ChatError("A committed file is unavailable or larger than 8 MiB.")
            sizes[fields[0]] = int(fields[2])
    if len(sizes) != len(ids) or sum(sizes[entry["blob"]] for entry in entries) > 64_000_000:
        raise ChatError("The committed checkout exceeds the 64 MB worktree setup bound.")
    for entry in entries:
        entry["bytes"] = sizes[entry["blob"]]
    if capture_source(workspace, owner)["digest"] != source["digest"]:
        raise ChatError("The selected source changed. Prepare a fresh worktree setup.")
    return {"id": uuid.uuid4().hex, "source": str(folder), "source_identity": identity,
        "git_identity": git_identity, "worktrees_identity": worktrees_identity,
        "parent": str(parent), "parent_identity": parent_identity,
        "name": name, "head": source["head"], "source_digest": source["digest"],
        "uncommitted_changes": len(source["changes"]), "files": entries, "expires_at": time.time() + 86400}


def validate_plan(workspace, owner, plan):
    folder, identity = _directory(workspace._require(owner))
    _, git_identity = _directory(folder / ".git")
    worktrees_identity = _metadata_root(folder / ".git")
    parent, parent_identity = _directory(plan["parent"])
    if (str(folder) != plan["source"] or identity != plan["source_identity"] or git_identity != plan["git_identity"]
            or parent_identity != plan["parent_identity"] or time.time() > plan["expires_at"]
            or worktrees_identity != plan["worktrees_identity"]
            or (parent / plan["name"]).exists() or (parent / plan["name"]).is_symlink()
            or capture_source(workspace, owner)["digest"] != plan["source_digest"]):
        raise ChatError("The source or destination changed. Export a fresh worktree setup.")


def program(plan):
    return ("#!/usr/bin/env python3\n\"\"\"Review and run with Python 3.11+. Exported by APRIL; no credentials included.\"\"\"\nPLAN = " + repr(plan) + "\n" + Path(__file__).with_name("worktree_runtime.py").read_text(encoding="utf-8")).encode("utf-8")
