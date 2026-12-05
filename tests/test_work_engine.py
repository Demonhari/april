import json
import tempfile
import unittest
from pathlib import Path

from chat import ChatError
from work_engine import WorkLedger, bounded, proposal_status
from workspace import WorkspaceStore


class WorkLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = WorkspaceStore(Path(self.temp.name) / "history.db")
        self.chat = self.store.create("owner")
        self.other_chat = self.store.create("other")
        self.ledger = WorkLedger(self.store)

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def test_evidence_redacts_embedded_and_structured_credentials_with_strict_byte_bound(self):
        secret = "separate-private-value"
        data = {"Authorization": "Bearer abcdef", "nested": {"api_key": "sk-private-value"},
                "log": "Authorization: Bearer abcdefghijklmnop password=hunter2 "
                       "sk-proj-abcdefghijklmnop github_pat_abcdefghijklmnop " + secret,
                "multibyte": "🌸" * 12000, "nonfinite": float("nan"), "invalid": "\ud800"}
        encoded = bounded(data, 2000, secrets=(secret,))
        self.assertLessEqual(len(encoded.encode("utf-8")), 2000)
        json.loads(encoded)
        for forbidden in ("hunter2", "abcdefgh", secret, "sk-proj-", "github_pat_"):
            self.assertNotIn(forbidden, encoded)
        small = json.loads(bounded({"number": float("nan"), "invalid": "\ud800"}))
        self.assertEqual(small["number"], "[non-finite number]")
        self.assertEqual(small["invalid"], "?")

    def test_runs_checkpoints_and_receipts_are_account_scoped(self):
        run = self.ledger.begin("owner", self.chat)
        self.ledger.checkpoint("owner", run, {"summary": "Read the evidence", "steps": ["Inspect source"], "sources": ["README.md"]})
        self.ledger.step("owner", run, "Repository read", {"path": "README.md"})
        receipt = self.ledger.receipt("owner", self.chat, "github", "comment_issue", "pending", {"number": 1}, {})
        for operation in (
                lambda: self.ledger.begin("other", self.chat),
                lambda: self.ledger.step("other", run, "Unauthorized"),
                lambda: self.ledger.checkpoint("other", run, {"summary": "Unauthorized"}),
                lambda: self.ledger.receipt_update("other", receipt, "succeeded", {}),
                lambda: self.ledger.detail("other", self.chat)):
            with self.assertRaises(ChatError):
                operation()
        self.assertEqual(self.ledger.detail("other", self.other_chat), {"runs": [], "receipts": []})
        self.assertIn("Read the evidence", self.ledger.context("owner", self.chat))

    def test_interrupted_startup_preserves_evidence_and_never_claims_action_success(self):
        run = self.ledger.begin("owner", self.chat)
        self.ledger.step("owner", run, "Awaiting service response", {}, status="running")
        self.ledger.checkpoint("owner", run, {"summary": "Checkpoint before submission"})
        pending = self.ledger.receipt("owner", self.chat, "gmail", "send_mail", "pending", {"to": "recipient@example.test"}, {"submitted": True}, "review-1")
        final = self.ledger.receipt("owner", self.chat, "github", "create_issue", "succeeded", {}, {"number": 7}, "review-2")
        self.ledger = WorkLedger(self.store)
        details = self.ledger.detail("owner", self.chat)
        self.assertEqual(details["runs"][0]["status"], "stopped")
        self.assertEqual(details["runs"][0]["steps"][0]["status"], "blocked")
        self.assertEqual(details["runs"][0]["checkpoint"]["summary"], "Checkpoint before submission")
        receipts = {r["id"]: r for r in details["receipts"]}
        self.assertEqual(receipts[pending]["status"], "uncertain")
        self.assertTrue(receipts[pending]["result"]["submitted"])
        self.assertTrue(receipts[pending]["result"]["interrupted"])
        self.assertEqual(receipts[final]["status"], "succeeded")
        self.ledger.receipt_update("owner", pending, "succeeded", {"id": "provider-message"})
        self.assertEqual(len(self.ledger.receipts("owner", self.chat)), 2)

    def test_review_receipt_is_single_and_confirmed_outcomes_are_not_reclassified(self):
        args = ("owner", self.chat, "github", "create_issue", "pending", {"title": "Reviewed title"}, {})
        receipt = self.ledger.receipt(*args, review_id="one-use")
        self.assertEqual(self.ledger.receipt(*args, review_id="one-use"), receipt)
        with self.assertRaisesRegex(ChatError, "already has a receipt"):
            self.ledger.receipt("owner", self.chat, "github", "create_issue", "succeeded", {}, {}, "one-use")
        self.ledger.receipt_update("owner", receipt, "succeeded", {"number": 42, "token": "not-saved"})
        with self.assertRaisesRegex(ChatError, "confirmed outcome"):
            self.ledger.receipt_update("owner", receipt, "failed", {})
        self.assertEqual(self.ledger.receipts("owner", self.chat)[0]["result"]["token"], "[redacted]")

    def test_old_unresolved_actions_survive_recent_receipt_history_limit(self):
        ident = self.ledger.receipt("owner", self.chat, "gmail", "send_mail", "uncertain", {}, {"note": "Outcome not confirmed"})
        for index in range(40):
            self.ledger.receipt("owner", self.chat, "github", "create_issue", "succeeded", {}, {"number": index})
        self.assertFalse(any(row["id"] == ident for row in self.ledger.receipts("owner", self.chat)))
        plan = self.ledger.resume_plan("owner", self.chat)
        self.assertEqual(plan["unresolved_action_count"], 1)
        self.assertEqual(plan["needs_provider_check"][0]["id"], ident)
        self.assertIn("Outcome not confirmed", self.ledger.context("owner", self.chat))
        with self.assertRaises(ChatError):
            self.ledger.unresolved_receipts("other", self.chat)
        self.ledger.receipt_update("owner", ident, "succeeded", {"message_id": "confirmed"})
        self.assertEqual(self.ledger.unresolved_receipts("owner", self.chat)["count"], 0)

    def test_invalid_checkpoint_cannot_replace_resume_state(self):
        run = self.ledger.begin("owner", self.chat)
        self.ledger.checkpoint("owner", run, {"summary": "Keep this checkpoint"})
        for invalid in ({"steps": [{"shell": "execute me"}]}, {"sources": ["x" * 2001]},
                        {"steps": ["🌸" * 2000] * 40}, {"status": "complete"}):
            with self.assertRaises(ChatError):
                self.ledger.checkpoint("owner", run, invalid)
        self.assertEqual(self.ledger.detail("owner", self.chat)["runs"][0]["checkpoint"]["summary"], "Keep this checkpoint")

    def test_task_links_cannot_cross_conversations_and_thread_handles_are_bounded(self):
        task = self.store.work_add("owner", "Task", "Review this repository", "code")
        self.store.work_begin("owner", task, self.chat)
        other = self.store.create("owner")
        with self.assertRaises(ChatError):
            self.ledger.begin("owner", other, task)
        run = self.ledger.begin("owner", self.chat, task)
        with self.assertRaises(ChatError):
            self.ledger.finish("owner", run, "complete", "../../untrusted")
        self.ledger.finish("owner", run, "awaiting_review", "thread_123")
        self.assertEqual(self.ledger.execution_thread("owner", self.chat), "thread_123")

    def test_model_proposals_remain_awaiting_review_or_explicit_approval(self):
        self.assertEqual(proposal_status("I finished everything."), "awaiting_review")
        self.assertEqual(proposal_status("```april-action\n{}\n```"), "awaiting_approval")
        self.assertEqual(proposal_status("Waiting", {"status": "blocked"}), "blocked")
        self.assertEqual(proposal_status("Waiting", {"status": "awaiting_approval"}), "awaiting_approval")


if __name__ == "__main__":
    unittest.main()
