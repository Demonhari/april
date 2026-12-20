"""End-to-end prompt and repository workflow regressions using offline doubles."""
import tempfile
from pathlib import Path
import unittest

from focused_chat import focused_input
from workspace import WorkspaceStore


class PrivateContinuity(unittest.TestCase):
    def test_intermediate_priorities_survive_prompt_assembly_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = WorkspaceStore(Path(tmp) / "chat.sqlite")
            chat = store.create("owner")
            model = {"slug": "example", "_focused": True}
            def turn(message, answer="Done"):
                mid, prompt, _ = store.begin_turn("owner", chat, message, model=model)
                store.save("owner", chat, mid, answer, "complete")
                return focused_input(store, "owner", prompt)
            turn("Review the APRIL desktop release")
            turn("Leave voice until last.", "PRIVATE OLD ASSISTANT TEXT")
            turn("Keep the PC for later.")
            turn("Tell me more")
            turn("Continue")
            prompt = turn("What's left to finish?")
            text = str(prompt)
            self.assertLess(text.index("Review the APRIL"), text.index("Leave voice until last."))
            self.assertLess(text.index("Leave voice until last."), text.index("Keep the PC for later."))
            self.assertNotIn("PRIVATE OLD ASSISTANT", text)
            self.assertEqual(prompt[-1]["content"], "What's left to finish?")
            self.assertEqual(sum(r["role"] == "assistant" for r in prompt), 2)
            self.assertNotIn("Earlier user messages", str(store.messages("owner", chat)))
            turn("പുതിയ വിഷയം. Choose a desk.")
            self.assertNotIn("voice", str(turn("Continue")))
            store.db.close()


class LocalFollowups(unittest.TestCase):
    def setUp(self):
        from work_engine import WorkLedger
        self.store = WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)
        self.ledger = WorkLedger(self.store)
        self.chat = self.store.create("owner")
        self.now = 1700000000

    def next(self, owner="owner"):
        from local_agenda import next_step
        return next_step(self.store, owner, [], [], self.now)["item"]

    def test_failed_reply_is_opt_in_owner_only_and_archiving_removes_it(self):
        from local_agenda import configure
        self.store.rename("owner", self.chat, "Check release")
        mid, _, _ = self.store.begin_turn("owner", self.chat, "sensitive prompt")
        self.store.save("owner", self.chat, mid, "sensitive answer", "failed")
        self.store.db.execute("UPDATE chats SET updated=?", (self.now - 1800,))
        configure(self.store, "owner", True, 0, 24, True)
        self.assertIsNone(self.next())
        for owner in ("owner", "other"):
            configure(self.store, owner, True, 0, 24, False, True)
        self.assertIsNone(self.next("other"))
        hint = self.next()
        self.assertEqual(hint["chat_id"], self.chat)
        self.assertNotIn("sensitive", str(hint))
        self.store.archive("owner", self.chat, True)
        self.assertIsNone(self.next())

    def test_draft_and_failed_live_check_clear_on_new_evidence(self):
        from local_agenda import configure
        from unittest.mock import patch
        configure(self.store, "owner", True, 0, 24, False, True)
        with patch("time.time", return_value=self.now - 3*86400):
            self.store.draft_save("owner", self.chat, "Launch notes", "Secret draft body")
        self.assertEqual(self.next()["kind"], "document")
        self.assertNotIn("Secret", str(self.next()))
        for offset, state in ((60, "failed"), (30, "succeeded")):
            with patch("time.time", return_value=self.now - offset):
                self.ledger.receipt("owner", self.chat, "browser", "site_page_checks", state, {}, {})
            self.assertEqual(self.next()["kind"], "conversation" if state == "failed" else "document")
        configure(self.store, "owner", False, 0, 24)
        self.assertIsNone(self.next())
