"""Exact repair receipts, source budgets, start uncertainty and account scopes."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from chat import ChatError
from coding_intelligence import repair_prompt
from coding_repairs import RepairHistory
from tests import test_coding_intelligence as fixture


class CodingRepairTests(unittest.TestCase):
    setUp = fixture.CodingIntelligenceTests.setUp
    tearDown = fixture.CodingIntelligenceTests.tearDown
    git = fixture.CodingIntelligenceTests.git
    receipt = fixture.CodingIntelligenceTests.receipt
    bridge = fixture.CodingIntelligenceTests.bridge

    def evidence(self, bridge=None):
        return (bridge or self.bridge()).code_failure_analysis()["value"]

    def run_latest(self, bridge):
        evidence = self.evidence(bridge)
        return bridge.run_code_repair(self.chat, evidence["failures"][0]["id"], evidence["source_digest"], "model")

    def test_repeat_signature_ignores_receipt_ids_but_preserves_exact_failure_evidence(self):
        self.receipt(); first = self.evidence()
        self.receipt(); second = self.evidence()
        before, after = first["failures"][0], second["failures"][0]
        self.assertNotEqual(before["id"], after["id"])
        self.assertEqual(before["signature"], after["signature"])
        self.assertEqual(after["matching_failure_receipts"], 2)
        self.receipt(output="A different command failure")
        changed = self.evidence()["failures"][0]
        self.assertNotEqual(changed["signature"], after["signature"])
        self.assertEqual(changed["matching_failure_receipts"], 1)

    def test_exact_receipt_is_consumed_once_and_visible_after_new_bridge_instance(self):
        self.receipt(); bridge = self.bridge(); bridge.approve = Mock(return_value=True)
        self.assertTrue(self.run_latest(bridge)["value"])
        again = self.run_latest(bridge)
        self.assertIn("already started", again["error"])
        self.assertEqual(len(bridge.started), 1); bridge.approve.assert_called_once()
        evidence = self.evidence()
        self.assertFalse(evidence["failures"][0]["repair"]["eligible"])
        self.assertTrue(evidence["failures"][0]["repair"]["receipt_consumed"])
        self.assertEqual(evidence["repair_history"]["used"], 1)
        self.assertEqual(evidence["repair_history"]["attempts"][0]["status"], "start_accepted")
        with self.assertRaisesRegex(ChatError, "cannot be replayed"):
            repair_prompt(evidence, evidence["failures"][0]["id"], evidence["source_digest"])

    def test_new_receipts_use_bounded_budget_until_source_changes(self):
        bridge = self.bridge()
        for index in range(3):
            self.receipt()
            evidence = self.evidence(bridge)
            self.assertEqual(evidence["repair_history"]["used"], index)
            self.assertEqual(evidence["failures"][0]["repair"]["signature_attempts"], index)
            self.assertTrue(self.run_latest(bridge)["value"])
        self.receipt(command="python other_check.py", output="A different failure")
        evidence = self.evidence(bridge)
        self.assertEqual(evidence["repair_history"]["remaining"], 0)
        fresh = next(row for row in evidence["failures"] if row["command"] == "python other_check.py")
        self.assertIn("budget", bridge.run_code_repair(self.chat, fresh["id"], evidence["source_digest"], "model")["error"])
        self.assertEqual(len(bridge.started), 3)
        (self.folder / "engine.py").write_text("def resume_work():\n    return 'new justified change'\n")
        self.receipt()
        self.assertEqual(self.evidence(bridge)["repair_history"]["used"], 0)
        self.assertTrue(self.run_latest(bridge)["value"])

    def test_decline_consumes_nothing_and_start_failure_remains_consumed(self):
        self.receipt(); bridge = self.bridge(); bridge.approve = lambda: False
        self.assertFalse(self.run_latest(bridge)["value"])
        self.assertEqual(self.evidence(bridge)["repair_history"]["used"], 0)
        bridge.approve = lambda: True
        bridge._start = Mock(return_value={"error": "A runtime start was not confirmed"})
        self.assertIn("error", self.run_latest(bridge))
        history = self.evidence(bridge)["repair_history"]
        self.assertEqual(history["used"], 1)
        self.assertEqual(history["attempts"][0]["status"], "start_unconfirmed")
        self.assertIn("error", self.run_latest(bridge)); bridge._start.assert_called_once()

    def test_start_exception_does_not_allow_replay_or_claim_completion(self):
        self.receipt(); bridge = self.bridge()
        bridge._start = Mock(side_effect=RuntimeError("Unconfirmed start"))
        self.assertIn("error", self.run_latest(bridge))
        self.assertEqual(self.evidence(bridge)["repair_history"]["attempts"][0]["status"], "start_unconfirmed")
        self.assertIn("error", self.run_latest(bridge)); bridge._start.assert_called_once()

    def test_repair_history_changed_during_native_review_blocks_start(self):
        self.receipt(); bridge = self.bridge(); history = RepairHistory(self.store)
        evidence = self.evidence(bridge)
        prepared = repair_prompt(evidence, evidence["failures"][0]["id"], evidence["source_digest"])
        bridge.approve = lambda: bool(history.consume("owner", self.workspace, self.chat, prepared))
        result = self.run_latest(bridge)
        self.assertIn("error", result); self.assertEqual(bridge.started, [])
        self.assertEqual(self.evidence(bridge)["repair_history"]["used"], 1)

    def test_conditional_insert_atomically_enforces_duplicate_and_source_budget(self):
        self.receipt(); evidence = self.evidence(); history = RepairHistory(self.store)
        prepared = repair_prompt(evidence, evidence["failures"][0]["id"], evidence["source_digest"])
        def consume(value):
            try: return history.consume("owner", self.workspace, self.chat, value)
            except ChatError: return None
        with ThreadPoolExecutor(max_workers=4) as pool:
            same = list(pool.map(consume, [prepared] * 4))
            different = list(pool.map(consume, [{**prepared, "failure_id": "fresh-" + str(index)} for index in range(4)]))
        self.assertEqual(sum(value is not None for value in same), 1)
        self.assertEqual(sum(value is not None for value in different), 2)
        self.assertEqual(self.evidence()["repair_history"]["used"], 3)

    def test_owner_workspace_and_saved_conversation_boundaries(self):
        self.receipt(); bridge = self.bridge(); evidence = self.evidence(bridge)
        self.assertTrue(self.run_latest(bridge)["value"])
        history = RepairHistory(self.store)
        other_folder = SimpleNamespace(_require=lambda owner: self.root / "other")
        self.assertEqual(history.annotate("owner", other_folder, evidence)["repair_history"]["used"], 0)
        other_owner = SimpleNamespace(_require=lambda owner: self.folder)
        self.assertEqual(history.annotate("other", other_owner, evidence)["repair_history"]["used"], 0)
        bridge._chat_store = lambda *_: SimpleNamespace(_require=lambda *_: None)
        bridge._confirm_native = Mock()
        self.assertIn("saved conversation", self.run_latest(bridge)["error"])
        bridge._confirm_native.assert_not_called()


if __name__ == "__main__":
    unittest.main()
