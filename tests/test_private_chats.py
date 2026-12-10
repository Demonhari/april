"""Real encrypted-store regressions: isolation, account binding and revocation."""
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from private_chats import IDLE_SECONDS, PrivateChatError, PrivateChats, private_chat_id
from project_sync import _export_payload
from storage_vault import VaultError
from workspace import WorkspaceStore, recall_history_rows


PASSWORD = "violet-river private passphrase"
SECRET = "HIDDEN-SOURCE-78f1 private conversation content"


class PrivateStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.now = 1000.0
        self.vault = PrivateChats(self.folder, clock=lambda: self.now)
        self.main = WorkspaceStore(self.folder / "chats.sqlite3")

    def tearDown(self):
        self.vault.lock()
        self.main.db.close()
        self.temp.cleanup()

    def open(self):
        return self.vault.unlock("owner", PASSWORD, create=not self.vault.configured("owner"))

    def test_encrypted_transcript_attachments_documents_and_receipts_never_join_main(self):
        self.main.save_project("owner", "Public", "Ordinary project")
        public = self.main.create("owner", "Public")
        store = self.open()
        private = store.create("owner")
        self.assertTrue(private_chat_id(private))
        files = [{"name": "hidden-attachment-78f1.txt", "size": len(SECRET),
                  "part": {"type": "input_text", "text": SECRET}}]
        mid, prompt, _ = store.begin_turn("owner", private, "I prefer " + SECRET, files)
        self.assertIn(SECRET, json.dumps(prompt))
        store.save("owner", private, mid, "Confidential answer " + SECRET, "complete")
        document = store.draft_save("owner", private, "hidden-document-78f1", SECRET)
        ledger = store.private_ledger
        run = ledger.begin("owner", private)
        ledger.step("owner", run, "Private evidence", {"text": SECRET})
        ledger.finish("owner", run, "complete")
        branch = store.fork("owner", private, mid)
        self.assertTrue(private_chat_id(branch))
        self.assertEqual(store.db.execute("SELECT count(*) FROM memories").fetchone()[0], 0)
        self.assertEqual(store.personalization("owner", private, SECRET), "")
        self.assertEqual(self.main.list("owner", SECRET), [])
        self.assertEqual(recall_history_rows(self.main.db, "owner", public, "Public", SECRET), [])
        self.assertEqual(self.main.library_search("owner", SECRET), [])
        self.assertNotIn(SECRET, json.dumps(_export_payload(self.main, "owner", "Public")))
        self.vault.lock()
        for file in self.folder.rglob("*"):
            if file.is_file():
                data = file.read_bytes()
                for marker in (SECRET, "hidden-attachment-78f1", "hidden-document-78f1"):
                    self.assertNotIn(marker.encode(), data, file.name)
                if file.suffix == ".vault":
                    self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        self.assertFalse(any(self.folder.rglob("*.sqlite3-journal")))
        reopened = self.open()
        self.assertEqual(reopened.draft_get("owner", document["id"])["body"], SECRET)
        self.assertEqual(reopened._files(reopened.messages("owner", private)[0]["id"]), files)
        self.assertIn(SECRET, reopened.private_ledger.detail("owner", private)["runs"][0]["steps"][0]["evidence"]["text"])

    def test_wrong_passphrase_and_tamper_preserve_ciphertext_and_never_fall_back(self):
        self.open().create("owner")
        self.vault.lock()
        path = self.vault._path("owner") / "conversations.vault"
        original = path.read_bytes()
        with self.assertRaisesRegex(PrivateChatError, "authenticated"):
            self.vault.unlock("owner", "wrong secret passphrase")
        self.assertEqual(path.read_bytes(), original)
        self.assertIsNone(self.vault.store)
        self.assertFalse(self.vault.status("owner")["unlocked"])
        self.now += 40
        changed = original[:-1] + bytes([original[-1] ^ 1])
        path.write_bytes(changed)
        with self.assertRaisesRegex(PrivateChatError, "authenticated"):
            self.vault.unlock("owner", PASSWORD)
        self.assertEqual(path.read_bytes(), changed)
        self.assertFalse((self.vault._path("owner") / "conversations.sqlite3").exists())

    def test_account_copy_and_stale_store_fail_closed_even_with_same_password(self):
        old = self.open()
        chat = old.create("owner")
        with self.assertRaises(PrivateChatError):
            old.messages("other-owner", chat)
        self.vault.lock()
        shutil.copytree(self.vault._path("owner"), self.vault._path("other-owner"))
        with self.assertRaisesRegex(PrivateChatError, "authenticated"):
            self.vault.unlock("other-owner", PASSWORD)
        with self.assertRaises(PrivateChatError):
            old.list("owner")
        with self.assertRaises(PrivateChatError):
            old.messages("owner", chat)
        with self.assertRaises(sqlite3.ProgrammingError):
            old.db.execute("SELECT * FROM messages")
        self.now += 40
        new = self.open()
        self.assertEqual(new.list("owner")[0]["id"], chat)
        self.assertIsNot(new, old)
        with self.assertRaises(PrivateChatError):
            old.create("owner")

    def test_expired_activity_cannot_unlock_and_last_streaming_snapshot_survives(self):
        store = self.open()
        chat = store.create("owner")
        mid, _, _ = store.begin_turn("owner", chat, SECRET)
        store.save("owner", chat, mid, "Last partial answer", "streaming")
        self.now += IDLE_SECONDS + 1
        self.assertTrue(self.vault.expired())
        self.assertFalse(self.vault.touch("owner"))
        with self.assertRaises(PrivateChatError):
            self.vault.require("owner", chat)
        with self.assertRaises(PrivateChatError):
            store.messages("owner", chat)
        self.vault.lock()
        reopened = self.open()
        row = reopened.messages("owner", chat)[-1]
        self.assertEqual(row["body"], "Last partial answer")
        self.assertEqual(row["status"], "stopped")

    def test_setup_failure_never_alters_normal_history_or_activates_partial_vault(self):
        public = self.main.create("owner")
        mid, _, _ = self.main.begin_turn("owner", public, "ordinary history")
        self.main.save("owner", public, mid, "ordinary answer", "complete")
        original = (self.folder / "chats.sqlite3").read_bytes()
        with patch("private_chats._atomic_write", side_effect=OSError("disk full")):
            with self.assertRaises(PrivateChatError):
                self.open()
        self.assertFalse(self.vault.configured("owner"))
        self.assertEqual((self.folder / "chats.sqlite3").read_bytes(), original)
        self.assertEqual(list(self.vault.directory.glob(".private-setup-*")), [])
        self.assertEqual(self.main.messages("owner", public)[-1]["body"], "ordinary answer")

    def test_failed_save_rolls_back_encrypted_store_without_plaintext_copy(self):
        store = self.open()
        chat = store.create("owner")
        original = (self.vault._path("owner") / "conversations.vault").read_bytes()
        with patch("storage_vault._atomic_write", side_effect=OSError("disk full")):
            with self.assertRaises(VaultError):
                store.rename("owner", chat, SECRET)
        self.assertEqual(store.list("owner")[0]["title"], "New chat")
        self.assertEqual((self.vault._path("owner") / "conversations.vault").read_bytes(), original)

    def test_symlink_and_incomplete_configuration_never_replace_existing_files(self):
        self.vault.directory.mkdir()
        target = self.folder / "unrelated"
        target.mkdir()
        (target / "owner-data").write_text("keep me")
        self.vault._path("owner").symlink_to(target, target_is_directory=True)
        with self.assertRaisesRegex(PrivateChatError, "real local"):
            self.vault.unlock("owner", PASSWORD)
        self.assertEqual((target / "owner-data").read_text(), "keep me")
        self.vault._path("owner").unlink()
        self.vault._path("owner").mkdir()
        with self.assertRaisesRegex(PrivateChatError, "incomplete"):
            self.vault.unlock("owner", PASSWORD)
        self.assertEqual(list(self.vault._path("owner").iterdir()), [])

    def test_injected_connection_uses_existing_data_and_default_ids_stay_ordinary(self):
        db = sqlite3.connect(":memory:", check_same_thread=False)
        from chat import Store
        base = Store(self.folder / "must-not-exist.sqlite3", connection=db)
        ident = base.create("owner")
        self.assertFalse(private_chat_id(ident))
        self.assertFalse((self.folder / "must-not-exist.sqlite3").exists())
        workspace = WorkspaceStore(self.folder / "still-must-not-exist.sqlite3", connection=db)
        self.assertEqual(workspace.list("owner")[0]["id"], ident)
        self.assertFalse((self.folder / "still-must-not-exist.sqlite3").exists())
        db.close()


if __name__ == "__main__":
    unittest.main()
