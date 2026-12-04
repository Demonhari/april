"""Reviewed provider operations, content revision checks and credential isolation."""
import asyncio
import copy
import json
import time
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock, Mock, patch

import httpx

from connections import Connections, ConnectionError, read_connected
from connector_actions import value_digest
from extra_connectors import ExtraConnectionError, read_extra
from provider_oauth import ProviderOAuthError, authorization, config, exchange, token
from reviewed_actions import ActionError, execute_action, validate_action, action_catalog
from tests.test_connections import FakeKeychain


class ProviderOAuthTests(unittest.TestCase):
    def test_public_clients_use_pkce_and_write_scopes_require_opt_in(self):
        for provider in ("slack", "dropbox", "microsoft"):
            cfg = config(provider, {"client_id": "registered-client", "callback_port": 8769})
            flow = authorization(cfg, "http://localhost:8769/oauth/callback")
            query = parse_qs(urlsplit(flow["url"]).query)
            self.assertEqual(query["code_challenge_method"], ["S256"])
            self.assertNotIn(flow["verifier"], flow["url"])
            scopes = query.get("scope", query.get("user_scope", [""]))[0]
            self.assertNotIn("chat:write", scopes)
            self.assertNotIn("Mail.Send", scopes)
            self.assertNotIn("files.content.write", scopes)
            write = authorization(cfg, "http://localhost:8769/oauth/callback", True)
            self.assertNotEqual(write["scopes"], flow["scopes"])
            with self.assertRaises(ProviderOAuthError):
                config(provider, {"client_id": "registered-client", "client_secret": "unwanted-secret"})

    def record(self):
        cfg = config("dropbox", {"client_id": "registered-client"})
        return {"provider_oauth": {"config": cfg, "grant": {"access_token": "old-access-token", "refresh_token": "refresh-secret",
                "expires_at": time.time() - 1}, "refresh_pending": False}, "token": "old-access-token",
                "auth_method": "provider_oauth", "allow_reviewed_writes": True}

    def test_refresh_rotates_once_and_preserves_connection_identity(self):
        connections = Connections(FakeKeychain()); connections.set("owner", "dropbox", self.record())
        identity = connections.get("owner", "dropbox")["connection_id"]
        calls = []
        def response(request):
            calls.append(request)
            self.assertEqual(str(request.url), "https://api.dropboxapi.com/oauth2/token")
            self.assertEqual(parse_qs(request.content.decode())["refresh_token"], ["refresh-secret"])
            return httpx.Response(200, json={"access_token": "new-access-token", "refresh_token": "rotated-refresh", "expires_in": 3600})
        transport = httpx.MockTransport(response)
        self.assertEqual(token(connections, "owner", "dropbox", transport), "new-access-token")
        self.assertEqual(token(connections, "owner", "dropbox", transport), "new-access-token")
        self.assertEqual(len(calls), 1)
        self.assertEqual(connections.get("owner", "dropbox")["connection_id"], identity)
        self.assertEqual(connections.get("owner", "dropbox")["provider_oauth"]["grant"]["refresh_token"], "rotated-refresh")
        self.assertIsNone(connections.get("other-owner", "dropbox"))

    def test_uncertain_refresh_is_not_replayed_and_redirects_never_followed(self):
        connections = Connections(FakeKeychain()); connections.set("owner", "dropbox", self.record())
        calls = []
        def response(request):
            calls.append(request)
            return httpx.Response(302, headers={"location": "https://unrelated.invalid/steal"})
        transport = httpx.MockTransport(response)
        with self.assertRaises(ProviderOAuthError): token(connections, "owner", "dropbox", transport)
        with self.assertRaisesRegex(ProviderOAuthError, "earlier renewal"): token(connections, "owner", "dropbox", transport)
        self.assertEqual(len(calls), 1)
        self.assertTrue(connections.get("owner", "dropbox")["provider_oauth"]["refresh_pending"])

    def test_reconnected_account_cannot_be_overwritten_by_old_refresh(self):
        connections = Connections(FakeKeychain()); connections.set("owner", "dropbox", self.record())
        def response(_):
            connections.set("owner", "dropbox", {"token": "different-provider-account"})
            return httpx.Response(200, json={"access_token": "stale-access-token", "expires_in": 3600})
        with self.assertRaisesRegex(ProviderOAuthError, "changed during renewal"):
            token(connections, "owner", "dropbox", httpx.MockTransport(response))
        self.assertEqual(connections.get("owner", "dropbox")["token"], "different-provider-account")

    def test_manual_tokens_do_not_gain_reviewed_write_permission(self):
        connections = Connections(FakeKeychain())
        connections.set("owner", "slack", {"token": "manual-token", "allow_reviewed_writes": True})
        self.assertFalse(connections.write_status("owner")["slack"])
        cfg = config("slack", {"client_id": "registered-client"})
        grant = exchange(cfg, {"code": "one-use-code"}, transport=httpx.MockTransport(lambda _: httpx.Response(200,
            json={"ok": True, "authed_user": {"access_token": "xoxp-granted-user-token", "refresh_token": "xoxe-refresh", "expires_in": 3600}})))
        self.assertEqual(grant["access_token"], "xoxp-granted-user-token")


class GoogleRefreshRaceTests(unittest.TestCase):
    def setUp(self):
        self.connections=Connections(FakeKeychain())
        self.google={"token_uri":"https://oauth2.googleapis.com/token","token":"old-access-token",
                     "refresh_token":"owner-refresh-token","client_id":"test.apps.googleusercontent.com","client_secret":"registered-client-secret"}
        self.connections.set("owner","gmail",{"google":self.google,"allow_reviewed_writes":True})
        self.original=self.connections.get("owner","gmail")
        self.credentials=Mock(valid=False,token="renewed-old-access-token")
        self.credentials.to_json.return_value=json.dumps({**self.google,"token":"renewed-old-access-token"})

    def test_google_refresh_cannot_resurrect_disconnected_connection(self):
        self.credentials.refresh.side_effect=lambda request:self.connections.remove("owner","gmail")
        with patch("google.oauth2.credentials.Credentials.from_authorized_user_info",return_value=self.credentials):
            with self.assertRaises(ConnectionError):self.connections.token("owner","gmail")
        self.credentials.refresh.assert_called_once()
        self.assertIsNone(self.connections.get("owner","gmail"))
        self.assertFalse(self.connections.write_status("owner")["gmail"])

    def test_google_refresh_cannot_replace_new_account_or_restore_write_permission(self):
        replacement={"google":{**self.google,"token":"new-account-token","refresh_token":"new-account-refresh"},"allow_reviewed_writes":False}
        self.credentials.refresh.side_effect=lambda request:self.connections.set("owner","gmail",replacement)
        with patch("google.oauth2.credentials.Credentials.from_authorized_user_info",return_value=self.credentials):
            with self.assertRaises(ConnectionError):self.connections.token("owner","gmail")
        self.credentials.refresh.assert_called_once()
        current=self.connections.get("owner","gmail")
        self.assertNotEqual(current["connection_id"],self.original["connection_id"])
        self.assertEqual(current["google"],replacement["google"])
        self.assertFalse(current["allow_reviewed_writes"])
        self.assertIsNone(self.connections.get("another-owner","gmail"))


class ReviewedConnectorTests(unittest.IsolatedAsyncioTestCase):
    def spec(self, provider, action, **arguments):
        return {"provider": provider, "action": action, "arguments": arguments}

    async def test_google_doc_revision_and_all_tab_occurrences_are_checked_before_write(self):
        spec = self.spec("drive", "replace_document_text", document_id="document1", revision_id="rev1", find="old", replace="new", expected_occurrences=2)
        requests = []
        def handler(request):
            requests.append(request)
            if request.method == "GET":
                self.assertEqual(request.url.params["includeTabsContent"], "true")
                return httpx.Response(200, json={"documentId": "document1", "revisionId": "rev1", "tabs": [
                    {"documentTab": {"body": {"content": [{"textRun": {"content": "old"}}]}}},
                    {"documentTab": {"body": {"content": [{"textRun": {"content": " old"}}]}}}]})
            payload = json.loads(request.content)
            self.assertEqual(payload["writeControl"], {"requiredRevisionId": "rev1"})
            return httpx.Response(200, json={"documentId": "document1", "replies": [{"replaceAllText": {"occurrencesChanged": 2}}]})
        result = await execute_action(spec, "fake-provider-token", httpx.MockTransport(handler))
        self.assertTrue(result["revision_pinned"])
        self.assertEqual([r.method for r in requests], ["GET", "POST"])
        requests.clear()
        with self.assertRaisesRegex(ActionError, "changed"):
            await execute_action(spec, "fake-provider-token", httpx.MockTransport(lambda r: requests.append(r) or httpx.Response(200, json={"revisionId": "new-rev"})))
        self.assertEqual([r.method for r in requests], ["GET"])

    async def test_sheet_read_hash_is_of_full_raw_values_and_stale_update_never_writes(self):
        values = [[1, "value"], [2, "x" * 3000]]
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"range": "'Sales'!A1:B2", "values": values}))
        result = await read_connected("drive", "read_sheet_range", {"file_id": "sheet1", "range": "'Sales'!A1:B2"}, "fake", transport)
        self.assertEqual(result["values_sha256"], value_digest(values))
        self.assertTrue(result["truncated"])
        spec = self.spec("drive", "update_sheet_range", spreadsheet_id="sheet1", range="'Sales'!A1:B2", expected_sha256=value_digest([["previous"]]), values=[["new"]])
        calls = []
        with self.assertRaisesRegex(ActionError, "changed"):
            await execute_action(spec, "fake", httpx.MockTransport(lambda r: calls.append(r.method) or httpx.Response(200, json={"values": values})))
        self.assertEqual(calls, ["GET"])

    async def test_calendar_delete_uses_exact_etag_and_does_not_send_invites(self):
        calls = []
        def handler(request):
            calls.append(request.method)
            if request.method == "GET": return httpx.Response(200, json={"id": "event1", "etag": '"revision1"'})
            self.assertEqual(request.headers["If-Match"], '"revision1"')
            self.assertEqual(request.url.params["sendUpdates"], "none")
            return httpx.Response(204)
        spec = self.spec("calendar", "delete_event", calendar_id="primary", event_id="event1", etag='"revision1"')
        result = await execute_action(spec, "fake", httpx.MockTransport(handler))
        self.assertTrue(result["deleted"]); self.assertEqual(calls, ["GET", "DELETE"])

    async def test_gmail_draft_is_not_sent_and_slack_rejection_is_not_success(self):
        calls = []
        def handler(request):
            calls.append((request.method, request.url.path))
            self.assertIn("message", json.loads(request.content))
            return httpx.Response(200, json={"id": "draft1"})
        spec = self.spec("gmail", "create_draft", to=["person@example.com"], subject="Subject", body="Text")
        result = await execute_action(spec, "fake", httpx.MockTransport(handler))
        self.assertFalse(result["sent"])
        self.assertEqual(calls, [("POST", "/gmail/v1/users/me/drafts")])
        spec = self.spec("slack", "send_message", channel_id="C123456", text="Approved message", thread_ts="")
        with self.assertRaises(ActionError):
            await execute_action(spec, "fake", httpx.MockTransport(lambda _: httpx.Response(200, json={"ok": False, "error": "missing_scope"})))

    def test_bad_types_and_nonfinite_cells_fail_before_provider_calls(self):
        with self.assertRaises(ActionError):
            validate_action(self.spec("gmail", "modify_labels", message_id="mail1", add_labels=[{}], remove_labels=[]))
        with self.assertRaises(ActionError):
            validate_action(self.spec("drive", "update_sheet_range", spreadsheet_id="sheet1", range="'Sales'!A1", expected_sha256="a" * 64, values=[[float("nan")]]))
        catalogue = action_catalog(["slack"])
        self.assertEqual(len(catalogue), 1); self.assertEqual(catalogue[0]["action"], "send_message")


class MicrosoftContentTests(unittest.IsolatedAsyncioTestCase):
    def metadata(self, **changes):
        return {"id": "file1", "name": "notes.txt", "size": 13, "eTag": '"rev1"', "file": {},
                "@microsoft.graph.downloadUrl": "https://account.files.1drv.com/private-path?secret=download-token", **changes}

    async def test_download_has_no_bearer_and_url_is_not_returned(self):
        calls = []
        def handler(request):
            calls.append(request.url.host)
            if request.url.host == "graph.microsoft.com":
                self.assertEqual(request.headers["Authorization"], "Bearer owner-token")
                return httpx.Response(200, json=self.metadata())
            self.assertNotIn("Authorization", request.headers)
            return httpx.Response(200, content=b"selected text")
        with patch("browser_tools.network_url", new=AsyncMock()):
            result = await read_extra("microsoft", "read_file_content", {"file_id": "file1"}, "owner-token", httpx.MockTransport(handler))
        self.assertEqual(result["text"], "selected text")
        self.assertTrue(result["revision_checked"])
        self.assertNotIn("download-token", json.dumps(result))
        self.assertEqual(calls, ["graph.microsoft.com", "account.files.1drv.com", "graph.microsoft.com"])

    async def test_foreign_download_and_changed_file_fail_closed(self):
        with self.assertRaises(ExtraConnectionError):
            await read_extra("microsoft", "read_file_content", {"file_id": "file1"}, "owner-token", httpx.MockTransport(
                lambda request: httpx.Response(200, json=self.metadata(**{"@microsoft.graph.downloadUrl": "https://unrelated.invalid/secret"}))))
        count = [0]
        def handler(request):
            if request.url.host != "graph.microsoft.com": return httpx.Response(200, content=b"selected text")
            count[0] += 1
            return httpx.Response(200, json=self.metadata(eTag='"rev1"' if count[0] == 1 else '"rev2"'))
        with patch("browser_tools.network_url", new=AsyncMock()), self.assertRaisesRegex(ExtraConnectionError, "changed"):
            await read_extra("microsoft", "read_file_content", {"file_id": "file1"}, "owner-token", httpx.MockTransport(handler))
