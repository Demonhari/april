"""Offline project actions: exact requests, stale reads, isolation and receipts."""
import asyncio
import copy
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from connections import Connections, ConnectionError, connection_tools_many, read_connected
from project_actions import LINEAR_CREATE, LINEAR_UPDATE, LINEAR_COMMENT
from project_connectors import LINEAR_ISSUE, LINEAR_TEAM_STATES, LINEAR_TEAM_ISSUES
from reviewed_actions import ActionError, ActionQueue, action_catalog, execute_action, validate_action
from test_connections import FakeKeychain

LINEAR_KEY = "linear-personal-test-key"
CLICKUP_KEY = "pk_clickup_personal_key"
STAMP = "2026-12-12T01:02:03.000Z"
ISSUE = {"id": "issue-uuid", "identifier": "APR-12", "title": "Release", "description": "Before",
         "updatedAt": STAMP, "team": {"id": "team-uuid", "name": "Product"},
         "state": {"id": "state-old", "name": "Open"}, "priority": 2,
         "url": "https://linear.app/demo/issue/APR-12/release"}
TASK = {"id": "task12", "name": "Release", "description": "Before", "date_updated": "1797037323000",
        "list": {"id": "123"}, "url": "https://app.clickup.com/t/task12", "status": {"status": "open"}}


def spec(provider, action, **arguments):
    return {"provider": provider, "action": action, "arguments": arguments}


class ProjectActionValidationTests(unittest.TestCase):
    def test_strict_changes_and_opt_in_catalog(self):
        valid = spec("linear", "update_issue", issue_id="APR-12", expected_updated_at=STAMP,
                     changes={"description": "", "priority": 0})
        self.assertEqual(validate_action(valid), valid)
        for change in ({}, {"teamId": "elsewhere"}, {"endpoint": "https://evil.invalid"},
                       {"priority": True}, {"state_id": "../teams"}, {"title": "\n"}):
            bad = copy.deepcopy(valid); bad["arguments"]["changes"] = change
            with self.subTest(change=change), self.assertRaises(ActionError):
                validate_action(bad)
        for priority in (True, 0, 5, "1"):
            with self.subTest(priority=priority), self.assertRaises(ActionError):
                validate_action(spec("clickup", "create_task", list_id="123", name="Work", description="",
                                     status="", priority=priority, notify_all=False))
        self.assertEqual(action_catalog(()), [])
        catalog = action_catalog(("linear", "clickup"))
        self.assertEqual(len(catalog), 6)
        self.assertTrue(all(row.get("argument_help") and row.get("notification_notice") for row in catalog))
        names = {row["name"] for group in connection_tools_many(("linear", "clickup")) for row in group["tools"]}
        self.assertFalse(names & {"create_issue", "update_issue", "create_task", "update_task", "add_comment"})

    def test_personal_keys_need_explicit_grant_and_separate_account(self):
        connections = Connections(FakeKeychain())
        for provider, token in (("linear", LINEAR_KEY), ("clickup", CLICKUP_KEY)):
            with patch("connections.verify_token", new=AsyncMock(return_value=True)):
                connections.connect_token("owner", provider, token)
                self.assertFalse(connections.write_status("owner")[provider])
                connections.connect_token("owner", provider, token, allow_write=True)
            self.assertTrue(connections.write_status("owner")[provider])
            self.assertFalse(connections.write_status("other")[provider])
            connections.set("owner", provider, {"token": token, "allow_reviewed_writes": True})
            self.assertFalse(connections.write_status("owner")[provider])
        with patch("connections.verify_token", new=AsyncMock(return_value=True)):
            with self.assertRaises(ConnectionError):
                connections.connect_token("owner", "slack", "slack_test_token", allow_write=True)
            with self.assertRaises(ConnectionError):
                connections.connect_token("owner", "linear", LINEAR_KEY, allow_write="true")

    def test_reviews_are_owner_bound_and_one_use(self):
        queue = ActionQueue()
        action = spec("linear", "create_issue", team_id="team-uuid", title="Release",
                      description="Body", state_id="", priority=0)
        review = queue.add("owner", action)
        with self.assertRaises(ActionError):
            queue.take("other", review["id"])
        self.assertEqual(queue.take("owner", review["id"]), action)
        # Only the bound owner can consume the handle, and only once.
        with self.assertRaises(ActionError):
            queue.take("owner", review["id"])


class ProjectActionRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_linear_create_exact_fixed_document_and_team_confirmation(self):
        calls = []
        proposal = spec("linear", "create_issue", team_id="team-uuid", title="Release",
                        description="A reviewed change", state_id="", priority=2)
        def reply(request):
            calls.append(request)
            self.assertEqual(request.headers["Authorization"], LINEAR_KEY)
            self.assertEqual(str(request.url), "https://api.linear.app/graphql")
            body = json.loads(request.content)
            self.assertEqual(body, {"query": LINEAR_CREATE, "variables": {"input": {
                "teamId": "team-uuid", "title": "Release", "description": "A reviewed change", "priority": 2}}})
            return httpx.Response(200, json={"data": {"issueCreate": {"success": True, "issue": ISSUE}}})
        receipt = await execute_action(proposal, LINEAR_KEY, httpx.MockTransport(reply))
        self.assertTrue(receipt["verified"])
        self.assertEqual(receipt["id"], "issue-uuid")
        self.assertEqual(len(calls), 1)
        self.assertNotIn(LINEAR_KEY, json.dumps(receipt))

    async def test_linear_update_resolves_identifier_and_pins_observed_time(self):
        calls = []
        proposal = spec("linear", "update_issue", issue_id="APR-12", expected_updated_at=STAMP,
                        changes={"state_id": "state-done", "title": "Finished"})
        def reply(request):
            body = json.loads(request.content); calls.append(body)
            if body["query"] == LINEAR_ISSUE:
                self.assertEqual(body["variables"], {"id": "APR-12"})
                return httpx.Response(200, json={"data": {"issue": ISSUE}})
            self.assertEqual(body, {"query": LINEAR_UPDATE, "variables": {"id": "issue-uuid", "input": {
                "stateId": "state-done", "title": "Finished"}}})
            return httpx.Response(200, json={"data": {"issueUpdate": {"success": True,
                "issue": {**ISSUE, "title": "Finished", "state": {"id": "state-done"}}}}})
        receipt = await execute_action(proposal, LINEAR_KEY, httpx.MockTransport(reply))
        self.assertFalse(receipt["atomic_version_condition"])
        self.assertEqual(receipt["preflight_updated_at"], STAMP)
        self.assertEqual(len(calls), 2)
        for row in ({**ISSUE, "updatedAt": "2026-12-12T01:02:04Z"}, {**ISSUE, "id": "wrong", "identifier": "OTHER-1"}):
            calls = []
            def stale(request):
                calls.append(request)
                return httpx.Response(200, json={"data": {"issue": row}})
            with self.assertRaises(ActionError):
                await execute_action(proposal, LINEAR_KEY, httpx.MockTransport(stale))
            self.assertEqual(len(calls), 1)

    async def test_linear_comment_uses_exact_body_and_resolved_uuid(self):
        proposal = spec("linear", "add_comment", issue_id="APR-12", expected_updated_at=STAMP, body="Reviewed **comment**")
        def reply(request):
            body = json.loads(request.content)
            if body["query"] == LINEAR_ISSUE:
                return httpx.Response(200, json={"data": {"issue": ISSUE}})
            self.assertEqual(body, {"query": LINEAR_COMMENT, "variables": {"input": {
                "issueId": "issue-uuid", "body": "Reviewed **comment**"}}})
            return httpx.Response(200, json={"data": {"commentCreate": {"success": True,
                "comment": {"id": "comment1", "body": "Reviewed **comment**", "issue": {"id": "issue-uuid"}}}}})
        result = await execute_action(proposal, LINEAR_KEY, httpx.MockTransport(reply))
        self.assertEqual(result["id"], "comment1")

    async def test_clickup_create_update_comment_and_required_fields(self):
        calls = []
        def reply(request):
            calls.append(request)
            self.assertEqual(request.headers["Authorization"], CLICKUP_KEY)
            self.assertEqual(request.url.host, "api.clickup.com")
            if request.method == "GET":
                self.assertEqual(request.url.path, "/api/v2/task/task12")
                return httpx.Response(200, json=TASK)
            body = json.loads(request.content)
            if request.url.path == "/api/v2/list/123/task":
                self.assertEqual(request.method, "POST")
                self.assertEqual(body, {"name": "Release", "description": "Exact", "priority": None,
                                       "notify_all": False, "check_required_custom_fields": True})
                return httpx.Response(200, json=TASK)
            if request.url.path.endswith("/comment"):
                self.assertEqual(request.method, "POST")
                self.assertEqual(body, {"comment_text": "Send exactly this", "notify_all": False})
                return httpx.Response(200, json={"id": 123456, "date": 1797037323000})
            self.assertEqual(request.method, "PUT")
            self.assertEqual(body, {"status": "complete", "priority": 3})
            return httpx.Response(200, json={**TASK, "status": {"status": "complete"}, "priority": {"id": "3"}})
        transport = httpx.MockTransport(reply)
        created = await execute_action(spec("clickup", "create_task", list_id="123", name="Release",
            description="Exact", status="", priority=None, notify_all=False), CLICKUP_KEY, transport)
        updated = await execute_action(spec("clickup", "update_task", task_id="task12", expected_updated_at_ms=TASK["date_updated"],
            changes={"status": "complete", "priority": 3}), CLICKUP_KEY, transport)
        commented = await execute_action(spec("clickup", "add_comment", task_id="task12", expected_updated_at_ms=TASK["date_updated"],
            body="Send exactly this", notify_all=False), CLICKUP_KEY, transport)
        self.assertEqual([created["id"], updated["id"], commented["id"]], ["task12", "task12", "123456"])
        self.assertEqual(len(calls), 5)
        self.assertIn("watchers", commented["notification_notice"])

    async def test_mutation_failures_do_not_retry_or_expose_provider_content(self):
        proposal = spec("linear", "create_issue", team_id="team-uuid", title="Release", description="", state_id="", priority=0)
        for response in (httpx.Response(302, headers={"Location": "https://evil.invalid"}),
                         httpx.Response(200, json={"errors": [{"message": LINEAR_KEY}], "data": {"issueCreate": {"success": True, "issue": ISSUE}}}),
                         httpx.Response(200, json={"data": {"issueCreate": {"success": False}}}),
                         httpx.Response(200, text="not JSON " + LINEAR_KEY)):
            calls = []
            def reply(request):
                calls.append(request); return response
            with self.assertRaises(ActionError) as caught:
                await execute_action(proposal, LINEAR_KEY, httpx.MockTransport(reply))
            self.assertNotIn(LINEAR_KEY, str(caught.exception))
            self.assertEqual(len(calls), 1)
        calls = []
        def changed(request):
            calls.append(request)
            return httpx.Response(200, json={**TASK, "date_updated": "1797037324000"})
        with self.assertRaises(ActionError):
            await execute_action(spec("clickup", "update_task", task_id="task12", expected_updated_at_ms=TASK["date_updated"],
                changes={"name": "New"}), CLICKUP_KEY, httpx.MockTransport(changed))
        self.assertEqual(len(calls), 1)

    async def test_scoped_reads_surface_valid_ids_and_continuations(self):
        def linear(request):
            body = json.loads(request.content)
            self.assertEqual(body["variables"], {"id": "team-uuid", "cursor": "next"})
            self.assertIn(body["query"], (LINEAR_TEAM_STATES, LINEAR_TEAM_ISSUES))
            field = "states" if body["query"] == LINEAR_TEAM_STATES else "issues"
            nodes = [{"id": "done-state", "name": "Done", "type": "completed"}] if field == "states" else [ISSUE]
            return httpx.Response(200, json={"data": {"team": {"id": "team-uuid", field: {
                "nodes": nodes, "pageInfo": {"hasNextPage": True, "endCursor": "after"}}}}})
        states = await read_connected("linear", "list_team_states", {"team_id": "team-uuid", "cursor": "next"}, LINEAR_KEY, httpx.MockTransport(linear))
        issues = await read_connected("linear", "list_team_issues", {"team_id": "team-uuid", "cursor": "next"}, LINEAR_KEY, httpx.MockTransport(linear))
        self.assertEqual(states["states"][0]["id"], "done-state")
        self.assertEqual(issues["next_cursor"], "after")
        def clickup(request):
            if request.url.path == "/api/v2/list/123":
                return httpx.Response(200, json={"id": "123", "name": "Sprint", "statuses": [{"id": "s1", "status": "complete", "type": "closed"}], "permission_level": "private"})
            if request.url.path == "/api/v2/list/123/task":
                self.assertEqual(request.url.params["page"], "100")
                return httpx.Response(200, json={"tasks": [TASK], "last_page": False})
            self.assertEqual(request.url.path, "/api/v2/team/45/space")
            self.assertEqual(request.url.params["archived"], "false")
            return httpx.Response(200, json={"spaces": [{"id": "67", "name": "Product", "members": [{"email": "secret"}]}]})
        transport = httpx.MockTransport(clickup)
        listing = await read_connected("clickup", "read_list", {"list_id": "123"}, CLICKUP_KEY, transport)
        page = await read_connected("clickup", "list_list_tasks", {"list_id": "123", "page": 100}, CLICKUP_KEY, transport)
        spaces = await read_connected("clickup", "list_spaces", {"workspace_id": "45"}, CLICKUP_KEY, transport)
        self.assertEqual(listing["list"]["statuses"][0]["name"], "complete")
        self.assertNotIn("permission_level", json.dumps(listing))
        self.assertTrue(page["page_limit_reached"])
        self.assertIsNone(page["next_page"])
        self.assertEqual(spaces["spaces"][0]["id"], "67")
        self.assertNotIn("secret", json.dumps(spaces))
