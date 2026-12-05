"""Actual document extraction through credential-scoped fake provider transports."""
import base64
import hashlib
import io
import json
import unittest

import httpx
from docx import Document
from PIL import Image

from connections import ConnectionError, read_connected
from connector_documents import ConnectorDocumentError, extract_content, normalize_image
from extra_connectors import ExtraConnectionError, read_extra


DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def document_bytes():
    document = Document()
    document.add_paragraph("Client clause one")
    document.add_paragraph("Second clause needs review")
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


def image_bytes():
    stream = io.BytesIO()
    Image.new("RGB", (24, 12), "blue").save(stream, format="PNG")
    return stream.getvalue()


def selected_range(raw):
    return {"unit": "paragraphs", "start": 2, "end": 2, "sheet": "",
            "expected_sha256": hashlib.sha256(raw).hexdigest()}


class DocumentByteTests(unittest.TestCase):
    def test_range_reads_original_paragraph_and_requires_same_bytes(self):
        raw = document_bytes()
        initial = extract_content(raw, "client.docx", DOCX)
        self.assertIn("Client clause", initial["text"])
        result = extract_content(raw, "client.docx", DOCX, selected_range=selected_range(raw))
        self.assertIn("Second clause", result["text"])
        self.assertNotIn("Client clause", result["text"])
        self.assertEqual(result["total_units"], 2)
        self.assertEqual(result["sha256"], initial["sha256"])
        with self.assertRaisesRegex(ConnectorDocumentError, "changed"):
            extract_content(raw, "client.docx", DOCX, selected_range={**selected_range(raw), "expected_sha256": "0" * 64})

    def test_raster_images_are_reencoded_and_active_formats_rejected(self):
        raw = image_bytes()
        result = extract_content(raw, "proof.png", "image/png")
        self.assertTrue(result["_image_inputs"][0].startswith("data:image/jpeg;base64,"))
        self.assertEqual(result["visuals"][0]["width"], 24)
        jpeg = base64.b64decode(result["_image_inputs"][0].split(",", 1)[1])
        self.assertNotEqual(raw, jpeg)
        self.assertEqual(Image.open(io.BytesIO(jpeg)).format, "JPEG")
        for name, mime in (("active.svg", "image/svg+xml"), ("macro.xlsm", DOCX)):
            with self.assertRaises(ConnectorDocumentError):
                extract_content(raw, name, mime)
        with self.assertRaises(ConnectorDocumentError):
            normalize_image(raw, "image/jpeg")

    def test_oversized_and_invalid_ranges_stop_before_parsing(self):
        with self.assertRaises(ConnectorDocumentError):
            extract_content(b"x" * (8 * 1024 * 1024 + 1), "large.txt", "text/plain")
        with self.assertRaises(ConnectorDocumentError):
            extract_content(b"text", "small.txt", "text/plain", selected_range={"start": True})


class ProviderDocumentTests(unittest.IsolatedAsyncioTestCase):
    token = "owner-scoped-provider-credential"

    async def test_gmail_docx_and_original_ranges_verify_attachment_membership(self):
        raw = document_bytes()
        calls = []
        def handler(request):
            calls.append(request)
            self.assertEqual(request.url.host, "gmail.googleapis.com")
            self.assertEqual(request.headers["Authorization"], "Bearer " + self.token)
            if request.url.path.endswith("/attachments/attachment1"):
                return httpx.Response(200, json={"size": len(raw), "data": base64.urlsafe_b64encode(raw).decode().rstrip("=")})
            return httpx.Response(200, json={"id": "message1", "payload": {"filename": "client.docx", "mimeType": DOCX,
                "body": {"attachmentId": "attachment1", "size": len(raw)}}})
        transport = httpx.MockTransport(handler)
        args = {"message_id": "message1", "attachment_id": "attachment1"}
        result = await read_connected("gmail", "read_attachment_content", args, self.token, transport)
        self.assertIn("Client clause", result["text"])
        self.assertTrue(result["membership_verified"])
        result = await read_connected("gmail", "read_attachment_range", {**args, **selected_range(raw)}, self.token, transport)
        self.assertIn("Second clause", result["text"])
        self.assertNotIn("Client clause", result["text"])
        before = len(calls)
        with self.assertRaisesRegex(ConnectionError, "belong"):
            await read_connected("gmail", "read_attachment_content", {**args, "attachment_id": "foreign"}, self.token, transport)
        self.assertEqual(len(calls), before + 1)

    async def test_gmail_image_vision_and_size_mismatch(self):
        raw = image_bytes()
        size = [len(raw)]
        def handler(request):
            if "/attachments/" in request.url.path:
                return httpx.Response(200, json={"data": base64.urlsafe_b64encode(raw).decode()})
            return httpx.Response(200, json={"id": "m", "payload": {"filename": "screen.png", "mimeType": "image/png",
                "body": {"attachmentId": "a", "size": size[0]}}})
        args = {"message_id": "m", "attachment_id": "a"}
        transport = httpx.MockTransport(handler)
        result = await read_connected("gmail", "read_attachment_content", args, self.token, transport)
        self.assertEqual(len(result["_image_inputs"]), 1)
        self.assertNotIn(self.token, json.dumps(result))
        size[0] += 1
        with self.assertRaisesRegex(ConnectionError, "size"):
            await read_connected("gmail", "read_attachment_content", args, self.token, transport)

    def drive_metadata(self, raw, **changes):
        return {"id": "file1", "name": "client.docx", "mimeType": DOCX, "size": str(len(raw)), "version": "12",
                "md5Checksum": hashlib.md5(raw).hexdigest(), "capabilities": {"canDownload": True}, **changes}

    async def test_drive_checks_revision_checksum_and_uses_only_fixed_media_endpoint(self):
        raw = document_bytes()
        calls = []
        def handler(request):
            calls.append(request)
            self.assertEqual(request.url.host, "www.googleapis.com")
            self.assertEqual(request.url.path, "/drive/v3/files/file1")
            if request.url.params.get("alt") == "media":
                return httpx.Response(200, content=raw)
            return httpx.Response(200, json=self.drive_metadata(raw))
        result = await read_connected("drive", "read_file_content", {"file_id": "file1"}, self.token, httpx.MockTransport(handler))
        self.assertIn("Second clause", result["text"])
        self.assertTrue(result["revision_checked"])
        self.assertEqual(len(calls), 3)
        metadata_reads = [0]
        def changed(request):
            if request.url.params.get("alt") == "media": return httpx.Response(200, content=raw)
            metadata_reads[0] += 1
            return httpx.Response(200, json=self.drive_metadata(raw, version=str(metadata_reads[0])))
        with self.assertRaisesRegex(ConnectionError, "changed"):
            await read_connected("drive", "read_file_content", {"file_id": "file1"}, self.token, httpx.MockTransport(changed))

    async def test_drive_exports_native_document_without_following_download_urls(self):
        raw = document_bytes()
        def handler(request):
            if request.url.path.endswith("/export"):
                self.assertEqual(request.url.params["mimeType"], DOCX)
                return httpx.Response(200, content=raw)
            return httpx.Response(200, json={"id": "file1", "name": "Native proposal", "version": "20",
                "mimeType": "application/vnd.google-apps.document", "capabilities": {"canDownload": True},
                "downloadUrl": "https://unrelated.test/private"})
        result = await read_connected("drive", "read_file_content", {"file_id": "file1"}, self.token, httpx.MockTransport(handler))
        self.assertTrue(result["native_export"])
        self.assertNotIn("unrelated.test", json.dumps(result))
        self.assertIn("Client clause", result["text"])

    async def test_drive_redirect_and_wrong_checksum_never_return_content(self):
        raw = document_bytes()
        calls = []
        def redirected(request):
            calls.append(request)
            if request.url.params.get("alt") == "media":
                return httpx.Response(302, headers={"Location": "https://unrelated.test/steal"})
            return httpx.Response(200, json=self.drive_metadata(raw))
        with self.assertRaises(ConnectionError):
            await read_connected("drive", "read_file_content", {"file_id": "file1"}, self.token, httpx.MockTransport(redirected))
        self.assertEqual(len(calls), 2)
        def corrupted(request):
            return httpx.Response(200, content=raw) if request.url.params.get("alt") == "media" else httpx.Response(200, json=self.drive_metadata(raw, md5Checksum="0" * 32))
        with self.assertRaisesRegex(ConnectionError, "checksum"):
            await read_connected("drive", "read_file_content", {"file_id": "file1"}, self.token, httpx.MockTransport(corrupted))

    async def test_dropbox_docx_pins_and_checks_downloaded_revision(self):
        raw = document_bytes()
        revision = ["rev1"]
        def handler(request):
            meta = {".tag": "file", "id": "id:file1", "name": "client.docx", "rev": "rev1", "size": len(raw)}
            if request.url.host == "content.dropboxapi.com":
                self.assertEqual(json.loads(request.headers["Dropbox-API-Arg"]), {"path": "/client.docx", "rev": "rev1"})
                return httpx.Response(200, content=raw, headers={"Dropbox-API-Result": json.dumps({**meta, "rev": revision[0]})})
            return httpx.Response(200, json=meta)
        transport = httpx.MockTransport(handler)
        result = await read_extra("dropbox", "read_file_content", {"path": "/client.docx"}, self.token, transport)
        self.assertTrue(result["revision_checked"])
        self.assertIn("Client clause", result["text"])
        ranged = await read_extra("dropbox", "read_file_range", {"path": "/client.docx", **selected_range(raw)}, self.token, transport)
        self.assertIn("Second clause", ranged["text"])
        revision[0] = "other"
        with self.assertRaisesRegex(ExtraConnectionError, "different revision"):
            await read_extra("dropbox", "read_file_content", {"path": "/client.docx"}, self.token, transport)

    async def test_microsoft_attachment_nested_parent_and_revision_checks(self):
        raw = document_bytes()
        calls = []
        parent = ["rev1"]
        def handler(request):
            calls.append(request)
            self.assertEqual(request.url.host, "graph.microsoft.com")
            self.assertEqual(request.headers["Authorization"], "Bearer " + self.token)
            if request.url.path.endswith("/$value"):
                return httpx.Response(200, content=raw)
            if request.url.path.endswith("/attachments/a"):
                self.assertNotIn("contentBytes", request.url.params["$select"])
                return httpx.Response(200, json={"@odata.type": "#microsoft.graph.fileAttachment", "id": "a", "name": "client.docx",
                    "contentType": DOCX, "size": len(raw), "lastModifiedDateTime": "2026-12-05T01:00:00Z"})
            self.assertEqual(request.url.path, "/v1.0/me/messages/m")
            return httpx.Response(200, json={"id": "m", "changeKey": parent[0]})
        args = {"message_id": "m", "attachment_id": "a"}
        transport = httpx.MockTransport(handler)
        result = await read_extra("microsoft", "read_attachment_content", args, self.token, transport)
        self.assertEqual(len(calls), 5)
        self.assertTrue(result["membership_verified"])
        self.assertIn("Second clause", result["text"])
        def changed(request):
            if request.url.path.endswith("/$value"): parent[0] = "rev2"
            return handler(request)
        with self.assertRaisesRegex(ExtraConnectionError, "changed"):
            await read_extra("microsoft", "read_attachment_content", args, self.token, httpx.MockTransport(changed))

    async def test_microsoft_attachment_listing_never_requests_content(self):
        def handler(request):
            self.assertEqual(request.url.path, "/v1.0/me/messages/m/attachments")
            self.assertNotIn("contentBytes", request.url.params["$select"])
            return httpx.Response(200, json={"value": [{"id": "a", "name": "client.pdf", "size": 400,
                "@odata.type": "#microsoft.graph.fileAttachment", "contentBytes": "not returned"}]})
        result = await read_extra("microsoft", "list_mail_attachments", {"message_id": "m", "page_token": ""}, self.token, httpx.MockTransport(handler))
        self.assertEqual(result["attachments"][0]["id"], "a")
        self.assertNotIn("contentBytes", json.dumps(result))
        self.assertFalse(result["content_read"])

    async def test_bad_ranges_and_identifiers_make_no_provider_request(self):
        transport = httpx.MockTransport(lambda _: self.fail("Invalid source reached a provider"))
        with self.assertRaises(ConnectionError):
            await read_connected("gmail", "read_attachment_content", {"message_id": "m", "attachment_id": "../other"}, self.token, transport)
        with self.assertRaises(ConnectionError):
            await read_connected("drive", "read_file_range", {"file_id": "file1", "unit": "pages", "start": 1, "end": 21, "sheet": "", "expected_sha256": "0" * 64}, self.token, transport)
