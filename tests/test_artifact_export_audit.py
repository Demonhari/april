import hashlib
import io
import unittest
from unittest.mock import patch

from artifact_design import quality_warnings
from artifact_export_audit import inspect_export
from artifact_preview import template, templates
from artifact_quality import clear_owner, next_review, start_review
from artifacts import ArtifactError, file_bytes, validate


class ExportAuditTests(unittest.TestCase):
    def test_malayalam_pdf_preserves_mixed_text_or_reports_missing_font(self):
        from pypdf import PdfReader
        from artifact_render import _MALAYALAM_FONTS
        from pathlib import Path
        spec = validate({"format": "pdf", "title": "Project", "body": "മലയാളം <report> & 800",
                         "design": {"header": "Review മലയാളം"}})
        with patch("artifact_render._MALAYALAM_FONTS", ()):
            with self.assertRaisesRegex(ArtifactError, "Malayalam"):
                file_bytes(spec)
        if any(Path(path).is_file() for path in _MALAYALAM_FONTS):
            raw = file_bytes(spec)
            text = PdfReader(io.BytesIO(raw)).pages[0].extract_text()
            self.assertNotIn("\x00", text)
            self.assertIn("<report> & 800", text)
            self.assertTrue(any("\u0d00" <= char <= "\u0d7f" for char in text))

    def test_pdf_review_flags_missing_glyphs_returned_as_nul(self):
        spec = validate({"format": "pdf", "title": "Report", "body": "Visible text"})
        with patch("pypdf.PageObject.extract_text", return_value="Report\n\x00"):
            self.assertIn("replacement glyph", inspect_export(spec, file_bytes(spec))["warnings"][0]["check"])

    def test_real_templates_preserve_native_structure(self):
        for row in templates():
            spec = validate(template(row["id"]))
            if spec["format"] not in {"docx", "xlsx", "pptx", "pdf"}:
                continue
            with self.subTest(template=row["id"]):
                raw = file_bytes(spec)
                result = inspect_export(spec, raw)
                self.assertEqual(result["sha256"], hashlib.sha256(raw).hexdigest())
                self.assertTrue(result["inventory"])
                self.assertTrue(result["checks"])
                self.assertIn("do not establish visual quality", result["note"])

    def test_workbook_literal_strings_formulas_missing_cells_and_precision_are_inspected(self):
        spec = validate({"format": "xlsx", "title": "Audit", "rows": [["Item", "Value"], ["=SUM(1,2)", 2], [None, None],
            ["Total", {"formula": "=SUM(B2:B3)"}], ["Long identifier", 9007199254740993]]})
        result = inspect_export(spec, file_bytes(spec))
        self.assertEqual(result["inventory"][0]["formula_cells"], 1)
        warnings = " ".join(row["check"] for row in result["warnings"])
        self.assertIn("not calculated", warnings)
        self.assertIn("integer precision", warnings)
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(file_bytes(spec)))
        book.active["A2"] = "=SUM(1,2)"  # Incorrectly promote a literal into a formula.
        changed = io.BytesIO(); book.save(changed); book.close()
        with self.assertRaisesRegex(ArtifactError, "text or formula"):
            inspect_export(spec, changed.getvalue())

    def test_omitted_text_or_native_object_in_export_is_rejected(self):
        from docx import Document
        from pptx import Presentation
        document = validate({"format": "docx", "title": "Audit", "body": "Preserve this paragraph."})
        doc = Document(io.BytesIO(file_bytes(document))); doc.paragraphs[1].text = "Changed"
        output = io.BytesIO(); doc.save(output)
        with self.assertRaisesRegex(ArtifactError, "paragraph text"):
            inspect_export(document, output.getvalue())
        spec = validate(template("executive-dashboard"))
        deck = Presentation(io.BytesIO(file_bytes(spec)))
        shape = next(shape for shape in deck.slides[0].shapes if shape.has_text_frame and shape.text == spec["slides"][0]["title"])
        shape.text = "Lost source title"; output = io.BytesIO(); deck.save(output)
        with self.assertRaisesRegex(ArtifactError, "visible text"):
            inspect_export(spec, output.getvalue())

    def test_native_table_content_is_checked_not_just_dimensions(self):
        from docx import Document
        from pptx import Presentation
        document = validate({"format": "docx", "title": "Audit", "blocks": [{"type": "table", "headers": ["Item"], "rows": [["Original"]]}]})
        original = file_bytes(document); inspect_export(document, original)
        doc = Document(io.BytesIO(original)); doc.tables[0].cell(1, 0).text = "Changed"
        output = io.BytesIO(); doc.save(output)
        with self.assertRaisesRegex(ArtifactError, "cell text"):
            inspect_export(document, output.getvalue())
        spec = validate({"format": "pptx", "title": "Audit", "slides": [{"title": "Source", "layout": "table", "headers": ["Item"], "rows": [["Original"]]}]})
        original = file_bytes(spec); inspect_export(spec, original)
        deck = Presentation(io.BytesIO(original)); next(shape.table for shape in deck.slides[0].shapes if shape.has_table).cell(1, 0).text = "Changed"
        output = io.BytesIO(); deck.save(output)
        with self.assertRaisesRegex(ArtifactError, "cell text"):
            inspect_export(spec, output.getvalue())

    def test_exported_geometry_and_source_layering_produce_actionable_diagnostics(self):
        from pptx import Presentation
        spec = validate({"format": "pptx", "title": "Layers", "slides": [{"title": "Layer order", "layout": "custom", "elements": [
            {"type": "text", "text": "Important content", "x": 1, "y": 1, "width": 4, "height": 1},
            {"type": "shape", "shape": "rectangle", "fill": "FFFFFF", "x": 1, "y": 1, "width": 4, "height": 1}]}]})
        self.assertTrue(any("covers this text" in row["check"] for row in quality_warnings(spec)))
        deck = Presentation(io.BytesIO(file_bytes(spec)))
        deck.slides[0].shapes[-1].left = deck.slide_width
        output = io.BytesIO(); deck.save(output)
        result = inspect_export(spec, output.getvalue())
        self.assertTrue(any("extends beyond" in row["check"] and row["page"] == 1 for row in result["warnings"]))

    def test_review_returns_inspection_bound_to_same_cached_export(self):
        from PIL import Image
        clear_owner("audit-owner"); self.addCleanup(lambda: clear_owner("audit-owner"))
        spec = {"format": "pdf", "title": "Audit", "body": "Reviewed source"}
        ident = start_review("audit-owner", "chat", spec)
        raster = io.BytesIO(); Image.new("RGB", (20, 20), "white").save(raster, format="PNG")
        with patch("artifact_review._rasterize", return_value=iter([(1, raster.getvalue())])):
            result = next_review("audit-owner", "chat", ident)
        self.assertEqual(result["sha256"], result["export_inspection"]["sha256"])
        self.assertEqual(result["export_inspection"]["inventory"][0]["page"], 1)
        self.assertTrue(result["all_pages_rendered"])
        with self.assertRaises(ArtifactError): next_review("other", "chat", ident)
