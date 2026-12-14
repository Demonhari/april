"""Mock Gmail and model transport around the real scheduler, grants and tools."""
import asyncio
import json
import sqlite3
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx

import responsibility_arrivals as arrivals
from background import run_job
from chat import ChatError
from responsibility_rules import configure, get, schema
from schedules import ScheduleError
from smart_work_capabilities import overview
from tests import test_responsibility_rules as base
from usage_signals import latest, recent_rates


def change(seq, *ids):
    return {"id": str(seq), "messagesAdded": [
        {"message": {"id": mid, "labelIds": ["INBOX"]}} for mid in ids]}


class InboxHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_profile_then_page_to_the_end_and_deduplicate(self):
        requested = []
        pages = [
            {"historyId": "25"},
            {"historyId": "65", "history": [change(25, "old"), change(26, "a", "b")], "nextPageToken": "p2"},
            {"historyId": "69", "history": [change(26, "a"), change(57, "c"),
                {"id": "59", "messagesAdded": [{"message": {"id": "sent", "labelIds": ["SENT"]}}]}]},
            {"historyId": "70", "history": [change(57, "c")]},
        ]

        def handle(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.host, "gmail.googleapis.com")
            self.assertEqual(request.headers["Authorization"], "Bearer test-only")
            self.assertNotIn("test-only", str(request.url))
            requested.append(request.url)
            return httpx.Response(200, json=pages.pop(0))

        transport = httpx.MockTransport(handle)
        token = AsyncMock(return_value="test-only")
        self.assertEqual(await arrivals.poll("", token, transport), ("25", []))
        self.assertEqual(await arrivals.poll("25", token, transport), ("69", ["a", "b", "c"]))
        self.assertEqual(await arrivals.poll("69", token, transport), ("70", []))
        self.assertEqual(len(requested), 4)
        self.assertEqual(requested[0].params["fields"], "historyId")
        self.assertEqual(requested[2].params["pageToken"], "p2")
        for url in requested[1:]:
            self.assertEqual(url.path, "/gmail/v1/users/me/history")
            self.assertEqual(url.params["labelId"], "INBOX")
            self.assertEqual(url.params["historyTypes"], "messageAdded")
        self.assertEqual(requested[3].params["startHistoryId"], "69")

    async def test_partial_outdated_or_malformed_never_advance(self):
        for page in [
            {"historyId": "4", "nextPageToken": "same"},
            {"historyId": "1"},
            {"historyId": "5", "history": [change(8, "later")]},
            {"historyId": "4", "history": [change(4, "../path")]},
            {"historyId": "4", "history": [change(4, *map(str, range(501)))]},
            {"historyId": "4", "history": [None]},
            {"historyId": "4", "history": [{"id": "3", "messagesAdded": [None]}]},
        ]:
            with patch("responsibility_arrivals._request", AsyncMock(return_value=page)), self.assertRaises(ScheduleError):
                await arrivals.poll("2", AsyncMock(return_value="test-only"))
        with self.assertRaisesRegex(ScheduleError, "expired"):
            await arrivals.poll("2", AsyncMock(return_value="test-only"),
                                httpx.MockTransport(lambda request: httpx.Response(404)))


class InvestigationTests(unittest.TestCase):
    def setUp(self):
        base.RuleTests.setUp(self)
        self.connections = {"gmail": {"connection_id": "account-a"}, "slack": {"connection_id": "team-a"}}
        self.bridge.connections.get = lambda owner, app: self.connections[app] if owner == "owner" else None
        self.bridge.connections.token = Mock(return_value="offline-grant")
        self.bridge.account.access_token = AsyncMock(return_value="offline-model")
        self.spec = {"event": "gmail", "effect": "investigate", "instruction": "Check launch dates and draft a reply.", "limit": 2}

    tearDown = base.RuleTests.tearDown

    def grant_apps(self):
        with self.store.db:
            self.store.db.execute("""UPDATE schedules SET providers='["gmail","slack"]' WHERE id=?""", (self.ident,))

    def arm(self, spec, confirm=lambda *_: True):
        current = self.monitors.status("owner", self.row["id"])[0]
        return configure(self.monitors, "owner", self.ident, current["control_digest"], spec,
                         confirm, lambda: self.bridge.owner, self.bridge.connections)

    def run_check(self):
        with self.store.db:
            self.store.db.execute("UPDATE schedules SET next_due=0 WHERE id=?", (self.ident,))
        job = self.schedules.claim("owner")
        self.assertEqual(job["id"], self.ident)
        with patch("background.notify_finished"):
            run_job(self.bridge, job)
        return self.monitors.status("owner", self.row["id"])[0]

    def test_grants_require_selected_sources_and_exact_native_review(self):
        with self.assertRaisesRegex(ChatError, "Gmail"):
            self.arm(self.spec)
        with self.assertRaisesRegex(ChatError, "access"):
            self.arm({**self.spec, "event": "evidence"})
        self.grant_apps()
        self.assertFalse(self.arm(self.spec, lambda *_: False))
        self.assertIsNone(get(self.store.db, "owner", self.ident))
        for spec in [{"event": "all"}, {"limit": 21}, {"web": True}, {"providers": ["github"]}, {"effect": "send"}]:
            with self.assertRaises(ChatError):
                self.arm({**self.spec, **spec})
        review = Mock(return_value=True)
        self.assertTrue(self.arm(self.spec, review))
        for label in ("new batch", "gmail, slack", "two extra passes", "2 trigger", "off", self.spec["instruction"]):
            self.assertIn(label, review.call_args.args[1])
        self.assertIsNone(get(self.store.db, "other", self.ident))

    def test_idle_uses_no_model_and_one_arrival_runs_two_bounded_passes(self):
        self.grant_apps()
        self.arm(self.spec)
        gmail = AsyncMock(side_effect=[{"historyId": "41"}, {"historyId": "42"},
                                     {"historyId": "43", "history": [change(43, "msg", "msg")]},
                                     {"historyId": "44"}, {"historyId": "45", "history": [change(45, "msg2")]}])
        rounds = []

        async def respond(token, model, context, delta, transport, tools, options, on_activity):
            rounds.append((context, options))
            idx = len(rounds)
            if idx == 2:
                return [{"type": "function_call", "call_id": "lookup", "namespace": "connected_gmail",
                         "name": "read_mail", "arguments": '{"message_id":"msg"}'}], 0
            if idx in (1, 5):
                delta("Check report token=private-marker")
            elif idx in (3, 6):
                delta("Investigation findings")
            else:
                delta("Verified draft")
            return [], 1

        with patch("responsibility_arrivals._request", gmail), patch("chat._stream_round", respond), \
                patch("connections.read_connected", AsyncMock(return_value={"subject": "Source evidence"})) as read:
            first = self.run_check()
            self.assertTrue(first["rule"]["baseline_ready"])
            self.assertIsNone(first["chat_id"])
            self.assertNotIn("mail_cursor", first["rule"])
            self.assertEqual(self.run_check()["rule"]["remaining"], 2)
            self.assertEqual(rounds, [])
            self.bridge.account.access_token.assert_not_awaited()
            report = self.run_check()
            self.assertEqual(report["rule"]["remaining"], 1, report)
            self.assertEqual(len(rounds), 4)
            self.assertIn("first_30_message_ids", str(rounds[0][0]))
            self.assertIn("new_message_count", str(rounds[0][0]))
            self.assertNotIn("private-marker", str(rounds[1:]))
            for _, options in rounds[1:]:
                self.assertIn("first_30_message_ids", options["personalization"])
                self.assertEqual(options["providers"], ("gmail", "slack"))
                self.assertTrue(options["_delegation_child"])
                self.assertFalse(options["web"])
                self.assertEqual(options["write_providers"], ())
            self.assertIn("Source evidence", str(rounds[3][0]))
            self.assertIn("Investigation findings", str(rounds[3][0]))
            read.assert_awaited_once_with("gmail", "read_mail", {"message_id": "msg"}, "offline-grant")
            self.assertNotIn("offline-grant", str(rounds))
            result = self.store.messages("owner", report["chat_id"])[-1]
            self.assertEqual(result["status"], "complete")
            self.assertIn("Verified draft", result["body"])
            self.assertEqual(result["body"].count("no successful connected app reads"), 1)
            self.assertEqual(self.run_check()["chat_id"], report["chat_id"])
            self.assertEqual(len(rounds), 4)
            last = self.run_check()
        self.assertEqual(last["state"], "paused", last)
        self.assertNotIn("rule", last)
        self.assertEqual([e["state"] for e in self.schedules.monitor_events("owner", self.ident)],
                         ["matched", "unchanged", "matched", "unchanged", "baseline"])
        self.assertEqual([call.args[2].get("startHistoryId") for call in gmail.await_args_list],
                         [None, "41", "42", "43", "44"])

    def test_identity_change_between_passes_stops_without_replay(self):
        self.grant_apps()
        self.arm(self.spec)
        calls = []

        async def chat(account, model, prompt, delta, **kwargs):
            calls.append(prompt)
            delta("Checked")
            if len(calls) == 2:
                self.connections["gmail"]["connection_id"] = "replacement"

        with patch("responsibility_arrivals._request", AsyncMock(side_effect=[
                {"historyId": "1"}, {"historyId": "3", "history": [change(2, "a")]}])), \
                patch("background.chat_with_tools", chat):
            self.run_check()
            result = self.run_check()
        self.assertIn("connection changed", result["last_error"])
        self.assertEqual((len(calls), result["state"], result["enabled"]), (2, "failed", 0))
        self.assertEqual(self.store.messages("owner", result["chat_id"])[-1]["status"], "failed")
        self.assertIsNone(get(self.store.db, "owner", self.ident))

    def test_ordinary_changed_evidence_authorizes_only_reviewed_reads(self):
        self.grant_apps()
        self.arm({**self.spec, "event": "evidence", "limit": 1})
        blocked = []

        async def chat(account, model, prompt, delta, **kwargs):
            delta("Reviewed result")
            if kwargs["options"].get("_delegation_child"):
                for namespace, name in (("connected_gmail", "send_mail"), ("github", "read_repository"),
                                        ("connected_calendar", "list_events"), ("execution", "run")):
                    blocked.append(await kwargs["execute"]({"namespace": namespace, "name": name, "arguments": "{}"}))

        with patch("background.chat_with_tools", chat), patch("background.dispatch_many") as dispatch, \
                patch("responsibility_arrivals._request") as gmail:
            first = self.run_check()
            self.assertEqual(first["rule"]["remaining"], 1)
            self.assertFalse(blocked)
            with self.store.db:
                self.store.db.execute("UPDATE work_items SET status='blocked' WHERE id=?", (self.task,))
            result = self.run_check()
            self.assertEqual(result["state"], "paused", result)
        self.assertEqual(len(blocked), 8)
        self.assertTrue(all("error" in item for item in blocked))
        dispatch.assert_not_called()
        gmail.assert_not_called()

    def test_cancelled_poll_does_not_request_a_model_or_advance_a_cursor(self):
        self.grant_apps()
        self.arm(self.spec)
        with patch("responsibility_arrivals._request", AsyncMock(side_effect=asyncio.CancelledError())), \
                patch("background.chat_with_tools") as model:
            result = self.run_check()
        self.assertIn("stopped", result["last_error"])
        self.assertEqual((result["state"], result["chat_id"]), ("failed", None))
        self.assertNotIn("rule", result)
        model.assert_not_called()

    def test_daily_usage_and_rate_windows_cover_every_research_round_and_text_only_analysis(self):
        self.grant_apps()
        self.arm({**self.spec, "event": "evidence"})
        requests = []

        def inference(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, headers={"content-type": "text/event-stream", "x-ratelimit-limit-requests": "80",
                                  "x-ratelimit-remaining-requests": str(80-len(requests)), "x-ratelimit-reset-requests": "5m"},
                                  text='data: {"type":"response.output_text.delta","delta":"Reviewed"}\n\n'
                                       'data: {"type":"response.completed","response":{"usage":{"input_tokens":5,"output_tokens":1}}}\n\n')

        client = httpx.AsyncClient

        def offline(**options):
            return client(**{**options, "transport": httpx.MockTransport(inference)})

        with patch("chat.httpx.AsyncClient", offline):
            self.run_check()
            with self.store.db:
                self.store.db.execute("UPDATE work_items SET status='blocked' WHERE id=?", (self.task,))
            self.assertEqual(self.run_check()["rule"]["remaining"], 1)
            self.assertEqual(overview(self.store, "owner")["periods"][0]["rounds"], 4)
            self.arm({**self.spec, "event": "evidence", "effect": "analyze", "limit": 1})
            with self.store.db:
                self.store.db.execute("UPDATE work_items SET status='complete' WHERE id=?", (self.task,))
            self.assertEqual(self.run_check()["state"], "paused")
        self.assertEqual(len(requests), 6)
        self.assertNotIn("tools", requests[-1])
        self.assertTrue(all(not any(key.startswith("_on") for key in req) for req in requests))
        self.assertEqual(overview(self.store, "owner")["periods"][0],
                         {"days": 1, "rounds": 6, "measured": 6, "input": 30, "output": 6})
        self.assertEqual(latest(self.store, "owner")[0]["status"], "completed")
        self.assertEqual(recent_rates(self.store, "owner")[0]["remaining"], 74)
        self.assertEqual(overview(self.store, "other")["periods"][0]["rounds"], 0)
        self.assertEqual(recent_rates(self.store, "other"), [])

    def test_migration_preserves_existing_rule_as_evidence_only(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE responsibility_rules(schedule_id TEXT PRIMARY KEY, owner TEXT, grant_id TEXT,
                    revision INTEGER, effect TEXT, instruction TEXT, remaining INTEGER, scope TEXT, connections TEXT)""")
        db.execute("""INSERT INTO responsibility_rules VALUES('check', 'owner', 'grant', 2, 'analyze',
                    'Check this', 1, 'scope', 'selected')""")
        schema(db)
        schema(db)
        row = get(db, "owner", "check")
        self.assertEqual((row["event"], row["mail_cursor"], row["instruction"], row["remaining"]),
                         ("evidence", "", "Check this", 1))
