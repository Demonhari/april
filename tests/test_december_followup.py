"""Regression coverage for long requests, no-op revisions and saved workflows."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import unittest

from assistant_profiles import AssistantProfiles, ASSISTANT_TEMPLATES
from chat import ChatError
from conversation_context import retrieval_query
from daily_briefings import DailyBriefings, DEFAULT_PROFILE
from research_evidence import saved_audits
from schedules import Schedules, next_wall_clock_due
from task_guidance import composer_suggestions, execution_plan
from work_engine import WorkLedger
from workspace import WorkspaceStore


class LongRequestTests(unittest.TestCase):
    def test_current_request_preserves_ends_and_budget(self):
        opening = "Investigate the actual project."
        ending = "Never publish the change before my approval."
        query = opening + "\n" + ("irrelevant filler " * 1000) + "\n" + ending
        for limit in (500, 6000, 12000):
            result = retrieval_query(query, [], max_chars=limit)
            self.assertTrue(result["query"].startswith(opening))
            self.assertTrue(result["query"].endswith(ending))
            self.assertLessEqual(len(result["query"]), limit)
            self.assertTrue(result["context_truncated"])
            self.assertFalse(result["grants_changed"])

    def test_ordinary_query_is_unchanged(self):
        text = "Explain this new topic."
        self.assertEqual(retrieval_query(text, [])["query"], text)


class LocalWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)

    def test_identical_assistant_save_keeps_default_and_stale_save_fails(self):
        profiles = AssistantProfiles(self.store)
        spec = dict(ASSISTANT_TEMPLATES[0])
        saved = profiles.save("owner", spec)
        selection = {"id": saved["id"], "revision": saved["revision"]}
        default = profiles.set_default("owner", selection, 0)
        self.assertEqual(profiles.save("owner", spec, saved["id"], saved["revision"]), saved)
        self.assertEqual(profiles.default("owner"), default)
        with self.assertRaises(ChatError):
            profiles.save("owner", spec, saved["id"], 0)
        changed = profiles.save("owner", {**spec, "title": "Changed"}, saved["id"], saved["revision"])
        self.assertEqual(changed["revision"], saved["revision"] + 1)
        self.assertIsNone(profiles.default("owner")["selection"])

    def test_completed_schedule_has_no_next_due(self):
        schedules = Schedules(self.store)
        briefings = DailyBriefings(self.store)
        briefings.save("owner", {**DEFAULT_PROFILE, "sections": ["schedules"]}, 0)
        when = datetime.now(timezone.utc).isoformat()
        ident = schedules.add("owner", "One time", "Inspect", "model", [], False, when)
        schedules.claim("owner")
        schedules.finish("owner", ident, None)
        item = briefings.snapshot("owner")["items"][0]
        self.assertEqual(item["status"], "complete")
        self.assertIn("no next run", item["detail"])
        self.assertNotIn("Next due", item["detail"])

    def test_audit_pages_are_keyset_scoped_and_invalid_rows_do_not_hide_older_pages(self):
        ledger = WorkLedger(self.store)
        chat = self.store.create("owner")
        run = ledger.begin("owner", chat)
        ids = [ledger.step("owner", run, "research_evidence.assess", {"claims": []}) for _ in range(7)]
        self.store.db.execute("UPDATE work_steps SET evidence='{}' WHERE id=?", (ids[-1],))
        first = saved_audits(self.store, "owner", chat)
        self.assertEqual([a["id"] for a in first["audits"]], list(reversed(ids[2:-1])))
        self.assertEqual(first["next_before"], ids[2])
        second = saved_audits(self.store, "owner", chat, first["next_before"])
        self.assertEqual([a["id"] for a in second["audits"]], list(reversed(ids[:2])))
        self.assertIsNone(second["next_before"])
        with self.assertRaises(ChatError):
            saved_audits(self.store, "other", chat, first["next_before"])
        with self.assertRaises(ChatError):
            saved_audits(self.store, "owner", chat, True)

    def test_new_briefing_rule_pins_timezone_and_existing_elapsed_schedules_stay_elapsed(self):
        schedules = Schedules(self.store)
        briefings = DailyBriefings(self.store)
        briefings.save("owner", {**DEFAULT_PROFILE, "timezone": "America/Los_Angeles"}, 0)
        from datetime import timedelta
        when = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()
        prepared = briefings.prepare("owner", 1, "model", [], False, when)
        self.assertEqual(prepared["wall_clock"]["timezone"], "America/Los_Angeles")
        ident = briefings.create("owner", prepared)["schedule_id"]
        self.assertEqual(briefings.current("owner", ident)["profile"]["revision"], 1)
        self.store.db.execute("UPDATE daily_briefing_wall_clocks SET local_time='01:00:00' WHERE schedule_id=?", (ident,))
        if prepared["wall_clock"]["local_time"] == "01:00:00":
            self.store.db.execute("UPDATE daily_briefing_wall_clocks SET local_time='02:00:00' WHERE schedule_id=?", (ident,))
        from schedules import ScheduleError
        with self.assertRaises(ScheduleError):
            briefings.current("owner", ident)


class CalendarAndRoutingTests(unittest.TestCase):
    def test_civil_time_through_dst_and_missed_days(self):
        zone = ZoneInfo("America/Los_Angeles")
        prior = datetime(2027, 3, 13, 8, tzinfo=zone).timestamp()
        due = next_wall_clock_due(prior, prior, zone.key, "08:00:00")
        self.assertEqual(datetime.fromtimestamp(due, zone), datetime(2027, 3, 14, 8, tzinfo=zone))
        self.assertEqual(due - prior, 23 * 3600)
        now = datetime(2027, 3, 17, 10, tzinfo=zone).timestamp()
        self.assertEqual(datetime.fromtimestamp(next_wall_clock_due(due, now, zone.key, "08:00:00"), zone),
                         datetime(2027, 3, 18, 8, tzinfo=zone))
        prior = datetime(2027, 3, 13, 2, 30, tzinfo=zone).timestamp()
        shifted = next_wall_clock_due(prior, prior, zone.key, "02:30:00")
        self.assertEqual(datetime.fromtimestamp(shifted, zone).hour, 3)
        prior = datetime(2027, 11, 6, 1, 30, tzinfo=zone).timestamp()
        repeated = next_wall_clock_due(prior, prior, zone.key, "01:30:00")
        self.assertEqual(datetime.fromtimestamp(repeated, zone).fold, 0)

    def test_source_hints_rank_only_registered_tools(self):
        schemas = [{"type": "namespace", "name": "connected_calendar", "tools": [{"name": "list_events"}]},
                   {"type": "namespace", "name": "connected_gmail", "tools": [{"name": "search_messages"}]}]
        plan = execution_plan("Check my calendar for meetings", {}, schemas)
        self.assertEqual(plan["steps"][0]["tools"][0], "connected_calendar.list_events")
        self.assertFalse(plan["grants_changed"])
        self.assertNotIn("connected_slack.search_messages", plan["tool_names"])
        suggested = composer_suggestions("Check my calendar", {"connected_apps"}, set())
        self.assertEqual(suggested["suggestions"][0]["capability"], "connected_apps")
        self.assertNotIn("connected_apps", [s["capability"] for s in composer_suggestions("Draft an email")["suggestions"]])


if __name__ == "__main__":
    unittest.main()
