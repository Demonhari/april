import asyncio
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from chat import ChatError, Store, discover, render, stream, external_url, guided_prompt

class FakeAccount:
    async def access_token(self):
        return "fake-test-token"

class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "chat.sqlite3")

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def test_history_and_isolation(self):
        chat = self.store.create("alice")
        mid, prompt = self.store.start("alice", chat, "Hi")
        self.assertEqual(prompt, [{"role":"user","content":"Hi"}])
        self.store.save("alice", chat, mid, "Hello", "complete")
        _, prompt = self.store.start("alice", chat, "Again")
        self.assertEqual([p["content"] for p in prompt], ["Hi","Hello","Again"])
        self.assertEqual(self.store.list("bob"), [])
        for operation in (lambda: self.store.messages("bob", chat),
                          lambda: self.store.delete("bob", chat),
                          lambda: self.store.start("bob", chat, "No")):
            with self.assertRaises(ChatError):
                operation()

    def test_retry_omits_partial_response(self):
        chat = self.store.create("owner")
        mid, _ = self.store.start("owner", chat, "Hi")
        self.store.save("owner", chat, mid, "partial", "stopped")
        mid, prompt = self.store.start("owner", chat)
        self.assertEqual(prompt, [{"role":"user","content":"Hi"}])
        self.store.save("owner", chat, mid, "Done", "complete")
        self.assertEqual(len(self.store.messages("owner",chat)),2)
        self.store.rename("owner",chat,"Changed")
        self.assertEqual(self.store.list("owner")[0]["title"],"Changed")
        self.store.delete("owner",chat)
        self.assertEqual(self.store.list("owner"),[])

    def test_markdown_is_inert(self):
        output = render('<script>alert(1)</script> ![x](https://example.com/a) [x](https://example.com)\n\n**bold**')
        self.assertNotIn("<script>",output)
        self.assertNotIn("<img",output)
        self.assertNotIn("<a ",output)
        self.assertIn('data-external-url="https://example.com"',output)
        self.assertNotIn("href=",output)
        self.assertIn("<strong>bold</strong>",output)

    def test_safe_markdown_links_and_formatting(self):
        output = render("## Heading\n\n~~old~~ **new** [Source](https://github.com/Demonhari/april)\n\n[bad](javascript:alert%281%29) [local](https://127.0.0.1/) [file](file:///etc/passwd)")
        self.assertIn("<h2>Heading</h2>", output)
        self.assertIn("<s>old</s>", output)
        self.assertIn('data-external-url="https://github.com/Demonhari/april"', output)
        self.assertNotIn('data-external-url="javascript:', output)
        self.assertNotIn('data-external-url="https://127.0.0.1/', output)
        self.assertNotIn('data-external-url="file:', output)
        self.assertNotIn("<a ", output)
        for value in ("https://user:pass@github.com/", "https://localhost/", "http://github.com/", "https://github.com:8080/", "https://github.com\\@example.com/", "https://github.com/\n"):
            self.assertIsNone(external_url(value))
        self.assertEqual(external_url("https://github.com/Demonhari/april"), "https://github.com/Demonhari/april")

    def test_guidance_preserves_local_prompt(self):
        original = [{"role":"user","content":"Hello"},{"role":"assistant","content":"Hi"},{"role":"user","content":"Explain this"}]
        outbound = guided_prompt(original)
        self.assertEqual(outbound[:2],original[:2])
        self.assertEqual(original[-1]["content"],"Explain this")
        self.assertIn("Respond like a capable conversational assistant",outbound[-1]["content"])
        self.assertTrue(outbound[-1]["content"].endswith("Explain this"))

class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_discovery(self):
        def handler(request):
            self.assertEqual(str(request.url),"https://api.openai.com/v1/models")
            self.assertEqual(request.headers["Authorization"],"Bearer fake-test-token")
            return httpx.Response(200,json={"models":[{"slug":"visible","visibility":"list","display_name":"Visible"},{"slug":"hidden","visibility":"hidden"}]})
        result=await discover(FakeAccount(),httpx.MockTransport(handler))
        self.assertEqual(result,[{"slug":"visible","label":"Visible"}])

    async def test_complete_stream(self):
        def handler(request):
            payload=json.loads(request.content)
            self.assertEqual(payload["model"],"visible")
            self.assertIs(payload["store"],False)
            self.assertIs(payload["stream"],True)
            self.assertEqual(request.headers["Accept"], "text/event-stream")
            self.assertEqual(set(payload), {"model", "input", "store", "stream"})
            return httpx.Response(200,headers={"content-type":"text/event-stream"},text='data: {"type":"response.output_text.delta","delta":"Hello"}\n\ndata: {"type":"response.completed"}\n\n')
        parts=[]
        await stream(FakeAccount(),"visible",[{"role":"user","content":"Hi"}],parts.append,httpx.MockTransport(handler))
        self.assertEqual(parts,["Hello"])

    async def test_truncated_stream_is_failure(self):
        transport=httpx.MockTransport(lambda _:httpx.Response(200,headers={"content-type":"text/event-stream"},text='data: {"type":"response.output_text.delta","delta":"Partial"}\n\n'))
        with self.assertRaises(ChatError):
            await stream(FakeAccount(),"visible",[],lambda _:None,transport)

    async def test_usage_limit_is_failure(self):
        transport=httpx.MockTransport(lambda _:httpx.Response(200,headers={"content-type":"text/event-stream"},text='data: {"type":"response.failed","response":{"error":{"code":"subscription_sharing_usage_limit_exceeded"}}}\n\n'))
        with self.assertRaisesRegex(ChatError,"usage limit"):
            await stream(FakeAccount(),"visible",[],lambda _:None,transport)

    async def test_stream_with_mislabeled_or_missing_content_type(self):
        sse = 'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"Hello"}\n\ndata: {"type":"response.completed"}\n\n'
        for headers in ({}, {"content-type":"application/octet-stream"},
                        {"content-type":"application/json"}, {"content-type":"text/plain"}):
            with self.subTest(headers=headers):
                transport = httpx.MockTransport(lambda _: httpx.Response(200, headers=headers, content=sse.encode()))
                parts = []
                await stream(FakeAccount(), "visible", [], parts.append, transport)
                self.assertEqual(parts, ["Hello"])

    async def test_http_200_json_usage_error(self):
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json={
            "error": {"code": "subscription_sharing_usage_limit_exceeded",
                      "message": "private prompt must not be displayed"}}))
        with self.assertRaisesRegex(ChatError, "usage limit") as caught:
            await stream(FakeAccount(), "visible", [], lambda _: self.fail("unexpected delta"), transport)
        self.assertNotIn("private prompt", str(caught.exception))

    async def test_http_200_json_never_marks_inference_complete(self):
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json={
            "status": "completed", "output_text": "not a streamed reply"}))
        with self.assertRaisesRegex(ChatError, "JSON instead of a response stream"):
            await stream(FakeAccount(), "visible", [], lambda _: self.fail("unexpected delta"), transport)

    async def test_html_is_rejected_without_leaking_body(self):
        transport = httpx.MockTransport(lambda _: httpx.Response(200,
            headers={"content-type":"text/html"}, text="<html>private body</html>"))
        with self.assertRaisesRegex(ChatError, "HTTP 200, text/html") as caught:
            await stream(FakeAccount(), "visible", [], lambda _: self.fail("unexpected delta"), transport)
        self.assertNotIn("private body", str(caught.exception))

    async def test_done_without_completed_is_failure(self):
        transport = httpx.MockTransport(lambda _: httpx.Response(200,
            content=b'data: {"type":"response.output_text.delta","delta":"Hi"}\n\ndata: [DONE]\n\n'))
        with self.assertRaisesRegex(ChatError, "before completion"):
            await stream(FakeAccount(), "visible", [], lambda _: None, transport)

if __name__=="__main__":
    unittest.main()


class PresentationTests(unittest.TestCase):
    def test_tables_and_static_diagram(self):
        table=render("| File | Purpose |\n| --- | --- |\n| \x60github_read.py\x60 | Read |")
        self.assertIn('class="table-scroll"',table)
        self.assertIn("<code>github_read.py</code>",table)
        good=render("\x60\x60\x60mermaid\nflowchart TD\nA[APRIL] --> B[Core]\nB --> C[OpenAI]\n\x60\x60\x60")
        self.assertIn('class="flow-diagram"',good)
        self.assertIn("OpenAI",good)
        bad=render("\x60\x60\x60mermaid\nflowchart TD\nA[<script>alert(1)</script>] --> B[Core]\nclick A javascript:alert(1)\n\x60\x60\x60")
        self.assertNotIn("<svg",bad)
        self.assertNotIn("<script>",bad)
        self.assertIn("<pre>",bad)

    def test_clipboard_is_write_only_and_reports_failure(self):
        from clipboard import copy_text
        written=[]
        def writer(text):
            written.append(text)
            return True
        self.assertEqual(copy_text("hello\nworld",writer),{"value":True})
        self.assertEqual(written,["hello\nworld"])
        self.assertIn("error",copy_text("",writer))
        self.assertIn("error",copy_text("x",lambda _:False))
        self.assertIn("error",copy_text("x\x00y",writer))
        self.assertEqual(written,["hello\nworld"])
