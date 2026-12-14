"""Passphrase-encrypted conversations kept outside the ordinary account store.

Only the salt, format and an account hash are visible on disk. Conversation
titles, attachments, documents, summaries and work receipts share one encrypted
SQLite snapshot. The account is also part of key derivation: copying a vault to
another account cannot unlock it, even with the same passphrase. Moving a saved conversation into the vault
requires an explicit native review and cannot protect copies made earlier.

This protects a closed vault and APRIL's ordinary history/context surfaces. It
does not protect against a compromised OS/process, memory inspection while open,
or copies the owner explicitly exported. Model requests still reach the selected
provider. Python/SQLite cannot promise secure erasure of previously allocated RAM.
"""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import uuid

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from chat import ChatError
from storage_vault import EncryptedConnection, VaultError, _atomic_write, _sync_directory
from workspace import WorkspaceStore
from work_engine import WorkLedger

PRIVATE_PREFIX = "private-"
IDLE_SECONDS = 300
KDF_NAME = "scrypt-131072-8-1-hkdf-sha256-account-v1"


class PrivateChatError(ChatError):
    pass


def private_chat_id(value):
    return isinstance(value, str) and value.startswith(PRIVATE_PREFIX)


def _owner(owner):
    if not isinstance(owner, str) or not owner or len(owner) > 4096:
        raise PrivateChatError("A verified account is required for private chats.")
    return owner


def _derive_key(password, salt, owner):
    if not isinstance(password, str) or not 12 <= len(password) <= 1024 or "\x00" in password:
        raise PrivateChatError("Use a private-chat passphrase of 12 to 1,024 characters.")
    material = Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(password.encode("utf-8"))
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                info=b"APRIL private conversations v1\x00" + _owner(owner).encode("utf-8")).derive(material)


class PrivateWorkspaceStore(WorkspaceStore):
    """A revocable in-memory store; it never joins normal history or memory."""
    is_private = True

    def __init__(self, connection, owner):
        self.private_owner = _owner(owner)
        self.private_open = True
        self.private_valid = None
        super().__init__(":memory:", connection=connection)
        self.private_ledger = WorkLedger(self)
        with self.lock:
            invalid = self.db.execute(
                "SELECT 1 FROM chats WHERE owner<>? OR substr(id,1,?)<>? LIMIT 1",
                (owner, len(PRIVATE_PREFIX), PRIVATE_PREFIX)).fetchone()
            if invalid:
                raise PrivateChatError("Private history does not belong to this account. No conversation was exposed.")

    def _check_owner(self, owner):
        if (not self.private_open or owner != self.private_owner
                or self.private_valid is not None and not self.private_valid()):
            raise PrivateChatError("Private chats are locked. Unlock them for this account first.")

    def _require(self, owner, chat_id):
        self._check_owner(owner)
        return super()._require(owner, chat_id)

    def _new_chat_id(self):
        return PRIVATE_PREFIX + str(uuid.uuid4())

    def create(self, owner, project=""):
        self._check_owner(owner)
        if project:
            raise PrivateChatError("Private chats cannot join ordinary projects.")
        return super().create(owner)

    def list(self, owner, query=""):
        self._check_owner(owner)
        return super().list(owner, query)

    def settings(self, owner):
        self._check_owner(owner)
        return {**super().settings(owner), "instructions": "", "memory": "",
                "recall": False, "semantic_recall": False, "indexed_recall": False,
                "auto_memory": False}

    def personalization(self, owner, chat_id, query=""):
        self._require(owner, chat_id)
        return ""

    def memory_extract(self, owner, chat_id, message_id):
        self._require(owner, chat_id)
        return []

    def close(self):
        with self.lock:
            self.private_open = False
            # Flush any coalesced streaming snapshot before dropping the DB/key.
            # A worker's retained reference cannot reopen the closed connection.
            self.db.close()


class PrivateChats:
    """One explicitly unlocked account vault; no persisted unlocked state/key."""
    def __init__(self, profile, *, clock=time.monotonic):
        self.directory = Path(profile) / "private-chats"
        self.clock = clock
        self.guard = threading.RLock()
        self.store = None
        self.owner = None
        self.deadline = 0
        self.generation = 0
        self._attempts = {}

    def _path(self, owner):
        return self.directory / hashlib.sha256(_owner(owner).encode("utf-8")).hexdigest()

    def configured(self, owner):
        if not owner:
            return False
        path = self._path(owner)
        return path.exists() or path.is_symlink()

    def _safe_directory(self, path):
        if self.directory.is_symlink() or path.is_symlink():
            raise PrivateChatError("Private chats require a real local directory.")
        if not self.directory.is_dir() or not path.is_dir():
            raise PrivateChatError("Private history is unavailable. Preserve its files before trying recovery.")

    def _configuration(self, path):
        self._safe_directory(path)
        file = path / "format.json"
        vault = path / "conversations.vault"
        if file.is_symlink() or vault.is_symlink() or not file.is_file() or not vault.is_file():
            raise PrivateChatError("Private history setup is incomplete. Preserve its files; no data will be replaced.")
        try:
            if file.stat().st_size > 2048:
                raise ValueError()
            value = json.loads(file.read_bytes())
            if set(value) != {"version", "kdf", "salt"} or value["version"] != 1 or value["kdf"] != KDF_NAME:
                raise ValueError()
            salt = base64.b64decode(value["salt"], validate=True)
            if len(salt) != 16:
                raise ValueError()
            return salt
        except (OSError, ValueError, TypeError, KeyError):
            raise PrivateChatError("Private history has an unsupported format. No data will be replaced.") from None

    def _create(self, owner, password):
        # Every staging byte is salt/configuration or ciphertext. The existing
        # main DB and its encryption settings are never touched.
        if self.directory.is_symlink():
            raise PrivateChatError("Private chats require a real local directory.")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)
        setup_path = self.directory / ".setup.lock"
        if setup_path.is_symlink():
            raise PrivateChatError("Private chats require real local files.")
        fd = os.open(setup_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        stage = None
        connection = None
        with os.fdopen(fd, "a+b") as setup_lock:
            try:
                fcntl.flock(setup_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise PrivateChatError("Private chat setup is already running in another APRIL process.") from None
            target = self._path(owner)
            if target.exists() or target.is_symlink():
                raise PrivateChatError("Private history already exists. Unlock it instead of replacing it.")
            salt = os.urandom(16)
            key = _derive_key(password, salt, owner)
            try:
                stage = Path(tempfile.mkdtemp(prefix=".private-setup-", dir=self.directory))
                _atomic_write(stage / "format.json", json.dumps({"version": 1, "kdf": KDF_NAME,
                    "salt": base64.b64encode(salt).decode("ascii")}).encode("utf-8"))
                seed = WorkspaceStore(":memory:")
                try:
                    data = seed.db.serialize()
                finally:
                    seed.db.close()
                connection = EncryptedConnection(stage / "conversations.vault", key, initial=data)
                connection.persist()
                connection.close()
                connection = None
                # The complete encrypted directory becomes authoritative in one
                # rename; interrupted pre-activation staging is never opened.
                os.rename(stage, target)
                stage = None
                _sync_directory(self.directory)
            finally:
                if connection is not None:
                    connection.close(persist_pending=False)
                if stage is not None:
                    shutil.rmtree(stage, ignore_errors=True)
        return key

    def unlock(self, owner, password, *, create=False):
        owner = _owner(owner)
        with self.guard:
            if self.current(self.store, owner):
                self.touch(owner)
                return self.store
            if self.store is not None:
                self.lock()
            failures, next_attempt = self._attempts.get(owner, (0, 0))
            if self.clock() < next_attempt:
                raise PrivateChatError("Wait a moment before trying the private-chat passphrase again.")
            path = self._path(owner)
            connection = None
            try:
                if create:
                    key = self._create(owner, password)
                else:
                    key = _derive_key(password, self._configuration(path), owner)
                connection = EncryptedConnection(path / "conversations.vault", key)
                store = PrivateWorkspaceStore(connection, owner)
            except Exception as exc:
                if connection is not None:
                    connection.close(persist_pending=False)
                if isinstance(exc, VaultError):
                    self._attempts[owner] = (failures + 1, self.clock() + min(30, 2 ** min(failures, 5)))
                    raise PrivateChatError("Private chats could not be authenticated. Check the passphrase and account. No history was replaced.") from None
                if isinstance(exc, PrivateChatError):
                    raise
                raise PrivateChatError("Private chats could not be opened safely. Preserve their files and try again.") from None
            self.store, self.owner = store, owner
            self.deadline = self.clock() + IDLE_SECONDS
            # Store methods hold store.lock. Keep this revocation predicate
            # lock-free so closing (manager guard -> store lock) cannot deadlock
            # against a concurrent read (store lock -> manager guard).
            store.private_valid = lambda: (self.store is store and self.owner == owner
                and store.private_open and self.clock() < self.deadline)
            self.generation += 1
            self._attempts.pop(owner, None)
            return store

    def current(self, store, owner):
        with self.guard:
            return (store is not None and store is self.store and self.owner == owner
                    and store.private_open and self.clock() < self.deadline)

    def require(self, owner, chat_id=None):
        with self.guard:
            if not self.current(self.store, owner):
                raise PrivateChatError("Private chats are locked. Unlock them for this account first.")
            if chat_id is not None:
                self.store._require(owner, chat_id)
            return self.store

    def touch(self, owner):
        with self.guard:
            # Activity cannot revive an expired lease. Authentication is needed.
            if not self.current(self.store, owner):
                return False
            self.deadline = self.clock() + IDLE_SECONDS
            return True

    def expired(self):
        with self.guard:
            return self.store is not None and self.clock() >= self.deadline

    def invalidate(self):
        """Revoke immediately even when a native dialog holds the bridge lock."""
        with self.guard:
            if self.store is not None:
                self.deadline = 0

    def lock(self):
        with self.guard:
            store = self.store
            self.store, self.owner, self.deadline = None, None, 0
            self.generation += 1
            if store is not None:
                store.close()
            return store is not None

    def status(self, owner):
        with self.guard:
            return {"configured": self.configured(owner), "unlocked": self.current(self.store, owner),
                    "generation": self.generation, "idle_seconds": IDLE_SECONDS,
                    "new_conversations_only": False,
                    "note": "Private conversations stay outside normal history, memory, projects and sync. Moving an existing chat does not erase earlier copies."}
