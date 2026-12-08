"""Recurring objective checks stay bound to reviewed sources and permissions."""
from datetime import datetime, timedelta, timezone
import sqlite3
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from background import run_job
from chat import ChatError
from responsibility_monitors import ResponsibilityMonitors
from schedules import ScheduleError
from tests import test_personal_agent as personal_test


class ResponsibilityMonitorTests(unittest.TestCase):
    def setUp(self):
        personal_test.PersonalAgentTests.setUp(self)
        self.monitors = ResponsibilityMonitors(self.store)
        self.when = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()

    tearDown = personal_test.PersonalAgentTests.tearDown

    def prepare(self):
        row = self.agent.detail("owner", self.row["id"])
        return self.monitors.prepare("owner", row["id"], row["revision"], row["review_digest"], "model", [], False, self.when)

    def create(self):
        return self.monitors.create("owner", self.prepare())["schedule_id"]

    def test_creation_links_one_schedule_atomically_with_change_notifications(self):
        before = len(self.schedules.list("owner"))
        ident = self.create()
        row = self.agent.detail("owner", self.row["id"])
        self.assertIn(ident, row["schedule_ids"])
        self.assertEqual(row["revision"], self.row["revision"] + 1)
        schedule = next(item for item in self.schedules.list("owner") if item["id"] == ident)
        self.assertEqual(schedule["notify_mode"], "change")
        self.assertEqual(schedule["interval_seconds"], self.spec["cadence_seconds"])
        self.assertEqual(schedule["providers"], [])
        self.assertFalse(schedule["web"])
        self.assertEqual(len(self.schedules.list("owner")), before + 1)
        with self.assertRaisesRegex(ChatError, "already has an active"):
            self.prepare()

    def test_failed_mapping_write_rolls_back_schedule_and_source_revision(self):
        prepared = self.prepare()
        self.store.db.execute("""CREATE TRIGGER reject_monitor BEFORE INSERT ON responsibility_monitors
            BEGIN SELECT RAISE(ABORT,'test failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.monitors.create("owner", prepared)
        self.assertEqual(len(self.schedules.list("owner")), 1)
        row = self.agent.detail("owner", self.row["id"])
        self.assertEqual(row["schedule_ids"], self.spec["schedule_ids"])
        self.assertEqual(row["revision"], self.row["revision"])

    def test_fresh_evidence_changes_but_approved_source_identity_is_fixed(self):
        ident = self.create()
        before = self.monitors.context("owner", ident)
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE work_items SET status='blocked' WHERE id=?", (self.task,))
        after = self.monitors.context("owner", ident)
        self.assertEqual(before["scope_digest"], after["scope_digest"])
        self.assertNotEqual(before["prompt"], after["prompt"])
        self.assertIn("blocked", after["prompt"])
        self.assertIsNone(self.monitors.context("other", ident))
        row = self.agent.detail("owner", self.row["id"])
        self.agent.save("owner", {**self.spec, "objective": "A changed objective", "schedule_ids": row["schedule_ids"]}, row["id"], row["revision"])
        with self.assertRaisesRegex(ScheduleError, "objective"):
            self.monitors.context("owner", ident)

    def test_removed_responsibility_cannot_turn_into_unbound_background_work(self):
        ident = self.create()
        row = self.agent.detail("owner", self.row["id"])
        self.agent.remove("owner", row["id"], row["revision"])
        schedule = next(item for item in self.schedules.list("owner") if item["id"] == ident)
        self.assertEqual(schedule["enabled"], 0)
        self.assertEqual(schedule["state"], "paused")
        with self.assertRaisesRegex(ScheduleError, "removed"):
            self.monitors.context("owner", ident)

    def test_background_uses_new_evidence_and_pauses_midrun_scope_changes(self):
        ident = self.create()
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE schedules SET next_due=0 WHERE id=?", (ident,))
        job = self.schedules.claim("owner")
        bridge = SimpleNamespace(owner="owner", guard=threading.RLock(), store=self.store, ledger=self.ledger, schedules=self.schedules,
            account=SimpleNamespace(access_token=AsyncMock(return_value="offline-token")), connections=SimpleNamespace(token=Mock()),
            busy=True, cancel=False, loop=None, task=None, activity="", error="")
        seen = []
        async def respond(account, model, prompt, delta, **kwargs):
            seen.append(prompt)
            self.assertIn("Fresh saved evidence", str(prompt))
            self.assertEqual(kwargs["options"]["write_providers"], ())
            row = self.agent.detail("owner", self.row["id"])
            self.agent.change_state("owner", row["id"], row["revision"], False)
            delta("Should not be saved as completed evidence")
        with patch("background.chat_with_tools", respond), patch("background.notify_finished"):
            run_job(bridge, job)
        self.assertEqual(len(seen), 1)
        schedule = next(item for item in self.schedules.list("owner") if item["id"] == ident)
        self.assertEqual(schedule["enabled"], 0)
        self.assertEqual(schedule["state"], "failed")
        self.assertIn("paused", schedule["last_error"])
        self.assertFalse(bridge.busy)

    def test_stale_native_review_cannot_create_an_extra_schedule(self):
        prepared = self.prepare()
        self.agent.change_state("owner", self.row["id"], self.row["revision"], False)
        with self.assertRaises(ChatError):
            self.monitors.create("owner", prepared)
        self.assertEqual(len(self.schedules.list("owner")), 1)

    def test_monitor_excludes_itself_and_ignores_schedule_bookkeeping(self):
        ident = self.create()
        before = self.monitors.context("owner", ident)
        observation = before["observation"]
        self.assertNotIn(ident, observation["result"]["schedule_ids"])
        self.assertNotIn(ident, before["prompt"])
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE schedules SET last_run=123,next_due=456,monitor_state='baseline',state='running' WHERE owner='owner'")
        middle = self.monitors.context("owner", ident)
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE schedules SET last_run=789,next_due=999,monitor_state='unchanged',state='queued' WHERE owner='owner'")
        after = self.monitors.context("owner", ident)
        self.assertEqual(middle["observation"], after["observation"])
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE schedules SET evidence_digest='new-source-evidence' WHERE id=?", (self.spec["schedule_ids"][0],))
        changed = self.monitors.context("owner", ident)
        self.assertNotEqual(after["observation"], changed["observation"])

    def test_local_only_check_records_baseline_unchanged_then_changed_evidence(self):
        ident = self.create()
        states = []
        async def respond(account, model, prompt, delta, **kwargs):
            self.assertIn("Fresh saved evidence", str(prompt))
            # This check needs no external calls: its evidence was read from
            # the explicitly linked local records before inference started.
            delta("Reviewed the selected saved evidence.")
        for iteration in range(3):
            with self.store.lock, self.store.db:
                self.store.db.execute("UPDATE schedules SET next_due=0 WHERE id=?", (ident,))
                if iteration == 2:
                    self.store.db.execute("UPDATE work_items SET status='blocked' WHERE id=?", (self.task,))
            job = self.schedules.claim("owner")
            self.assertEqual(job["id"], ident)
            bridge = SimpleNamespace(owner="owner", guard=threading.RLock(), store=self.store, ledger=self.ledger, schedules=self.schedules,
                account=SimpleNamespace(access_token=AsyncMock(return_value="offline-token")), connections=SimpleNamespace(token=Mock()),
                busy=True, cancel=False, loop=None, task=None, activity="", error="")
            with patch("background.chat_with_tools", respond), patch("background.notify_finished"):
                run_job(bridge, job)
            self.assertEqual(bridge.error, "")
            latest = self.schedules.monitor_events("owner", ident)[0]
            states.append((latest["state"], latest["notified"]))
        self.assertEqual(states, [("baseline", 0), ("unchanged", 0), ("changed", 1)])


if __name__ == "__main__":
    unittest.main()
