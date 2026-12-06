import io
import tempfile
import unittest
from pathlib import Path

from attachments import prepare_file
from chat import ChatError
from document_index import extract_text
from semantic_recall import rerank_recall, cosine
from workspace import WorkspaceStore


class DocumentKnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.store = WorkspaceStore(self.path / "history.db")

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_durable_revisions_conflicts_and_account_scope(self):
        chat = self.store.create("a")
        draft = self.store.draft_save("a", chat, "Plan", "First")
        updated = self.store.draft_save("a", chat, "Plan", "Second", draft["id"], 1)
        with self.assertRaises(ChatError):
            self.store.draft_save("a", chat, "Plan", "Stale overwrite", draft["id"], 1)
        with self.assertRaises(ChatError):
            self.store.draft_get("b", draft["id"])
        restored = self.store.draft_restore("a", draft["id"], 1, 2)
        self.assertEqual((restored["revision"], restored["body"]), (3, "First"))
        self.assertEqual(self.store.draft_revision("a", draft["id"], 2)["body"], "Second")
        self.store.db.close()
        self.store = WorkspaceStore(self.path / "history.db")
        self.assertEqual(self.store.draft_get("a", draft["id"])["revision"], 3)
        self.assertEqual(len(self.store.draft_history("a", draft["id"])), 3)
        self.store.delete("a", chat)
        self.assertEqual(self.store.draft_list("a"), [])

    def test_project_pdf_retrieval_is_opt_in_and_scoped(self):
        from reportlab.pdfgen.canvas import Canvas
        path = self.path / "source.pdf"
        canvas = Canvas(str(path))
        canvas.drawString(40, 750, "Quartz production budget is 4200 units.")
        canvas.save()
        file_id = self.store.library_add("a", [prepare_file(path)])[0]
        self.assertEqual(self.store.library_search("a", "quartz budget")[0]["id"], file_id)
        self.assertEqual(self.store.library_search("b", "quartz"), [])
        self.store.save_project("a", "Work", "")
        self.store.save_project("a", "Other", "")
        self.store.project_file_link("a", "Work", file_id)
        chat = self.store.create("a", "Work")
        self.assertNotIn("4200", self.store.personalization("a", chat, "quartz"))
        self.store.set_project_retrieval("a", "Work", True)
        self.assertIn("4200", self.store.personalization("a", chat, "quartz"))
        other = self.store.create("a", "Other")
        self.assertNotIn("4200", self.store.personalization("a", other, "quartz"))
        self.store.project_file_link("a", "Work", file_id, False)
        self.assertNotIn("4200", self.store.personalization("a", chat, "quartz"))

    def test_office_text_extraction_and_assistant_provenance(self):
        from docx import Document
        from openpyxl import Workbook
        from pptx import Presentation
        doc = Document(); doc.add_paragraph("Phoenix rollout confirmed")
        buf = io.BytesIO(); doc.save(buf)
        self.assertIn("Phoenix", extract_text(buf.getvalue(), ".docx")["text"])
        book = Workbook(); book.active.append(["Region", "Revenue"]); book.active.append(["South", 42])
        buf = io.BytesIO(); book.save(buf)
        self.assertIn("South", extract_text(buf.getvalue(), ".xlsx")["text"])
        deck = Presentation(); slide = deck.slides.add_slide(deck.slide_layouts[1]); slide.shapes.title.text = "Mercury roadmap"
        buf = io.BytesIO(); deck.save(buf)
        self.assertIn("Mercury", extract_text(buf.getvalue(), ".pptx")["text"])
        old = self.store.create("a")
        mid, _, _ = self.store.begin_turn("a", old, "What happened?")
        self.store.save("a", old, mid, "Phoenix rollout confirmed", "complete")
        self.store.save_settings("a", {"instructions":"", "memory":"", "recall":True, "theme":"system"})
        context = self.store.personalization("a", self.store.create("a"), "Phoenix rollout")
        self.assertIn("Phoenix rollout confirmed", context)
        self.assertIn("assistant message", context)
        self.assertIn("unverified historical claims", context)

    def test_semantic_paraphrase_reranking_and_fallback(self):
        rows = [{"title":"Shipping · user message 1", "body":"Your parcel will arrive next Friday."},
                {"title":"Weather · user message 2", "body":"Tomorrow is sunny."}]
        vectors = {"When is my delivery due?": [1., 0.], rows[0]["body"]: [.99, .01], rows[1]["body"]: [0., 1.]}
        result = rerank_recall("When is my delivery due?", rows, [], embedder=vectors.get)
        self.assertEqual(result["mode"], "semantic")
        self.assertIn("parcel", result["matches"][0][1])
        self.assertEqual(cosine([0], [0]), None)
        fallback = rerank_recall("query", rows, [("Source", "exact keyword")], embedder=lambda _:None)
        self.assertEqual(fallback["mode"], "keyword")
        self.assertEqual(fallback["matches"], [("Source", "exact keyword")])
        self.assertEqual(fallback["reason"], "Keyword recall; no usable local sentence similarities.")


if __name__ == "__main__":
    unittest.main()
