"""Failure-injection tests for authenticated history and atomic migration."""
import base64
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import storage_vault as vault


class Credentials:
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "chats.sqlite3"
        self.credentials = Credentials()
        self.store = SimpleNamespace(db=sqlite3.connect(self.path), lock=threading.RLock())
        with self.store.db:
            self.store.db.execute("CREATE TABLE notes(id INTEGER PRIMARY KEY,body TEXT)")
            self.store.db.execute("INSERT INTO notes VALUES(1,'private owner history')")
        self.addCleanup(self.close)

    def close(self):
        try:
            self.store.db.close()
        except (sqlite3.Error, vault.VaultError):
            pass

    def enable(self):
        return vault.enable(self.store, self.path, self.credentials)

    def reopen(self):
        self.store.db.close()
        self.store.db = vault.connect(self.path, self.credentials)
        return self.store.db

    def test_ciphertext_roundtrip_commits_and_no_plaintext_files(self):
        value = self.enable()
        self.assertTrue(value["plaintext_removed"])
        self.assertFalse(self.path.exists())
        encrypted = vault.vault_path(self.path)
        self.assertTrue(encrypted.read_bytes().startswith(vault.MAGIC))
        self.assertNotIn(b"private owner history", encrypted.read_bytes())
        self.assertEqual(encrypted.stat().st_mode & 0o777, 0o600)
        self.assertTrue(Path(str(encrypted)+".recovery").exists())
        with self.store.db:
            self.store.db.execute("INSERT INTO notes VALUES(2,'next private record')")
        db = self.reopen()
        self.assertEqual([r[0] for r in db.execute("SELECT body FROM notes ORDER BY id")],
                         ["private owner history", "next private record"])
        self.assertFalse(list(self.path.parent.glob(".april-encrypt-*")))
        self.assertFalse(list(self.path.parent.glob(".april-vault-*")))
        self.assertFalse(vault.status(self.store)["plaintext_residual"])

    def test_tamper_wrong_key_and_missing_key_never_overwrite_history(self):
        self.enable()
        self.store.db.close()
        path = vault.vault_path(self.path)
        original = path.read_bytes()
        key_name = next(iter(self.credentials.values))
        correct_key = self.credentials.values[key_name]
        self.credentials.values[key_name] = base64.b64encode(AESGCM.generate_key(bit_length=256)).decode()
        with self.assertRaisesRegex(vault.VaultError, "authenticated"):
            vault.connect(self.path, self.credentials)
        self.assertEqual(path.read_bytes(), original)
        self.credentials.values[key_name] = correct_key
        path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        with self.assertRaisesRegex(vault.VaultError, "authenticated"):
            vault.connect(self.path, self.credentials)
        tampered = path.read_bytes()
        self.credentials.values.clear()
        with self.assertRaisesRegex(vault.VaultError, "key is unavailable"):
            vault.connect(self.path, self.credentials)
        self.assertEqual(path.read_bytes(), tampered)

    def test_failed_recovery_staging_keeps_plaintext_store_authoritative(self):
        original_write = vault._atomic_write
        calls = []
        def fail_second(path, content):
            calls.append(path)
            if len(calls) == 2:
                raise OSError("disk full")
            return original_write(path, content)
        with patch("storage_vault._atomic_write", side_effect=fail_second):
            with self.assertRaisesRegex(vault.VaultError, "not enabled"):
                self.enable()
        self.assertFalse(vault.vault_path(self.path).exists())
        self.assertFalse(Path(str(vault.vault_path(self.path))+".recovery").exists())
        with self.store.db:
            self.store.db.execute("INSERT INTO notes VALUES(2,'written after failed migration')")
        db = self.reopen()
        self.assertEqual(db.execute("SELECT body FROM notes WHERE id=2").fetchone()[0], "written after failed migration")

    def test_failed_activation_directory_sync_removes_only_new_ciphertexts(self):
        original_sync = vault._sync_directory
        def fail_activation(path):
            if Path(path) == self.path.parent and vault.vault_path(self.path).exists():
                raise OSError("directory sync failed")
            return original_sync(path)
        with patch("storage_vault._sync_directory", side_effect=fail_activation):
            with self.assertRaisesRegex(vault.VaultError, "not enabled"):
                self.enable()
        self.assertTrue(self.path.exists())
        self.assertFalse(vault.vault_path(self.path).exists())
        with self.store.db:
            self.store.db.execute("INSERT INTO notes VALUES(2,'still writable')")
        self.assertEqual(self.reopen().execute("SELECT count(*) FROM notes").fetchone()[0], 2)

    def test_failed_cleanup_stops_old_store_instead_of_allowing_divergence(self):
        original_sync = vault._sync_directory
        original_unlink = Path.unlink
        def fail_activation(path):
            if Path(path) == self.path.parent and vault.vault_path(self.path).exists():
                raise OSError("directory sync failed")
            return original_sync(path)
        def fail_unlink(path, *args, **kwargs):
            if path == vault.vault_path(self.path):
                raise OSError("cannot remove primary")
            return original_unlink(path, *args, **kwargs)
        with patch("storage_vault._sync_directory", side_effect=fail_activation), patch.object(Path, "unlink", fail_unlink):
            with self.assertRaisesRegex(vault.VaultError, "actions are stopped"):
                self.enable()
        with self.assertRaises(sqlite3.ProgrammingError):
            self.store.db.execute("INSERT INTO notes VALUES(2,'must not diverge')")
        self.store.db = vault.connect(self.path, self.credentials)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM notes").fetchone()[0], 1)

    def test_transaction_write_failure_rolls_back_to_confirmed_state(self):
        self.enable()
        db = self.store.db
        disk = vault.vault_path(self.path).read_bytes()
        with patch("storage_vault._atomic_write", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(vault.VaultError, "rolled back"):
                with db:
                    db.execute("INSERT INTO notes VALUES(2,'must roll back')")
        self.assertEqual(db.execute("SELECT count(*) FROM notes").fetchone()[0], 1)
        self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertIs(db.row_factory, sqlite3.Row)
        self.assertEqual(vault.vault_path(self.path).read_bytes(), disk)
        with db:
            db.execute("INSERT INTO notes VALUES(3,'later success')")
        self.assertEqual([r[0] for r in self.reopen().execute("SELECT id FROM notes ORDER BY id")], [1, 3])

    def test_failure_after_replace_poison_blocks_writes_and_close_does_not_retry(self):
        self.enable()
        db = self.store.db
        original_write = vault._atomic_write
        def installed_then_failed(path, content):
            original_write(path, content)
            raise OSError("fsync outcome uncertain")
        with patch("storage_vault._atomic_write", side_effect=installed_then_failed) as writes:
            with self.assertRaisesRegex(vault.VaultError, "paused"):
                with db:
                    db.execute("INSERT INTO notes VALUES(2,'possibly installed')")
            self.assertTrue(vault.status(self.store)["paused"])
            with self.assertRaises(vault.VaultError):
                db.execute("INSERT INTO notes VALUES(3,'must never be added')")
            with self.assertRaises(vault.VaultError):
                db.cursor()
            db.close()
            self.assertEqual(writes.call_count, 1)
        self.store.db = vault.connect(self.path, self.credentials)
        self.assertEqual([r[0] for r in self.store.db.execute("SELECT id FROM notes ORDER BY id")], [1, 2])

    def test_lock_is_exclusive_and_released_after_close_or_failed_authentication(self):
        self.enable()
        with self.assertRaisesRegex(vault.VaultError, "already open"):
            vault.connect(self.path, self.credentials)
        self.store.db.close()
        self.store.db = vault.connect(self.path, self.credentials)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM notes").fetchone()[0], 1)

    def test_rollback_and_uncommitted_close_do_not_persist_unapproved_changes(self):
        self.enable()
        db = self.store.db
        with self.assertRaises(ValueError):
            with db:
                db.execute("INSERT INTO notes VALUES(2,'rolled back')")
                raise ValueError("abort")
        db.execute("INSERT INTO notes VALUES(3,'uncommitted')")
        with self.assertRaisesRegex(vault.VaultError, "Commit"):
            db.persist()
        db = self.reopen()
        self.assertEqual([r[0] for r in db.execute("SELECT id FROM notes")], [1])

    def test_preexisting_recovery_and_symlink_paths_are_never_overwritten(self):
        recovery = Path(str(vault.vault_path(self.path))+".recovery")
        recovery.write_bytes(b"owner backup")
        with self.assertRaisesRegex(vault.VaultError, "recovery file"):
            self.enable()
        self.assertEqual(recovery.read_bytes(), b"owner backup")
        recovery.unlink()
        external = self.path.parent / "external"
        external.write_bytes(b"untouched")
        vault.vault_path(self.path).symlink_to(external)
        with self.assertRaises(vault.VaultError):
            vault.connect(self.path, self.credentials)
        self.assertEqual(external.read_bytes(), b"untouched")

    def test_streaming_deltas_coalesce_but_final_and_normal_transactions_flush(self):
        self.enable()
        db = self.store.db
        original_write = vault._atomic_write
        with patch("storage_vault.time.monotonic", return_value=100), patch("storage_vault._atomic_write", wraps=original_write) as writes:
            db._last_flush = 100
            for index in range(5):
                with db.stream_snapshot("streaming"), db:
                    db.execute("UPDATE notes SET body=? WHERE id=1", ("partial "+str(index),))
            self.assertEqual(writes.call_count, 0)
            with db.stream_snapshot("complete"), db:
                db.execute("UPDATE notes SET body='final answer' WHERE id=1")
            self.assertEqual(writes.call_count, 1)
            with db.stream_snapshot("streaming"), db:
                db.execute("UPDATE notes SET body='another partial' WHERE id=1")
            self.assertEqual(writes.call_count, 1)
            # An ordinary ledger/settings transaction also flushes pending text.
            with db:
                db.execute("INSERT INTO notes VALUES(2,'normal durable change')")
            self.assertEqual(writes.call_count, 2)
        self.assertEqual(self.reopen().execute("SELECT body FROM notes WHERE id=1").fetchone()[0], "another partial")

    def test_stream_interval_failed_flush_restores_confirmed_data(self):
        self.enable()
        db = self.store.db
        with patch("storage_vault.time.monotonic", return_value=100):
            db._last_flush = 100
            with db.stream_snapshot("streaming"), db:
                db.execute("UPDATE notes SET body='buffered partial' WHERE id=1")
        with patch("storage_vault.time.monotonic", return_value=103), patch("storage_vault._atomic_write", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(vault.VaultError, "rolled back"):
                with db.stream_snapshot("streaming"), db:
                    db.execute("UPDATE notes SET body='latest partial' WHERE id=1")
        self.assertEqual(db.execute("SELECT body FROM notes WHERE id=1").fetchone()[0], "private owner history")
        self.assertEqual(db._stream_depth, 0)
        for status in ("failed", "stopped", "paused"):
            with db.stream_snapshot(status), db:
                db.execute("UPDATE notes SET body=? WHERE id=1", (status,))
            disk = vault._decrypt(vault.vault_path(self.path).read_bytes(), db._vault_key)
            check = sqlite3.connect(":memory:")
            check.deserialize(disk)
            self.assertEqual(check.execute("SELECT body FROM notes WHERE id=1").fetchone()[0], status)
            check.close()

    def test_paused_snapshot_flushes_immediately_inside_a_streaming_context(self):
        self.enable()
        db = self.store.db
        with patch("storage_vault.time.monotonic", return_value=100), \
                patch("storage_vault._atomic_write", wraps=vault._atomic_write) as writes:
            db._last_flush = 100
            with db.stream_snapshot("streaming"):
                with db:
                    db.execute("UPDATE notes SET body='buffered partial' WHERE id=1")
                self.assertEqual(writes.call_count, 0)
                with db.stream_snapshot("paused"), db:
                    db.execute("UPDATE notes SET body='paused partial' WHERE id=1")
                self.assertEqual(writes.call_count, 1)
                self.assertEqual(db._stream_depth, 1)
                # Inspect authenticated disk bytes before either close() or the
                # outer context could make a deferred snapshot appear durable.
                disk = vault._decrypt(vault.vault_path(self.path).read_bytes(), db._vault_key)
                check = sqlite3.connect(":memory:")
                try:
                    check.deserialize(disk)
                    self.assertEqual(check.execute("SELECT body FROM notes WHERE id=1").fetchone()[0], "paused partial")
                finally:
                    check.close()
            self.assertEqual(db._stream_depth, 0)

    def test_chat_store_uses_stream_coalescing_and_persists_final_status(self):
        from chat import Store
        self.store.db.close()
        chat_store = Store(self.path)
        self.store = chat_store
        chat = chat_store.create("owner")
        message, _ = chat_store.start("owner", chat, "Hello")
        vault.enable(chat_store, self.path, self.credentials)
        db = chat_store.db
        original_write = vault._atomic_write
        with patch("storage_vault.time.monotonic", return_value=100), patch("storage_vault._atomic_write", wraps=original_write) as writes:
            db._last_flush = 100
            chat_store.save("owner", chat, message, "Partial", "streaming")
            self.assertEqual(writes.call_count, 0)
            chat_store.save("owner", chat, message, "Complete", "complete")
            self.assertEqual(writes.call_count, 1)
        db.close()
        with patch("april_common.credentials.MacOSKeychain", return_value=self.credentials):
            reopened = Store(self.path)
        self.store = reopened
        self.assertEqual(reopened.messages("owner", chat)[-1]["body"], "Complete")
        self.assertEqual(reopened.messages("owner", chat)[-1]["status"], "complete")


if __name__ == "__main__":
    unittest.main()
