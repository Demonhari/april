"""Bounded filesystem helpers; not an isolation boundary against the local owner."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from contextlib import suppress
from pathlib import Path, PurePosixPath
from typing import Any

MAX_FILE_BYTES = 64 * 1024
MAX_OUTPUT_BYTES = 1024 * 1024
SECRET = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"
    r"|\b(?:sk-proj-|sk-ant-|ghp_|github_pat_)[A-Za-z0-9_-]{16,}"
)
BLOCKED_PARTS = {
    ".git",
    ".claude",
    ".codex",
    ".ssh",
    ".aws",
    ".azure",
    ".config",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "dist",
    "build",
    "credentials",
    "keychains",
    "models",
    "logs",
    "data",
}
BLOCKED_SUFFIXES = {
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".gguf",
    ".onnx",
    ".safetensors",
    ".pyc",
    ".dmg",
    ".zip",
}


class DeveloperError(RuntimeError):
    """A preview error. Callers must redact diagnostics before displaying them."""

    def __init__(self, message: str, *, reason: str | None = None) -> None:
        self.reason = reason
        super().__init__(message)


def digest(value: Any) -> str:
    content = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(content.encode()).hexdigest()


def private_dir(path: Path) -> Path:
    path = path.expanduser().absolute()
    if path.resolve() in {Path("/"), Path.home().resolve()}:
        raise DeveloperError("Use a dedicated APRIL directory, not your home or filesystem root.")
    if path.is_symlink():
        raise DeveloperError("APRIL's private directory must not be a symlink.")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(descriptor).st_uid != os.getuid():
            raise DeveloperError("APRIL's private directory must belong to the current user.")
        os.fchmod(descriptor, 0o700)
    finally:
        os.close(descriptor)
    return path.resolve()


def safe_relative(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise DeveloperError("A bounded relative file path is required.")
    path = PurePosixPath(value)
    if path.is_absolute() or any(p in {"", ".", ".."} for p in value.split("/")):
        raise DeveloperError("Absolute paths and traversal are not allowed.")
    if "\\" in value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise DeveloperError("Unsupported file path characters.")
    lowered = {p.casefold() for p in path.parts}
    if lowered & BLOCKED_PARTS or path.suffix.casefold() in BLOCKED_SUFFIXES:
        raise DeveloperError("Sensitive or generated file categories are excluded.")
    if any(p.casefold().startswith(".env") for p in path.parts):
        raise DeveloperError("Environment files are never included.")
    if any(
        re.search(r"(?i)(?:^|[._-])(secret|credential|token|private-key)s?(?:[._-]|$)", p)
        for p in path.parts
    ):
        raise DeveloperError("Credential-like filenames are excluded.")
    return path.as_posix()


def read_text(root: Path, relative: str) -> str:
    """Read relative to trusted root, refusing linked, special, or oversized inputs."""
    relative = safe_relative(relative)
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = relative.split("/")
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise DeveloperError("Only ordinary, non-hardlinked text files are supported.")
            raw = stream.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES or b"\x00" in raw:
            raise DeveloperError("A source file is too large or binary.")
        text = raw.decode("utf-8")
        if SECRET.search(text):
            raise DeveloperError("A possible secret was found; that file cannot be shared.")
        return text
    finally:
        os.close(directory)


def write_new(root: Path, relative: str, content: str, *, limit: int = MAX_FILE_BYTES) -> None:
    """Create only. Callers must supply a private staging root, not an original repository."""
    relative = safe_relative(relative)
    if not isinstance(content, str) or len(content.encode()) > limit:
        raise DeveloperError("Generated file exceeds the size limit.")
    if "\x00" in content or SECRET.search(content):
        raise DeveloperError("Generated file contains binary data or a possible secret.")
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = relative.split("/")
        for part in parts[:-1]:
            with suppress(FileExistsError):
                os.mkdir(part, 0o700, dir_fd=directory)
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(
            parts[-1],
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory,
        )
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        os.close(directory)


def redact(text: str) -> str:
    text = SECRET.sub("[REDACTED]", text)
    text = re.sub(r"(?i)(bearer\s+)\S+", r"\1[REDACTED]", text)
    text = re.sub(
        r"(?i)((?:api[_-]?key|token|password|secret)\s*[:=]\s*)\S+",
        r"\1[REDACTED]",
        text,
    )
    return text.replace(str(Path.home()), "~")
