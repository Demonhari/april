import base64
import json
import unittest

import httpx

from connections import read_connected, ConnectionError


class ConnectorDepthTests(unittest.IsolatedAsyncioTestCase):
    async def test_thread_reads_messages_and_attachment_metadata(self):
        payload = {"id": "thread1", "messages": [{"id": "message1", "threadId": "thread1", "payload": {
            "mimeType": "multipart/mixed", "headers": [{"name": "Subject", "value": "Report"}],
            "parts": [{"mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(b"Review the numbers").decode()}},
                      {"mimeType": "text/csv", "filename": "data.csv", "body": {"attachmentId": "attachment1", "size": 11}}]}}]}
        def handler(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.path, "/gmail/v1/users/me/threads/thread1")
            self.assertEqual(request.url.params["format"], "full")
            return httpx.Response(200, json=payload)
        result = await read_connected("gmail", "read_thread", {"thread_id": "thread1"}, "scoped", httpx.MockTransport(handler))
        self.assertEqual(result["messages"][0]["body"], "Review the numbers")
        self.assertEqual(result["messages"][0]["attachments"][0]["name"], "data.csv")

    async def test_attachment_requires_membership_and_bounded_utf8(self):
        def handler(request):
            if request.url.path.endswith("/attachments/attachment1"):
                return httpx.Response(200, json={"data": base64.urlsafe_b64encode(b"x,y\n1,2").decode()})
            return httpx.Response(200, json={"payload": {"mimeType": "text/csv", "filename": "data.csv",
                                                       "body": {"attachmentId": "attachment1", "size": 7}}})
        transport = httpx.MockTransport(handler)
        result = await read_connected("gmail", "read_attachment_text", {"message_id": "message1", "attachment_id": "attachment1"}, "scoped", transport)
        self.assertEqual(result["content"], "x,y\n1,2")
        with self.assertRaisesRegex(ConnectionError, "belong"):
            await read_connected("gmail", "read_attachment_text", {"message_id": "message1", "attachment_id": "other"}, "scoped", transport)

    async def test_binary_attachment_is_not_downloaded(self):
        requests = []
        def handler(request):
            requests.append(request.url.path)
            return httpx.Response(200, json={"payload": {"mimeType": "application/pdf", "filename": "report.pdf",
                                                       "body": {"attachmentId": "attachment1", "size": 700}}})
        result = await read_connected("gmail", "read_attachment_text", {"message_id": "message1", "attachment_id": "attachment1"}, "scoped", httpx.MockTransport(handler))
        self.assertFalse(result["supported"])
        self.assertEqual(len(requests), 1)

    async def test_drive_content_search_escapes_query_and_returns_pagination(self):
        def handler(request):
            self.assertEqual(request.url.host, "www.googleapis.com")
            self.assertIn("fullText contains 'Hari\\'s plan'", request.url.params["q"])
            self.assertEqual(request.url.params["pageToken"], "page2")
            return httpx.Response(200, json={"files": [{"id": "doc1", "name": "Plan"}], "nextPageToken": "page3"})
        result = await read_connected("drive", "search_file_contents", {"query": "Hari's plan", "page_token": "page2"}, "scoped", httpx.MockTransport(handler))
        self.assertEqual(result["next_page_token"], "page3")

    async def test_multi_sheet_metadata_and_explicit_range(self):
        def handler(request):
            self.assertEqual(request.url.host, "sheets.googleapis.com")
            self.assertEqual(request.method, "GET")
            if "/values/" in request.url.path:
                self.assertIn("'Second sheet'!A1:B2", request.url.path)
                self.assertEqual(request.url.params["valueRenderOption"], "UNFORMATTED_VALUE")
                return httpx.Response(200, json={"range": "'Second sheet'!A1:B2", "values": [["Name", "Sales"], ["A", 10]]})
            return httpx.Response(200, json={"spreadsheetId": "sheet1", "properties": {"title": "Sales"},
                                            "sheets": [{"properties": {"sheetId": 0, "title": "First"}}, {"properties": {"sheetId": 1, "title": "Second sheet"}}]})
        transport = httpx.MockTransport(handler)
        book = await read_connected("drive", "read_spreadsheet", {"file_id": "sheet1"}, "scoped", transport)
        self.assertEqual(book["sheets"][1]["title"], "Second sheet")
        result = await read_connected("drive", "read_sheet_range", {"file_id": "sheet1", "range": "'Second sheet'!A1:B2"}, "scoped", transport)
        self.assertEqual(result["values"][1][1], 10)
        for selected in ("A1:B2", "Data!A1:ZZ999999", "Data!A0:B2"):
            with self.assertRaises(ConnectionError):
                await read_connected("drive", "read_sheet_range", {"file_id": "sheet1", "range": selected}, "scoped", httpx.MockTransport(lambda _: self.fail("network")))

    async def test_selected_calendar_and_deployment_verification(self):
        def calendar(request):
            self.assertIn("team@example.com", request.url.path)
            return httpx.Response(200, json={"items": [{"id": "event1", "summary": "Review"}]})
        result = await read_connected("calendar", "list_calendar_events", {"calendar_id": "team@example.com", "start": "2026-12-04T00:00:00Z", "end": "2026-12-05T00:00:00Z"}, "scoped", httpx.MockTransport(calendar))
        self.assertEqual(result["events"][0]["id"], "event1")
        def deploy(request):
            self.assertEqual(request.url.path, "/v1/services/srv-test/deploys/dep-test")
            return httpx.Response(200, json={"id": "dep-test", "status": "build_in_progress", "commit": {"id": "a" * 40}, "envVars": "not returned"})
        result = await read_connected("render", "deployment_status", {"service_id": "srv-test", "deploy_id": "dep-test"}, "scoped", httpx.MockTransport(deploy))
        self.assertFalse(result["succeeded"])
        self.assertNotIn("envVars", result)
        self.assertEqual(result["commit"]["id"], "a" * 40)

    async def test_github_issue_reads_use_fixed_endpoints_and_bounded_bodies(self):
        def handler(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.path, "/repos/owner/repo/issues/7/comments")
            self.assertEqual(request.url.params["page"], "2")
            return httpx.Response(200, json=[{"id": 1, "body": "x" * 10000, "user": {"login": "author"}, "token": "not returned"}])
        result = await read_connected("github", "read_issue_comments", {"repository": "owner/repo", "number": 7, "page": 2}, "scoped", httpx.MockTransport(handler))
        self.assertTrue(result["items"][0]["truncated"])
        self.assertEqual(len(result["items"][0]["body"]), 6000)
        self.assertNotIn("token", result["items"][0])
