"""Offline integration checks for the optional composer and document workflows."""
import asyncio
import base64
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from attachments import AttachmentError, prepare_batch, prepare_file
from chat import ChatError
from document_structure import apply_operation, validate_operation
from artifacts import ArtifactError
from generation import generation_options
from live_voice import LiveVoiceSession
from response_evaluation import capture_template, evaluate, markdown_report
from site_acceptance import validate_checks, observe_checks
from tests.test_realtime_voice import Socket, Audio, until
from turn_assistance import suggestions
from workflow_router import route_options
from workspace import WorkspaceStore


class TurnAssistanceTests(unittest.TestCase):
    def test_only_new_owner_request_with_explicit_web_grant(self):
        options = generation_options({"mode": "chat", "web": False, "auto_route": True, "smart_web": True})
        routed = route_options("Latest GitHub and Slack news", options)
        self.assertTrue(routed["web"])
        self.assertEqual(routed["_workflow_route"]["suggested_apps"], ["github", "slack"])
        self.assertEqual(routed.get("connector", ""), "")
        self.assertFalse(options["web"])
        for overrides in ({"smart_web": False}, {"auto_route": False}, {"_private_chat": True}):
            self.assertFalse(route_options("News today", {**options, **overrides})["web"])
        self.assertFalse(route_options("News today", options, resumed=True)["web"])
        self.assertFalse(route_options("News today", options, current_request="Rewrite this")["web"])
        for text in ("Price today without browsing", "No web, current price", "Latest, use only my files"):
            self.assertFalse(suggestions(text)["web"])
        self.assertTrue(suggestions("ഇന്നത്തെ കാലാവസ്ഥ")["web"])
        for option in ({"smart_web": 1}, {"repair_attempts": True}, {"repair_attempts": 3}):
            with self.assertRaises((ValueError, ChatError)):
                generation_options(option)

    def test_same_project_recall_only_uses_completed_exchange(self):
        store = WorkspaceStore(":memory:")
        self.addCleanup(store.db.close)
        for who, workspace in [("a", "One"), ("a", "Two"), ("b", "One")]:
            store.save_project(who, workspace, "")
            chat = store.create(who, workspace)
            mid, *_ = store.begin_turn(who, chat, "previous work")
            store.save(who, chat, mid, who + workspace + " result", "complete")
            mid, *_ = store.begin_turn(who, chat, "what else")
            store.save(who, chat, mid, "interrupted data", "stopped")
        chat = store.create("a", "One")
        settings = store.settings("a")
        store.save_settings("a", {**settings, "recall": False})
        self.assertNotIn("aOne result", store.personalization("a", chat, "Continue"))
        store.save_settings("a", {**settings, "recall": True})
        content = store.personalization("a", chat, "Continue")
        self.assertIn("aOne result", content)
        for other in ("aTwo result", "bOne result", "interrupted data"):
            self.assertNotIn(other, content)
        self.assertNotIn("Latest completed exchange", store.personalization("a", chat, "Write a poem"))

    def test_failed_verification_requires_stable_receipt_and_same_test(self):
        from verification_loop import failed_test
        last = {"status":"failed", "stable_source": True, "matches_final_source":True,
                "command":"/bin/zsh -lc 'python -m pytest -q'", "cwd":"/workspace", "exit_code":1,
                "source_after":"a","source_before":"a"}
        proof = {"commands":[last],"status":"completed","source_digest":"a"}
        self.assertEqual(failed_test(proof, "/workspace"), ("python -m pytest -q","/workspace"))
        self.assertIsNone(failed_test(proof, "/workspace", ("npm test","/workspace")))
        for change in ({"exit_code":0},{"command":"pytest && echo ok"},{"source_after":"b"},
                       {"cwd":"/elsewhere"},{"status":"declined"},{"stable_source":False}):
            self.assertIsNone(failed_test({**proof, "commands":[{**last, **change}]}, "/workspace"))

    def test_overlap_and_failed_recording_windows_are_not_double_counted(self):
        from recording_analysis import video_coverage
        def read(a, b):
            return {"state":"read", "start_seconds":a, "end_seconds":b, "frame_times_seconds":[4],
                    "frame_count":1, "audio_returned":False}
        result = video_coverage(12, [read(3, 6), read(1, 5), {"state":"unavailable"}])
        self.assertEqual(result["read_window_seconds"], 5)
        self.assertEqual(result["sampled_frames"], 1)
        self.assertEqual(result["outside_read_windows"], [[0, 1], [6, 12]])

    def test_batch_limits_and_zip_priority(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "repo.zip"
            with zipfile.ZipFile(path, "w") as archive:
                for i in range(130):
                    archive.writestr("src/file%d.py" % i, "source %d" % i)
                archive.writestr("README.md", "Top priority content")
                for ignored in ["../parent.py", ".env.py", "keys/secret.py", "node_modules/m.js", "dist/x.js"]:
                    archive.writestr(ignored, "Sensitive content")
            excerpt = prepare_file(path)["part"]["text"]
            self.assertIn("80 excerpts", excerpt)
            self.assertIn("Top priority content", excerpt)
            self.assertNotIn("Sensitive content", excerpt)
            file = Path(folder) / "notes.txt"
            file.write_text("notes")
            self.assertEqual(len(prepare_batch([file] * 10)), 10)
            with self.assertRaises(AttachmentError):
                prepare_batch([file] * 11)
            with file.open("wb") as out:
                out.truncate(32 * 1024 * 1024 + 1)
            with self.assertRaises(AttachmentError):
                prepare_file(file)

    def test_paired_rubric_and_timings_require_comparable_settings(self):
        rows = [{"id": "check" + str(i), "prompt": "Test", "history": [], "checks": {}, "rubric": ["evidence"]}
                for i in range(20)]
        records = capture_template(rows)
        for entry in records:
            first = entry["surface"] == "april"
            entry.update(model="same", mode="research", elapsed_seconds=1 if first else 2, response="example",
                human_review={"scores": {"evidence": 3 if first else 2}, "verdict": "meets_criteria",
                              "response_sha256": hashlib.sha256(b"example").hexdigest()})
        result = evaluate(rows, records)
        self.assertEqual(result["paired_observations"]["april"]["p95_seconds"], 1)
        self.assertIn("APRIL higher", markdown_report(result))
        records[0]["model"] = "different"
        records[2]["response"] = "unreviewed change"
        paired = evaluate(rows, records)["paired_observations"]
        self.assertEqual(paired["timed_pairs"], 19)
        self.assertIsNone(paired["chatgpt"]["p95_seconds"])
        self.assertEqual(paired["rubrics"]["evidence"]["april_higher"], 18)


class OfficeTests(unittest.TestCase):
    def test_preserves_text_styles_and_rejects_stale_proposals(self):
        from docx import Document
        document = Document()
        cell = document.add_table(rows=1, cols=1).cell(0, 0)
        cell.text = "Before"
        cell.paragraphs[0].runs[0].bold = True
        change = validate_operation("docx", {"operation": "table_cell", "table": 1, "row": 1,
                                             "column": 1, "expected": "Before", "replacement": "After"})
        apply_operation(document, "docx", change)
        saved = io.BytesIO()
        document.save(saved)
        updated = Document(saved).tables[0].cell(0, 0)
        self.assertEqual(updated.text, "After")
        self.assertTrue(updated.paragraphs[0].runs[0].bold)
        with self.assertRaises(ArtifactError):
            apply_operation(document, "docx", change)

    def test_bounded_slide_layout_and_color_scale(self):
        from pptx import Presentation
        from openpyxl import Workbook, load_workbook
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = "Title"
        box = slide.shapes.add_textbox(1000, 1000, 2000, 2000)
        box.text = "Subtitle"
        spec = {"operation": "position_text", "slide": 1, "expected_title": "Title",
                "text": "Subtitle", "box": [5, 20, 80, 40]}
        apply_operation(deck, "pptx", validate_operation("pptx", spec))
        self.assertEqual(box.left, round(deck.slide_width * .05))
        with self.assertRaises(ArtifactError):
            validate_operation("pptx", {**spec, "box": [85, 0, 40, 40]})
        book = Workbook()
        change = validate_operation("xlsx", {"operation": "color_scale", "sheet": "Sheet",
                                    "range": "A1:A2", "low": "FF0000", "high": "00FF00"})
        with self.assertRaises(ArtifactError):
            apply_operation(book, "xlsx", change)
        book.active["A1"], book.active["A2"] = 1, 2
        apply_operation(book, "xlsx", change)
        saved = io.BytesIO()
        book.save(saved)
        self.assertEqual(len(load_workbook(saved).active.conditional_formatting), 1)


class AudioAndSiteTests(unittest.IsolatedAsyncioTestCase):
    async def test_controls_need_a_unique_enabled_match_and_never_click(self):
        checks = validate_checks("https://site.onrender.com", [
            {"path": "/", "text": "Go", "kind": "button"}, {"path": "/", "text": "Info", "kind": "link"},
            {"path": "/", "text": "Name", "kind": "field"}, {"path": "/", "text": "Stop", "kind": "button"}])
        async def run(name, args):
            self.assertIn(name, ("find_controls", "new_tab", "open"))
            return {"url": "https://site.onrender.com/", "tab": 4, "text": "Go Info Name Stop",
                    "controls": [{"tag": "button", "label": "Go"}, {"tag": "a", "label": "Info", "href": "/info"},
                                 {"tag": "input", "label": "Name", "readonly": True, "value": "private value"},
                                 {"tag": "button", "label": "Stop", "ambiguous": True}]}
        receipt = await observe_checks(run, checks, lambda: None)
        self.assertEqual([c["matched"] for c in receipt["checks"]], [True, True, False, False])
        self.assertNotIn("private value", json.dumps(receipt))

    async def test_live_opens_only_after_ack_and_finishes(self):
        socket, device = Socket(), Audio()
        live = LiveVoiceSession("sk-" + "x"*30, "owner", device, connector=lambda *_: socket)
        live._used = True
        task = asyncio.create_task(live.run())
        await until(lambda: socket.sent)
        self.assertEqual(socket.sent[0]["type"], "session.start")
        self.assertFalse(socket.sent[0]["session"]["store"])
        self.assertFalse(device.starts)
        socket.feed({"type": "session.started", "session": socket.sent[0]["session"]})
        await until(lambda: live._ready)
        audio = b"\x01\x00"*240
        live.input_audio(audio)
        await until(lambda: socket.sent[-1]["type"] == "session.input_audio.append")
        live.mute(True)
        await until(lambda: socket.sent[-1]["type"] == "session.input_audio.mute")
        socket.feed({"type": "session.output_audio.delta", "delta": base64.b64encode(audio).decode()})
        await until(lambda: device.played)
        self.assertEqual(device.played[0][0], audio)
        live.stop()
        await until(lambda: socket.sent[-1]["type"] == "session.close")
        socket.feed({"type": "session.closed"})
        await task
        self.assertTrue(live.finalized and device.closed)
        self.assertNotIn("sk-", json.dumps(live.status()))

    async def test_live_mismatched_privacy_never_starts_microphone(self):
        socket, device = Socket(), Audio()
        live = LiveVoiceSession("sk-" + "x"*30, "owner", device, connector=lambda *_: socket)
        socket.feed({"type": "session.started", "session": {**live.configuration["session"], "store": True}})
        await live.run()
        self.assertFalse(device.starts)
        self.assertTrue(live.status()["error"])
