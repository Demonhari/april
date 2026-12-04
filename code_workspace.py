"""Owner-facing file editor, git evidence and reversible text checkpoints.

This is not a model execution tool. It exposes bounded text files from a native
selected folder. Commands are delegated to the existing Codex sandbox through
the bridge, never executed by this module. Git commands here are fixed reads.
"""
import difflib
from contextlib import contextmanager
import hashlib
import json
import os
import itertools
from pathlib import Path, PurePosixPath
import stat
import time
import uuid
import zlib

from chat import ChatError
from workspace_files import BLOCKED

MAX_FILE = 300_000
MAX_FILES = 600
MAX_SNAPSHOT = 8_000_000
OMIT = frozenset({".git", ".venv", ".venv-chat", "node_modules", "__pycache__", ".april-build", "dist", "build", ".next", ".DS_Store"})


def _private(name):
    return (name in OMIT or name.startswith(".") or BLOCKED.search(name) is not None or name.lower() in {"auth.json", "oauth.json"} or
            any(ord(c)<32 or ord(c)==127 for c in name) or
            name.lower().endswith((".pem", ".key", ".p12", ".pfx", ".keystore")))


def _sha(data):
    return hashlib.sha256(data).hexdigest()


class CodingWorkspace:
    def __init__(self, store, data_directory):
        self.store, self.data_directory = store, Path(data_directory).resolve()
        self.owner = self.folder = self.identity = None
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS code_checkpoints(
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, folder TEXT NOT NULL,
                label TEXT NOT NULL, created REAL NOT NULL, snapshot BLOB NOT NULL,
                after_json TEXT, limited INTEGER NOT NULL DEFAULT 0)""")

    def enable(self, owner, folder, approve):
        raw = Path(folder)
        if raw.is_symlink() or not raw.is_absolute():
            raise ChatError("Select a real project folder.")
        folder = raw.resolve(strict=True)
        if not folder.is_dir() or folder in {Path.home().resolve(), Path(folder.anchor)}:
            raise ChatError("Choose a project folder, not your home folder or disk.")
        if folder == self.data_directory or self.data_directory in folder.parents or folder in self.data_directory.parents:
            raise ChatError("APRIL account data cannot be opened as a coding workspace.")
        if approve("Open this coding workspace?\n\n" + str(folder) +
                   "\n\nAPRIL can display and save text files you select. Saves use conflict checks and text checkpoints. "
                   "Hidden credential files, symbolic links, dependencies and large/binary files are excluded. "
                   "Code execution is enabled separately through Local work.") is not True:
            return False
        info = folder.stat()
        self.owner, self.folder, self.identity = owner, folder, (info.st_dev, info.st_ino)
        return self.status(owner)

    def disable(self):
        self.owner = self.folder = self.identity = None
        return True

    def _require(self, owner):
        if not self.folder or self.owner != owner:
            raise ChatError("Choose a coding workspace for this account first.")
        try:
            info = self.folder.stat()
            valid = not self.folder.is_symlink() and (info.st_dev, info.st_ino) == self.identity
        except OSError:
            valid = False
        if not valid:
            self.disable()
            raise ChatError("The selected workspace changed. Choose it again.")
        return self.folder

    def status(self, owner):
        if not self.folder or owner != self.owner:
            return {"enabled": False}
        self._require(owner)
        return {"enabled": True, "folder": str(self.folder), "name": self.folder.name,
                "max_file_bytes": MAX_FILE, "checkpoint_limit_bytes": MAX_SNAPSHOT}

    def _path(self, owner, relative, allow_new=False):
        folder = self._require(owner)
        if not isinstance(relative, str) or not relative or len(relative) > 1200 or "\\" in relative or "\x00" in relative:
            raise ChatError("Choose a file within the coding workspace.")
        p = PurePosixPath(relative)
        if p.is_absolute() or any(part in {".", ".."} or _private(part) for part in p.parts):
            raise ChatError("This path is outside the editable workspace files.")
        path = folder
        for part in p.parts:
            path /= part
            if path.is_symlink():
                raise ChatError("Symbolic links cannot be opened or changed.")
        if not path.parent.is_dir() or not allow_new and not path.is_file():
            raise ChatError("The selected file is unavailable.")
        if not path.resolve().is_relative_to(folder):
            raise ChatError("The selected file is outside the workspace.")
        return path

    @contextmanager
    def _parent(self, owner, relative):
        """Walk from a pinned root descriptor; no path component follows links."""
        folder = self._require(owner)
        if (not isinstance(relative, str) or not relative or len(relative)>1200 or
                "\\" in relative or "\x00" in relative or relative.startswith("/")):
            raise ChatError("Choose a file within the coding workspace.")
        parts = relative.split("/")
        if any(not part or part in {".", ".."} or _private(part) for part in parts):
            raise ChatError("This path is outside the editable workspace files.")
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        opened = []
        try:
            fd = os.open(folder, flags); opened.append(fd)
            info = os.fstat(fd)
            if (info.st_dev, info.st_ino) != self.identity:
                raise ChatError("The workspace changed. Select it again.")
            for part in parts[:-1]:
                fd = os.open(part, flags, dir_fd=fd); opened.append(fd)
            yield fd, parts[-1]
        except OSError:
            raise ChatError("The selected file or its parent changed or is unavailable.") from None
        finally:
            for fd in reversed(opened):
                os.close(fd)

    @staticmethod
    def _read_at(parent, name):
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
                raise ChatError("The editor supports ordinary UTF-8 files up to 300 KB.")
            data = stream.read(MAX_FILE + 1)
        if len(data) > MAX_FILE or b"\x00" in data:
            raise ChatError("This file is binary or too large for the editor.")
        return data

    def read(self, owner, relative):
        with self._parent(owner, relative) as (parent, name):
            data = self._read_at(parent, name)
        try:
            text = data.decode("utf-8")
        except UnicodeError:
            raise ChatError("This file is not UTF-8 text.") from None
        if len(data) > MAX_FILE or "\x00" in text:
            raise ChatError("This file is binary or too large for the editor.")
        return {"path": relative, "body": text, "sha256": _sha(data), "bytes": len(data)}

    def tree(self, owner):
        folder = self._require(owner)
        result, limited = [], False
        visited = 0
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        def walk(fd, prefix, depth):
            nonlocal visited, limited
            if depth > 20:
                limited = True; return
            with os.scandir(fd) as entries:
                names = sorted(item.name for item in itertools.islice(entries, max(1, 6001-visited)))
            for name in names:
                visited += 1
                if visited > 6000 or len(result) >= MAX_FILES:
                    limited = True; return
                if _private(name):
                    continue
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        child = os.open(name, flags, dir_fd=fd)
                        try: walk(child, prefix+name+"/", depth+1)
                        finally: os.close(child)
                    elif stat.S_ISREG(info.st_mode) and info.st_size <= MAX_FILE:
                        result.append({"path": prefix+name, "bytes": info.st_size})
                except OSError:
                    limited = True
        root = os.open(folder, flags)
        try:
            info = os.fstat(root)
            if (info.st_dev, info.st_ino) != self.identity:
                raise ChatError("The workspace changed. Select it again.")
            walk(root, "", 0)
        finally:
            os.close(root)
        return {"files": result, "limited": limited, "folder": str(folder)}

    def checkpoint(self, owner, label="Before local work", files=None):
        self._require(owner)
        with self.store.lock:
            count, stored = self.store.db.execute("SELECT count(*),coalesce(sum(length(snapshot)),0) FROM code_checkpoints WHERE owner=?", (owner,)).fetchone()
        if count >= 100 or stored >= 48*1024*1024:
            raise ChatError("The checkpoint limit is reached. Remove an old checkpoint in Coding workspace before continuing.")
        tree = self.tree(owner) if files is None else {"files": [{"path": path} for path in files], "limited": False}
        snapshot, total, limited = {}, 0, tree["limited"]
        for entry in tree["files"]:
            try:
                value = self.read(owner, entry["path"])
            except (ChatError, OSError):
                limited = True
                continue
            total += value["bytes"]
            if total > MAX_SNAPSHOT:
                limited = True
                break
            snapshot[value["path"]] = value["body"]
        ident = str(uuid.uuid4())
        payload = zlib.compress(json.dumps(snapshot, ensure_ascii=False).encode())
        with self.store.lock, self.store.db:
            count, stored = self.store.db.execute("SELECT count(*),coalesce(sum(length(snapshot)),0) FROM code_checkpoints WHERE owner=?", (owner,)).fetchone()
            if count >= 100 or stored + len(payload) > 48*1024*1024:
                raise ChatError("The checkpoint limit is reached. Remove an old checkpoint before continuing.")
            self.store.db.execute("INSERT INTO code_checkpoints VALUES(?,?,?,?,?,?,?,?)",
                (ident, owner, str(self.folder), str(label)[:160], time.time(),
                 payload, None, int(limited)))
        return {"id": ident, "files": len(snapshot), "limited": limited}

    def _checkpoint(self, owner, ident):
        self._require(owner)
        with self.store.lock:
            row = self.store.db.execute("SELECT * FROM code_checkpoints WHERE id=? AND owner=? AND folder=?",
                (ident, owner, str(self.folder))).fetchone()
        if not row:
            raise ChatError("Checkpoint not found for this workspace and account.")
        return dict(row)

    def seal(self, owner, ident):
        row = self._checkpoint(owner, ident)
        before = json.loads(zlib.decompress(row["snapshot"]))
        after = {}
        # A checkpoint rolls back only files it actually captured. New files and
        # omitted binary/large/credential files are never deleted by rollback.
        for relative in before:
            try:
                after[relative] = self.read(owner, relative)["sha256"]
            except (ChatError, OSError):
                after[relative] = None
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE code_checkpoints SET after_json=? WHERE id=? AND owner=?",
                                  (json.dumps(after), ident, owner))
        return self.list_checkpoints(owner)

    def list_checkpoints(self, owner):
        if not self.folder or self.owner != owner:
            return []
        with self.store.lock:
            return [dict(row) for row in self.store.db.execute(
                "SELECT id,label,created,limited,after_json IS NOT NULL AS ready FROM code_checkpoints WHERE owner=? AND folder=? ORDER BY created DESC LIMIT 100",
                (owner, str(self.folder)))]

    def remove_checkpoint(self, owner, ident):
        self._checkpoint(owner, ident)
        with self.store.lock, self.store.db:
            self.store.db.execute("DELETE FROM code_checkpoints WHERE id=? AND owner=?", (ident, owner))
        return True

    def _write(self, owner, relative, body, expected):
        with self._parent(owner, relative) as (parent, name):
            def current_hash():
                try: return _sha(self._read_at(parent, name))
                except FileNotFoundError: return None
            if current_hash() != expected:
                raise ChatError("The file changed since it was read. Reload it before saving.")
            mode = os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode & 0o777 if expected is not None else 0o600
            temporary = ".april-edit-"+uuid.uuid4().hex
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            try:
                with os.fdopen(fd, "wb") as stream:
                    os.fchmod(stream.fileno(), mode)
                    stream.write(body.encode("utf-8")); stream.flush(); os.fsync(stream.fileno())
                if current_hash() != expected:
                    raise ChatError("The file changed while saving. Reload it before trying again.")
                os.replace(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
                os.fsync(parent)
            finally:
                try: os.unlink(temporary, dir_fd=parent)
                except FileNotFoundError: pass

    def save(self, owner, relative, body, expected):
        if not isinstance(body, str) or len(body.encode("utf-8")) > MAX_FILE or "\x00" in body:
            raise ChatError("Save a UTF-8 text file under 300 KB.")
        before = self.read(owner, relative)
        if before["sha256"] != expected:
            raise ChatError("The file changed since it was opened. Reload before saving.")
        checkpoint = self.checkpoint(owner, "Before editing " + relative, [relative])
        self._write(owner, relative, body, expected)
        self.seal(owner, checkpoint["id"])
        return {**self.read(owner, relative), "checkpoint": checkpoint["id"]}

    def rollback_preview(self, owner, ident):
        row = self._checkpoint(owner, ident)
        if not row["after_json"]:
            raise ChatError("This checkpoint has no completed after-state. Review files manually.")
        before = json.loads(zlib.decompress(row["snapshot"]))
        after = json.loads(row["after_json"])
        changes, diff = [], []
        for relative, body in before.items():
            path = self._path(owner, relative, allow_new=True)
            current = self.read(owner, relative) if path.exists() else {"body": "", "sha256": None}
            if current["sha256"] != after.get(relative):
                raise ChatError("A checkpoint file has changed again: " + relative + ". Review it before rollback.")
            if current["body"] != body or current["sha256"] is None:
                changes.append({"path": relative, "body": body, "expected": current["sha256"]})
                diff.extend(difflib.unified_diff(current["body"].splitlines(True), body.splitlines(True), fromfile=relative, tofile=relative + " (checkpoint)"))
        text = "".join(diff)
        if len(text) > 40000:
            raise ChatError("The rollback is too large for one review. Restore the relevant files individually.")
        return {"checkpoint": ident, "changes": changes, "diff": text, "limited": bool(row["limited"])}

    def rollback(self, owner, ident, approve):
        preview = self.rollback_preview(owner, ident)
        if not preview["changes"]:
            return {"restored": 0}
        if approve("Restore these captured text files?\n\nNew files and files outside the checkpoint are kept.\n\n" + preview["diff"]) is not True:
            return {"cancelled": True}
        # Repeat every freshness check after the native dialog.
        fresh = self.rollback_preview(owner, ident)
        recovery = self.checkpoint(owner, "Before rollback", [item["path"] for item in fresh["changes"]])
        restored = []
        try:
            for item in fresh["changes"]:
                self._write(owner, item["path"], item["body"], item["expected"])
                restored.append(item["path"])
        except (OSError, ChatError):
            self.seal(owner, recovery["id"])
            raise ChatError("Rollback stopped after restoring " + str(len(restored)) + " files. Review the workspace and the Before rollback checkpoint.") from None
        self.seal(owner, recovery["id"])
        return {"restored": len(restored), "paths": restored, "recovery_checkpoint": recovery["id"]}

    def git(self, owner):
        from git_workspace import inspect
        return inspect(self, owner)
