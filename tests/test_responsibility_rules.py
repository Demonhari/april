"""Exercise the real scheduler with offline model responses and per-trigger grants."""
from datetime import datetime, timedelta, timezone
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from background import run_job
from chat import ChatError
from schedules import ScheduleError
from responsibility_monitors import ResponsibilityMonitors
from responsibility_rules import configure, get
import schedule_templates
from tests import test_personal_agent as personal


class RuleTests(unittest.TestCase):
    def setUp(self):
        personal.PersonalAgentTests.setUp(self)
        self.monitors = ResponsibilityMonitors(self.store)
        when = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        prepared = self.monitors.prepare("owner", self.row["id"], 1, self.row["review_digest"], "model", [], False, when)
        self.ident = self.monitors.create("owner", prepared)["schedule_id"]
        self.bridge = SimpleNamespace(owner="owner", guard=threading.RLock(), store=self.store, ledger=self.ledger,
            schedules=self.schedules, account=SimpleNamespace(), connections=SimpleNamespace(), cancel=False,
            busy=True, loop=None, task=None, activity="", error="")
        self.extra_calls = []

    tearDown = personal.PersonalAgentTests.tearDown

    def set_rule(self, effect, count=1, confirm=lambda *_: True):
        current = self.monitors.status("owner", self.row["id"])[0]
        spec = {"effect": effect, "instruction": "" if effect == "pause" else "Describe the impact.", "limit": count}
        return configure(self.monitors, "owner", self.ident, current["control_digest"], spec,
                         confirm, lambda: self.bridge.owner, self.bridge.connections)

    def run_check(self, state, fail=False):
        with self.store.db:
            self.store.db.execute("UPDATE schedules SET next_due=0 WHERE id=?", (self.ident,))
            self.store.db.execute("UPDATE work_items SET status=? WHERE id=?", (state, self.task))
        job = self.schedules.claim("owner")
        self.assertEqual(job["id"], self.ident)

        async def main(account, model, prompt, delta, **kwargs):
            delta("Unexpected update. token=hidden-test-secret")

        async def extra(account, model, prompt, delta, **kwargs):
            self.extra_calls.append((model, prompt, kwargs["options"]))
            if fail:
                raise ValueError("Interrupted request")
            delta("These are potential effects.")

        with patch("background.chat_with_tools", main), patch("background.stream", extra), patch("background.notify_finished"):
            run_job(self.bridge, job)
        return next(row for row in self.schedules.list("owner") if row["id"] == self.ident)

    def test_repeated_evidence_does_not_spend_and_final_trigger_pauses(self):
        self.assertTrue(self.set_rule("analyze", 2))
        self.run_check("queued")
        self.run_check("queued")
        self.assertEqual(self.extra_calls, [])
        first = self.run_check("blocked")
        self.assertEqual(first["state"], "queued")
        self.assertEqual(get(self.store.db, "owner", self.ident)["remaining"], 1)
        self.run_check("blocked")
        last = self.run_check("complete")
        self.assertEqual(len(self.extra_calls), 2)
        model, prompt, options = self.extra_calls[0]
        self.assertEqual(model, "model")
        self.assertEqual(options, {"web": False})
        self.assertNotIn("hidden-test-secret", str(prompt))
        self.assertIn("Describe the impact.", str(prompt))
        self.assertEqual((last["state"], last["enabled"]), ("paused", 0))
        self.assertIsNone(get(self.store.db, "owner", self.ident))
        result = self.store.messages("owner", last["chat_id"])[-1]
        self.assertIn("potential effects", result["body"])
        self.assertEqual(result["status"], "complete")

    def test_review_creates_only_a_local_item_and_pauses(self):
        self.set_rule("review")
        self.run_check("queued")
        result = self.run_check("blocked")
        self.assertEqual(result["state"], "paused")
        self.assertFalse(self.extra_calls)
        rows = [row for row in self.store.work_list("owner") if row["id"] != self.task]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "queued")
        item = self.store.work_get("owner", rows[0]["id"])
        self.assertIn("Unexpected update", item["prompt"])
        self.assertNotIn("hidden-test-secret", item["prompt"])
        self.assertIn("prepared for review", self.schedules.monitor_events("owner", self.ident)[0]["description"])

    def test_failed_analysis_is_incomplete_and_not_retried(self):
        self.set_rule("analyze", 5)
        self.run_check("queued")
        row = self.run_check("failed", fail=True)
        self.assertEqual((row["enabled"], row["state"]), (0, "failed"))
        self.assertIsNone(get(self.store.db, "owner", self.ident))
        self.assertEqual(self.store.messages("owner", row["chat_id"])[-1]["status"], "failed")

    def test_denied_stale_and_cross_account_reviews_never_arm(self):
        self.assertFalse(self.set_rule("pause", confirm=lambda *_: False))
        with self.assertRaises(ChatError):
            self.set_rule("review", 2)
        with self.assertRaises(ChatError):
            self.set_rule("analyze", 21)
        def switch(*_):
            self.bridge.owner = "other"
            return True
        with self.assertRaises(ChatError):
            self.set_rule("pause", confirm=switch)
        self.assertIsNone(get(self.store.db, "owner", self.ident))

    def test_cross_account_provider_replacement_stops_before_inference(self):
        with self.store.db:
            self.store.db.execute("""UPDATE schedules SET providers='["github"]' WHERE id=?""", (self.ident,))
        connection = {"connection_id": "approved"}
        self.bridge.connections.get = lambda *_: connection
        self.set_rule("analyze", 2)
        connection["connection_id"] = "new-account"
        result = self.run_check("blocked")
        self.assertIn("connection changed", result["last_error"])
        self.assertEqual(result["state"], "failed")
        self.assertIsNone(result["chat_id"])
        self.assertFalse(self.extra_calls)

    def test_pause_reaction_survives_restart_without_reusing_owner_permission(self):
        from workspace import WorkspaceStore
        from work_engine import WorkLedger
        from schedules import Schedules
        self.set_rule("pause")
        self.run_check("queued")
        self.store.db.close()
        self.bridge.store = self.store = WorkspaceStore(self.path)
        self.bridge.ledger = WorkLedger(self.store)
        self.bridge.schedules = self.schedules = Schedules(self.store)
        self.monitors = ResponsibilityMonitors(self.store)
        result = self.run_check("blocked")
        self.assertEqual(result["state"], "paused")
        self.assertIsNone(get(self.store.db, "owner", self.ident))
        self.assertFalse(self.extra_calls)
        self.assertEqual(len(self.store.work_list("owner")), 1)

    def test_match_rule_only_spends_on_rising_edge(self):
        self.schedules.configure_monitor("owner", self.ident, "match", "released")
        self.set_rule("analyze", 2)
        def check(state):
            async def respond(account, model, prompt, delta, **kwargs):
                kwargs["options"]["_on_tool_result"]({"name": "read"}, {"stage": state})
                delta("Model mentions released regardless of the structured evidence.")
            async def extra(*args, **kwargs):
                self.extra_calls.append("called")
                args[3]("Analysis")
            with self.store.db:
                self.store.db.execute("UPDATE schedules SET next_due=0 WHERE id=?", (self.ident,))
            with patch("background.chat_with_tools", respond), patch("background.stream", extra), patch("background.notify_finished"):
                run_job(self.bridge, self.schedules.claim("owner"))
        for state in ("pending", "released", "released", "pending"):
            check(state)
        self.assertEqual(self.extra_calls, ["called"])
        check("released")
        self.assertEqual(self.extra_calls, ["called", "called"])

    def test_changes_clear_preapproval(self):
        self.set_rule("review")
        self.schedules.configure_monitor("owner", self.ident, "match", "confirmed")
        self.assertIsNone(get(self.store.db, "owner", self.ident))
        self.set_rule("analyze", 3)
        self.agent.change_state("owner", self.row["id"], 2, False)
        self.assertIsNone(get(self.store.db, "owner", self.ident))

    def test_template_cannot_carry_access_history_or_hidden_fields(self):
        with self.store.db:
            self.store.db.execute("""UPDATE schedules SET providers='["github"]', web=1, match_text='sensitive',
                prompt='Look up sam@example.org https://private.invalid/secret token=not-here' WHERE id=?""", (self.schedule,))
        text = schedule_templates.export(self.store, "owner", self.schedule)
        for private in ("example.org", "private.invalid", "not-here", "github", "sensitive", self.schedule):
            self.assertNotIn(private, text)
        spec = schedule_templates.parse(text)
        self.assertEqual(set(spec), schedule_templates.FIELDS)
        with self.assertRaises(ChatError):
            schedule_templates.export(self.store, "other", self.schedule)
        with self.assertRaises(ChatError):
            schedule_templates.export(self.store, "owner", self.ident)
        for update in ({"providers": ["gmail"]}, {"interval_seconds": True}, {"watch_limit": 101}, {"prompt": "hidden\u202etext"}):
            with self.assertRaises((ChatError, ScheduleError)):
                schedule_templates.parse(json.dumps({**spec, **update}))
        with self.assertRaises(ChatError):
            schedule_templates.parse('{"title":"First",' + text[1:])
        self.assertEqual(len(self.schedules.list("owner")), 2)
