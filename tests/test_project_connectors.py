"""Offline request, projection, authorization and search integration tests."""
import json
import unittest

import httpx

from connections import ConnectionError, read_connected, dispatch_many, connection_tools_many
from connected_search import execute_search
from connection_checks import probe_provider
from extra_connectors import verify_token, ExtraConnectionError
from project_connectors import LINEAR_SEARCH, LINEAR_ISSUE, LINEAR_PROFILE

LINEAR_KEY = "linear-test-personal-key"
CLICKUP_KEY = "pk_test_personal_key"
ISSUE = {"id": "uuid-1", "identifier": "ABC-1", "title": "Release", "url": "https://linear.app/demo/issue/ABC-1/release", "updatedAt": "2026-12-10", "state": {"name": "Open"}}


class ProjectConnectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_linear_fixed_document_search_and_selected_read(self):
        calls = []
        def reply(request):
            calls.append(request)
            self.assertEqual(str(request.url), "https://api.linear.app/graphql")
            self.assertEqual(request.headers["Authorization"], LINEAR_KEY)
            self.assertEqual(request.method, "POST")
            data = json.loads(request.content)
            if data["query"] == LINEAR_SEARCH:
                self.assertEqual(data["variables"], {"term": 'a" } mutation {', "cursor": None})
                return httpx.Response(200, json={"data": {"issues": {"nodes": [ISSUE], "pageInfo": {"hasNextPage": True, "endCursor": "opaque"}}}})
            self.assertEqual(data["query"], LINEAR_ISSUE)
            self.assertEqual(data["variables"], {"id": "uuid-1"})
            return httpx.Response(200, json={"data": {"issue": {**ISSUE, "description": LINEAR_KEY+" evidence"}}})
        transport = httpx.MockTransport(reply)
        found = await read_connected("linear", "search_issues", {"query": 'a" } mutation {', "cursor": ""}, LINEAR_KEY, transport)
        self.assertEqual(found["issues"][0]["identifier"], "ABC-1")
        self.assertEqual(found["next_cursor"], "opaque")
        item = await read_connected("linear", "read_issue", {"issue_id": "uuid-1"}, LINEAR_KEY, transport)
        self.assertNotIn(LINEAR_KEY, json.dumps(item))
        self.assertIn("evidence", item["issue"]["description"])
        self.assertEqual(len(calls), 2)

    async def test_clickup_workspace_tasks_and_no_attachment_or_custom_field_leaks(self):
        calls = []
        task = {"id": "a123", "name": "Review", "status": {"status": "open"}, "url": "https://app.clickup.com/t/a123",
                "description": "Full task", "attachments": [{"url": "https://private.invalid/?secret=abc"}], "custom_fields": [{"value": "secret-value"}]}
        def reply(request):
            calls.append(request)
            self.assertEqual(request.url.host, "api.clickup.com")
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.headers["Authorization"], CLICKUP_KEY)
            if request.url.path == "/api/v2/team":
                return httpx.Response(200, json={"teams": [{"id": "123", "name": "Team", "members": [{"email": "private@example.test"}]}]})
            if request.url.path == "/api/v2/team/123/task":
                self.assertEqual(request.url.params["page"], "0")
                return httpx.Response(200, json={"tasks": [task], "last_page": False})
            self.assertEqual(request.url.path, "/api/v2/task/a123")
            return httpx.Response(200, json=task)
        transport = httpx.MockTransport(reply)
        workspaces = await read_connected("clickup", "list_workspaces", {}, CLICKUP_KEY, transport)
        self.assertEqual(workspaces["workspaces"], [{"id": "123", "name": "Team"}])
        page = await read_connected("clickup", "list_tasks", {"workspace_id": "123", "page": 0}, CLICKUP_KEY, transport)
        self.assertEqual(page["next_page"], 1)
        self.assertNotIn("Full task", json.dumps(page))
        detail = await read_connected("clickup", "read_task", {"task_id": "a123"}, CLICKUP_KEY, transport)
        self.assertEqual(detail["task"]["description"], "Full task")
        for secret in ("private.invalid", "secret-value", CLICKUP_KEY):
            self.assertNotIn(secret, json.dumps(detail))
        self.assertEqual(len(calls), 3)

    async def test_unapproved_arguments_mutations_and_redirects_fail_closed(self):
        calls = []
        def redirect(request):
            calls.append(request)
            return httpx.Response(302, headers={"Location": "https://attacker.invalid"})
        transport = httpx.MockTransport(redirect)
        for provider, name, args, token in (
            ("linear", "mutate", {"query": "mutation"}, LINEAR_KEY),
            ("linear", "search_issues", {"query": "x", "cursor": "", "endpoint": "https://evil.test"}, LINEAR_KEY),
            ("clickup", "read_task", {"task_id": "../user"}, CLICKUP_KEY),
            ("clickup", "list_tasks", {"workspace_id": "123", "page": True}, CLICKUP_KEY),
            ("clickup", "profile", {}, "not-personal-token"),
        ):
            with self.assertRaises(ConnectionError):
                await read_connected(provider, name, args, token, transport)
        self.assertFalse(calls)
        with self.assertRaises(ConnectionError):
            await read_connected("linear", "profile", {}, LINEAR_KEY, transport)
        self.assertEqual(len(calls), 1)
        with self.assertRaises(ConnectionError):
            await read_connected("linear", "profile", {}, LINEAR_KEY, httpx.MockTransport(
                lambda _: httpx.Response(200, json={"data": {"viewer": {"id": "id"}}, "errors": [{"message": LINEAR_KEY}]})))

    async def test_health_and_identity_probes_use_the_correct_raw_key(self):
        for provider, key, body in (("linear", LINEAR_KEY, {"data": {"viewer": {"id": "abc", "name": "Private"}}}),
                                     ("clickup", CLICKUP_KEY, {"user": {"id": 3, "username": "Private"}})):
            requests = []
            def reply(request):
                requests.append(request)
                self.assertEqual(request.headers["Authorization"], key)
                if provider == "linear":
                    self.assertEqual(json.loads(request.content)["query"], LINEAR_PROFILE)
                return httpx.Response(200, json=body)
            transport = httpx.MockTransport(reply)
            self.assertTrue(await verify_token(provider, key, transport))
            health = await probe_provider(provider, key, transport=transport)
            self.assertTrue(health["live_verified"])
            self.assertNotIn("Private", json.dumps(health))
            self.assertNotIn(key, json.dumps(health))
            self.assertEqual(len(requests), 2)
        denied = await probe_provider("linear", LINEAR_KEY, transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"data": {"viewer": {"id": "abc"}}, "errors": [{"message": "denied"}]})))
        self.assertFalse(denied["live_verified"])

    async def test_cross_app_search_preserves_selection_and_original_read_route(self):
        async def execute(call):
            self.assertEqual(call["namespace"], "connected_linear")
            self.assertEqual(call["name"], "search_issues")
            return {"issues": [{"id": "uuid-1", "name": "Release"}], "next_cursor": "opaque"}
        request = {"name": "search", "namespace": "connected_search", "arguments": json.dumps({"query": "release", "providers": ["linear"], "limit": 5})}
        result = await execute_search(request, ("linear", "clickup"), execute)
        source = result["sources"][0]
        self.assertEqual(source["results"][0]["read_next"]["name"], "read_issue")
        self.assertEqual(source["results"][0]["read_next"]["arguments"], {"issue_id": "uuid-1"})
        self.assertEqual(source["next_search"]["arguments"]["cursor"], "opaque")
        rejected = await execute_search(request, ("clickup",), execute)
        self.assertEqual(rejected["reads_started"], 0)
        async def secret(_):
            self.fail("An unselected provider must not request a token.")
        rejected = await dispatch_many({"namespace":"connected_linear","name":"profile","arguments":"{}"}, ("clickup",), secret)
        self.assertIn("error", rejected)
        names = {t["name"] for group in connection_tools_many(("linear","clickup")) for t in group["tools"]}
        self.assertFalse(names & {"mutate", "update_issue", "create_task", "delete_task"})
