"""Regression coverage for December bridge, connected reads, and desktop refinements."""
import json
import unittest
from unittest.mock import patch

import httpx

from artifacts import validate
from connections import ConnectionError, read_connected, connection_tools_many
from memory_overview import memory_overview
from native_bridge import UI_METHODS
from personal_agent import PersonalAgent
from project_connectors import LINEAR_COMMENTS
from space_formula_preview import calculation_report
from task_guidance import source_hints, composer_suggestions
from workspace import WorkspaceStore
from tests.test_remote_reply_draft import StubClient
from remote_worker import RemoteError


class DesktopDepthTests(unittest.TestCase):
    def test_new_reviewed_native_methods_are_exposed(self):
        from app import Bridge
        for name in ("set_responsibility_auto_queue", "prepare_remote_email_reply"):
            self.assertIn(name, UI_METHODS)
            self.assertTrue(callable(getattr(Bridge, name)))

    def test_source_hints_do_not_grant_project_apps(self):
        self.assertEqual(source_hints("Read Linear issues and ClickUp tasks"), ["linear", "clickup"])
        result = composer_suggestions("Read ClickUp tasks", available=("connected_apps",))
        self.assertTrue(result["local_only"])
        self.assertIn("connected_apps", [row["capability"] for row in result["suggestions"]])

    def test_overview_distinguishes_edited_source_and_auto_saved(self):
        def row(ident, **extra):
            return {"id": ident, "state": "active", "memory_key": ident,
                    "content": "New wording", "category": "fact", **extra}
        entries = memory_overview([row("edited", source_message=3, source_quote="Old wording"),
                                   row("auto", source_message=4, source_quote="New wording", auto_saved=True),
                                   row("expired", expired=True)])["groups"][0]["entries"]
        self.assertEqual(entries[0]["source_kind"], "owner_edited_quote")
        self.assertIn("Automatically saved", entries[1]["source"])
        self.assertEqual(len(entries), 2)

    def test_workbook_rank_and_percentile_without_mutating_formulas(self):
        spec = validate({"format": "xlsx", "title": "Sample", "rows": [
            [1, 3, 9, "ignored"], [{"formula": "=LARGE(A1:D1,2)"},
              {"formula": "=SMALL(A1:D1,2)"}, {"formula": "=PERCENTILE(A1:D1,0.25)"},
              {"formula": "=IFERROR(LARGE(A1:D1,4),-1)"}]]})
        before = json.dumps(spec, sort_keys=True)
        report = calculation_report(spec)
        self.assertEqual([c["value"] for c in report["cells"]], [3, 3, 2, -1])
        self.assertEqual(before, json.dumps(spec, sort_keys=True))
        self.assertFalse(report["saved_values_changed"])

    def test_auto_queue_explains_unresolved_action(self):
        store = WorkspaceStore(":memory:")
        self.addCleanup(store.db.close)
        agent = PersonalAgent(store)
        task = store.work_add("owner", "Build", "Review", "work")
        row = agent.save("owner", {"title": "Release", "objective": "Review releases",
                    "cadence_seconds": 3600, "work_ids": [task], "schedule_ids": []})
        with patch("personal_agent.time.time", return_value=10000):
            agent.configure_auto_queue("owner", row["id"], row["revision"], row["review_digest"], True)
            self.assertFalse(agent.detail("owner", row["id"])["auto_queue"]["blocked_by_unresolved_action"])
            agent.queue("owner", row["id"], row["revision"], row["review_digest"])
        status = agent.detail("owner", row["id"])["auto_queue"]
        self.assertTrue(status["blocked_by_unresolved_action"])
        self.assertTrue(status["blocking_work_id"])


class ProjectDiscussionTests(unittest.IsolatedAsyncioTestCase):
    async def test_linear_fixed_discussion_and_pagination(self):
        key = "linear-test-personal-key"
        calls = []
        def reply(request):
            calls.append(request)
            self.assertEqual(request.url.host, "api.linear.app")
            body = json.loads(request.content)
            self.assertEqual(body["query"], LINEAR_COMMENTS)
            self.assertEqual(body["variables"], {"id": "ABC-1", "cursor": "opaque"})
            return httpx.Response(200, json={"data": {"issue": {
                "id": "uuid-1", "identifier": "ABC-1", "comments": {
                    "nodes": [{"id": "c1", "body": key+" note", "createdAt": "2026-12-10",
                               "user": {"id": "u1", "name": "Author", "email": "not-in-output@example.test"}}],
                    "pageInfo": {"hasNextPage": True, "endCursor": "next"}}}}})
        data = await read_connected("linear", "list_issue_comments", {"issue_id": "ABC-1", "cursor": "opaque"}, key, httpx.MockTransport(reply))
        self.assertEqual(data["next_cursor"], "next")
        self.assertEqual(data["comments"][0]["author"], "Author")
        self.assertNotIn(key, json.dumps(data))
        self.assertNotIn("not-in-output", json.dumps(data))
        self.assertEqual(len(calls), 1)

    async def test_clickup_exact_cursor_and_scoped_page_search(self):
        key = "pk_test_personal_key"
        calls = []
        def reply(request):
            calls.append(request)
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.host, "api.clickup.com")
            if request.url.path == "/api/v2/team/123/task":
                return httpx.Response(200, json={"tasks": [{"id": "t1", "name": "Unrelated"}], "last_page": False})
            self.assertEqual(request.url.path, "/api/v2/task/t1/comment")
            if len(calls) == 2:
                self.assertFalse(request.url.query)
                return httpx.Response(200, json={"comments": [
                    {"id": str(n), "date": str(1000-n), "comment_text": "note", "user": {"username": "Author"}}
                    for n in range(25)]})
            self.assertEqual(dict(request.url.params), {"start": "976", "start_id": "24"})
            return httpx.Response(200, json={"comments": []})
        transport = httpx.MockTransport(reply)
        search = await read_connected("clickup", "search_workspace_tasks", {"workspace_id": "123", "query": "release", "page": 0}, key, transport)
        self.assertEqual(search["tasks"], [])
        self.assertEqual(search["scanned"], 1)
        self.assertEqual(search["next_page"], 1)
        first = await read_connected("clickup", "list_task_comments", {"task_id": "t1", "start": "", "start_id": ""}, key, transport)
        self.assertEqual(len(first["comments"]), 25)
        second = await read_connected("clickup", "list_task_comments", {"task_id": "t1", **first["next_page"]}, key, transport)
        self.assertFalse(second["has_more"])
        with self.assertRaises(ConnectionError):
            await read_connected("clickup", "list_task_comments", {"task_id": "t1", "start": "1", "start_id": ""}, key, transport)
        with self.assertRaises(ConnectionError):
            await read_connected("clickup", "list_task_comments", {"task_id": "../user", "start": "", "start_id": ""}, key, transport)
        self.assertEqual(len(calls), 3)
        tools = {tool["name"] for group in connection_tools_many(("clickup", "linear")) for tool in group["tools"]}
        self.assertTrue({"list_task_comments", "list_issue_comments", "search_workspace_tasks"} <= tools)
        self.assertFalse({"create_task", "update_issue"} & tools)

    async def test_reply_draft_discloses_omissions_and_rejects_empty_sanitized_body(self):
        client = StubClient()
        client.receipt["attachment_count"] = 2
        client.receipt["attachment_omitted"] = 1
        draft = await client.prepare_email_reply("owner", "a"*64)
        self.assertEqual(draft["attachment_omitted"], 1)
        self.assertFalse(draft["sent"])
        client.job["result"] = "\x01\x02"
        with self.assertRaises(RemoteError):
            await client.prepare_email_reply("owner", "a"*64)
