"""Bounded Git evidence without status/diff filters, hooks or textconv.

Only plumbing that reads stored objects/index entries runs in Git. Working-file
diffs are produced in Python from descriptor-scoped reads. Repository-defined
clean/process filters must never execute merely because the owner opens a diff.
"""
import difflib
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import tempfile
import time

from chat import ChatError

MAX_OUTPUT = 200000
MAX_OBJECTS = 1200
MAX_BYTES = 8_000_000


def _run(executable, folder, args, input_bytes=b"", limit=MAX_OUTPUT):
    environment = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "C.UTF-8", "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1"}
    command = [executable, "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.hooksPath="+os.devnull,
        "-c", "protocol.allow=never", "-c", "protocol.ext.allow=never", "-c", "protocol.ssh.allow=never",
        "-c", "protocol.https.allow=never", "-c", "protocol.http.allow=never", "-c", "protocol.file.allow=never", *args]
    with tempfile.TemporaryFile() as stdin:
        stdin.write(input_bytes); stdin.seek(0)
        process = subprocess.Popen(command, cwd=folder, env=environment, stdin=stdin,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        selector, result, deadline = selectors.DefaultSelector(), bytearray(), time.monotonic()+8
        selector.register(process.stdout, selectors.EVENT_READ)
        limited, eof = False, False
        try:
            while time.monotonic() < deadline:
                if selector.select(.1):
                    chunk = os.read(process.stdout.fileno(), 16384)
                    if not chunk:
                        eof = True; break
                    result.extend(chunk)
                    if len(result) > limit:
                        limited = True; break
                elif process.poll() is not None:
                    continue
            else:
                limited = True
            if not eof and process.poll() is None:
                process.kill()
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait(timeout=2); limited = True
        finally:
            selector.close(); process.stdout.close()
            if process.poll() is None:
                process.kill(); process.wait(timeout=2)
        return process.returncode, bytes(result[:limit]), limited


def inspect(workspace, owner):
    from code_workspace import _private, MAX_FILE, MAX_FILES
    folder = workspace._require(owner)
    executable = shutil.which("git")
    if not executable or Path(executable).resolve().is_relative_to(folder):
        return {"available": False, "note": "Install Git outside the selected workspace to inspect changes."}
    root_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(root_fd)
        if (info.st_dev, info.st_ino) != workspace.identity:
            raise ChatError("The workspace changed. Select it again.")
    finally:
        os.close(root_fd)
    def run(args, input_bytes=b"", limit=MAX_OUTPUT):
        workspace._require(owner)
        return _run(executable, folder, args, input_bytes, limit)
    code, top, _ = run(["rev-parse", "--show-toplevel"])
    if code or Path(top.decode("utf-8", "replace").strip()).resolve() != folder:
        return {"available": True, "repository": False, "note": "Choose the Git repository's root folder to inspect its changes."}
    _, promisor, _ = run(["config", "--local", "--get-regexp", r"(^extensions\.partialclone$|^remote\..*\.promisor$)"])
    if promisor.strip():
        return {"available": True, "repository": False, "note": "This is a partial clone. Fetch its required objects yourself before using APRIL's offline Git view; automatic fetching is disabled."}
    _, raw_head, _ = run(["rev-parse", "--verify", "HEAD"])
    head = raw_head.decode("ascii", "ignore").strip()
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head):
        head = ""
    _, raw_tree, tree_cut = run(["ls-tree", "-rz", "--full-tree", head]) if head else (0, b"", False)
    _, raw_index, index_cut = run(["ls-files", "--stage", "-z"])
    _, raw_untracked, untracked_cut = run(["ls-files", "--others", "--exclude-standard", "-z"])
    def entries(raw, index=False):
        result, conflicts = {}, set()
        for record in raw.split(b"\0"):
            if b"\t" not in record:
                continue
            meta, path = record.split(b"\t", 1)
            try:
                path = path.decode("utf-8"); fields = meta.decode("ascii").split()
            except UnicodeError:
                continue
            if len(fields) != 3 or len(path)>1200 or any(_private(p) or p in {"", ".", ".."} for p in path.split("/")):
                continue
            mode, object_id = fields[0], fields[1] if index else fields[2]
            if mode not in {"100644", "100755"} or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", object_id):
                continue
            if index and fields[2] != "0":
                conflicts.add(path); continue
            if not index and fields[1] != "blob":
                continue
            result[path] = object_id
        return result, conflicts
    before, _ = entries(raw_tree)
    index, conflicts = entries(raw_index, True)
    tree = workspace.tree(owner)
    untracked = set(raw_untracked.decode("utf-8", "replace").split("\0"))
    working_paths = {row["path"] for row in tree["files"] if row["path"] in before or row["path"] in index or row["path"] in untracked}
    paths = sorted(set(before) | set(index) | working_paths)
    limited = tree_cut or index_cut or untracked_cut or tree["limited"] or len(paths) > MAX_FILES
    paths = paths[:MAX_FILES]
    object_ids = sorted({mapping[p] for mapping in (before, index) for p in paths if p in mapping})[:MAX_OBJECTS]
    request = ("\n".join(object_ids)+"\n").encode() if object_ids else b""
    _, sizes, cut = run(["cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)"], request)
    limited |= cut
    approved, total = [], 0
    for line in sizes.decode("ascii", "ignore").splitlines():
        fields = line.split()
        if len(fields) != 3 or fields[0] not in object_ids or fields[1] != "blob" or not fields[2].isdigit():
            continue
        size = int(fields[2])
        if size > MAX_FILE or total+size > MAX_BYTES:
            limited = True; continue
        approved.append(fields[0]); total += size
    request = ("\n".join(approved)+"\n").encode() if approved else b""
    _, blobs, cut = run(["cat-file", "--batch"], request, MAX_BYTES+MAX_OBJECTS*100)
    limited |= cut
    bodies, offset = {}, 0
    for ident in approved:
        end = blobs.find(b"\n", offset)
        if end < 0:
            limited = True; break
        fields = blobs[offset:end].split(); offset = end+1
        if len(fields) != 3 or fields[0] != ident.encode() or fields[1] != b"blob" or not fields[2].isdigit():
            limited = True; break
        size = int(fields[2])
        if size > MAX_FILE or offset+size >= len(blobs):
            limited = True; break
        raw = blobs[offset:offset+size]; offset += size+1
        try:
            if b"\x00" not in raw:
                bodies[ident] = raw.decode("utf-8")
        except UnicodeError:
            pass
    statuses, unstaged, staged, working_bytes = [], [], [], 0
    for path in paths:
        if path in conflicts:
            statuses.append("UU "+path); continue
        if path in before and before[path] not in bodies or path in index and index[path] not in bodies:
            limited = True; continue
        base = bodies.get(before.get(path), "")
        stage = bodies.get(index.get(path), "")
        try:
            if path in working_paths:
                current = workspace.read(owner, path)["body"]
            else:
                # A tracked file omitted by the listing may be oversized or a
                # symlink; never present it as a deletion without checking.
                with workspace._parent(owner, path) as (parent, leaf):
                    try:
                        os.stat(leaf, dir_fd=parent, follow_symlinks=False)
                    except FileNotFoundError:
                        current = ""
                    else:
                        limited = True; continue
        except (ChatError, OSError):
            limited = True; continue
        working_bytes += len(current.encode())
        if working_bytes > MAX_BYTES:
            limited = True; break
        if path not in index and path not in before:
            statuses.append("?? "+path); continue
        left = "A" if path not in before and path in index else "D" if path in before and path not in index else "M" if base != stage else " "
        right = "D" if path in index and path not in working_paths else "M" if stage != current else " "
        if left != " " or right != " ":
            statuses.append(left+right+" "+path)
        if stage != current:
            unstaged.extend(difflib.unified_diff(stage.splitlines(True), current.splitlines(True), fromfile="index/"+path, tofile="working/"+path))
        if base != stage:
            staged.extend(difflib.unified_diff(base.splitlines(True), stage.splitlines(True), fromfile="HEAD/"+path, tofile="index/"+path))
        if sum(map(len, unstaged))+sum(map(len, staged)) > MAX_OUTPUT:
            limited = True; break
    _, final_head, _ = run(["rev-parse", "--verify", "HEAD"])
    if head and final_head.decode("ascii", "ignore").strip() != head:
        raise ChatError("Git HEAD changed while reading the diff. Refresh it to inspect one revision.")
    return {"available": True, "repository": True, "head": head or "Unborn branch", "status": "\n".join(statuses),
        "diff": "".join(unstaged)[:MAX_OUTPUT], "staged_diff": "".join(staged)[:MAX_OUTPUT], "limited": bool(limited),
        "note": "Bounded raw-text comparison; repository filters, hooks, textconv and external diff programs were not executed."}
