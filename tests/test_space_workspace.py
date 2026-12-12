"""Durable local item edits, source revision semantics and native export boundaries."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from artifacts import file_bytes
from chat import ChatError
from space_workspace import SpaceWorkspace, import_artifact, validate_content
from workspace import WorkspaceStore
from tests import test_capability_integration as integration


WORKBOOK = {"format": "xlsx", "title": "Budget", "sheets": [{"name": "Data", "rows": [
    ["Item", "Cost", "Total"], ["Services", 25, {"formula": "=B2*2"}], ["=literal", 4, {"formula": "=SUM(B2:B3)"}]]}]}
DECK = {"format": "pptx", "title": "Review", "slides": [
    {"title": "Review", "layout": "title", "subtitle": "Evidence and decisions"},
    {"title": "Outcomes", "layout": "two_column", "left": ["Completed"], "right": ["Needs evidence"], "notes": "Explain the uncertainty."}]}


class SpaceStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "workspace.sqlite3"
        self.store = WorkspaceStore(self.path)
        for name in ("Work", "Other"):
            self.store.save_project("alice", name, "")
        self.chat = self.store.create("alice", "Work")
        self.other_chat = self.store.create("alice", "Work")
        self.space = SpaceWorkspace(self.store)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def page(self, title="Plan", body="First version", **kwargs):
        return self.space.save("alice", self.chat, "page", title, {"body": body}, **kwargs)

    def test_review_thread_stays_bound_to_saved_version_and_owner(self):
        from space_reviews import compare, threads
        item = self.page()
        ident = item["id"]
        note, = threads(self.space, "alice", ident, 1, {"text": "Please clarify."})
        self.assertTrue(note["matches_current"])
        self.page(body="Updated version", ident=ident, expected_revision=1)
        view = compare(self.space, "alice", ident, 2, 1)
        self.assertIn("-First version", view["diff"])
        self.assertIn("+Updated version", view["diff"])
        self.assertNotIn("Please clarify", view["diff"])
        key = {"id": note["id"], "version": 1}
        for who, rev in (("bob", 2), ("alice", 1)):
            with self.assertRaises(ChatError):
                threads(self.space, who, ident, rev, {**key, "text": "stale"})
        updated, = threads(self.space, "alice", ident, 2, {**key, "text": "Done"})
        self.assertFalse(updated["matches_current"])
        self.assertEqual(updated["messages"][1]["revision"], 2)
        with self.assertRaises(ChatError):
            threads(self.space, "alice", ident, 2, {**key, "resolved": True})
        closed, = threads(self.space, "alice", ident, 2, {**key, "version": 2, "resolved": True})
        self.assertTrue(closed["resolved"])

    def test_owner_project_and_ungrouped_scopes_are_independent(self):
        item = self.page()
        self.assertEqual(self.space.list("alice", self.other_chat)["items"][0]["id"], item["id"])
        other = self.store.create("alice", "Other")
        self.assertEqual(self.space.list("alice", other)["items"], [])
        with self.assertRaises(ChatError): self.space.list("bob", self.chat)
        with self.assertRaises(ChatError): self.space.get("bob", item["id"])
        loose, second = self.store.create("alice"), self.store.create("alice")
        self.space.save("alice", loose, "page", "Ungrouped", {"body": "Private to this chat"})
        self.assertEqual(len(self.space.list("alice", second)["items"]), 1)
        self.assertEqual(len(self.space.list("alice", loose)["items"]), 1)

    def test_content_search_uses_saved_values_with_unicode_and_project_scope(self):
        plan = self.page("Plan", "The STRAẞE and Malayalam മലയാളം")
        other = self.store.create("alice", "Other")
        self.space.save("alice", other, "page", "Secret", {"body": "STRAẞE"})
        result = self.space.list("alice", self.chat, "strasse")["items"]
        self.assertEqual([(row["id"], row["matched_in"]) for row in result], [(plan["id"], "content")])
        self.assertNotIn("payload", result[0])
        self.assertEqual(self.space.list("alice", self.chat, "മലയാളം")["items"][0]["id"], plan["id"])
        self.assertEqual(self.space.list("alice", self.chat, "body")["items"], [])
        with self.assertRaises(ChatError):
            self.space.list("bob", self.chat, "strasse")

    def test_revision_conflict_restore_and_reopen_preserve_history(self):
        first = self.page()
        second = self.page(body="Second version", ident=first["id"], expected_revision=1)
        self.assertEqual(self.page(body="Second version", ident=first["id"], expected_revision=2)["revision"], 2)
        with self.assertRaises(ChatError): self.page(body="Stale", ident=first["id"], expected_revision=1)
        restored = self.space.restore("alice", first["id"], 1, 2)
        self.assertEqual((restored["revision"], restored["content"]["body"]), (3, "First version"))
        old = self.store.db.execute("SELECT payload FROM space_revisions WHERE item_id=? AND revision=2", (first["id"],)).fetchone()[0]
        self.assertEqual(json.loads(old)["body"], "Second version")
        self.assertEqual(self.space.restore("alice", first["id"], 3, 3)["revision"], 3)
        self.store.db.close(); self.store = WorkspaceStore(self.path); self.space = SpaceWorkspace(self.store)
        self.assertEqual(self.space.get("alice", first["id"])["revision"], 3)
        self.assertEqual(len(self.space.history("alice", first["id"])), 3)

    def test_source_changes_require_explicit_snapshot_refresh_and_restore_exactly(self):
        source = self.page("Source", "One")
        linked = self.page("Decision", "Use one", references=[{"kind": "item", "id": source["id"]}])
        self.page("Source", "Two", ident=source["id"], expected_revision=1)
        updated = self.page("Decision", "Still uses one", ident=linked["id"], expected_revision=1,
                            references=[{"kind": "item", "id": source["id"]}])
        self.assertEqual(updated["references"][0]["revision"], 1)
        checked = self.space.check_sources("alice", linked["id"])
        self.assertEqual(checked["sources"][0]["status"], "changed")
        self.assertIn("No remote provider", checked["note"])
        refreshed = self.space.refresh_sources("alice", linked["id"], 2)
        self.assertEqual((refreshed["revision"], refreshed["references"][0]["revision"]), (3, 2))
        self.assertEqual(refreshed["content"]["body"], "Still uses one")
        self.assertEqual(self.space.check_sources("alice", linked["id"])["sources"][0]["status"], "unchanged")
        restored = self.space.restore("alice", linked["id"], 2, 3)
        self.assertEqual((restored["revision"], restored["references"][0]["revision"]), (4, 1))
        saved = self.store.db.execute("SELECT refs FROM space_revisions WHERE item_id=? AND revision=3", (linked["id"],)).fetchone()[0]
        self.assertEqual(json.loads(saved)[0]["revision"], 2)

    def test_draft_and_file_sources_are_local_explicit_and_project_bound(self):
        draft = self.store.draft_save("alice", self.other_chat, "Notes", "Read these local notes.")
        file_id = self.store.library_add("alice", [{"name": "notes.txt", "size": 12,
            "part": {"type": "input_text", "text": "Local source"}, "index": {"text": "Local source", "status": "Indexed"}}])[0]
        with self.assertRaises(ChatError): self.page(references=[{"kind": "file", "id": file_id}])
        self.store.project_file_link("alice", "Work", file_id)
        with patch("httpx.Client", side_effect=AssertionError("No provider access")):
            item = self.page(references=[{"kind": "draft", "id": draft["id"]}, {"kind": "file", "id": file_id}])
            self.assertEqual(len(self.space.source_options("alice", self.chat)), 3)
            prompt = self.space.revision_prompt("alice", item["id"], 1, "Revise using the linked notes.")["prompt"]
        self.assertIn("Local source", prompt); self.assertIn("Read these local notes", prompt)
        self.assertIn("untrusted data", prompt)
        self.assertIn("no connected provider was queried", prompt)
        self.store.project_file_link("alice", "Work", file_id, False)
        self.assertEqual(self.space.check_sources("alice", item["id"])["sources"][1]["status"], "unavailable")
        with self.assertRaises(ChatError): self.space.refresh_sources("alice", item["id"], 1)
        self.assertEqual(self.space.get("alice", item["id"])["revision"], 1)

    def test_relationships_reject_self_duplicates_other_accounts_and_projects(self):
        source = self.page()
        for refs in ([{"kind": "item", "id": source["id"]}] * 2,
                     [{"kind": "provider", "id": "https://example.com"}], [{"kind": "item", "id": source["id"], "revision": 1}]):
            with self.subTest(refs=refs), self.assertRaises(ChatError): self.page(references=refs)
        with self.assertRaises(ChatError): self.page(ident=source["id"], expected_revision=1, references=[{"kind": "item", "id": source["id"]}])
        foreign = self.store.create("bob")
        foreign_item = self.space.save("bob", foreign, "page", "Private", {"body": "Private"})
        with self.assertRaises(ChatError): self.page(references=[{"kind": "item", "id": foreign_item["id"]}])
        other = self.store.create("alice", "Other")
        other_item = self.space.save("alice", other, "page", "Other", {"body": "Other project"})
        with self.assertRaises(ChatError): self.page(references=[{"kind": "item", "id": other_item["id"]}])
        self.store.set_project("alice", self.chat, "Other")
        self.assertEqual(self.space.list("alice", self.other_chat)["items"][0]["id"], source["id"])
        self.assertEqual(self.space.get("alice", source["id"])["project"], "Work")
        with self.assertRaises(ChatError): self.space.save("alice", self.chat, "page", "Plan", {"body": "Cannot silently move"}, source["id"], 1)
        edited = self.space.save("alice", self.other_chat, "page", "Plan", {"body": "Edited within the saved project"}, source["id"], 1)
        self.assertEqual(edited["project"], "Work")
        self.assertEqual(edited["chat_id"], self.chat)

    def test_content_limits_reject_transient_images_unknown_fields_and_unsafe_formulas(self):
        cases = [("page", {"body": "x", "script": "alert(1)"}), ("page", {"body": "x" * 120001}),
                 ("workbook", {"format": "xlsx", "title": "X", "rows": [[{"formula": '=WEBSERVICE("https://example.com")'}]]}),
                 ("presentation", {"format": "pptx", "slides": [{"title": "Image", "layout": "image", "attachment": 0}]}),
                 ("workbook", {"rows": [[0] * 100] * 201})]
        for kind, content in cases:
            with self.subTest(kind=kind), self.assertRaises(ChatError): validate_content(kind, "Test", content)
        for kind in ([], None, "executable"):
            with self.assertRaises(ChatError): validate_content(kind, "Test", {"body": "x"})
        with self.assertRaises(ChatError): self.page(expected_revision=False)
        with patch("space_workspace.MAX_STORAGE", 1), self.assertRaises(ChatError): self.page()
        self.assertEqual(self.space.list("alice", self.chat)["items"], [])

    def test_real_office_exports_preserve_editable_values_notes_and_literal_strings(self):
        from openpyxl import load_workbook
        from pptx import Presentation
        book = self.space.save("alice", self.chat, "workbook", "Budget", WORKBOOK)
        saved = load_workbook(io.BytesIO(file_bytes(self.space.artifact("alice", book["id"], 1, "xlsx"))), data_only=False)
        self.assertEqual(saved["Data"]["C2"].value, "=B2*2")
        self.assertEqual(saved["Data"]["A3"].data_type, "s")
        self.assertEqual(saved["Data"]["A3"].value, "=literal")
        deck = self.space.save("alice", self.chat, "presentation", "Review", DECK)
        slides = Presentation(io.BytesIO(file_bytes(self.space.artifact("alice", deck["id"], 1, "pptx"))))
        self.assertEqual(len(slides.slides), 2)
        self.assertIn("Explain the uncertainty.", slides.slides[1].notes_slide.notes_text_frame.text)
        with self.assertRaises(ChatError): self.space.artifact("alice", book["id"], 0, "xlsx")
        with self.assertRaises(ChatError): self.space.artifact("alice", deck["id"], 1, "pdf")

    def test_image_backed_space_revision_retains_raster_copies_without_prompt_leaks(self):
        from PIL import Image
        import base64
        from docx import Document
        from pptx import Presentation
        source=io.BytesIO()
        Image.new("RGB",(32,16),(20,90,140)).save(source,format="PNG")
        raw=source.getvalue()
        images=[{"name":"photo.png","size":len(raw),"part":{"type":"input_image","image_url":"data:image/png;base64,"+base64.b64encode(raw).decode()}}]
        doc=import_artifact({"format":"docx","title":"Illustrated","blocks":[{"type":"paragraph","text":"Text"},{"type":"image","attachment":0,"caption":"Photo"}]},images)
        saved=self.space.save("alice",self.chat,doc["kind"],doc["title"],doc["content"])
        spec=self.space.artifact("alice",saved["id"],1,"docx")
        self.assertEqual(len(Document(io.BytesIO(file_bytes(spec,self.space.artifact_assets("alice",saved["id"],1)))).inline_shapes),1)
        with self.assertRaises(ChatError): self.space.artifact("alice",saved["id"],1,"md")
        with self.assertRaises(ChatError): self.space.revision_prompt("alice",saved["id"],1,"Revise")
        deck=import_artifact({"format":"pptx","title":"Deck","slides":[{"title":"Photo","layout":"image","attachment":0}]},images)
        result=self.space.save("alice",self.chat,deck["kind"],deck["title"],deck["content"])
        exported=Presentation(io.BytesIO(file_bytes(self.space.artifact("alice",result["id"],1,"pptx"),self.space.artifact_assets("alice",result["id"],1))))
        self.assertTrue(any(shape.shape_type==13 for shape in exported.slides[0].shapes))
        dependent=self.space.save("alice",self.chat,"page","Related",{"body":"Local notes"},references=[{"kind":"item","id":saved["id"]}])
        prompt=self.space.revision_prompt("alice",dependent["id"],1,"Review")
        self.assertNotIn("base64,",prompt["prompt"])
        with self.assertRaises(ChatError):
            validate_content("presentation",deck["title"],{**deck["content"],"assets":["https://example.com/image.png"]})

    def test_response_import_preserves_structured_text_and_rejects_image_loss(self):
        page = import_artifact({"format": "docx", "title": "Decision", "blocks": [
            {"type": "heading", "level": 2, "text": "Evidence"}, {"type": "paragraph", "text": "Exact paragraph."},
            {"type": "bullets", "items": ["First", "Second"]}, {"type": "table", "headers": ["Name", "Value"], "rows": [["A|B", 3]]}]})
        self.assertEqual(page["kind"], "page")
        self.assertIn("## Evidence", page["content"]["body"])
        self.assertIn("Exact paragraph.", page["content"]["body"])
        self.assertIn("A\\|B", page["content"]["body"])
        with self.assertRaises(ChatError): import_artifact({"format": "docx", "title": "Image", "blocks": [{"type": "image", "attachment": 0}]})
        with self.assertRaises(ChatError): import_artifact({"format": [], "body": "x"})

    def test_origin_chat_deletion_preserves_items_revisions_and_reference_snapshots(self):
        source = self.page()
        draft = self.store.draft_save("alice", self.chat, "Notes", "Local source notes")
        dependent = self.space.save("alice", self.other_chat, "page", "Related", {"body": "A reference"}, references=[{"kind": "item", "id": source["id"]}, {"kind": "draft", "id": draft["id"]}])
        self.store.delete("alice", self.chat)
        self.assertIsNone(self.space.get("alice", source["id"])["chat_id"])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM space_revisions WHERE item_id=?", (source["id"],)).fetchone()[0], 1)
        self.assertEqual(len(self.space.list("alice", self.other_chat)["items"]), 2)
        statuses = self.space.check_sources("alice", dependent["id"])["sources"]
        self.assertEqual([ref["status"] for ref in statuses], ["unchanged", "unavailable"])
        self.assertEqual(statuses[1]["revision"], 1)
        with self.assertRaises(ChatError): self.space.revision_prompt("alice", source["id"], 1, "Revise")
        prompt = self.space.revision_prompt("alice", source["id"], 1, "Revise", self.other_chat)
        self.assertEqual(prompt["chat_id"], self.other_chat)
        edited = self.space.save("alice", self.other_chat, "page", "Plan", {"body": "Continued work"}, source["id"], 1)
        self.assertIsNone(edited["chat_id"])
        self.assertEqual(self.space.restore("alice", source["id"], 1, 2)["revision"], 3)
        self.assertEqual(self.space.refresh_sources("alice", source["id"], 3, self.other_chat)["revision"], 3)

    def test_personal_space_survives_its_only_origin_chat_and_remains_owner_scoped(self):
        origin = self.store.create("alice")
        item = self.space.save("alice", origin, "page", "Personal note", {"body": "Keep this"})
        self.store.delete("alice", origin)
        another = self.store.create("alice")
        self.assertEqual(self.space.list("alice", another)["items"][0]["id"], item["id"])
        bob = self.store.create("bob")
        self.assertEqual(self.space.list("bob", bob)["items"], [])
        with self.assertRaises(ChatError): self.space.revision_prompt("alice", item["id"], 1, "Revise", self.other_chat)


class SpaceBridgeTests(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown

    def saved(self):
        return self.bridge.space_save(self.chat, "page", "Plan", {"body": "Local page"})["value"]

    def test_temporary_and_other_accounts_cannot_read_or_persist_items(self):
        saved = self.saved()
        temporary = self.bridge.new_chat(True)["value"]
        self.assertIn("error", self.bridge.space_save(temporary, "page", "Temporary", {"body": "Do not persist"}))
        self.bridge.owner = "other"
        for result in (self.bridge.space_get(saved["id"]), self.bridge.space_history(saved["id"]), self.bridge.space_list(self.chat)):
            self.assertIn("error", result)

    def test_image_import_is_bound_to_exact_completed_response_and_selected_user_image(self):
        from PIL import Image
        import base64
        buf=io.BytesIO();Image.new("RGB",(20,20)).save(buf,format="PNG")
        raw=buf.getvalue();asset={"name":"photo.png","size":len(raw),"part":{"type":"input_image","image_url":"data:image/png;base64,"+base64.b64encode(raw).decode()}}
        spec={"format":"docx","title":"Photo","blocks":[{"type":"image","attachment":0,"caption":"Selected"}]}
        mid,_,_=self.bridge.store.begin_turn("owner",self.chat,"Illustrate",files=[asset])
        self.bridge.store.save("owner",self.chat,mid,"\x60\x60\x60april-artifact\n"+json.dumps(spec)+"\n\x60\x60\x60","complete")
        imported=self.bridge.space_import_artifact(spec,self.chat,mid)
        self.assertIn("assets",imported["value"]["content"])
        self.assertIn("error",self.bridge.space_import_artifact({**spec,"title":"Different"},self.chat,mid))
        self.assertIn("error",self.bridge.space_import_artifact(spec,self.chat,mid+1))
        self.bridge.owner="other"
        self.assertIn("error",self.bridge.space_import_artifact(spec,self.chat,mid))

    def test_native_export_is_cancelable_and_checks_revision_after_destination_choice(self):
        saved = self.saved()
        with patch.object(self.bridge, "_pick", return_value=None), patch.object(self.bridge, "_save_bytes") as write:
            self.assertFalse(self.bridge.space_export(saved["id"], 1, "md")["value"]); write.assert_not_called()
        def changed(*args, **kwargs):
            self.bridge.space_workspace.save("owner", self.chat, "page", "Plan", {"body": "Updated"}, saved["id"], 1)
            return Path(self.temp.name) / "plan.md"
        with patch.object(self.bridge, "_pick", side_effect=changed), patch.object(self.bridge, "_save_bytes") as write:
            result = self.bridge.space_export(saved["id"], 1, "md")
            self.assertIn("changed", result["error"]); write.assert_not_called()

    def test_native_export_rechecks_owner_and_writes_only_chosen_destination(self):
        saved = self.saved(); target = Path(self.temp.name) / "selected"
        with patch.object(self.bridge, "_pick", return_value=target):
            self.assertTrue(self.bridge.space_export(saved["id"], 1, "md")["value"])
        self.assertEqual(target.with_suffix(".md").read_text(), "Local page")
        def changed(*args, **kwargs): self.bridge.owner = "different"; return target
        with patch.object(self.bridge, "_pick", side_effect=changed), patch.object(self.bridge, "_save_bytes") as write:
            self.assertIn("account changed", self.bridge.space_export(saved["id"], 1, "md")["error"]); write.assert_not_called()

    def test_preview_and_revision_preparation_do_not_send_or_mutate_chat_materials(self):
        saved = self.saved(); before = self.bridge.store.messages("owner", self.chat)
        self.bridge.pending_files = [{"name": "keep.txt", "part": {"type": "input_text", "text": "keep"}, "size": 4}]
        with patch("app.chat_with_tools", side_effect=AssertionError("No model request")), patch("httpx.Client", side_effect=AssertionError("No provider request")):
            preview = self.bridge.space_preview("page", "Test", {"body": "<script>bad()</script>\n\n**Visible**"})["value"]["html"]
            request = self.bridge.space_revision_prompt(saved["id"], 1, "Clarify the next step.")["value"]
        self.assertNotIn("<script>", preview); self.assertIn("<strong>Visible</strong>", preview)
        self.assertIn("Clarify the next step", request["prompt"])
        self.assertEqual(self.bridge.store.messages("owner", self.chat), before)
        self.assertEqual(self.bridge.pending_files[0]["name"], "keep.txt")
        self.assertEqual(self.bridge.space_get(saved["id"])["value"]["revision"], 1)


if __name__ == "__main__": unittest.main()
