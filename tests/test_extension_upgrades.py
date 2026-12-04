import asyncio
import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from artifact_preview import preview, template, templates
from artifacts import file_bytes
from chat import ChatError
from document_index import ocr_pdf, IndexError as DocumentIndexError
from extension_skills import InstructionSkills
from mcp_client import Extensions, ExtensionError
from rich import render_block
from workspace import WorkspaceStore


class SkillsAndComponentsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = WorkspaceStore(Path(self.tmp.name)/"history.db")
        self.skills = InstructionSkills(self.store)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_skills_are_explicit_account_scoped_and_revision_checked(self):
        row = self.skills.save("owner", "Careful review", "Cite evidence. Inspect actual files.", "Review a change")
        self.assertEqual(self.skills.context("owner", []), "")
        self.assertEqual(self.skills.list("other"), [])
        with self.assertRaises(ChatError):
            self.skills.context("other", [row["id"]])
        context = self.skills.context("owner", [row["id"]])
        self.assertIn("Cite evidence", context)
        self.assertIn("do not authorize tools", context)
        self.skills.save("owner", "Careful review", "Check behavior and evidence.", ident=row["id"], expected_revision=1)
        with self.assertRaises(ChatError):
            self.skills.save("owner", "Stale", "Overwrite", ident=row["id"], expected_revision=1)
        with self.assertRaises(ChatError):
            self.skills.remove("owner", row["id"], 1)
        self.skills.remove("owner", row["id"], 2)
        self.assertEqual(self.skills.list("owner"), [])

    def test_skills_limit_context_and_reject_duplicates(self):
        rows = [self.skills.save("owner", "Skill "+str(i), "x"*24000) for i in range(3)]
        with self.assertRaises(ChatError):
            self.skills.context("owner", [row["id"] for row in rows])
        with self.assertRaises(ChatError):
            self.skills.context("owner", [rows[0]["id"]]*2)

    def test_fixed_components_escape_untrusted_content_and_reject_actions(self):
        evil = '<img src=x onerror="alert(1)">'
        table = render_block("april-table", json.dumps({"title":evil,"headers":["Item","Value"],"rows":[[evil,7]]}))
        self.assertIn("table-filter", table)
        self.assertNotIn("<img", table)
        self.assertIn("&lt;img", table)
        quiz = render_block("april-quiz", json.dumps({"title":"Quiz", "questions":[{"question":evil,"options":["One","Two"],"answer":1,"explanation":evil}]}))
        self.assertIn('data-answer="1"', quiz)
        self.assertNotIn("<img", quiz)
        bad_quiz = {"title":"Quiz", "questions":[{"question":"Q","options":["A","B"],"answer":True}]}
        self.assertIsNone(render_block("april-quiz", json.dumps(bad_quiz)))
        form = {"title":"Plan", "fields":[{"id":"topic","label":evil,"type":"text","required":True}]}
        self.assertIn("Nothing is sent automatically", render_block("april-form", json.dumps(form)))
        self.assertIsNone(render_block("april-form", json.dumps({**form,"action":"https://attacker.test/send"})))
        self.assertIsNone(render_block("april-form", json.dumps({"title":"Login", "fields":[{"id":"password","label":"Password","type":"password"}]})))
        self.assertIsNone(render_block("april-form", json.dumps({"title":"Login", "fields":[{"id":"api_key","label":"API key","type":"text"}]})))

    def test_templates_export_and_static_previews_do_not_evaluate_formulas(self):
        for row in templates():
            spec = template(row["id"])
            rendered = preview(spec)
            self.assertIn("Content preview", rendered)
            self.assertGreater(len(file_bytes(spec)), 100)
        self.assertIn("=B2-C2", preview(template("budget")))
        self.assertIn("spreadsheet application calculates", preview(template("budget")))
        rendered = preview({"format":"docx","title":"<script>bad</script>","body":"<img src=x>"})
        self.assertNotIn("<script>", rendered)
        self.assertNotIn("<img", rendered)

    def test_pdf_ocr_limits_pages_and_labels_transcription(self):
        from reportlab.pdfgen.canvas import Canvas
        from PIL import Image
        pdf = io.BytesIO(); canvas = Canvas(pdf); canvas.showPage(); canvas.showPage(); canvas.save()
        buf = io.BytesIO(); Image.new("RGB", (8,8), "white").save(buf, "PNG")
        received = []
        def renderer(data, pages):
            received.extend(pages)
            for number in pages:
                yield number, buf.getvalue()
        result = ocr_pdf(pdf.getvalue(), [2], renderer=renderer, recognizer=lambda _: ["Recognized line"])
        self.assertEqual(received, [2])
        self.assertEqual(result["pages"], [2])
        self.assertIn("[Page 2 · OCR]", result["text"])
        self.assertIn("verify transcription", result["status"])
        self.assertTrue(result["truncated"])
        for pages in ([0], [3], [1,1], [True], list(range(1,22))):
            with self.assertRaises(DocumentIndexError):
                ocr_pdf(pdf.getvalue(), pages, renderer=renderer)


class PermissionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = WorkspaceStore(Path(self.tmp.name)/"history.db")
        class Keys:
            def __init__(self): self.data = {}
            def set_password(self,s,k,v): self.data[(s,k)] = v
            def get_password(self,s,k): return self.data.get((s,k))
            def delete_password(self,s,k): self.data.pop((s,k),None)
        self.extensions = Extensions(self.store, Keys())
        self.tools = [{"name": "read", "description": "Read data", "inputSchema":{"type":"object","additionalProperties":False}},
                      {"name": "write", "description": "Write data", "inputSchema":{"type":"object","additionalProperties":False}}]
        self.calls = []
        def handler(request):
            payload = json.loads(request.content)
            method = payload["method"]; self.calls.append(method)
            if method == "notifications/initialized": return httpx.Response(202)
            result = {"protocolVersion":"2025-11-25","capabilities":{"tools":{}}} if method == "initialize" else {"tools":self.tools} if method == "tools/list" else {"content":[]}
            return httpx.Response(200,json={"jsonrpc":"2.0","id":payload["id"],"result":result})
        self.transport = httpx.MockTransport(handler)
        self.ident = await self.extensions.add("owner","Selected tools","https://example.test/mcp",transport=self.transport)

    async def asyncTearDown(self):
        self.store.db.close(); self.tmp.cleanup()

    async def test_disabled_tools_never_discovered_or_invoked(self):
        self.extensions.set_tools("owner",self.ident,["read"])
        self.assertEqual([t["name"] for t in self.extensions.descriptions("owner",[self.ident])[0]["tools"]],["read"])
        count = len(self.calls)
        with self.assertRaises(ExtensionError):
            await self.extensions.call("owner",[self.ident],self.ident,"write",{},lambda *_: self.fail("Disabled tool reached review"),self.transport)
        self.assertEqual(len(self.calls),count)
        with self.assertRaises(ExtensionError):
            self.extensions.set_tools("other",self.ident,["read"])

    async def test_refresh_disables_new_or_changed_tools_and_preserves_revocation(self):
        self.extensions.set_tools("owner",self.ident,["read"])
        self.tools.append({"name":"new_tool","description":"New","inputSchema":{"type":"object"}})
        refreshed = await self.extensions.refresh("owner",self.ident,self.transport)
        self.assertEqual([t["name"] for t in refreshed["tools"] if t["enabled"]],["read"])
        self.tools[0] = {**self.tools[0],"description":"Read changed resource"}
        refreshed = await self.extensions.refresh("owner",self.ident,self.transport)
        self.assertFalse(any(t["enabled"] for t in refreshed["tools"]))

    async def test_permission_change_during_review_prevents_call(self):
        def approve(*_):
            self.extensions.set_tools("owner",self.ident,[])
            return True
        with self.assertRaises(ExtensionError):
            await self.extensions.call("owner",[self.ident],self.ident,"write",{},approve,self.transport)
        self.assertNotIn("tools/call",self.calls)

    async def test_failed_oauth_grant_cleanup_never_leaves_a_token_connection(self):
        from mcp_oauth import SERVICE as OAUTH_SERVICE
        backend = self.extensions.backend
        original_set = backend.set_password
        def fail_grant(service, key, value):
            if service == OAUTH_SERVICE:
                raise RuntimeError("Keychain unavailable")
            return original_set(service, key, value)
        grant = {"version": 1, "endpoint": "https://example.test/oauth", "access_token": "private-oauth-token"}
        before = self.extensions.list("owner")
        with patch.object(backend, "set_password", side_effect=fail_grant), patch.object(backend, "delete_password", side_effect=RuntimeError("Keychain delete failed")):
            with self.assertRaisesRegex(ExtensionError, "not saved"):
                await self.extensions.add_oauth("owner", "Failed OAuth", grant["endpoint"], grant, self.transport)
        self.assertEqual(self.extensions.list("owner"), before)
        self.assertNotIn("tools/call", self.calls)


if __name__ == "__main__":
    unittest.main()
