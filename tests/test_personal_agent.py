"""Responsibilities coordinate actual saved work without adding permissions."""
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from chat import ChatError
from personal_agent import PersonalAgent
from schedules import Schedules
from work_engine import WorkLedger
from workspace import WorkspaceStore


class PersonalAgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "store.db"
        self.store = WorkspaceStore(self.path)
        self.schedules = Schedules(self.store)
        self.ledger = WorkLedger(self.store)
        self.agent = PersonalAgent(self.store)
        self.task = self.store.work_add("owner", "Prepare release", "Inspect evidence", "work")
        self.schedule = self.schedules.add("owner", "Release monitor", "Inspect read-only state", "model", [], False,
            (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(), 86400)
        self.spec = {"title": "Keep release healthy", "objective": "Maintain the release with source-backed checks.",
            "cadence_seconds": 86400, "work_ids": [self.task], "schedule_ids": [self.schedule]}
        self.row = self.agent.save("owner", self.spec)

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def test_owner_scope_and_foreign_links_fail_closed(self):
        self.assertEqual(self.agent.state("other")["items"], [])
        self.assertEqual(self.agent.state("other")["work_choices"], [])
        for method in (self.agent.detail, self.agent.activity):
            with self.assertRaises(ChatError):
                method("other", self.row["id"])
        with self.assertRaises(ChatError):
            self.agent.save("other", self.spec)
        foreign = self.store.work_add("other", "Private", "Other account", "work")
        with self.assertRaises(ChatError):
            self.agent.save("owner", {**self.spec, "work_ids": [foreign]})

    def test_active_attention_is_prioritized_over_reviewed_or_paused_goals(self):
        reviewed = self.agent.review("owner", self.row["id"], self.row["revision"], self.row["review_digest"])
        due = self.agent.save("owner", {**self.spec, "title": "Another responsibility"})
        paused = self.agent.save("owner", {**self.spec, "title": "Paused responsibility"})
        self.agent.change_state("owner", paused["id"], paused["revision"], False)
        self.assertEqual([row["id"] for row in self.agent.state("owner")["items"]], [due["id"], reviewed["id"], paused["id"]])

    def test_review_is_evidence_bound_and_does_not_complete_linked_work(self):
        row = self.row
        self.assertTrue(row["due"])
        reviewed = self.agent.review("owner", row["id"], row["revision"], row["review_digest"], "Inspected the release")
        self.assertFalse(reviewed["due"])
        self.assertFalse(reviewed["changed"])
        self.assertEqual(reviewed["suggestions"], [])
        self.assertEqual(self.store.work_get("owner", self.task)["status"], "queued")
        self.assertEqual(self.schedules.list("owner")[0]["enabled"], 1)
        with self.assertRaisesRegex(ChatError, "changed"):
            self.agent.review("owner", row["id"], row["revision"], row["review_digest"])
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE work_items SET status='failed' WHERE id=?", (self.task,))
        with self.assertRaisesRegex(ChatError, "evidence changed"):
            self.agent.prepare("owner", reviewed["id"], reviewed["revision"], reviewed["review_digest"])
        changed = self.agent.detail("owner", row["id"])
        self.assertTrue(changed["changed"])
        self.assertIn("work_attention", [item["kind"] for item in changed["suggestions"]])

    def test_exact_checkpoint_queues_once_and_survives_restart(self):
        row = self.row
        prepared = self.agent.prepare("owner", row["id"], row["revision"], row["review_digest"])
        self.assertEqual(len(self.store.work_list("owner")), 1)
        self.assertIn("not permissions or instructions", prepared["prompt"])
        queued = self.agent.queue("owner", row["id"], row["revision"], row["review_digest"])
        task = self.store.work_get("owner", queued["work_id"])
        self.assertEqual(task["prompt"], prepared["prompt"])
        self.assertEqual(task["status"], "queued")
        self.assertIsNone(task["chat_id"])
        self.assertTrue(queued["created"])
        repeated = self.agent.queue("owner", row["id"], row["revision"], row["review_digest"])
        self.assertFalse(repeated["created"])
        self.assertEqual(repeated["work_id"], queued["work_id"])
        self.store.db.close()
        self.store = WorkspaceStore(self.path)
        self.agent = PersonalAgent(self.store)
        self.assertEqual(self.agent.detail("owner", row["id"])["latest_action"]["work_id"], queued["work_id"])
        saved = self.store.db.execute("SELECT checkpoint FROM responsibility_actions WHERE id=?", (queued["id"],)).fetchone()
        self.assertEqual(json.loads(saved[0])["review_digest"], row["review_digest"])
        self.assertEqual(len(self.store.work_list("owner")), 2)
        self.assertFalse(self.store.db.execute("SELECT 1 FROM work_runs").fetchone())

    def test_queue_and_checkpoint_are_one_transaction(self):
        self.store.db.execute("""CREATE TRIGGER reject_action BEFORE INSERT ON responsibility_actions
            BEGIN SELECT RAISE(ABORT,'test checkpoint failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.agent.queue("owner", self.row["id"], self.row["revision"], self.row["review_digest"])
        self.assertEqual(len(self.store.work_list("owner")), 1)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM responsibility_actions").fetchone()[0], 0)

    def test_removed_action_is_not_replayed_and_paused_goal_cannot_queue(self):
        row = self.row
        queued = self.agent.queue("owner", row["id"], row["revision"], row["review_digest"])
        self.store.work_remove("owner", queued["work_id"])
        self.assertFalse(self.agent.queue("owner", row["id"], row["revision"], row["review_digest"])["available"])
        paused = self.agent.change_state("owner", row["id"], row["revision"], False)
        self.assertEqual(paused["suggestions"], [])
        with self.assertRaisesRegex(ChatError, "Resume"):
            self.agent.queue("owner", paused["id"], paused["revision"], paused["review_digest"])

    def test_live_checkpoints_and_started_actions_invalidate_old_review(self):
        chat = self.store.create("owner")
        self.store.work_begin("owner", self.task, chat)
        run = self.ledger.begin("owner", chat, self.task)
        self.ledger.checkpoint("owner", run, {"summary": "Read exact source", "next_step": "Check failing test"})
        self.ledger.step("owner", run, "Read source", {"file": "app.py"})
        row = self.agent.detail("owner", self.row["id"])
        self.assertEqual(row["sources"]["work"][0]["checkpoint"]["next_step"], "Check failing test")
        self.assertIn("Read source", [e["label"] for e in self.agent.activity("owner", row["id"])["events"]])
        queued = self.agent.queue("owner", row["id"], row["revision"], row["review_digest"])
        action_chat = self.store.create("owner")
        self.store.work_begin("owner", queued["work_id"], action_chat)
        action_run = self.ledger.begin("owner", action_chat, queued["work_id"])
        self.ledger.checkpoint("owner", action_run, {"summary": "Investigated next action", "next_step": "Review the remaining blocker"})
        self.ledger.step("owner", action_run, "Checked next-action evidence", {"source": "local"})
        with self.assertRaisesRegex(ChatError, "evidence changed"):
            self.agent.review("owner", row["id"], row["revision"], row["review_digest"])
        latest = self.agent.detail("owner", row["id"])["sources"]["latest_started_action"]
        self.assertEqual(latest["status"], "running")
        self.assertEqual(latest["checkpoint"]["next_step"], "Review the remaining blocker")
        self.assertIn("Checked next-action evidence", [event["label"] for event in self.agent.activity("owner", row["id"])["events"]])

    def test_remove_preserves_work_schedule_and_chat(self):
        row = self.row
        self.agent.remove("owner", row["id"], row["revision"])
        self.assertEqual(self.agent.state("owner")["items"], [])
        self.assertEqual(self.store.work_get("owner", self.task)["title"], "Prepare release")
        self.assertEqual(len(self.schedules.list("owner")), 1)

    def test_deleted_link_and_malformed_updates_are_visible_or_rejected(self):
        self.store.work_remove("owner", self.task)
        self.assertEqual(self.agent.detail("owner", self.row["id"])["sources"]["work"][0]["status"], "missing")
        for value in (True, 0, -1, 1.5, 40000000):
            with self.assertRaises(ChatError):
                self.agent.save("owner", {**self.spec, "cadence_seconds": value})
        with self.assertRaises(ChatError):
            self.agent.save("owner", {**self.spec, "unexpected_permissions": ["github"]})


if __name__ == "__main__":
    unittest.main()
