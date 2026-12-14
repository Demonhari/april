"""Fixed Git operations shared by the reviewed desktop and exported setup."""
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time


def checked_directory(path, identity):
    path = Path(path)
    if not path.is_absolute() or any(part.is_symlink() for part in (path, *path.parents)):
        raise RuntimeError("A reviewed folder path changed or contains a symbolic link.")
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or [info.st_dev, info.st_ino] != identity:
        raise RuntimeError("A reviewed folder was replaced. Export a fresh worktree setup.")
    return path


def create(PLAN, *, interactive):
    if sys.version_info < (3, 11) or time.time() > PLAN["expires_at"]:
        raise RuntimeError("Use Python 3.11+ and a worktree setup exported in the last 24 hours.")
    source = checked_directory(PLAN["source"], PLAN["source_identity"])
    checked_directory(source / ".git", PLAN["git_identity"])
    parent = checked_directory(PLAN["parent"], PLAN["parent_identity"])
    name = PLAN["name"]
    if not name or name in {".", ".."} or "/" in name or "\\" in name or "\0" in name:
        raise RuntimeError("The destination name is invalid.")
    destination = parent / name
    if destination.exists() or destination.is_symlink():
        raise RuntimeError("The destination already exists. No existing folder will be replaced.")
    executable = shutil.which("git", path="/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin")
    if not executable or Path(executable).resolve().is_relative_to(source) or Path(executable).resolve().is_relative_to(destination):
        raise RuntimeError("Install Git outside the selected source and destination first.")
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "LANG": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1"}
    git = [executable, "--no-pager", "-c", "core.hooksPath=" + os.devnull,
        "-c", "core.fsmonitor=false", "-c", "core.sparseCheckout=false", "-c", "core.splitIndex=false",
        "-c", "protocol.allow=never", "-c", "protocol.ext.allow=never", "-c", "protocol.file.allow=never",
        "-c", "protocol.http.allow=never", "-c", "protocol.https.allow=never", "-c", "protocol.ssh.allow=never",
        "-c", "submodule.recurse=false", "-c", "credential.helper="]
    created = None
    admin = None
    admin_identity = None
    worktrees_identity = PLAN["worktrees_identity"]
    def check_metadata():
        common = source / ".git" / "commondir"
        if common.exists() or common.is_symlink():
            raise RuntimeError("Git common-directory indirection changed. No worktree mutation is allowed.")
        root = source / ".git" / "worktrees"
        if worktrees_identity is not None:
            checked_directory(root, worktrees_identity)
        elif root.exists() or root.is_symlink():
            raise RuntimeError("Git worktree metadata changed. Export a fresh setup.")
    def check_paths():
        checked_directory(source, PLAN["source_identity"])
        checked_directory(source / ".git", PLAN["git_identity"])
        checked_directory(parent, PLAN["parent_identity"])
        check_metadata()
        if created is not None:
            checked_directory(destination, created)
        if admin is not None:
            checked_directory(admin, admin_identity)
    def run(arguments, *, cwd=source, limit=2000000):
        check_paths()
        # A temporary output sink bounds Python memory even for damaged objects.
        with tempfile.TemporaryFile() as output:
            metadata = admin if cwd == destination else source / ".git"
            if metadata is None:
                raise RuntimeError("Worktree metadata is not ready.")
            subprocess.run(git + ["--git-dir=" + str(metadata), "--work-tree=" + str(cwd)] + arguments, cwd=cwd, env=env,
                stdin=subprocess.DEVNULL, stdout=output, shell=False, check=True, timeout=60)
            if output.tell() > limit:
                raise RuntimeError("Git output exceeded the reviewed bound.")
            output.seek(0)
            return output.read(limit + 1)
    def check_head():
        if run(["rev-parse", "--verify", "HEAD"]).strip() != PLAN["head"].encode("ascii"):
            raise RuntimeError("The source HEAD changed. Export a fresh worktree setup.")
    check_head()
    if interactive:
        print("APRIL isolated worktree review")
        print("Source:", source)
        print("Destination:", destination)
        print("Detached commit:", PLAN["head"])
        print("Files:", len(PLAN["files"]), "Uncommitted source changes excluded:", PLAN["uncommitted_changes"])
        print("Registers a local Git worktree and copies raw committed files. No hooks, checkout filters, network, packages or project code run.")
        print("The original working files are untouched; Git records the new worktree in the original repository metadata.")
        if input("Type CREATE WORKTREE to continue, or anything else to cancel: ").strip() != "CREATE WORKTREE":
            print("Cancelled. No worktree was created.")
            return
    check_paths(); check_head()
    # Create/pin the metadata parent ourselves before Git can follow it. A
    # concurrent existing path fails mkdir rather than being adopted silently.
    if worktrees_identity is None:
        git_fd = os.open(source / ".git", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(git_fd)
            if [info.st_dev, info.st_ino] != PLAN["git_identity"]:
                raise RuntimeError("The Git metadata directory changed.")
            os.mkdir("worktrees", 0o700, dir_fd=git_fd)
            metadata_fd = os.open("worktrees", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=git_fd)
            try:
                info = os.fstat(metadata_fd)
                worktrees_identity = [info.st_dev, info.st_ino]
            finally:
                os.close(metadata_fd)
        finally:
            os.close(git_fd)
    check_paths(); check_head()
    parent_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(parent_fd)
        if [info.st_dev, info.st_ino] != PLAN["parent_identity"]:
            raise RuntimeError("The selected parent changed.")
        os.mkdir(name, 0o700, dir_fd=parent_fd)
        info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        created = [info.st_dev, info.st_ino]
    finally:
        os.close(parent_fd)
    run(["worktree", "add", "--detach", "--no-checkout", "--", str(destination), PLAN["head"]])
    marker = destination / ".git"
    if not stat.S_ISREG(marker.lstat().st_mode):
        raise RuntimeError("The generated worktree metadata is not an ordinary file.")
    marker_fd = os.open(marker, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(marker_fd, "r", encoding="utf-8") as stream:
        pointer = stream.read(4097)
    if not pointer.startswith("gitdir: ") or len(pointer) > 4096:
        raise RuntimeError("The generated worktree metadata is invalid.")
    admin = Path(pointer[8:].strip())
    if not admin.is_absolute() or not admin.is_relative_to(source / ".git" / "worktrees"):
        raise RuntimeError("Worktree metadata left the reviewed repository.")
    info = admin.lstat(); admin_identity = [info.st_dev, info.st_ino]
    checked_directory(admin, admin_identity)
    run(["read-tree", PLAN["head"]], cwd=destination)
    root_fd = os.open(destination, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(root_fd)
        if [info.st_dev, info.st_ino] != created:
            raise RuntimeError("The worktree folder changed.")
        for entry in PLAN["files"]:
            check_paths(); check_head()
            relative = entry["path"]
            parts = relative.split("/")
            if (not parts or relative.startswith("/") or "\\" in relative or
                    any(part in {"", ".", "..", ".git"} or any(ord(c) < 32 for c in part) for part in parts)):
                raise RuntimeError("A reviewed file path is invalid.")
            raw = run(["cat-file", "blob", entry["blob"]], limit=entry["bytes"])
            if len(raw) != entry["bytes"] or hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() != entry["blob"]:
                raise RuntimeError("A committed blob no longer matches the reviewed size and hash.")
            opened = []
            try:
                fd = root_fd
                for part in parts[:-1]:
                    try:
                        os.mkdir(part, 0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                    fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    opened.append(fd)
                target = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                with os.fdopen(target, "wb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                    os.fchmod(stream.fileno(), 0o755 if entry["mode"] == "100755" else 0o644)
            finally:
                for fd in reversed(opened):
                    os.close(fd)
    finally:
        os.close(root_fd)
    check_paths(); check_head()
    if run(["rev-parse", "--verify", "HEAD"], cwd=destination).strip() != PLAN["head"].encode("ascii"):
        raise RuntimeError("The new worktree HEAD does not match its review.")
    if not interactive:
        return destination
    print("Created the exact committed worktree. No commands or tests from the project were run.")
    print("Return to APRIL, select this folder in Coding workspace, and separately enable Local work for it.")
    print("APRIL runs one local coding task at a time. Choose the original folder again to return to its working files.")


if __name__ == "__main__":
    try:
        if "PLAN" not in globals():
            raise RuntimeError("Use the setup file exported by APRIL after reviewing the destination.")
        create(PLAN, interactive=True)
    except (RuntimeError, OSError, ValueError, EOFError, KeyboardInterrupt, subprocess.SubprocessError) as error:
        print("Worktree setup stopped:", str(error), file=sys.stderr)
        print("A partial folder or registered Git worktree may remain. Inspect it locally before retrying; no cleanup or overwriting is automatic.", file=sys.stderr)
        sys.exit(1)
