import unittest
from unittest.mock import patch

from personal_agent import PersonalAgent
from workspace import WorkspaceStore


class ResponsibilityAutoQueueTests(unittest.TestCase):
    def test_explicit_opt_in_changed_evidence_and_stale_revision(self):
        store = WorkspaceStore(":memory:")
        self.addCleanup(store.db.close)
        agent = PersonalAgent(store)
        task = store.work_add("owner", "Build", "Review", "work")
        spec = {"title": "Release", "objective": "Review releases", "cadence_seconds": 3600,
                "work_ids": [task], "schedule_ids": []}
        row = agent.save("owner", spec)
        ident = row["id"]
        self.assertEqual(agent.auto_queue_due("owner"), [])
        def change(title):
            with store.db:
                store.db.execute("UPDATE work_items SET title=? WHERE owner=? AND id=?", (title, "owner", task))
        with patch("personal_agent.time.time", return_value=10000):
            enabled = agent.configure_auto_queue("owner", ident, row["revision"], row["review_digest"], True)
            self.assertTrue(enabled["enabled"])
            self.assertEqual(agent.auto_queue_due("owner"), [])
            change("Build updated")
        with patch("personal_agent.time.time", return_value=14000):
            self.assertEqual(agent.auto_queue_due("other"), [])
            created = agent.auto_queue_due("owner")
            self.assertEqual(len(created), 1)
            self.assertEqual(store.work_get("owner", created[0])["status"], "queued")
            self.assertEqual(agent.auto_queue_due("owner"), [])
            change("Build changed again")
        with patch("personal_agent.time.time", return_value=18000):
            self.assertEqual(agent.auto_queue_due("owner"), [])
            current = agent.detail("owner", ident)
            paused = agent.change_state("owner", ident, current["revision"], False)
            self.assertFalse(paused["auto_queue"]["enabled"])
            self.assertTrue(paused["auto_queue"]["needs_review"])
        with patch("personal_agent.time.time", return_value=22000):
            self.assertEqual(agent.auto_queue_due("owner"), [])
        self.assertEqual(len(store.work_list("owner")), 2)
