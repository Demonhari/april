"""Native exact-source consolidation never silently approves inferred memory."""
import time
import unittest
from unittest.mock import patch

from chat import ChatError
from memory_consolidation import MemoryConsolidationReviews
from workspace import WorkspaceStore


class MemoryConsolidationTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)
        self.reviews = MemoryConsolidationReviews(self.store)
        self.first = self.store.memory_save("owner", "working device", "I build on a MacBook.")
        self.expiry = time.time() + 1000
        self.second = self.store.memory_save("owner", "response style", "എനിക്ക് ചുരുക്കം മറുപടി മതി.", "preference",
            policy={"scope_project": "", "expires_at": self.expiry, "pinned": True})

    def revisions(self, *ids):
        rows = {row["id"]: row for row in self.store.memory_list("owner")}
        return [{"id": ident, "revision": rows[ident]["revision"]} for ident in ids or (self.first, self.second)]

    def prepare(self, relation="consolidates"):
        return self.reviews.prepare("owner", self.revisions(), self.first, relation)

    def test_exact_source_spans_native_review_and_preserved_history(self):
        prepared = self.prepare()
        content = prepared["proposal"]["content"]
        for source in prepared["sources"]:
            start, end = source["output_span"]
            self.assertEqual(content[start:end], source["content"])
        self.assertEqual(self.store.memory_reconciliation_history("owner"), [])
        seen = []
        def confirm(title, message):
            seen.append(message)
            self.assertIn("I build on a MacBook.", message)
            self.assertIn("എനിക്ക് ചുരുക്കം മറുപടി മതി.", message)
            return True
        result = self.reviews.apply("owner", prepared["review_id"], confirm, lambda: "owner")
        self.assertTrue(result["approved"])
        self.assertEqual(len(seen), 1)
        rows = {row["id"]: row for row in self.store.memory_list("owner")}
        self.assertEqual(rows[self.first]["content"], content)
        self.assertEqual(rows[self.first]["expires_at"], self.expiry)
        self.assertTrue(rows[self.first]["pinned"])
        self.assertEqual(rows[self.second]["state"], "superseded")
        self.assertEqual(len(self.store.memory_reconciliation_history("owner")[0]["sources"]), 2)
        with self.assertRaises(ChatError):
            self.reviews.apply("owner", prepared["review_id"], confirm, lambda: "owner")

    def test_decline_and_expiration_are_single_use_and_do_not_change_rows(self):
        prepared = self.prepare()
        self.assertFalse(self.reviews.apply("owner", prepared["review_id"], lambda *_: False, lambda: "owner")["approved"])
        with self.assertRaises(ChatError):
            self.reviews.apply("owner", prepared["review_id"], lambda *_: True, lambda: "owner")
        prepared = self.prepare()
        with patch("memory_consolidation.time.time", return_value=prepared["expires_at"] + 1):
            with self.assertRaisesRegex(ChatError, "expired"):
                self.reviews.apply("owner", prepared["review_id"], lambda *_: True, lambda: "owner")
        self.assertEqual(self.revisions(), [{"id": self.first, "revision": 1}, {"id": self.second, "revision": 1}])

    def test_sources_changed_before_or_during_native_confirmation_fail_closed(self):
        prepared = self.prepare()
        def confirm(*_):
            self.store.memory_save("owner", "response style", "A changed preference", "preference", self.second, 1)
            return True
        with self.assertRaisesRegex(ChatError, "changed"):
            self.reviews.apply("owner", prepared["review_id"], confirm, lambda: "owner")
        self.assertEqual(self.store.memory_reconciliation_history("owner"), [])
        prepared = self.prepare()
        self.store.db.execute("UPDATE memories SET source_quote='Changed without a revision' WHERE id=?", (self.first,))
        with self.assertRaisesRegex(ChatError, "original source changed"):
            self.reviews.apply("owner", prepared["review_id"], lambda *_: self.fail("Must not open native dialog"), lambda: "owner")

    def test_other_owner_and_account_switch_cannot_apply_prepared_wording(self):
        prepared = self.prepare()
        with self.assertRaises(ChatError):
            self.reviews.apply("other", prepared["review_id"], lambda *_: True, lambda: "other")
        owner = ["owner"]
        def confirm(*_):
            owner[0] = "other"
            return True
        with self.assertRaisesRegex(ChatError, "account changed"):
            self.reviews.apply("owner", prepared["review_id"], confirm, lambda: owner[0])
        self.assertEqual(self.store.memory_reconciliation_history("owner"), [])

    def test_same_key_disagreement_needs_explicit_correction_and_keeps_exact_choice(self):
        # Existing extraction creates a reviewable suggested statement, not an
        # automatic replacement of the current approved preference.
        self.store.db.execute("UPDATE memories SET memory_key='working device',state='suggested' WHERE id=?", (self.second,))
        with self.assertRaisesRegex(ChatError, "Choose the correction"):
            self.prepare()
        prepared = self.reviews.prepare("owner", self.revisions(), self.second, "corrects")
        self.assertEqual(prepared["proposal"]["content"], "എനിക്ക് ചുരുക്കം മറുപടി മതി.")
        self.assertIsNone(next(row for row in prepared["sources"] if row["id"] == self.first)["output_span"])
        result = self.reviews.apply("owner", prepared["review_id"], lambda *_: True, lambda: "owner")
        self.assertEqual(result["kept"], self.second)
        self.assertEqual(self.store.memory_reconciliation_history("owner")[0]["kind"], "corrects")

    def test_project_scope_and_original_message_binding_are_preserved(self):
        self.store.save_project("owner", "Build", "")
        self.store.memory_configure("owner", self.second, 1, {"scope_project": "Build", "expires_at": self.expiry, "pinned": True})
        with self.assertRaisesRegex(ChatError, "same project"):
            self.prepare()
        self.store.memory_configure("owner", self.second, 2, {"scope_project": "", "expires_at": self.expiry, "pinned": True})
        chat = self.store.create("owner")
        assistant, _, _ = self.store.begin_turn("owner", chat, "I build on a MacBook.")
        self.store.save("owner", chat, assistant, "Acknowledged", "complete")
        user_id = self.store.db.execute("SELECT id FROM messages WHERE chat_id=? AND role='user'", (chat,)).fetchone()[0]
        self.store.db.execute("UPDATE memories SET source_chat=?,source_message=?,source_quote=content WHERE id=?", (chat, user_id, self.first))
        prepared = self.prepare()
        self.assertTrue(prepared["sources"][0]["quote_in_source"])
        self.store.db.execute("UPDATE messages SET body='Corrected original message' WHERE id=?", (user_id,))
        with self.assertRaisesRegex(ChatError, "original source changed"):
            self.reviews.apply("owner", prepared["review_id"], lambda *_: True, lambda: "owner")


if __name__ == "__main__":
    unittest.main()
