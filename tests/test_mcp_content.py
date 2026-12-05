"""MCP multimodal data is inspected without exposing remote bytes or credentials."""
import base64
import io
import json
import tempfile
import unittest
from pathlib import Path

import httpx
from PIL import Image, PngImagePlugin

from mcp_client import Extensions
from mcp_content import normalize_result
from workspace import WorkspaceStore
from tests.test_mcp_client import Keychain, TOOL


def png_bytes(*, noisy=False, metadata=None):
    image = Image.effect_noise((700, 700), 90).convert("RGB") if noisy else Image.new("RGBA", (20, 10), "red")
    stream = io.BytesIO()
    info = PngImagePlugin.PngInfo()
    if metadata: info.add_text("note", metadata)
    image.save(stream, format="PNG", pnginfo=info)
    return stream.getvalue()


def image_block(raw):
    return {"type": "image", "mimeType": "image/png", "data": base64.b64encode(raw).decode()}


class MCPContentTests(unittest.TestCase):
    def test_images_decode_and_reencode_with_metadata_removed(self):
        raw = png_bytes(metadata="private source metadata")
        normalized = normalize_result({"content": [image_block(raw)]})
        self.assertEqual(len(normalized["_image_inputs"]), 1)
        self.assertEqual(normalized["visual_coverage"]["images_validated"], 1)
        jpeg = base64.b64decode(normalized["_image_inputs"][0].split(",", 1)[1])
        self.assertEqual(Image.open(io.BytesIO(jpeg)).format, "JPEG")
        self.assertNotIn(b"private source metadata", jpeg)
        ordinary = json.dumps({key: value for key, value in normalized.items() if key != "_image_inputs"})
        self.assertNotIn(base64.b64encode(raw).decode(), ordinary)
        self.assertNotIn('"data"', ordinary)

    def test_unsafe_images_and_reflected_credentials_are_omitted(self):
        token = "a-secret-provider-credential"
        result = normalize_result({"content": [image_block(png_bytes(metadata=token)),
            {"type": "image", "mimeType": "image/svg+xml", "data": base64.b64encode(b"<svg/>").decode()},
            {"type": "image", "mimeType": "image/png", "data": "not valid base64"},
            {"type": "text", "text": "Useful text remains"}]}, secrets=(token,))
        self.assertEqual(result["_image_inputs"], [])
        self.assertEqual(result["visual_coverage"]["images_omitted"], 3)
        self.assertNotIn(token, json.dumps(result))
        self.assertEqual(result["result"]["content"][0]["text"], "Useful text remains")

    def test_only_three_images_are_offered_and_no_spoofed_private_input_survives(self):
        block = image_block(png_bytes())
        result = normalize_result({"content": [block] * 4, "_image_inputs": ["evil"],
            "structuredContent": {"_image_inputs": ["injected"], "blob": block["data"], "count": 4}})
        self.assertEqual(len(result["_image_inputs"]), 3)
        self.assertEqual(result["visual_coverage"]["images_omitted"], 1)
        self.assertNotIn("injected", json.dumps(result))
        self.assertEqual(result["result"]["structuredContent"]["count"], 4)
        self.assertEqual(result["result"]["structuredContent"]["blob"], "[binary content omitted]")

    def test_embedded_text_and_https_links_remain_inert_readable_resources(self):
        result = normalize_result({"content": [
            {"type": "resource", "resource": {"uri": "report://quarterly/1", "mimeType": "text/markdown", "text": "# Report\nRevenue 42"}},
            {"type": "resource_link", "uri": "https://example.test/report", "name": "Quarterly report", "description": "Source file"},
            {"type": "resource_link", "uri": "https://example.test/report?token=private", "name": "Private download"},
            {"type": "resource_link", "uri": "javascript:alert(1)", "name": "Unsafe"},
            {"type": "audio", "mimeType": "audio/wav", "data": "not played"}]})
        content = result["result"]["content"]
        self.assertEqual(content[0]["resource"]["text"], "# Report\nRevenue 42")
        self.assertEqual(content[1]["uri"], "https://example.test/report")
        self.assertFalse(content[1]["fetched"])
        self.assertTrue(content[1]["https_link"])
        self.assertNotIn("token=private", json.dumps(result))
        self.assertNotIn("alert(1)", json.dumps(result))
        self.assertEqual(len(result["result"]["omissions"]), 3)

    def test_embedded_image_resource_and_text_blob_use_same_validators(self):
        raw = png_bytes()
        result = normalize_result({"content": [
            {"type": "resource", "resource": {"uri": "image://output/1", "mimeType": "image/png", "blob": base64.b64encode(raw).decode()}},
            {"type": "resource", "resource": {"uri": "file://source/report.txt", "mimeType": "text/plain", "blob": base64.b64encode(b"Selected report text").decode()}}]})
        self.assertEqual(len(result["_image_inputs"]), 1)
        self.assertEqual(result["result"]["content"][1]["resource"]["text"], "Selected report text")


class MCPMultimodalInvocationTests(unittest.IsolatedAsyncioTestCase):
    async def test_reviewed_http_tool_image_over_old_transport_limit_reaches_vision(self):
        with tempfile.TemporaryDirectory() as directory:
            store = WorkspaceStore(Path(directory) / "history.db")
            extensions = Extensions(store, Keychain())
            raw = png_bytes(noisy=True)
            block = image_block(raw)
            self.assertGreater(len(block["data"]), 512000)
            requests = []
            reviews = []
            def handler(request):
                payload = json.loads(request.content)
                requests.append(payload["method"])
                self.assertEqual(request.method, "POST")
                self.assertEqual(str(request.url), "https://mcp.example.test/tools")
                if payload["method"] == "notifications/initialized": return httpx.Response(202)
                if payload["method"] == "initialize":
                    result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}}
                elif payload["method"] == "tools/list": result = {"tools": [TOOL]}
                else: result = {"content": [block]}
                return httpx.Response(200, json={"jsonrpc": "2.0", "id": payload["id"], "result": result})
            transport = httpx.MockTransport(handler)
            try:
                ident = await extensions.add("owner", "Visual output", "https://mcp.example.test/tools", "private-access-token", transport)
                result = await extensions.call("owner", [ident], ident, "write_note", {"body": "Reviewed"},
                    lambda *args: reviews.append(args) or True, transport)
                self.assertEqual(len(reviews), 1)
                self.assertEqual(result["status"], "succeeded")
                self.assertEqual(len(result["_image_inputs"]), 1)
                self.assertEqual(requests.count("tools/call"), 1)
                self.assertNotIn("private-access-token", json.dumps(result))
            finally:
                store.db.close()
