from __future__ import annotations

import hashlib
import os
import platform
import stat
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from services.cloud.protocol import Action, validate_action


class Workspace:
    def __init__(self, root: Path, apps: dict[str, str] | None = None):
        root = root.expanduser()
        if root.is_symlink() or not root.is_dir():
            raise ValueError("Workspace must be an existing non-symlink directory")
        self.root = root.resolve(strict=True)
        if self.root in {Path.home().resolve(), Path(self.root.anchor)}:
            raise ValueError("Choose a dedicated workspace, not an entire home directory or disk")
        self.apps = apps or {}

    @contextmanager
    def parent(self, relative: str) -> Iterator[tuple[int, str]]:
        if os.name == "nt":
            raise ValueError("POSIX workspace handles are unavailable")
        parts = Path(relative).parts
        if not parts or any(p in {"..", ""} for p in parts) or Path(relative).is_absolute():
            raise ValueError("Invalid workspace-relative path")
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(self.root, flags)
        try:
            for part in parts[:-1]:
                new = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = new
            yield fd, parts[-1]
        finally:
            os.close(fd)

    def read(self, relative: str) -> dict[str, Any]:
        # Windows read/write execution is intentionally unavailable until native
        # handle/reparse-point containment has passed target-Windows tests.
        if os.name == "nt":
            raise ValueError("Windows filesystem actions are not yet release-verified")
        with self.parent(relative) as (parent, name):
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as f:
                info = os.fstat(f.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("Only ordinary single-link files are readable")
                content = f.read(16385)
                if len(content) > 16384:
                    raise ValueError("File exceeds 16 KiB; choose a smaller text file")
        return {
            "text": content.decode("utf-8"),
            "sha256": hashlib.sha256(content).hexdigest(),
            "path": relative,
        }

    def list(self, relative: str) -> dict[str, Any]:
        if os.name == "nt":
            raise ValueError("Windows filesystem actions are not yet release-verified")
        if relative == ".":
            fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        else:
            with self.parent(relative) as (parent, name):
                fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            with os.scandir(fd) as it:
                entries: list[dict[str, Any]] = []
                for item in it:
                    if len(entries) == 200:
                        break
                    entries.append(
                        {
                            "name": item.name,
                            "directory": item.is_dir(follow_symlinks=False),
                            "symlink": item.is_symlink(),
                        }
                    )
            return {"entries": entries, "limit": 200}
        finally:
            os.close(fd)

    def create_text(self, relative: str, text: str, expected: str) -> dict[str, Any]:
        if os.name == "nt" or expected != "absent":
            raise ValueError(
                "This release permits new-file creation only; overwriting requires"
                " a separately verified adapter"
            )
        encoded = text.encode()
        if len(encoded) > 16384:
            raise ValueError("Text exceeds 16 KiB")
        with self.parent(relative) as (parent, name):
            fd = os.open(
                name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent
            )
            with os.fdopen(fd, "wb") as f:
                f.write(encoded)
                f.flush()
                os.fsync(f.fileno())
            os.fsync(parent)
        return {"path": relative, "sha256": hashlib.sha256(encoded).hexdigest(), "created": True}

    def execute(self, action: Action) -> dict[str, Any]:
        validate_action(action)
        cap, args = action.capability, action.arguments
        if cap == "system.info":
            return {
                "os": platform.system(),
                "architecture": platform.machine(),
                "python": platform.python_version(),
            }
        if cap == "files.list":
            return self.list(args["path"])
        if cap == "files.read":
            return self.read(args["path"])
        if cap == "files.write_text":
            return self.create_text(args["path"], args["text"], args["expected_sha256"])
        if cap == "apps.open":
            target = self.apps.get(args["app_id"])
            if not target or not Path(target).is_absolute() or not Path(target).exists():
                raise ValueError("Application ID is not in this device's local allowlist")
            argv = ["/usr/bin/open", "-a", target] if platform.system() == "Darwin" else [target]
            # Trusted, fixed application launch only. No model-supplied argv or shell.
            subprocess.Popen(
                argv,
                cwd=self.root,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
                env={
                    k: v
                    for k, v in os.environ.items()
                    if k
                    in {
                        "PATH",
                        "HOME",
                        "DISPLAY",
                        "WAYLAND_DISPLAY",
                        "XDG_RUNTIME_DIR",
                        "SYSTEMROOT",
                    }
                },
            )
            return {
                "launch_requested": True,
                "app_id": args["app_id"],
                "note": "Launch accepted by OS; application UI not verified",
            }
        raise ValueError("Unsupported capability")
