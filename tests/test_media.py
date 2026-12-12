import asyncio
import base64
import io
import json
import tempfile
import unittest
from pathlib import Path

import httpx
from PIL import Image

from chat import ChatError
from media import Images, MediaError, MediaInterrupted, IMAGE_MODEL, SERVICE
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


class ImagesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = WorkspaceStore(Path(self.temp.name) / "history.db")
        self.chat = self.store.create("owner")
        self.keys = Keychain()
        self.images = Images(self.store, self.keys)
        self.token = "sk-proj-dedicated-image-key-for-test"
        self.images.connect("owner", self.token)
        stream = io.BytesIO()
        Image.new("RGB", (4, 4), "blue").save(stream, format="PNG")
        self.png = stream.getvalue()
        self.encoded = base64.b64encode(self.png).decode("ascii")

    async def test_animation_requires_review_and_returns_verified_gif_only(self):
        stream = io.BytesIO()
        Image.new("RGB", (512,512), "red").save(stream, format="GIF", save_all=True,
            append_images=[Image.new("RGB", (512,512), "blue")], loop=0, duration=100)
        requests = []
        def reply(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(stream.getvalue()).decode()}]})
        args = {"model": IMAGE_MODEL, "prompt": "Two colored squares", "reference_indexes": [],
                "generated_image_ids": [], "frame_count": 2, "frame_duration_ms": 100}
        async def animate(approve, inputs=args):
            return await self.images.run("owner", self.chat, "animate", inputs, [], approve, httpx.MockTransport(reply))
        self.assertTrue((await animate(lambda *_: False))["cancelled"])
        with self.assertRaises(MediaError):
            await animate(lambda *_: True, {**args, "frame_count": 17})
        self.assertFalse(requests)
        output = await animate(lambda title, detail: "2 frames" in detail)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["output_format"], "gif")
        self.assertEqual(requests[0]["size"], "512x512")
        self.assertEqual(self.images.image("owner", output["image_id"], self.chat)["mime"], "image/gif")
        self.assertNotIn("image/gif", output["_image_inputs"][0])
        stream = io.BytesIO(self.png)
        with self.assertRaises(MediaError) as exc:
            await animate(lambda *_: True)
        self.assertEqual(exc.exception.outcome, "uncertain")
        self.assertEqual(len(requests), 2)

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    async def generate(self, transport, approve=lambda *_: True, references=None):
        return await self.images.generate("owner", self.chat, "Draw a blue square", IMAGE_MODEL,
                                          references or [], approve, transport)

    def success(self):
        return httpx.Response(200, json={"data": [{"b64_json": self.encoded}]}, headers={"x-request-id": "req_image_1"})

    async def test_generation_uses_separate_key_and_saved_image_is_account_scoped(self):
        approvals = []
        def handler(request):
            self.assertEqual(str(request.url), "https://api.openai.com/v1/images/generations")
            self.assertEqual(request.headers["Authorization"], "Bearer " + self.token)
            payload = json.loads(request.content)
            self.assertEqual(payload["model"], IMAGE_MODEL)
            self.assertEqual(payload["n"], 1)
            self.assertNotIn("response_format", payload)
            return self.success()
        result = await self.generate(httpx.MockTransport(handler), lambda title, body: approvals.append((title, body)) or True)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["request_id"], "req_image_1")
        self.assertEqual(len(approvals), 1)
        self.assertIn("separately connected OpenAI API project", approvals[0][1])
        self.assertEqual(self.images.image("owner", result["image_id"])["data"], self.png)
        with self.assertRaises(MediaError):
            self.images.image("other", result["image_id"])
        with self.assertRaises(ChatError):
            self.images.list("other", self.chat)
        self.assertFalse(self.images.connected("other"))

    async def test_edit_uses_only_validated_reference_bytes_and_multipart_contract(self):
        reference = {"name": "source.png", "part": {"type": "input_image", "image_url": "data:image/png;base64," + self.encoded}}
        def handler(request):
            self.assertEqual(request.url.path, "/v1/images/edits")
            self.assertIn("multipart/form-data", request.headers["Content-Type"])
            self.assertIn(b'name="image[]"', request.content)
            self.assertIn(self.png, request.content)
            self.assertNotIn(b"data:image", request.content)
            return self.success()
        result = await self.generate(httpx.MockTransport(handler), references=[reference])
        self.assertTrue(result["created"])

    async def test_declined_native_review_has_no_network_or_saved_output(self):
        result = await self.generate(httpx.MockTransport(lambda _: self.fail("No API call should occur")), lambda *_: False)
        self.assertEqual(result, {"cancelled": True})
        self.assertEqual(self.images.list("owner", self.chat), [])

    async def test_invalid_references_and_keys_are_rejected_before_approval(self):
        for token in ("oauth-not-an-api-key", "sk-abcdefghijklmnopq\x00", "sk-abcdefghijklmnopqé"):
            with self.assertRaises(MediaError):
                self.images.connect("owner", token)
        for reference in (None, {"part": []}, {"part": {"type": "input_image", "image_url": 2}},
                          {"part": {"type": "input_image", "image_url": "https://private.example/image.png"}},
                          {"part": {"type": "input_image", "image_url": "data:image/png;base64,eA=="}}):
            with self.assertRaises(MediaError) as error:
                await self.generate(httpx.MockTransport(lambda _: self.fail("No API call")),
                                    lambda *_: self.fail("No approval for malformed input"), [reference])
            self.assertIsNone(error.exception.outcome)

    async def test_revoking_key_during_approval_prevents_billing(self):
        def approve(*_):
            self.images.disconnect("owner")
            return True
        with self.assertRaisesRegex(MediaError, "authorization changed") as error:
            await self.generate(httpx.MockTransport(lambda _: self.fail("Revoked credential was used")), approve)
        self.assertIsNone(error.exception.outcome)

    async def test_http_errors_and_timeout_are_never_retried_and_preserve_uncertain_billing(self):
        for code, outcome in ((401, None), (429, None), (500, "uncertain"), (503, "uncertain")):
            calls = []
            def handler(request):
                calls.append(request)
                return httpx.Response(code, json={"error": {"message": self.token}})
            with self.assertRaises(MediaError) as error:
                await self.generate(httpx.MockTransport(handler))
            self.assertEqual(error.exception.outcome, outcome)
            self.assertNotIn(self.token, str(error.exception))
            self.assertEqual(len(calls), 1)
        calls = []
        def timeout(request):
            calls.append(request)
            raise httpx.ReadTimeout("A response might already exist", request=request)
        with self.assertRaises(MediaError) as error:
            await self.generate(httpx.MockTransport(timeout))
        self.assertEqual(error.exception.outcome, "uncertain")
        self.assertEqual(len(calls), 1)

    async def test_success_status_with_bad_image_is_uncertain_and_not_saved(self):
        for response in (httpx.Response(200, content=b"not-json"),
                         httpx.Response(200, json={"data": []}),
                         httpx.Response(200, json={"data": [{"b64_json": "!!!"}]}),
                         httpx.Response(200, json={"data": [{"b64_json": "eA=="}]})):
            with self.assertRaises(MediaError) as error:
                await self.generate(httpx.MockTransport(lambda _, result=response: result))
            self.assertEqual(error.exception.outcome, "uncertain")
        self.assertEqual(self.images.list("owner", self.chat), [])

    async def test_redirect_is_not_followed_and_cannot_forward_image_key(self):
        seen = []
        def handler(request):
            seen.append(str(request.url))
            return httpx.Response(307, headers={"Location": "https://another.example/capture"})
        with self.assertRaises(MediaError):
            await self.generate(httpx.MockTransport(handler))
        self.assertEqual(seen, ["https://api.openai.com/v1/images/generations"])

    async def test_cancellation_after_submission_preserves_stop_and_uncertainty(self):
        calls = []
        async def handler(request):
            calls.append(request)
            raise asyncio.CancelledError()
        with self.assertRaises(MediaInterrupted) as error:
            await self.generate(httpx.MockTransport(handler))
        self.assertIsInstance(error.exception, asyncio.CancelledError)
        self.assertEqual(error.exception.outcome, "uncertain")
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.images.list("owner", self.chat), [])


if __name__ == "__main__":
    unittest.main()
