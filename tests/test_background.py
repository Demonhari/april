import asyncio
import sqlite3
import threading
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from background import _read_authorized, run_job, tick
from chat import ModelUnavailable
from schedules import Schedules
from work_engine import WorkLedger
from workspace import WorkspaceStore


NOW = 1_700_000_000
WHEN = datetime.fromtimestamp(NOW, timezone.utc).isoformat()


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)
        self.bridge = SimpleNamespace(owner="alice", guard=threading.RLock(), store=self.store,
            ledger=WorkLedger(self.store), schedules=Schedules(self.store),
            account=SimpleNamespace(access_token=AsyncMock(return_value="model-token")),
            connections=SimpleNamespace(token=Mock(return_value="app-token")),
            busy=False, cancel=False, loop=None, task=None, activity="", error="",
            _voice_context=None, _last_schedule_check=0)
        self.clock = patch("schedules.time.time", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def schedule(self, providers=(), claim=True, owner="alice"):
        ident = self.bridge.schedules.add(owner, "Report", "Read selected sources.", "model", providers,
                                          False, WHEN, 300)
        if not claim:
            return ident
        self.bridge.busy = True
        return self.bridge.schedules.claim(owner, NOW)

    async def complete(self, account, model, prompt, delta, **kwargs):
        await account.access_token()
        delta("Result from the selected sources.")

    def assert_idle(self):
        self.assertFalse(self.bridge.busy)
        self.assertIsNone(self.bridge.loop)
        self.assertIsNone(self.bridge.task)
        self.assertEqual(self.bridge.activity, "")

    def test_success_links_chat_records_review_and_requeues_once(self):
        job = self.schedule()
        with patch("background.chat_with_tools", self.complete), patch("background.notify_finished") as notify:
            run_job(self.bridge, job)
        self.assert_idle()
        self.assertEqual(self.bridge.error, "")
        row = self.bridge.schedules.list("alice")[0]
        self.assertEqual((row["state"], row["enabled"], row["next_due"]), ("queued", 1, NOW+300))
        self.assertEqual(self.store.messages("alice", row["chat_id"])[-1]["status"], "complete")
        self.assertEqual(self.bridge.ledger.detail("alice", row["chat_id"])["runs"][0]["status"], "awaiting_review")
        notify.assert_called_once_with("Report")

    def test_rejected_scheduled_model_is_removed_without_switching_or_requeuing(self):
        job = self.schedule()
        self.bridge._reject_model = Mock()
        with patch("background.chat_with_tools", side_effect=ModelUnavailable("Choose another model.")) as chat:
            run_job(self.bridge, job)
        chat.assert_awaited_once()
        self.bridge._reject_model.assert_called_once_with("alice", "model")
        row = self.bridge.schedules.list("alice")[0]
        self.assertEqual((row["model"], row["state"], row["enabled"]), ("model", "failed", 0))
        self.assert_idle()

    def test_readonly_schema_rejects_hidden_capabilities_and_cross_provider_tokens(self):
        job = self.schedule(("gmail",))
        job.update({"execute": True, "images": True, "write_providers": ("gmail",),
                    "_extra_tools": [{"name": "execution"}]})
        denied = [
            {"namespace": name, "name": "run", "arguments": "{}"}
            for name in ("execution", "browser", "images", "extensions", "research", "work")
        ] + [
            {"namespace": "april", "name": "execution.run", "arguments": "{}"},
            {"namespace": "connected_gmail", "name": "send_mail", "arguments": "{}"},
            {"namespace": "connected_calendar", "name": "list_events", "arguments": "{}"},
            {"name": "connected_github.read_repository", "arguments": "{}"},
            {"namespace": {}, "name": "read_mail", "arguments": "{}"},
            {"namespace": "connected_gmail", "name": {}, "arguments": "{}"},
            None,
        ]
        async def fake_chat(account, model, prompt, delta, **kwargs):
            options = kwargs["options"]
            self.assertEqual(options["providers"], ("gmail",))
            self.assertEqual(options["write_providers"], ())
            self.assertNotIn("_extra_tools", options)
            self.assertNotIn("execute", options)
            for call in denied:
                self.assertIn("error", await kwargs["execute"](call))
            call = {"namespace": "connected_gmail", "name": "read_mail", "arguments": '{"message_id":"id"}'}
            result = await kwargs["execute"](call)
            self.assertEqual(result, {"read": True})
            options["_on_tool_result"](call, result)
            delta("Read the selected mail.")

        async def dispatch(call, providers, token):
            self.assertEqual(providers, ("gmail",))
            self.assertEqual(await token("gmail"), "app-token")
            return {"read": True}

        with patch("background.chat_with_tools", fake_chat), patch("background.dispatch_many", side_effect=dispatch) as dispatch_mock, patch("background.notify_finished"):
            run_job(self.bridge, job)
        self.assertEqual(self.bridge.error, "")
        dispatch_mock.assert_awaited_once()
        self.bridge.connections.token.assert_called_once_with("alice", "gmail")
        self.assert_idle()

    def test_account_switch_during_refresh_never_returns_new_token_to_model(self):
        job = self.schedule()
        received = []
        async def refresh():
            self.bridge.owner = "bob"
            return "changed-account-token"
        self.bridge.account.access_token = refresh
        async def fake_chat(account, model, prompt, delta, **kwargs):
            received.append(await account.access_token())
            delta("Should not be emitted")
        with patch("background.chat_with_tools", fake_chat), patch("background.notify_finished") as notify:
            run_job(self.bridge, job)
        self.assertEqual(received, [])
        self.assertIn("account changed", self.bridge.error)
        row = self.bridge.schedules.list("alice")[0]
        self.assertEqual((row["enabled"], row["state"]), (0, "failed"))
        self.assertEqual(self.bridge.schedules.list("bob"), [])
        self.assertEqual(self.store.list("bob"), [])
        notify.assert_not_called()
        self.assert_idle()

    def test_cancellation_is_incomplete_and_disables_retry(self):
        job = self.schedule()
        async def cancelled(account, model, prompt, delta, **kwargs):
            delta("Partial answer")
            raise asyncio.CancelledError()
        with patch("background.chat_with_tools", cancelled), patch("background.notify_finished") as notify:
            run_job(self.bridge, job)
        row = self.bridge.schedules.list("alice")[0]
        self.assertEqual((row["enabled"], row["state"]), (0, "failed"))
        self.assertEqual(self.store.messages("alice", row["chat_id"])[-1]["status"], "stopped")
        self.assertIsNone(self.bridge.schedules.claim("alice", NOW+10000))
        notify.assert_not_called()
        self.assert_idle()

    def test_ledger_save_failure_always_releases_busy_and_pauses_schedule(self):
        job = self.schedule()
        with patch("background.chat_with_tools", self.complete), patch.object(self.bridge.ledger, "finish", side_effect=sqlite3.OperationalError("disk error")), patch("background.notify_finished") as notify:
            run_job(self.bridge, job)
        self.assert_idle()
        self.assertIn("work record", self.bridge.error)
        row = self.bridge.schedules.list("alice")[0]
        self.assertEqual((row["state"], row["enabled"]), ("failed", 0))
        notify.assert_not_called()

    def test_schedule_save_failure_releases_busy_and_leaves_recoverable_chat(self):
        job = self.schedule()
        with patch("background.chat_with_tools", self.complete), patch.object(self.bridge.schedules, "finish", side_effect=sqlite3.OperationalError("disk error")), patch("background.notify_finished") as notify:
            run_job(self.bridge, job)
        self.assert_idle()
        row = self.bridge.schedules.list("alice")[0]
        self.assertEqual(row["state"], "running")
        self.assertTrue(row["chat_id"])
        self.assertIsNone(self.bridge.schedules.claim("alice", NOW+10000))
        self.bridge.schedules.recover()
        row = self.bridge.schedules.list("alice")[0]
        self.assertEqual((row["state"], row["enabled"]), ("interrupted", 0))
        self.assertIn("completion", self.bridge.error)
        notify.assert_not_called()

    def test_result_save_failure_is_failed_in_ledger_and_schedule(self):
        job = self.schedule()
        save = self.store.save
        def fail_final(owner, chat_id, mid, text, status):
            if status != "streaming":
                raise sqlite3.OperationalError("disk error")
            return save(owner, chat_id, mid, text, status)
        with patch("background.chat_with_tools", self.complete), patch.object(self.store, "save", side_effect=fail_final), patch("background.notify_finished") as notify:
            run_job(self.bridge, job)
        self.assert_idle()
        row = self.bridge.schedules.list("alice")[0]
        self.assertEqual((row["state"], row["enabled"]), ("failed", 0))
        self.assertEqual(self.bridge.ledger.detail("alice", row["chat_id"])["runs"][0]["status"], "failed")
        self.assertIn("save the scheduled result", self.bridge.error)
        notify.assert_not_called()

    def test_worker_start_failure_and_claim_failure_do_not_strand_ui(self):
        self.schedule(claim=False)
        with patch("background.threading.Thread") as worker:
            worker.return_value.start.side_effect = RuntimeError("No thread available")
            self.assertFalse(tick(self.bridge))
        self.assert_idle()
        self.assertEqual(self.bridge.schedules.list("alice")[0]["state"], "failed")
        self.assertIn("could not start", self.bridge.error)
        with patch.object(self.bridge.schedules, "claim", side_effect=sqlite3.OperationalError("disk error")):
            self.assertFalse(tick(self.bridge, immediate=True))
        self.assert_idle()
        self.assertIn("No scheduled request was started", self.bridge.error)

    def test_tick_respects_owner_busy_and_active_voice(self):
        self.schedule(claim=False)
        for changed in ({"owner": None}, {"busy": True}, {"_voice_context": {"active": True}}):
            before = {key: getattr(self.bridge, key) for key in changed}
            for key, value in changed.items():
                setattr(self.bridge, key, value)
            with self.subTest(changed=changed), patch("background.run_job") as run:
                self.assertFalse(tick(self.bridge, immediate=True))
                run.assert_not_called()
            for key, value in before.items():
                setattr(self.bridge, key, value)

    def test_readonly_job_deadline_stops_and_requires_review(self):
        job = self.schedule()
        async def slow(*args, **kwargs):
            await asyncio.sleep(10)
        with patch("background.chat_with_tools", slow), patch("background.MAX_RUN_SECONDS", .005), patch("background.notify_finished") as notify:
            run_job(self.bridge, job)
        self.assert_idle()
        self.assertIn("15-minute limit", self.bridge.error)
        row = self.bridge.schedules.list("alice")[0]
        self.assertEqual((row["state"], row["enabled"]), ("failed", 0))
        notify.assert_not_called()

    def test_fixed_computation_and_public_repository_reads_remain_available(self):
        for call in ({"name": "april.calculate"}, {"namespace": "april", "name": "calculate"},
                     {"name": "github.read_repository"}, {"namespace": "github", "name": "read_repository"}):
            with self.subTest(call=call):
                self.assertTrue(_read_authorized(call, ()))
