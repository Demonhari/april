"""Opt-in authenticated SQLite snapshots; plaintext lives only in memory.

The ordinary SQLite API is retained so every existing account-scoped table is
covered. Successful transaction exits atomically persist a fresh AES-GCM
snapshot. No plaintext journal or temporary database is created. The profile's
instance lock excludes the UI/background pair; an additional vault lock protects
other callers. Whole-database snapshots trade memory/IO for no native SQLCipher
dependency on Intel Macs. They are intentionally bounded to 256 MiB.
"""
import base64
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"APRIL-VAULT-1\x00"
MAX_DATABASE = 256 * 1024 * 1024
STREAM_CHECKPOINT_SECONDS = 2.0


class VaultError(RuntimeError):
    pass


def vault_path(path):
    return Path(str(path) + ".vault")


def _key(path, credentials=None, create=False):
    if credentials is None:
        from april_common.credentials import MacOSKeychain
        credentials = MacOSKeychain()
    name = "history-vault-" + hashlib.sha256(str(Path(path).absolute()).encode()).hexdigest()
    value = credentials.get(name)
    if value is None and create:
        value = base64.b64encode(AESGCM.generate_key(bit_length=256)).decode("ascii")
        credentials.set(name, value)
    try:
        key = base64.b64decode(value, validate=True)
        if len(key) != 32:
            raise ValueError()
        return key
    except (TypeError, ValueError):
        raise VaultError("The history encryption key is unavailable. Unlock macOS Keychain; APRIL will not replace the encrypted history.") from None


def _encrypt(data, key):
    if len(data) > MAX_DATABASE:
        raise VaultError("Encrypted history has reached its 256 MiB limit. Export projects before adding more data.")
    nonce = os.urandom(12)
    return MAGIC + nonce + AESGCM(key).encrypt(nonce, data, MAGIC)


def _decrypt(data, key):
    if len(data) > MAX_DATABASE + 100 or not data.startswith(MAGIC):
        raise VaultError("The encrypted history has an unsupported format or size.")
    try:
        data = AESGCM(key).decrypt(data[len(MAGIC):len(MAGIC)+12], data[len(MAGIC)+12:], MAGIC)
    except Exception:
        raise VaultError("Encrypted history could not be authenticated. Keep the file and restore an encrypted backup; no data was overwritten.") from None
    if not data.startswith(b"SQLite format 3\x00"):
        raise VaultError("The decrypted history is not a SQLite database.")
    return data


def _atomic_write(path, content):
    path = Path(path)
    if path.is_symlink():
        raise VaultError("The history destination must not be a symbolic link.")
    fd, temporary = tempfile.mkstemp(prefix=".april-vault-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        _sync_directory(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _sync_directory(path):
    directory_fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


class VaultCursor(sqlite3.Cursor):
    def execute(self, *args, **kwargs):
        self.connection._usable()
        return super().execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        self.connection._usable()
        return super().executemany(*args, **kwargs)

    def executescript(self, *args, **kwargs):
        self.connection._usable()
        return super().executescript(*args, **kwargs)


class EncryptedConnection(sqlite3.Connection):
    def __init__(self, path, key, initial=None):
        self.vault_path = Path(path)
        self._vault_key = key
        self._vault_closed = False
        self._vault_poisoned = False
        self._last_digest = None
        self._last_snapshot = None
        self._last_flush = time.monotonic()
        self._stream_depth = 0
        self._vault_lock = None
        lock_path = Path(str(path) + ".lock")
        if self.vault_path.is_symlink() or lock_path.is_symlink():
            raise VaultError("Encrypted history must use real local files.")
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        self._vault_lock = os.fdopen(fd, "a+b")
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(self._vault_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._vault_lock.close()
            raise VaultError("Encrypted history is already open in another APRIL process.") from None
        try:
            super().__init__(":memory:", check_same_thread=False)
            if not hasattr(self, "deserialize"):
                raise VaultError("This Python SQLite build does not support encrypted history. Install Python 3.12 or later.")
            data = initial
            if data is None:
                if self.vault_path.stat().st_size > MAX_DATABASE + 100:
                    raise VaultError("Encrypted history exceeds the supported size.")
                data = _decrypt(self.vault_path.read_bytes(), key)
            self.deserialize(data)
            self.execute("PRAGMA temp_store=MEMORY")
            self.execute("PRAGMA foreign_keys=ON")
            if self.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise VaultError("History failed SQLite integrity verification. No data was overwritten.")
            self._last_digest = hashlib.sha256(data).digest() if initial is None else None
            self._last_snapshot = data if initial is None else None
            self.row_factory = sqlite3.Row
        except Exception:
            try:
                super().close()
            except Exception:
                pass
            self._vault_lock.close()
            raise

    def _usable(self):
        if self._vault_poisoned:
            raise VaultError("History persistence is uncertain. Further database actions are paused. Reopen APRIL and review the last result before retrying.")

    def execute(self, *args, **kwargs):
        self._usable()
        return super().execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        self._usable()
        return super().executemany(*args, **kwargs)

    def executescript(self, *args, **kwargs):
        self._usable()
        return super().executescript(*args, **kwargs)

    def cursor(self, factory=VaultCursor):
        self._usable()
        return super().cursor(factory)

    def __enter__(self):
        self._usable()
        return super().__enter__()

    def _confirmed(self, data):
        self._last_snapshot = data
        self._last_digest = hashlib.sha256(data).digest()
        self._last_flush = time.monotonic()

    @contextmanager
    def stream_snapshot(self, status):
        """Coalesce only incomplete deltas; final/ordinary transactions flush.

        No background thread is created. During an active stream, an arriving
        delta checkpoints at least every two seconds. If the stream stalls,
        the last partial text remains buffered until the next save or close.
        """
        if status not in {"streaming", "complete", "failed", "stopped", "paused"}:
            raise VaultError("Invalid response persistence status.")
        self._usable()
        # A final save can occur inside a larger adapter context; it must still
        # override any inherited deferral rather than silently staying buffered.
        previous = self._stream_depth
        self._stream_depth = previous + 1 if status == "streaming" else 0
        try:
            yield self
        finally:
            self._stream_depth = previous

    def _transaction_snapshot(self):
        if self._stream_depth and time.monotonic() - self._last_flush < STREAM_CHECKPOINT_SECONDS:
            return
        self.persist()

    def _persistence_failed(self):
        """Roll back only if the disk still contains the last acknowledged state.

        A rename can succeed before a directory fsync fails. That outcome is
        uncertain, so continuing with either version would conceal a failure.
        """
        restored = False
        if self._last_snapshot is not None:
            try:
                persisted = _decrypt(self.vault_path.read_bytes(), self._vault_key)
                if hashlib.sha256(persisted).digest() == self._last_digest:
                    super().rollback()
                    self.deserialize(self._last_snapshot)
                    self.row_factory = sqlite3.Row
                    super().execute("PRAGMA temp_store=MEMORY")
                    super().execute("PRAGMA foreign_keys=ON")
                    restored = True
            except Exception:
                pass
        if restored:
            raise VaultError("Could not save encrypted history. The local database changes were rolled back. Check disk space and retry; external actions may still need an outcome check.")
        self._vault_poisoned = True
        raise VaultError("Encrypted history could not be confirmed on disk. Further database actions are paused. Reopen APRIL and review the last result before retrying.")

    def persist(self):
        if self._vault_closed:
            return
        self._usable()
        if self.in_transaction:
            raise VaultError("Commit the current transaction before persisting encrypted history.")
        data = self.serialize()
        digest = hashlib.sha256(data).digest()
        if digest != self._last_digest:
            try:
                _atomic_write(self.vault_path, _encrypt(data, self._vault_key))
            except Exception:
                self._persistence_failed()
            self._confirmed(data)

    def __exit__(self, kind, value, traceback):
        result = super().__exit__(kind, value, traceback)
        if kind is None:
            self._transaction_snapshot()
        return result

    def commit(self):
        self._usable()
        super().commit()
        self._transaction_snapshot()

    def close(self, persist_pending=True):
        if self._vault_closed:
            return
        try:
            if self.in_transaction:
                super().rollback()
            if persist_pending and not self._vault_poisoned:
                self.persist()
        finally:
            try:
                super().close()
            finally:
                self._vault_closed = True
                if self._vault_lock:
                    self._vault_lock.close()
                self._vault_key = b""
                self._last_snapshot = None


def connect(path, credentials=None):
    if str(path) == ":memory:":
        return sqlite3.connect(":memory:", check_same_thread=False)
    if Path(path).is_symlink():
        raise VaultError("History must use a real local file.")
    encrypted = vault_path(path)
    if encrypted.exists() or encrypted.is_symlink():
        return EncryptedConnection(encrypted, _key(path, credentials))
    return sqlite3.connect(path, check_same_thread=False)


def enable(store, path, credentials=None):
    """Called only after native owner approval and while the bridge is idle."""
    if isinstance(store.db, EncryptedConnection):
        return {"encrypted": True, "migrated": False}
    path = Path(path)
    destination = vault_path(path)
    recovery = Path(str(destination) + ".recovery")
    with store.lock:
        if path.is_symlink():
            raise VaultError("History must use a real local file.")
        if destination.exists() or destination.is_symlink():
            raise VaultError("An encrypted history already exists. Restart APRIL to open it.")
        if recovery.exists() or recovery.is_symlink():
            raise VaultError("An encrypted recovery file already exists. Preserve it before starting another migration.")
        old = store.db
        old.commit()
        if not hasattr(old, "serialize"):
            raise VaultError("This Python SQLite build cannot encrypt local history.")
        data = old.serialize()
        if len(data) > MAX_DATABASE:
            raise VaultError("This history is too large for encrypted snapshots. Export projects first.")
        key = _key(path, credentials, create=True)
        new = EncryptedConnection(destination, key, initial=data)
        staging = None
        installed = []
        try:
            # Finish both encrypted files before activating either. The live
            # database remains plaintext until the final directory fsync.
            staging = Path(tempfile.mkdtemp(prefix=".april-encrypt-", dir=path.parent))
            data = new.serialize()
            encrypted = _encrypt(data, key)
            staged_primary, staged_recovery = staging / "history", staging / "recovery"
            _atomic_write(staged_primary, encrypted)
            _atomic_write(staged_recovery, encrypted)
            # Hard-link installation is same-filesystem and fails atomically if
            # another file appeared; unlike replace it never overwrites one.
            for source, target in ((staged_recovery, recovery), (staged_primary, destination)):
                os.link(source, target, follow_symlinks=False)
                installed.append((target, source.stat().st_ino, source.stat().st_dev))
                _sync_directory(path.parent)
            new._confirmed(data)
        except Exception:
            cleanup_failed = False
            for target, inode, device in reversed(installed):
                try:
                    info = target.lstat()
                    if (info.st_ino, info.st_dev) != (inode, device) or target.is_symlink():
                        cleanup_failed = True
                        continue
                    target.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    cleanup_failed = True
            new.close(persist_pending=False)
            if cleanup_failed:
                # Never allow more plaintext writes when next startup could
                # select an installed snapshot of an earlier version.
                old.close()
                raise VaultError("History migration could not finish or clean up safely. Database actions are stopped. Preserve the history files and reopen APRIL before continuing.") from None
            raise VaultError("History encryption was not enabled. Your original history remains active and unchanged; check disk space and retry.") from None
        finally:
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)
        store.db = new
        old.close()
        # Replacing the selected local history is explicitly described in the
        # approval dialog. Crash before cleanup preserves a valid encrypted copy.
        plaintext_removed = True
        for suffix in ("", "-journal", "-wal", "-shm"):
            candidate = Path(str(path) + suffix)
            try:
                if candidate.is_symlink():
                    plaintext_removed = False
                elif candidate.exists():
                    candidate.unlink()
            except OSError:
                plaintext_removed = False
        return {"encrypted": True, "migrated": True, "recovery_copy": True,
                "plaintext_removed": plaintext_removed,
                "note": "Encrypted history enabled." if plaintext_removed else "Encrypted history is active, but an old plaintext file could not be removed. Close APRIL and remove the old history file after checking the encrypted copy."}


def status(store):
    encrypted = isinstance(store.db, EncryptedConnection)
    residual = encrypted and any(Path(str(store.db.vault_path).removesuffix(".vault")+suffix).exists() for suffix in ("", "-journal", "-wal", "-shm"))
    return {"encrypted": encrypted, "format": "AES-256-GCM" if encrypted else "SQLite",
            "available": hasattr(store.db, "serialize") and hasattr(store.db, "deserialize"),
            "limit_bytes": MAX_DATABASE,
            "plaintext_residual": bool(residual), "paused": bool(encrypted and store.db._vault_poisoned),
            "note": ("Encrypted history is active; an old plaintext history file remains and needs removal." if residual else
                     "Keychain-backed encrypted snapshots; the open database is in memory.") if encrypted else "Local history is stored in a SQLite file. Encryption is optional."}
