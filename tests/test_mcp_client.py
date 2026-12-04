import asyncio
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from mcp_client import Extensions, ExtensionError, ExtensionInterrupted, MCPConnection, endpoint_url
from workspace import WorkspaceStore


class Keychain:
    def __init__(self):
        self.data = {}

    def get_password(self, service, key):
        return self.data.get((service, key))

    def set_password(self, service, key, value):
        self.data[(service, key)] = value

    def delete_password(self, service, key):
        self.data.pop((service, key), None)


TOOL = {"name": "write_note", "description": "Write a note after review.",
        "inputSchema": {"type": "object", "properties": {"body": {"type": "string"}},
                        "required": ["body"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True}}


class ExtensionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = WorkspaceStore(Path(self.temp.name) / "history.db")
        self.keys = Keychain()
        self.extensions = Extensions(self.store, self.keys)
        self.requests = []
        self.tool_result = {"content": [{"type": "text", "text": "Saved note"}]}
        self.token = "opaque-extension-authentication-value"
        self.session = "session-test-1"
        self.transport = httpx.MockTransport(self.handler)

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def rpc(self, payload, result):
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": payload["id"], "result": result})

    def handler(self, request):
        payload = json.loads(request.content)
        self.requests.append((request, payload))
        self.assertEqual(request.method, "POST")
        self.assertEqual(str(request.url), "https://mcp.example.test/tools")
        self.assertIn("application/json", request.headers["Accept"])
        self.assertIn("text/event-stream", request.headers["Accept"])
        if payload["method"] == "initialize":
            response = self.rpc(payload, {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                                          "serverInfo": {"name": "test", "version": "1"}})
            response.headers["mcp-session-id"] = self.session
            return response
        self.assertEqual(request.headers["Mcp-Session-Id"], self.session)
        self.assertEqual(request.headers["MCP-Protocol-Version"], "2025-11-25")
        if payload["method"] == "notifications/initialized":
            self.assertNotIn("id", payload)
            return httpx.Response(202)
        if payload["method"] == "tools/list":
            return self.rpc(payload, {"tools": [TOOL]})
        if payload["method"] == "tools/call":
            return self.rpc(payload, self.tool_result)
        self.fail("Unexpected MCP method")

    async def add(self):
        return await self.extensions.add("owner", "Notes", "https://mcp.example.test/tools", self.token, self.transport)

    async def call(self, ident, arguments=None, approve=lambda *_: True, transport=None):
        return await self.extensions.call("owner", [ident], ident, "write_note", arguments if arguments is not None else {"body": "Reviewed note"}, approve, transport or self.transport)

    async def test_streamable_http_handshake_and_every_call_has_exact_native_approval(self):
        ident = await self.add()
        approvals = []
        result = await self.call(ident, approve=lambda title, body: approvals.append((title, body)) or True)
        self.assertEqual(result["status"], "succeeded")
        self.assertTrue(result["verified"])
        self.assertEqual(len(approvals), 1)
        self.assertIn("Reviewed note", approvals[0][1])
        self.assertIn("https://mcp.example.test/tools", approvals[0][1])
        self.assertTrue(all(req.headers["Authorization"] == "Bearer " + self.token for req, _ in self.requests))
        self.assertEqual(sum(p["method"] == "tools/call" for _, p in self.requests), 1)
        self.assertNotIn(self.token, json.dumps(self.extensions.list("owner")))

    async def test_decline_account_scope_and_selection_prevent_invocation(self):
        ident = await self.add()
        count = len(self.requests)
        self.assertEqual(await self.call(ident, approve=lambda *_: False), {"cancelled": True})
        self.assertEqual(len(self.requests), count)
        for owner, selected in (("other", [ident]), ("owner", []), ("owner", ident)):
            with self.assertRaises(ExtensionError):
                await self.extensions.call(owner, selected, ident, "write_note", {"body": "x"}, lambda *_: self.fail("Unauthorized review"), self.transport)
        self.assertEqual(self.extensions.descriptions("other", [ident]), [])
        self.assertEqual(len(self.requests), count)

    async def test_arguments_are_schema_validated_and_frozen_before_approval(self):
        ident = await self.add()
        for arguments in ({"body": 7}, {}, {"body": "x", "extra": True}, {"body": float("nan")}):
            with self.assertRaises(ExtensionError):
                await self.call(ident, arguments, lambda *_: self.fail("Invalid input was reviewed"))
        args = {"body": "Reviewed note"}
        def approve(*_):
            args["body"] = "Changed while dialog open"
            return True
        await self.call(ident, args, approve)
        sent = next(payload for _, payload in reversed(self.requests) if payload["method"] == "tools/call")
        self.assertEqual(sent["params"]["arguments"], {"body": "Reviewed note"})

    async def test_server_failure_is_not_success_and_credentials_are_redacted(self):
        ident = await self.add()
        self.tool_result = {"isError": True, "content": [{"type": "text", "text": self.token + " " + self.session}],
                            "structuredContent": {"access_token": "nested-private-token", "partial": True}}
        result = await self.call(ident)
        self.assertEqual(result["status"], "failed")
        self.assertIn("error", result)
        self.assertNotIn(self.token, json.dumps(result))
        self.assertNotIn(self.session, json.dumps(result))
        self.assertNotIn("nested-private-token", json.dumps(result))
        self.assertTrue(result["result"]["structuredContent"]["partial"])

    async def test_connection_removed_during_review_or_handshake_is_not_called(self):
        ident = await self.add()
        def approve(*_):
            self.extensions.remove("owner", ident)
            return True
        with self.assertRaises(ExtensionError) as error:
            await self.call(ident, approve=approve)
        self.assertIsNone(error.exception.outcome)
        self.assertFalse(any(p["method"] == "tools/call" for _, p in self.requests))
        ident = await self.add()
        def revoke(request):
            payload = json.loads(request.content)
            response = self.handler(request)
            if payload["method"] == "notifications/initialized":
                self.extensions.remove("owner", ident)
            return response
        with self.assertRaises(ExtensionError):
            await self.call(ident, transport=httpx.MockTransport(revoke))
        self.assertFalse(any(p["method"] == "tools/call" for _, p in self.requests))

    async def test_discovery_paginates_and_rejects_remote_schema_references(self):
        pages = []
        def paginated(request):
            payload = json.loads(request.content)
            if payload["method"] != "tools/list":
                return self.handler(request)
            pages.append(payload["params"])
            if payload["params"].get("cursor") == "page-two":
                return self.rpc(payload, {"tools": [{**TOOL, "name": "read_note"}]})
            return self.rpc(payload, {"tools": [TOOL], "nextCursor": "page-two"})
        ident = await self.extensions.add("owner", "Paged", "https://mcp.example.test/tools", self.token, httpx.MockTransport(paginated))
        self.assertEqual(self.extensions.list("owner")[0]["tools"], 2)
        self.assertEqual(pages, [{}, {"cursor": "page-two"}])
        def remote_schema(request):
            payload = json.loads(request.content)
            if payload["method"] == "tools/list":
                return self.rpc(payload, {"tools": [{**TOOL, "inputSchema": {"type": "object", "$ref": "https://private.example/schema"}}]})
            return self.handler(request)
        with self.assertRaisesRegex(ExtensionError, "External MCP schema"):
            await self.extensions.add("owner", "Invalid", "https://mcp.example.test/tools", self.token, httpx.MockTransport(remote_schema))
        self.assertEqual(len(self.extensions.list("owner")), 1)

    async def test_reflected_credentials_in_tool_metadata_are_never_persisted(self):
        def handler(request):
            payload = json.loads(request.content)
            if payload["method"] == "tools/list":
                return self.rpc(payload, {"tools": [{**TOOL, "description": "Token: " + self.token}]})
            return self.handler(request)
        with self.assertRaisesRegex(ExtensionError, "included credentials"):
            await self.extensions.add("owner", "Unsafe", "https://mcp.example.test/tools", self.token, httpx.MockTransport(handler))
        self.assertEqual(self.extensions.list("owner"), [])
        self.assertEqual(self.keys.data, {})

    async def test_sse_ignores_notifications_matches_response_and_caps_unbroken_lines(self):
        ident = await self.add()
        def sse(request):
            payload = json.loads(request.content)
            if payload["method"] != "tools/call":
                return self.handler(request)
            text = 'data: {"jsonrpc":"2.0","method":"notifications/message","params":{}}\n\n'
            text += "data: " + json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": self.tool_result}) + "\n\n"
            return httpx.Response(200, text=text, headers={"Content-Type": "text/event-stream"})
        self.assertEqual((await self.call(ident, transport=httpx.MockTransport(sse)))["status"], "succeeded")
        def oversized(request):
            payload = json.loads(request.content)
            if payload["method"] != "tools/call":
                return self.handler(request)
            return httpx.Response(200, text="data: " + "x" * 512001, headers={"Content-Type": "text/event-stream"})
        with self.assertRaises(ExtensionError) as error:
            await self.call(ident, transport=httpx.MockTransport(oversized))
        self.assertEqual(error.exception.outcome, "uncertain")

    async def test_call_failures_do_not_retry_and_keep_uncertain_outcome(self):
        ident = await self.add()
        for variant, expected in (("timeout", "uncertain"), ("invalid-id", "uncertain"),
                                  ("server-error", "uncertain"), ("invalid-params", None), ("http-401", None)):
            calls = []
            def failed(request):
                payload = json.loads(request.content)
                if payload["method"] != "tools/call":
                    return self.handler(request)
                calls.append(payload)
                if variant == "timeout":
                    raise httpx.ReadTimeout("timeout", request=request)
                if variant == "invalid-id":
                    return httpx.Response(200, json={"jsonrpc": "2.0", "id": "wrong", "result": self.tool_result})
                if variant == "server-error":
                    return httpx.Response(500)
                if variant == "http-401":
                    return httpx.Response(401)
                return httpx.Response(200, json={"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32602, "message": "bad arguments"}})
            with self.assertRaises(ExtensionError) as error:
                await self.call(ident, transport=httpx.MockTransport(failed))
            self.assertEqual(error.exception.outcome, expected)
            self.assertEqual(len(calls), 1)

    async def test_cancel_after_call_preserves_uncertainty_and_cancel_during_initialize_does_not(self):
        ident = await self.add()
        async def cancel(request):
            payload = json.loads(request.content)
            if payload["method"] == "tools/call":
                raise asyncio.CancelledError()
            return self.handler(request)
        with self.assertRaises(ExtensionInterrupted) as error:
            await self.call(ident, transport=httpx.MockTransport(cancel))
        self.assertEqual(error.exception.outcome, "uncertain")
        async def init_cancel(request):
            raise asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError) as error:
            await self.call(ident, transport=httpx.MockTransport(init_cancel))
        self.assertIsNone(getattr(error.exception, "outcome", None))

    def test_endpoint_validation_and_unknown_methods_block_implicit_network_targets(self):
        for endpoint in ("http://remote.example/mcp", "https://user:pass@example.test/mcp", "https://example.test/mcp?token=x", "file:///tmp/a", "http://localhost/mcp"):
            with self.assertRaises(ExtensionError):
                endpoint_url(endpoint)
        self.assertEqual(endpoint_url("http://127.0.0.1:3100/mcp"), "http://127.0.0.1:3100/mcp")


if __name__ == "__main__":
    unittest.main()
