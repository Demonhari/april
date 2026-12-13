"""Bounded Git evidence without status/diff filters, hooks or textconv.

Only plumbing that reads stored objects/index entries runs in Git. Working-file
diffs are produced in Python from descriptor-scoped reads. Repository-defined
clean/process filters must never execute merely because the owner opens a diff.
"""
import base64
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import stat
import tempfile
import time

from chat import ChatError
from coding_paths import reviewable_path

MAX_OUTPUT = 200000
MAX_OBJECTS = 1200
MAX_BYTES = 8_000_000
MAX_SOURCE_FILE_BYTES = 8 * 1024 * 1024
MAX_SOURCE_CHANGE_BYTES = 32 * 1024 * 1024


def _read_source(workspace, owner, relative, byte_limit=MAX_SOURCE_FILE_BYTES):
    """Read an ordinary project file without following any symlink component."""
    folder = workspace._require(owner)
    parts = relative.split("/")
    if not reviewable_path(relative):
        raise ChatError("This path is outside the reviewed source scope.")
    opened = []
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW); opened.append(fd)
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino) != workspace.identity:
            raise ChatError("The workspace changed. Select it again.")
        for part in parts[:-1]:
            fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd); opened.append(fd)
        file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(file_fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > byte_limit:
                raise ChatError("A source file is special or above the 8 MiB snapshot limit: " + relative)
            data = stream.read(byte_limit + 1)
            after = os.fstat(stream.fileno())
        current = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
        signature = lambda row: (row.st_dev, row.st_ino, row.st_size, row.st_mtime_ns, row.st_mode)
        if len(data) > byte_limit or signature(before) != signature(after) or signature(after) != signature(current):
            raise ChatError("A source file changed during inspection. Retry: " + relative)
        return data, "100755" if before.st_mode & 0o111 else "100644"
    except FileNotFoundError:
        return None
    except OSError:
        raise ChatError("A source path changed or contains a symbolic link: " + relative) from None
    finally:
        for fd in reversed(opened):os.close(fd)


def _stage_entries(raw, omitted):
    """Read the index independently of HEAD. A rename adds a new index path."""
    staged, excluded = {}, set()
    for record in raw.split(b"\0"):
        if not record:
            continue
        try:
            meta, name = record.split(b"\t", 1)
            mode, oid, stage = meta.decode("ascii").split()
            path = name.decode("utf-8")
        except (UnicodeError, ValueError):
            raise ChatError("Invalid Git index entry. Review it locally.") from None
        if stage != "0":
            raise ChatError("Resolve Git merge conflicts before preparing publication.")
        if not re.fullmatch(r"[0-9a-f]{40}", oid) or path in staged or path in excluded:
            raise ChatError("Ambiguous Git index entry.")
        if not reviewable_path(path) or set(path.split("/")) & omitted or mode not in {"100644", "100755"}:
            excluded.add(path)
        else:
            staged[path] = {"sha": oid, "mode": mode}
    return staged, excluded


def _stage_bodies(run, staged):
    """Read raw Git objects in one bounded batch, never through checkout filters."""
    ids = sorted({row["sha"] for row in staged.values()})
    if not ids:
        return {}
    data = run(["cat-file", "--batch"], 64_000_000 + len(ids)*100,
               ("\n".join(ids)+"\n").encode("ascii"))
    offset, bodies = 0, {}
    for oid in ids:
        end = data.find(b"\n", offset, offset+100)
        if end < 0 or not re.fullmatch(oid.encode()+rb" blob [0-9]+", data[offset:end]):
            raise ChatError("A staged object is missing or invalid.")
        size = int(data[offset:end].split()[-1])
        offset = end+1
        raw = data[offset:offset+size]
        if (size > MAX_SOURCE_FILE_BYTES or data[offset+size:offset+size+1] != b"\n"
                or hashlib.sha1(b"blob %d\0" % size + raw).hexdigest() != oid):
            raise ChatError("A staged blob exceeds 8 MiB or failed verification.")
        bodies[oid] = raw
        offset += size+1
    return bodies


def capture_source(workspace, owner, *, include_bodies=False, staged_only=False):
    """Pin raw local source and HEAD without Git filters, hooks, or network.

    The digest covers eligible tracked files and nonignored untracked files.
    Private paths, dependencies and ignored outputs are explicitly excluded;
    evidence must describe this scope rather than imply a complete machine image.
    """
    from code_workspace import OMIT
    folder = workspace._require(owner)
    executable = shutil.which("git")
    if not executable or Path(executable).resolve().is_relative_to(folder):
        raise ChatError("Install Git outside the selected workspace first.")
    if type(staged_only) is not bool:
        raise ChatError("Select workspace or staged changes.")
    def run(args, limit=2_000_000, payload=b""):
        workspace._require(owner)
        code, raw, limited = _run(executable, folder, args, payload, limit=limit)
        if limited or code:
            raise ChatError("Git source inspection failed or exceeded its bound. Inspect the repository locally.")
        return raw
    top = run(["rev-parse", "--show-toplevel"]).decode("utf-8", "strict").strip()
    if Path(top).resolve() != folder:
        raise ChatError("Select the Git repository root before preparing publication.")
    _, promisor, _ = _run(executable, folder, ["config", "--local", "--get-regexp", r"(^extensions\.partialclone$|^remote\..*\.promisor$)"])
    if promisor.strip():
        raise ChatError("Partial clones need their objects fetched outside APRIL before an exact source review.")
    head = run(["rev-parse", "--verify", "HEAD"]).decode("ascii", "strict").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        raise ChatError("GitHub publication needs an existing SHA-1 Git commit.")
    raw_tree = run(["ls-tree", "-rz", "--full-tree", head])
    raw_untracked = run(["ls-files", "--others", "--exclude-standard", "-z"])
    index_command = ["ls-files", "--stage", "-z"]
    raw_index = run(index_command)
    staged, protected = _stage_entries(raw_index, OMIT)
    if any(record.startswith(b"S ") for record in run(["ls-files", "-t", "-z"]).split(b"\0")):
        raise ChatError("Sparse checkout paths require a full checkout before source review.")
    tracked, excluded = {}, []
    for record in raw_tree.split(b"\0"):
        if not record:continue
        try:
            meta, raw_path = record.split(b"\t", 1)
            mode, kind, blob = meta.decode("ascii").split()
            path = raw_path.decode("utf-8", "strict")
        except (ValueError, UnicodeError):
            raise ChatError("A Git path cannot be represented safely for review.") from None
        if len(tracked) + len(excluded) >= 5000:
            raise ChatError("Source review supports at most 5,000 tracked paths.")
        if not reviewable_path(path) or any(part in OMIT for part in path.split("/")) or kind != "blob" or mode not in {"100644", "100755"}:
            excluded.append({"path": path[:300], "reason": "protected or unsupported tracked path"})
            continue
        tracked[path] = {"sha": blob, "mode": mode}
    try:
        untracked = {p.decode("utf-8", "strict") for p in raw_untracked.split(b"\0") if p}
    except UnicodeError:
        raise ChatError("An untracked Git path cannot be represented safely for review.") from None
    paths = set(tracked) | set(staged)
    outside_head = {row["path"] for row in excluded}
    if protected - outside_head or protected & set(tracked):
        raise ChatError("The index includes a new protected path or unsupported file type. Review it locally.")
    if staged_only and any(path not in tracked and entry["sha"] == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
                           for path,entry in staged.items()):
        # "git add -N" uses the empty blob as a placeholder. An actual staged
        # empty file has the same object ID. Ask Git which paths are committed.
        added = set(run(["diff","--cached","--no-ext-diff","--no-textconv","--no-renames",
                         "--ita-invisible-in-index","--name-only","--diff-filter=A","-z",head,"--"]).split(b"\0"))
        if any(path.encode() not in added for path in set(staged)-set(tracked)):
            raise ChatError("An intent-to-add path has no staged content. Stage it fully or unstage it.")
    if staged_only and outside_head - protected:
        raise ChatError("Staged changes remove an unsupported path. Review it locally.")
    for path in (() if staged_only else untracked):
        if reviewable_path(path) and not any(part in OMIT for part in path.split("/")):
            paths.add(path)
        else:
            excluded.append({"path": path[:300], "reason": "protected or generated untracked path"})
    if len(paths) > 1500:
        raise ChatError("Source review supports at most 1,500 eligible files. Narrow the project or review locally.")
    bodies = _stage_bodies(run, staged) if staged_only else {}
    manifest, changes, total, changed_bytes = {}, [], 0, 0
    for path in sorted(paths):
        if staged_only:
            entry = staged.get(path)
            value = (bodies[entry["sha"]], entry["mode"]) if entry else None
        else:
            value = _read_source(workspace, owner, path)
        previous = tracked.get(path)
        if value is None:
            if previous:
                manifest[path] = None
            if previous:changes.append({"path": path, "operation": "delete",
                "base_blob_sha": previous["sha"], "base_mode": previous["mode"]})
            continue
        raw, mode = value
        total += len(raw)
        if total > 64_000_000:
            raise ChatError("The source snapshot exceeds 64 MB. Use a smaller reviewable workspace.")
        digest = hashlib.sha256(raw).hexdigest()
        blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        manifest[path] = {"sha256": digest, "mode": mode, "bytes": len(raw)}
        if previous and previous == {"sha": blob, "mode": mode}:continue
        row = {"path": path, "operation": "replace" if previous else "create", "mode": mode,
               "sha256": digest, "bytes": len(raw), "blob_sha": blob}
        if previous:row.update(base_blob_sha=previous["sha"], base_mode=previous["mode"])
        try:
            if b"\0" in raw:raise ValueError()
            body=raw.decode("utf-8", "strict")
            row["content_kind"]="text" if len(raw)<=300000 else "large_text"
        except (ValueError, UnicodeError):
            row["content_kind"]="binary"
        if include_bodies:
            changed_bytes += len(raw)
            if changed_bytes > MAX_SOURCE_CHANGE_BYTES:
                raise ChatError("Changed source content exceeds the 32 MiB publication limit. Publish a smaller change.")
            if row["content_kind"] == "text":row["body"]=body
            else:row["content_base64"]=base64.b64encode(raw).decode("ascii")
        changes.append(row)
    if (head != run(["rev-parse", "--verify", "HEAD"]).decode().strip()
            or raw_index != run(index_command)
            or raw_untracked != run(["ls-files", "--others", "--exclude-standard", "-z"])):
        raise ChatError("The repository changed during source inspection. Retry.")
    workspace._require(owner)
    # Version the fingerprint so incomplete legacy snapshots cannot match new receipts.
    scope = {"format": 2, "head": head, "files": manifest, "excluded": sorted(excluded, key=lambda row:row["path"])}
    digest = hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {**scope, "digest": digest, "changes": changes, "file_count": len(manifest), "bytes": total,
        "staged_only": staged_only,
        "scope_note": ("Staged files only. Test results apply only when their exact captured source matches the index."
                       if staged_only else "Eligible tracked source and nonignored new files; ignored dependencies, private paths and generated outputs are outside this source digest.")}


def _run(executable, folder, args, input_bytes=b"", limit=MAX_OUTPUT, *, index_file=None):
    environment = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "C.UTF-8", "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1"}
    if index_file is not None:
        environment["GIT_INDEX_FILE"] = str(index_file)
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
