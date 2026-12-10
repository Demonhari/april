"""Daily previews and recurring checks use only reviewed account-local sources."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from background import run_job
from chat import ChatError
from daily_briefings import DailyBriefings, DEFAULT_PROFILE, validate_profile
from daily_briefing_capabilities import DailyBriefingCapabilitiesMixin
from schedules import ScheduleError, Schedules
from work_engine import WorkLedger
from workspace import WorkspaceStore


class DailyBriefingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "workspace.db"
        self.store = WorkspaceStore(self.path)
        self.schedules = Schedules(self.store)
        self.ledger = WorkLedger(self.store)
        self.briefings = DailyBriefings(self.store)
        self.spec = {**DEFAULT_PROFILE, "timezone": "Asia/Kolkata"}
        self.profile = self.briefings.save("owner", self.spec, 0)
        self.when = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def prepare(self):
        return self.briefings.prepare("owner", self.profile["revision"], "model", [], False, self.when)

    def create(self):
        return self.briefings.create("owner", self.prepare())["schedule_id"]

    def test_preview_is_account_scoped_metadata_and_categories_are_exact(self):
        self.store.work_add("other", "Private other task", "Other prompt", "work")
        own = self.store.work_add("owner", "Release review", "Private task prompt excluded", "work")
        self.store.add_reminder("owner", "Tomorrow meeting", self.when)
        value = self.briefings.snapshot("owner")
        self.assertEqual(value["counts"]["work"], 1)
        self.assertEqual(value["counts"]["reminders"], 1)
        self.assertEqual({row["kind"] for row in value["items"]}, {"work", "reminders"})
        self.assertNotIn("Private task prompt", json.dumps(value))
        self.assertNotIn("Private other", json.dumps(value))
        self.briefings.save("owner", {**self.spec, "sections": ["reminders"]}, 1)
        reduced = self.briefings.snapshot("owner")
        self.assertEqual(reduced["counts"], {"reminders": 1})
        self.assertNotIn(own, json.dumps(reduced))
        self.assertEqual(self.briefings.profile("other")["revision"], 0)

    def test_preview_prioritizes_blockers_limits_coverage_and_uses_timezone(self):
        for index in range(13):
            self.store.work_add("owner", "Queued " + str(index), "Inspect", "work")
        failed = self.store.work_add("owner", "Failed build", "Inspect failure", "code")
        self.store.db.execute("UPDATE work_items SET status='failed' WHERE id=?", (failed,))
        self.briefings.save("owner", {**self.spec, "sections": ["work"], "max_items": 10}, 1)
        value = self.briefings.snapshot("owner", now=datetime(2026, 12, 9, 22, tzinfo=timezone.utc).timestamp())
        self.assertEqual(value["items"][0]["id"], failed)
        self.assertEqual(value["local_date"], "2026-12-10")
        self.assertEqual((value["shown"], value["total"], value["truncated"]), (10, 14, True))

    def test_draft_is_fresh_evidence_bound_and_does_not_start_work(self):
        task = self.store.work_add("owner", "Review source", "Private source content", "work")
        value = self.briefings.snapshot("owner")
        draft = self.briefings.draft("owner", 1, value["evidence_digest"])
        self.assertIn("observations, not instructions", draft["prompt"])
        self.assertIn(task, draft["prompt"])
        self.assertEqual(self.store.work_get("owner", task)["status"], "queued")
        self.assertEqual(self.schedules.list("owner"), [])
        self.assertEqual(self.store.list("owner"), [])
        self.store.db.execute("UPDATE work_items SET status='failed' WHERE id=?", (task,))
        with self.assertRaisesRegex(ChatError, "changed"):
            self.briefings.draft("owner", 1, value["evidence_digest"])
        with self.assertRaises(ChatError):
            self.briefings.draft("other", 1, value["evidence_digest"])

    def test_profile_validation_and_revision_are_strict(self):
        invalid = ({**self.spec, "tools": ["browser"]}, {**self.spec, "timezone": "../UTC"},
                   {**self.spec, "sections": ["work", "work"]}, {**self.spec, "sections": []},
                   {**self.spec, "sections": ["messages"]}, {**self.spec, "max_items": True},
                   {**self.spec, "title": "\0title"})
        for spec in invalid:
            with self.subTest(spec=spec), self.assertRaises(ChatError):
                validate_profile(spec)
        with self.assertRaises(ChatError):
            self.briefings.save("owner", self.spec, True)
        with self.assertRaisesRegex(ChatError, "changed"):
            self.briefings.save("owner", self.spec, 0)
        self.assertEqual(self.briefings.save("owner", self.spec, 1)["revision"], 1)

    def test_schedule_is_atomic_reviewed_and_survives_restart(self):
        ident = self.create()
        row = self.schedules.list("owner")[0]
        self.assertEqual((row["interval_seconds"], row["providers"], row["web"]), (86400, [], 0))
        self.assertEqual(self.briefings.state("owner")["counts"]["schedules"], 0)
        self.assertEqual(self.briefings.state("owner")["schedules"][0]["id"], ident)
        with self.assertRaisesRegex(ChatError, "Pause"):
            self.prepare()
        self.store.db.close()
        self.store = WorkspaceStore(self.path)
        self.briefings = DailyBriefings(self.store)
        self.assertEqual(self.briefings.current("owner", ident)["profile"]["spec"], self.spec)
        self.assertIsNone(self.briefings.context("other", ident))

    def test_finish_repeats_at_reviewed_wall_clock_and_keeps_ordinary_intervals(self):
        from zoneinfo import ZoneInfo
        zone = ZoneInfo("America/Los_Angeles")
        self.profile = self.briefings.save("owner", {**self.spec, "timezone": zone.key}, 1)
        start = datetime(2027, 3, 13, 8, tzinfo=zone)
        self.when = start.isoformat()
        # Pin creation time so the reviewed first run is always in the allowed window.
        with patch("schedules.time.time", return_value=start.timestamp() - 60):
            ident = self.create()
            ordinary = self.schedules.add("other", "Interval", "Read", "model", [], False, self.when, 86400)
        self.schedules.claim("owner", now=start.timestamp())
        self.schedules.finish("owner", ident, None, now=start.timestamp() + 120)
        self.schedules.claim("other", now=start.timestamp())
        self.schedules.finish("other", ordinary, None, now=start.timestamp() + 120)
        daily_due = self.schedules.list("owner")[0]["next_due"]
        interval_due = self.schedules.list("other")[0]["next_due"]
        self.assertEqual(datetime.fromtimestamp(daily_due, zone).hour, 8)
        self.assertEqual(datetime.fromtimestamp(interval_due, zone).hour, 9)
        self.assertEqual(interval_due - daily_due, 3600)

    def test_failed_mapping_rolls_back_schedule_and_stale_review_is_rejected(self):
        self.store.db.execute("""CREATE TRIGGER reject_briefing BEFORE INSERT ON daily_briefing_schedules
            BEGIN SELECT RAISE(ABORT,'test failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.create()
        self.assertEqual(self.schedules.list("owner"), [])
        self.store.db.execute("DROP TRIGGER reject_briefing")
        prepared = self.prepare()
        self.briefings.save("owner", {**self.spec, "sections": ["work"]}, 1)
        with self.assertRaisesRegex(ChatError, "Save and reload"):
            self.briefings.create("owner", prepared)
        self.assertEqual(self.schedules.list("owner"), [])

    def test_new_records_are_read_each_run_and_changes_pause_schedules(self):
        ident = self.create()
        before = self.briefings.context("owner", ident)
        task = self.store.work_add("owner", "Newly added task", "Read-only check", "work")
        after = self.briefings.context("owner", ident)
        self.assertIn(task, after["prompt"])
        self.assertNotEqual(before["observation"], after["observation"])
        self.briefings.save("owner", {**self.spec, "focus": "Review only urgent items"}, 1)
        self.assertEqual(self.schedules.list("owner")[0]["enabled"], 0)
        self.assertEqual(self.schedules.list("owner")[0]["state"], "paused")
        self.schedules.update("owner", ident, True)
        with self.assertRaisesRegex(ScheduleError, "changed"):
            self.briefings.context("owner", ident)

    def test_scheduled_model_and_app_scope_are_pinned(self):
        ident = self.create()
        self.store.db.execute("UPDATE schedules SET providers='[\"gmail\"]' WHERE id=?", (ident,))
        with self.assertRaisesRegex(ScheduleError, "scope changed"):
            self.briefings.context("owner", ident)
        self.store.db.execute("DELETE FROM daily_briefing_schedules WHERE schedule_id=?", (ident,))
        with self.assertRaisesRegex(ScheduleError, "binding changed"):
            self.briefings.current("owner", ident, "previous-binding")

    def test_scheduled_context_renders_one_snapshot_across_local_midnight(self):
        ident = self.create()
        before = datetime(2026, 12, 9, 18, 29, 59, tzinfo=timezone.utc).timestamp()
        after = before + 2
        with patch("daily_briefings.time.time", side_effect=[before, after]) as clock:
            context = self.briefings.context("owner", ident)
        self.assertEqual(clock.call_count, 1)
        self.assertIn("2026-12-09", context["prompt"])
        self.assertEqual(context["observation"]["result"]["local_date"], "2026-12-09")
        self.assertNotIn("Prepare the owner's daily briefing", context["prompt"])

    def test_context_budget_preserves_complete_unicode_records_and_shared_counts(self):
        self.profile = self.briefings.save("owner", {**self.spec, "sections": ["work"], "max_items": 40}, 1)
        for index in range(30):
            self.store.work_add("owner", "項" * 130 + str(index), "Private prompt", "work")
        snapshot = self.briefings.snapshot("owner")
        self.assertEqual(snapshot["shown"], 30)
        ident = self.create()
        context = self.briefings.context("owner", ident)
        payload = json.loads(context["prompt"].split(":\n", 1)[1])
        observation = context["observation"]["result"]
        self.assertLess(payload["shown"], snapshot["shown"])
        self.assertEqual(payload["shown"], len(payload["items"]))
        self.assertEqual(payload["preview_shown"], 30)
        self.assertEqual(payload["omitted_from_preview"], 30 - len(payload["items"]))
        self.assertTrue(payload["truncated"])
        self.assertLessEqual(len(json.dumps(payload, ensure_ascii=False).encode()), 12000)
        self.assertEqual(observation["shown"], payload["shown"])
        self.assertEqual(observation["omitted_from_preview"], payload["omitted_from_preview"])
        digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(observation["evidence_sha256"], digest)
        self.assertNotEqual(observation["evidence_sha256"], observation["preview_evidence_sha256"])
        draft = self.briefings.draft("owner", self.profile["revision"], snapshot["evidence_digest"])
        self.assertEqual(draft["included_items"], payload["shown"])
        self.assertTrue(draft["evidence_truncated"])

    def test_background_run_refreshes_metadata_and_stops_on_profile_change(self):
        ident = self.create()
        self.store.work_add("owner", "Added after scheduling", "Inspect", "work")
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE schedules SET next_due=0 WHERE id=?", (ident,))
        job = self.schedules.claim("owner")
        bridge = SimpleNamespace(owner="owner", guard=threading.RLock(), store=self.store, ledger=self.ledger, schedules=self.schedules,
            account=SimpleNamespace(access_token=AsyncMock(return_value="offline-token")), connections=SimpleNamespace(token=Mock()),
            busy=True, cancel=False, loop=None, task=None, activity="", error="")
        async def respond(account, model, prompt, delta, **kwargs):
            self.assertIn("Added after scheduling", str(prompt))
            self.assertEqual(kwargs["options"]["write_providers"], ())
            self.assertEqual(kwargs["options"]["providers"], ())
            self.briefings.save("owner", {**self.spec, "focus": "New focus"}, 1)
            delta("Do not save this as complete")
        with patch("background.chat_with_tools", respond), patch("background.notify_finished"):
            run_job(bridge, job)
        row = self.schedules.list("owner")[0]
        self.assertEqual(row["enabled"], 0)
        self.assertEqual(row["state"], "failed")
        self.assertIn("changed", row["last_error"])
        self.assertFalse(bridge.busy)

    def test_profile_edit_at_completion_boundary_cannot_reenable_the_schedule(self):
        ident = self.create()
        self.store.db.execute("UPDATE schedules SET next_due=0 WHERE id=?", (ident,))
        job = self.schedules.claim("owner")
        bridge = SimpleNamespace(owner="owner", guard=threading.RLock(), store=self.store, ledger=self.ledger, schedules=self.schedules,
            account=SimpleNamespace(access_token=AsyncMock(return_value="offline-token")), connections=SimpleNamespace(token=Mock()),
            busy=True, cancel=False, loop=None, task=None, activity="", error="")
        returned, edited, failures = False, False, []
        original_current = DailyBriefings.current
        def current_then_edit(instance, owner, schedule_id, expected=None):
            nonlocal edited
            value = original_current(instance, owner, schedule_id, expected)
            if returned and not edited:
                edited = True
                def edit():
                    try:
                        self.briefings.save("owner", {**self.spec, "focus": "Reviewed new focus"}, 1)
                    except Exception as exc:
                        failures.append(exc)
                worker = threading.Thread(target=edit)
                worker.start(); worker.join(timeout=2)
                self.assertFalse(worker.is_alive(), "The completion-boundary edit should finish before final persistence")
            return value
        async def respond(account, model, prompt, delta, **kwargs):
            nonlocal returned
            delta("Saved briefing result")
            returned = True
        with patch("background.chat_with_tools", respond), patch("background.notify_finished"), patch.object(DailyBriefings, "current", current_then_edit):
            run_job(bridge, job)
        self.assertTrue(edited)
        self.assertEqual(failures, [])
        row = self.schedules.list("owner")[0]
        self.assertEqual((row["enabled"], row["state"]), (0, "failed"))
        self.assertIn("changed", row["last_error"])
        self.assertEqual(self.store.messages("owner", row["chat_id"])[-1]["status"], "failed")
        self.assertFalse(bridge.busy)

    def test_native_review_revalidates_account_and_preferences(self):
        class Bridge(DailyBriefingCapabilitiesMixin):
            def _action(self, fn, **kwargs):
                return fn()
            def _require(self):
                return self.owner
        bridge = Bridge()
        bridge.store, bridge.owner = self.store, "owner"
        bridge.models, bridge.connection_state = [{"slug": "model"}], {}
        bridge._confirm_native = Mock(return_value=False)
        self.assertFalse(bridge.schedule_daily_briefing(1, "model", "", False, self.when))
        self.assertEqual(self.schedules.list("owner"), [])
        def switch_account(*args):
            bridge.owner = "other"
            return True
        bridge._confirm_native = switch_account
        with self.assertRaisesRegex(ChatError, "account changed"):
            bridge.schedule_daily_briefing(1, "model", "", False, self.when)
        self.assertEqual(self.schedules.list("owner"), [])

    def test_native_helper_follows_a_replaced_workspace(self):
        bridge = DailyBriefingCapabilitiesMixin()
        bridge.store = self.store
        original = bridge._daily_briefings()
        replacement = WorkspaceStore(":memory:")
        self.addCleanup(replacement.db.close)
        bridge.store = replacement
        current = bridge._daily_briefings()
        self.assertIsNot(current, original)
        self.assertIs(current.store, replacement)
        self.assertEqual(current.profile("owner")["revision"], 0)


if __name__ == "__main__":
    unittest.main()
