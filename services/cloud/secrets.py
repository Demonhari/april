from __future__ import annotations

import contextlib
import json
import os
import secrets
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class EncryptedSecretStore:
    """Atomic encrypted secret map. Runtime master key is supplied by systemd credentials.

    Host-root compromise is outside this boundary. The encrypted file is not a
    substitute for independently retained disaster-recovery key material.
    """

    def __init__(self, path: Path, key: bytes):
        if len(key) != 32:
            raise ValueError("Master key must contain exactly 32 bytes")
        self.path, self.cipher = path, AESGCM(key)
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)

    @classmethod
    def from_environment(cls) -> EncryptedSecretStore:
        directory = Path(os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent"))
        path = Path(os.environ.get("APRIL_SECRET_STORE_PATH", "/var/lib/april-cloud/secrets.enc"))
        # Do not reinterpret ordinary environment text as a plaintext key.
        if not directory.is_absolute() or not str(directory.resolve()).startswith(
            "/run/credentials/"
        ):
            raise ValueError("Production cloud secrets require a systemd credentials directory")
        key_file = directory / "april-master"
        if key_file.is_symlink() or not key_file.is_file():
            raise ValueError("Systemd master credential is missing")
        if not path.is_absolute() or path.is_symlink():
            raise ValueError("Encrypted secret store must be an absolute, non-symlink path")
        return cls(path, key_file.read_bytes())

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        import fcntl

        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(self.path) + ".lock", flags, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _read(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        if self.path.is_symlink() or self.path.stat().st_mode & 0o077:
            raise ValueError("Encrypted credentials have unsafe permissions")
        data = self.path.read_bytes()
        return json.loads(self.cipher.decrypt(data[:12], data[12:], b"april-secrets-v1"))

    @staticmethod
    def _name(key: Any) -> str:
        return str(getattr(key, "value", key))

    def get(self, key: Any) -> str | None:
        with self._locked():
            return self._read().get(self._name(key))

    def require(self, key: str) -> str:
        value = self.get(key)
        if not value:
            raise ValueError("A required cloud credential is not configured: " + key)
        return value

    def set(self, key: Any, value: str) -> None:
        if not isinstance(value, str) or not value:
            raise ValueError("A credential must be nonempty text")
        with self._locked():
            data = self._read()
            data[self._name(key)] = value
            self._write(data)

    def delete(self, key: Any) -> None:
        with self._locked():
            data = self._read()
            data.pop(self._name(key), None)
            self._write(data)

    def exists(self, key: Any) -> bool:
        return self.get(key) is not None

    def rotate(self, key: Any, value: str) -> str | None:
        with self._locked():
            data = self._read()
            previous = data.get(self._name(key))
            data[self._name(key)] = value
            self._write(data)
            return previous

    @property
    def backend_name(self) -> str:
        return "systemd-encrypted"

    def _write(self, data: dict[str, str]) -> None:
        nonce = secrets.token_bytes(12)
        payload = nonce + self.cipher.encrypt(nonce, json.dumps(data).encode(), b"april-secrets-v1")
        fd, name = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(name, self.path)
            directory_fd = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if os.path.exists(name):
                os.unlink(name)
