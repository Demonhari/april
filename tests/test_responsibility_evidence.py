"""Attention compares actual saved outcomes and preserves reviewed baselines."""
import json
import unittest

from chat import ChatError
from personal_agent import PersonalAgent
from responsibility_evidence import comparison_evidence, evidence_changes
from tests import test_personal_agent as fixtures


class ResponsibilityEvidenceTests(unittest.TestCase):
    setUp = fixtures.PersonalAgentTests.setUp
    tearDown = fixtures.PersonalAgentTests.tearDown
    def reviewed(self):
        return self.agent.review("owner", self.row["id"], self.row["revision"], self.row["review_digest"])

    def test_clock_and_schedule_delivery_churn_does_not_trigger_new_attention(self):
        reviewed = self.reviewed()
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE work_items SET updated=updated+100 WHERE id=?", (self.task,))
            self.store.db.execute("UPDATE schedules SET next_due=next_due+86400,last_run=123,state='running' WHERE id=?", (self.schedule,))
        current = self.agent.detail("owner", self.row["id"])
        self.assertFalse(current["changed"])
        self.assertEqual(current["suggestions"], [])
        self.assertEqual(current["changes"]["total"], 0)
        self.assertEqual(current["review_digest"], reviewed["review_digest"])
        self.agent.prepare("owner", reviewed["id"], reviewed["revision"], reviewed["review_digest"])

    def test_changed_failure_is_prioritized_with_exact_before_after_and_stale_review_rejected(self):
        reviewed = self.reviewed()
        other = self.agent.save("owner", {**self.spec, "work_ids": [], "schedule_ids": [], "title": "Due review"})
        self.store.db.execute("UPDATE work_items SET status='failed' WHERE id=?", (self.task,))
        state = self.agent.state("owner")
        self.assertEqual(state["items"][0]["id"], reviewed["id"])
        self.assertEqual(state["brief"]["counts"]["blocked"], 1)
        self.assertEqual(state["brief"]["counts"]["changed"], 1)
        change = next(row for row in state["items"][0]["changes"]["items"] if row["field"] == "status")
        self.assertEqual((change["before"], change["after"]), ("queued", "failed"))
        self.assertEqual(change["source_id"], self.task)
        with self.assertRaisesRegex(ChatError, "evidence changed"):
            self.agent.prepare("owner", reviewed["id"], reviewed["revision"], reviewed["review_digest"])
        self.assertEqual(state["items"][1]["id"], other["id"])

    def test_snapshot_and_diffs_survive_restart_and_are_owner_scoped(self):
        self.reviewed()
        self.store.db.execute("UPDATE work_items SET status='blocked' WHERE id=?", (self.task,))
        self.store.db.commit()
        self.agent = PersonalAgent(self.store)
        row = self.agent.detail("owner", self.row["id"])
        self.assertTrue(row["changes"]["available"])
        self.assertGreater(row["changes"]["total"], 0)
        snapshot = json.loads(self.store.db.execute("SELECT evidence_snapshot FROM responsibility_reviews").fetchone()[0])
        self.assertEqual(snapshot["version"], 1)
        self.assertNotIn("updated", snapshot["sources"]["work"][0])
        self.assertEqual(self.agent.state("other")["brief"]["needs_attention"], 0)

    def test_legacy_snapshot_explains_missing_baseline_without_inventing_changes(self):
        reviewed = self.reviewed()
        self.store.db.execute("UPDATE responsibility_reviews SET evidence_snapshot='{}'")
        row = self.agent.detail("owner", reviewed["id"])
        self.assertFalse(row["changes"]["available"])
        self.assertEqual(row["changes"]["items"], [])

    def test_shared_monitor_comparison_preserves_observations_but_not_repeated_events(self):
        first = {"schedules": [{"id": "s", "state": "queued", "latest_event": {"id": "one", "state": "changed", "evidence_digest": "same"}}]}
        second = {"schedules": [{"id": "s", "state": "running", "latest_event": {"id": "two", "state": "unchanged", "evidence_digest": "same"}}]}
        self.assertEqual(comparison_evidence(first), comparison_evidence(second))
        second["schedules"][0]["latest_event"]["evidence_digest"] = "different"
        compared = evidence_changes({"version": 1, "sources": comparison_evidence(first)}, comparison_evidence(second))
        self.assertEqual(compared["items"][0]["field"], "latest_event.evidence_digest")


if __name__ == "__main__":
    unittest.main()
