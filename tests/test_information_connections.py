"""Native credential isolation and single-read authorization without live services."""
import asyncio
import json
import types
import unittest
from unittest.mock import patch

import httpx

from chat import ChatError
from information_capabilities import InformationCapabilitiesMixin
from information_connections import InformationConnections, SERVICE
from information_providers import ProviderError
from tests.test_information_providers import call, market


class Keychain:
    def __init__(self):
        self.values = {}
    def get_password(self, service, key):
        return self.values.get((service, key))
    def set_password(self, service, key, value):
        self.values[(service, key)] = value
    def delete_password(self, service, key):
        self.values.pop((service, key), None)


class Host(InformationCapabilitiesMixin):
    def __init__(self):
        self.owner = "owner-a"
        self.connections = types.SimpleNamespace(backend=Keychain())
        self._init_information_capabilities()
        self.reviews = []
        self.approve = True
        self.on_review = None
    def _action(self, action, **_):
        return action()
    def _require(self):
        if not self.owner:
            raise ChatError("Sign in")
        return self.owner
    def _confirm_native(self, title, message):
        self.reviews.append((title, message))
        if self.on_review:
            self.on_review()
        return self.approve


class InformationConnectionTests(unittest.TestCase):
    def test_keychain_isolates_accounts_providers_and_rotates_identity(self):
        backend = Keychain(); store = InformationConnections(backend)
        store.connect("a", "brave", "brave-secret")
        store.connect("a", "football", "football-secret")
        store.connect("b", "brave", "other-secret")
        self.assertEqual(store.get("a", "brave")["token"], "brave-secret")
        self.assertEqual(store.get("b", "brave")["token"], "other-secret")
        old = store.get("a", "brave")["connection_id"]
        store.connect("a", "brave", "brave-new-secret")
        self.assertNotEqual(store.get("a", "brave")["connection_id"], old)
        store.disconnect("a", "brave")
        self.assertIsNone(store.get("a", "brave"))
        self.assertEqual(store.get("a", "football")["token"], "football-secret")
        self.assertEqual(store.get("b", "brave")["token"], "other-secret")
        self.assertTrue(all(service == SERVICE for service, _ in backend.values))
        for invalid in ("", "x\nyyyyyyyyy", "not a header token", 123, "é"*20):
            with self.assertRaises(ProviderError):
                store.connect("a", "brave", invalid)

    def test_invalid_stored_record_is_removable_and_status_has_no_secret(self):
        host = Host()
        host.information_connections.connect(host.owner, "brave", "never-in-webview")
        status = host.info_provider_status()
        self.assertNotIn("never-in-webview", json.dumps(status))
        self.assertFalse(status["providers"][0]["live_verified"])
        key = host.information_connections._key(host.owner, "brave")
        host.connections.backend.set_password(SERVICE, key, '{"token":"bad","extra":1}')
        with self.assertRaises(ProviderError):
            host.information_connections.get(host.owner, "brave")
        self.assertIn("needs reconnection", host.info_provider_status()["providers"][2]["problem"])
        host.info_provider_disconnect("brave")
        self.assertIsNone(host.information_connections.get(host.owner, "brave"))

    def test_native_connect_never_reads_provider_or_accepts_token_from_webview(self):
        host = Host()
        with patch("information_capabilities.secret_prompt", return_value="secure-native-key") as prompt, patch("httpx.AsyncClient", side_effect=AssertionError("No implicit network")):
            result = host.info_provider_connect("brave")
            status = host.info_provider_status()
        self.assertTrue(result["connected"])
        self.assertFalse(result["live_verified"])
        self.assertNotIn("secure-native-key", json.dumps([result, status]))
        self.assertIn("separately", prompt.call_args.args[1])
        with patch("information_capabilities.secret_prompt", return_value=None):
            self.assertFalse(host.info_provider_connect("football"))
        def switch(*args):
            host.owner = "owner-b"
            return "must-not-be-saved"
        with patch("information_capabilities.secret_prompt", side_effect=switch), self.assertRaises(ChatError):
            host.info_provider_connect("football")
        self.assertIsNone(host.information_connections.get("owner-a", "football"))
        self.assertIsNone(host.information_connections.get("owner-b", "football"))


class InformationReviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.host = Host()
        self.host.information_connections.connect(self.host.owner, "finnhub", "private-provider-key")
        self.request = call("stock_quote", symbol="AAPL")
        self.requests = []
        def handler(request):
            self.requests.append(request)
            return httpx.Response(200, json=market(request.url.path))
        self.transport = httpx.MockTransport(handler)

    async def run_read(self, **kwargs):
        return await self.host._execute_information_tool("owner-a", self.request, enabled=True, transport=self.transport, **kwargs)

    async def test_approval_is_single_use_query_specific_and_has_no_token(self):
        result = await self.run_read()
        self.assertNotIn("error", result)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(len(self.host.reviews), 1)
        review = self.host.reviews[0][1]
        self.assertIn('"symbol": "AAPL"', review)
        self.assertIn("separately billed", review)
        self.assertNotIn("private-provider-key", review)
        result = await self.run_read()
        self.assertNotIn("error", result)
        self.assertEqual(len(self.host.reviews), 2)
        status = self.host.info_provider_status()
        self.assertTrue(status["providers"][0]["last_check"]["live_verified"])
        self.assertNotIn("private-provider-key", json.dumps(status))
        self.assertNotIn("AAPL", json.dumps(status))

    async def test_decline_and_missing_web_permission_send_no_requests(self):
        self.host.approve = False
        result = await self.run_read()
        self.assertIn("declined", result["error"])
        self.assertEqual(self.requests, [])
        self.host.approve = True
        self.host.reviews.clear()
        result = await self.host._execute_information_tool("owner-a", self.request, enabled=1, transport=self.transport)
        self.assertIn("Web", result["error"])
        self.assertEqual(self.requests, [])
        self.assertEqual(self.host.reviews, [])

    async def test_account_or_connection_change_during_review_invalidates_approval(self):
        self.host.on_review = lambda: setattr(self.host, "owner", "owner-b")
        with self.assertRaises(ChatError):
            await self.run_read()
        self.assertEqual(self.requests, [])
        self.host.owner = "owner-a"
        self.host.on_review = lambda: self.host.information_connections.connect("owner-a", "finnhub", "rotated-provider-key")
        with self.assertRaises(ChatError):
            await self.run_read()
        self.assertEqual(self.requests, [])

    async def test_revocation_after_first_http_request_prevents_second_and_discards_results(self):
        def handler(request):
            self.requests.append(request)
            self.host.information_connections.disconnect("owner-a", "finnhub")
            return httpx.Response(200, json=market(request.url.path))
        self.transport = httpx.MockTransport(handler)
        with self.assertRaises(ChatError):
            await self.run_read()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.host._information_checks, {})

    async def test_turn_cancellation_before_and_after_review_never_uses_credential(self):
        def cancelled():
            raise asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.run_read(require_current=cancelled)
        self.assertEqual(self.host.reviews, [])
        self.assertEqual(self.requests, [])
        state = {"cancelled": False}
        self.host.on_review = lambda: state.update(cancelled=True)
        def current():
            if state["cancelled"]:
                raise asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.run_read(require_current=current)
        self.assertEqual(self.requests, [])

    async def test_malformed_tool_cannot_trigger_native_review_or_leak_credentials(self):
        self.request["arguments"] = '{"symbol":"AAPL","url":"https://other.example"}'
        result = await self.run_read()
        self.assertIn("error", result)
        self.assertEqual(self.host.reviews, [])
        self.assertEqual(self.requests, [])
