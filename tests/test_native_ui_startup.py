"""Cold start and local workflows on both Mac builds, without owner credentials."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


def probe():
    import threading
    from types import SimpleNamespace
    import webview
    from cocoa_bridge import CocoaTransport
    from native_bridge import UI_METHODS
    from ui_bundle import load_ui

    ready = threading.Event()
    read = threading.Event()

    def state(chat_id, query):
        read.set()
        return {"connected": False, "models": [], "chats": [], "messages": [],
                "capabilities": {}, "busy": False, "current_valid": False}

    def report(stage, line=0):
        if stage in ("ready", "recovered"):
            ready.set()
        return {"value": True}

    host = SimpleNamespace(**{name: lambda *args: None for name in UI_METHODS})
    host.state = state
    host.report_ui_status = report
    transport = CocoaTransport(host)
    window = webview.create_window("APRIL offline startup", html=load_ui(channel=transport.channel),
                                   hidden=True, text_select=True)
    window.events.before_load += transport.attach

    def close():
        ready.wait(20)
        window.destroy()

    webview.start(close, gui="cocoa", debug=False, http_server=False)
    if not (read.is_set() and ready.is_set()):
        raise RuntimeError("No successful WebKit state round trip")
    print("APRIL WebKit state round trip passed")


@unittest.skipUnless(sys.platform == "darwin", "Real WKWebView requires macOS")
class NativeStartupTests(unittest.TestCase):
    def test_native_app_discovery_and_permission_state_without_prompting(self):
        from desktop_tools import AppleAccessibility
        adapter = AppleAccessibility()
        self.assertIsInstance(adapter.trusted(prompt=False), bool)
        apps = adapter.applications()
        self.assertLessEqual(len(apps), 100)
        self.assertFalse(any(app["pid"] == os.getpid() for app in apps))

    def test_initial_state_round_trip_in_cocoa(self):
        result = subprocess.run([sys.executable, "-m", "tests.test_native_ui_startup", "--probe"],
                                cwd=Path(__file__).resolve().parents[1], timeout=45,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("APRIL WebKit state round trip passed", result.stdout)


class DesktopRoundTripTests(unittest.TestCase):
    """Also run on Linux. The Mac jobs use real Quartz to render the saved pages."""

    def test_reopen_94_case_fixture_and_recover_only_missing_observations(self):
        from contextlib import closing
        from desktop_evaluation import combine, desktop_cases, missing_template
        from response_evaluation import read_records
        from response_evaluation_store import ResponseRuns
        from workspace import WorkspaceStore

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "comparison.sqlite"
            store = WorkspaceStore(path)
            with closing(store.db):
                runs = ResponseRuns(store)
                rows, _, empty, _ = combine(runs, "owner", [])
                self.assertEqual((len(rows), empty["missing_text"]), (94, 40))
                checklist = Path(folder) / "missing.jsonl"
                checklist.write_bytes(missing_template(rows, empty))
                records = read_records(checklist)
                self.assertEqual(len(records), 188)
                for row in records:
                    row.update(response="Offline test fixture", model="fixture")
                    if row["mode"] != "text_only":
                        row.update(mode="manual", context_sha256="a" * 64)
                ident = runs.begin("owner", store.create("owner"), rows, {}, records=records, source="imported")
            store = WorkspaceStore(path)
            with closing(store.db):
                runs = ResponseRuns(store)
                self.assertEqual(runs.list("other"), [])
                rows, _, coverage, _ = combine(runs, "owner", [ident])
                self.assertEqual((coverage["matched"], coverage["reviewed"]), (94, 0))
                pending = [json.loads(line) for line in missing_template(rows, coverage).splitlines()]
                expected = {(case["id"], surface) for case in desktop_cases() if not case["live_text"]
                            for surface in ("april", "chatgpt")}
                self.assertEqual(len(pending), 108)
                self.assertEqual({(r["case_id"], r["surface"]) for r in pending}, expected)
                self.assertTrue(all(r["missing_evidence"] == r["required_evidence"] and not r["response"]
                                    for r in pending))

    def test_reopen_project_after_correction_and_continue_without_crossing_accounts(self):
        from workspace import WorkspaceStore
        from desktop_evaluation import desktop_cases
        from contextlib import closing

        prompts = {case["id"]: case["prompt"] for case in desktop_cases()}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.sqlite"
            store = WorkspaceStore(path)
            with closing(store.db):
                for project in ("Cedar", "Birch"):
                    store.save_project("owner", project, "")
                chat = store.create("owner", "Cedar")
                cedar = {"scope_project": "Cedar", "pinned": False, "expires_at": None}
                ident = store.memory_save("owner", "budget", "900 credits", policy=cedar)
                store.memory_save("owner", "supported computers", "Intel plus Apple silicon", policy=cedar)
                store.memory_save("owner", "budget", "1200 credits", policy={**cedar, "scope_project": "Birch"})
                store.memory_save("owner", "budget", "600 credits", ident=ident, expected_revision=1)
                for text in ("Review the Cedar release", "Keep the hardware work for later.", "Continue"):
                    mid, _, _ = store.begin_turn("owner", chat, text)
                    store.save("owner", chat, mid, "Acknowledged.", "complete")

            store = WorkspaceStore(path)
            with closing(store.db):
                query = prompts["memory_reviewed_correction_scope"]
                current = store.memory_context("owner", query, "Cedar")
                self.assertIn("600 credits", current)
                self.assertIn("Intel plus Apple silicon", current)
                self.assertNotIn("900 credits", current)
                self.assertNotIn("1200 credits", current)
                self.assertIn("1200 credits", store.memory_context("owner", "budget", "Birch"))
                self.assertEqual(store.memory_context("other", query, "Cedar"), "")
                self.assertEqual([e["content"] for e in store.memory_timeline("owner", ident)["events"]],
                                 ["600 credits", "900 credits"])
                mid, prompt, _ = store.begin_turn("owner", chat, "How far are we?",
                                                  model={"slug": "example", "_focused": True})
                self.assertIn("Review the Cedar release", str(prompt))
                self.assertIn("Keep the hardware work for later.", str(prompt))
                store.save("owner", chat, mid, "Offline test only", "complete")
                fresh = store.create("owner", "Cedar")
                _, clean, _ = store.begin_turn("owner", fresh, "How far are we?")
                self.assertNotIn("Review the Cedar release", str(clean))

    def test_workspace_snapshot_edit_conflict_and_reviewed_rollback(self):
        from contextlib import closing
        from chat import ChatError
        from code_workspace import CodingWorkspace
        from workspace import WorkspaceStore
        from workspace_files import snapshot_folder

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "project"
            root.mkdir()
            source = root / "notes.md"
            source.write_text("Original")
            (root / "credentials.json").write_text("{}")
            (root / "shortcut.md").symlink_to(source)
            self.assertEqual(snapshot_folder(root)["files"], {"notes.md": "Original"})
            store = WorkspaceStore(":memory:")
            with closing(store.db):
                editor = CodingWorkspace(store, Path(folder) / "state")
                editor.enable("owner", root, lambda review: True)
                opened = editor.read("owner", source.name)
                with self.assertRaises(ChatError):
                    editor.read("other", source.name)
                changed = editor.save("owner", source.name, "Updated", opened["sha256"])
                self.assertEqual(source.read_text(), "Updated")
                with self.assertRaises(ChatError):
                    editor.save("owner", source.name, "Stale", opened["sha256"])
                checkpoint = changed["checkpoint"]
                self.assertTrue(editor.rollback("owner", checkpoint, lambda review: False)["cancelled"])
                self.assertEqual(source.read_text(), "Updated")
                self.assertEqual(editor.rollback("owner", checkpoint, lambda review: True)["restored"], 1)
                self.assertEqual(source.read_text(), "Original")

    def test_kolkata_reminder_reopens_at_the_same_instant(self):
        from contextlib import closing
        from datetime import datetime
        from unittest.mock import patch
        from desktop_evaluation import desktop_cases
        from workspace import WorkspaceStore

        case = next(c for c in desktop_cases() if c["id"] == "schedule_explicit_time_zone")
        self.assertIn("tomorrow at 09:00 Asia/Kolkata", case["prompt"])
        now = datetime.fromisoformat("2026-12-31T12:00:00+00:00").timestamp()
        with tempfile.TemporaryDirectory() as folder, patch("workspace.time.time", return_value=now):
            path = Path(folder) / "reminder.sqlite"
            store = WorkspaceStore(path)
            with closing(store.db):
                ident = store.add_reminder("owner", "Review the Cedar brief", "2027-01-01T09:00:00+05:30")
            store = WorkspaceStore(path)
            with closing(store.db):
                self.assertEqual(store.reminders("other"), [])
                saved, = store.reminders("owner")
                self.assertEqual(saved["id"], ident)
                self.assertEqual(saved["repeat_days"], 0)
                self.assertEqual(saved["due"], datetime.fromisoformat("2027-01-01T03:30:00+00:00").timestamp())
                store.finish_reminder("owner", ident, delete=True)
                self.assertEqual(store.reminders("owner"), [])

    def test_save_reopen_editable_office_files_and_render_both_pdf_pages(self):
        from artifact_export_audit import inspect_export
        from artifact_review import _rasterize, availability
        from artifacts import validate, file_bytes, write_selected
        from docx import Document
        from openpyxl import load_workbook
        from pptx import Presentation
        from PIL import Image

        rows = [["Team", "Spend"], ["Design", 1200], ["Engineering", 3400], ["Operations", 900]]
        specs = {
            "xlsx": {"sheets": [
                {"name": "Costs", "rows": rows, "chart": {"type": "bar", "category_column": 1, "value_column": 2}},
                {"name": "Totals", "rows": [["Label", "Value"], ["=literal", {"formula": "=SUM(Costs!B2:B4)"}]]}]},
            "docx": {"body": "Release on Monday.", "blocks": [{"type": "table", "headers": rows[0], "rows": rows[1:]}]},
            "pptx": {"slides": [{"title": name, "bullets": [str(amount)]} for name, amount in rows[1:]]},
            "pdf": {"blocks": [{"type": "paragraph", "text": "First page"}, {"type": "page_break"},
                               {"type": "paragraph", "text": "Second page"}]},
        }
        with tempfile.TemporaryDirectory() as folder:
            for fmt, fields in specs.items():
                with self.subTest(format=fmt):
                    spec = validate({"format": fmt, "title": "Cedar", **fields})
                    data = file_bytes(spec)
                    path = Path(folder) / ("Cedar." + fmt)
                    write_selected(path, data)
                    inspection = inspect_export(spec, path.read_bytes())
                    self.assertEqual(inspection["sha256"], hashlib.sha256(data).hexdigest())
                    if fmt == "xlsx":
                        book = load_workbook(path)
                        try:
                            self.assertEqual(sum(cell.value for cell in book["Costs"]["B"][1:]), 5500)
                            self.assertEqual(book["Totals"]["A2"].data_type, "s")
                            self.assertEqual(book["Totals"]["B2"].value, "=SUM(Costs!B2:B4)")
                            self.assertEqual(len(book["Costs"]._charts), 1)
                        finally:
                            book.close()
                    elif fmt == "pptx":
                        deck = Presentation(path)
                        self.assertEqual(len(deck.slides), 3)
                        self.assertTrue(any(shape.has_text_frame and shape.text == "Engineering"
                                            for shape in deck.slides[1].shapes))
                    elif fmt == "docx":
                        doc = Document(path)
                        self.assertEqual(doc.tables[0].cell(2, 1).text, "3400")
                        doc.paragraphs[1].text = "Release on Tuesday."
                        edited = Path(folder) / "Edited.docx"
                        doc.save(edited)
                        self.assertEqual(Document(edited).tables[0].cell(2, 1).text, "3400")
                        self.assertEqual(Document(path).paragraphs[1].text, "Release on Monday.")
                    else:
                        self.assertEqual(len(inspection["inventory"]), 2)
                        if sys.platform == "darwin" or availability()["pdf"]:
                            pages = list(_rasterize(path.read_bytes(), [1, 2]))
                            self.assertEqual([n for n, _ in pages], [1, 2])
                            for _, raw in pages:
                                with Image.open(io.BytesIO(raw)) as page:
                                    low, high = page.convert("L").getextrema()
                                    self.assertGreater(high - low, 100)


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        probe()
    else:
        unittest.main()
