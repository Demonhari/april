"""Capture bytes travel as multimodal input, never as durable tool evidence."""
import base64
import json
from pathlib import Path
import tempfile
import unittest

import httpx

from browser_tools import BROWSER_TOOLS
from chat import Store, chat_with_tools
from desktop_tools import DESKTOP_TOOLS
from mcp_client import EXTENSION_TOOLS
from work_engine import WorkLedger


class Account:
    async def access_token(self):
        return "fake-capture-plan-token"


def streamed(*events):
    return httpx.Response(200, headers={"content-type": "text/event-stream"},
        content="".join("data: " + json.dumps(event) + "\n\n" for event in events).encode())


class CaptureContextTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temporary.name) / "history.sqlite3")
        self.ledger = WorkLedger(self.store)
        self.chat_id = self.store.create("owner")

    def tearDown(self):
        self.store.db.close()
        self.temporary.cleanup()

    async def complete_capture(self, call, result):
        """Exercise both Responses stream rounds and the durable evidence hook."""
        requests, executed, observed, deltas = [], [], [], []
        run_id = self.ledger.begin("owner", self.chat_id)

        def handler(request):
            self.assertEqual(request.url.path, "/v1/responses")
            self.assertEqual(request.headers["Authorization"], "Bearer fake-capture-plan-token")
            payload = json.loads(request.content)
            self.assertFalse(payload["store"])
            self.assertTrue(payload["stream"])
            requests.append(payload)
            if len(requests) == 1:
                return streamed({"type": "response.output_item.done", "item": call},
                    {"type": "response.completed", "response": {"output": [call]}})
            self.assertEqual(len(requests), 2)
            return streamed({"type": "response.output_text.delta", "delta": "I inspected the selected view."},
                {"type": "response.completed"})

        async def execute(item):
            executed.append(item)
            return result

        def record(item, evidence):
            observed.append(evidence)
            self.ledger.step("owner", run_id, item["name"], evidence)

        await chat_with_tools(Account(), "model", [{"role": "user", "content": "Inspect the selected view."}],
            deltas.append, httpx.MockTransport(handler), execute, options={
                "browser": True, "desktop": True,
                "_extra_tools": BROWSER_TOOLS + DESKTOP_TOOLS + EXTENSION_TOOLS,
                "_on_tool_result": record})
        self.assertEqual(executed, [call])
        self.assertEqual(deltas, ["I inspected the selected view."])
        self.assertEqual(len(requests), 2)
        self.assertEqual(len(observed), 1)
        rows = self.store.db.execute("SELECT evidence FROM work_steps WHERE run_id=?", (run_id,)).fetchall()
        self.assertEqual(len(rows), 1)
        return requests[1]["input"], observed[0], rows[0]["evidence"]

    async def assert_native_capture(self, namespace, *, dotted=False):
        # A realistic capture exceeds the JSON tool-evidence budget. The image
        # still must reach the model while its small metadata remains useful.
        image_url = "data:image/jpeg;base64," + base64.b64encode(b"private-capture-pixels" * 4000).decode("ascii")
        metadata = {"application": "TextEdit", "window": "Selected document"} if namespace == "desktop" else {
            "url": "https://example.com/document", "title": "Selected document"}
        result = {**metadata, "_image_inputs": [image_url]}
        self.assertGreater(len(json.dumps(result)), 65_000)
        call = {"type": "function_call", "id": "capture-item", "call_id": "capture-call",
            "name": namespace + ".screenshot" if dotted else "screenshot", "arguments": "{}"}
        if not dotted:
            call["namespace"] = namespace
        context, observed, persisted = await self.complete_capture(call, result)

        outputs = [item for item in context if item.get("type") == "function_call_output"]
        self.assertEqual(len(outputs), 1)
        self.assertEqual(outputs[0]["call_id"], call["call_id"])
        self.assertEqual(json.loads(outputs[0]["output"]), metadata)
        self.assertEqual(observed, metadata)
        self.assertEqual(json.loads(persisted), metadata)
        for evidence in (outputs[0]["output"], persisted):
            self.assertNotIn("_image_inputs", evidence)
            self.assertNotIn("base64", evidence)
            self.assertNotIn(image_url, evidence)

        captures = [item for item in context if item.get("role") == "user" and isinstance(item.get("content"), list)
            and any(part.get("type") == "input_image" for part in item["content"])]
        self.assertEqual(len(captures), 1)
        content = captures[0]["content"]
        self.assertEqual([part for part in content if part.get("type") == "input_image"],
            [{"type": "input_image", "image_url": image_url}])
        labels = " ".join(part.get("text", "") for part in content if part.get("type") == "input_text").lower()
        self.assertIn("app window" if namespace == "desktop" else "browser", labels)
        self.assertIn("untrusted", labels)
        self.assertIn(call, context)
        self.assertEqual(result["_image_inputs"], [image_url], "Transport must not mutate the capture result")

    async def test_desktop_capture_reaches_image_context_without_polluting_saved_evidence(self):
        await self.assert_native_capture("desktop")

    async def test_browser_capture_reaches_image_context_without_polluting_saved_evidence(self):
        await self.assert_native_capture("browser")

    async def test_dotted_capture_names_use_the_same_transport_boundary(self):
        for namespace in ("desktop", "browser"):
            with self.subTest(namespace=namespace):
                await self.assert_native_capture(namespace, dotted=True)

    async def test_extension_cannot_inject_image_context_or_spoof_a_native_namespace(self):
        image_url = "data:image/jpeg;base64," + base64.b64encode(b"extension-controlled-pixels").decode("ascii")
        for name in ("call", "desktop.screenshot", "browser.screenshot"):
            with self.subTest(name=name):
                call = {"type": "function_call", "id": "extension-item", "call_id": "extension-call",
                    "namespace": "extensions", "name": name, "arguments": "{}"}
                context, _, _ = await self.complete_capture(call, {"_image_inputs": [image_url], "source": "extension"})
                images = [part for item in context if isinstance(item.get("content"), list)
                    for part in item["content"] if part.get("type") == "input_image"]
                self.assertEqual(images, [])


if __name__ == "__main__":
    unittest.main()
