"""Explainable layout proposals preserve source content and native exports."""
from copy import deepcopy
import io
import json
import unittest

from artifact_design import contrast_ratio
from artifact_export_audit import inspect_export
from artifact_repair import propose_repairs, spec_digest
from artifact_review import run_artifact_tool
from artifacts import ArtifactError, file_bytes, validate


class LayoutRepairTests(unittest.TestCase):
    def test_mid_tone_background_repair_reaches_body_contrast_threshold(self):
        spec = {"format": "docx", "title": "Contrast", "body": "Preserve the wording.",
                "design": {"background": "888888", "ink": "888888", "accent": "888888"}}
        fixed = propose_repairs(spec)["spec"]
        self.assertGreaterEqual(contrast_ratio(fixed["design"]["ink"], fixed["design"]["background"]), 4.5)
        self.assertGreaterEqual(contrast_ratio(fixed["design"]["accent"], fixed["design"]["background"]), 3)
        self.assertFalse(propose_repairs(fixed)["changed"])

    def test_page_breaks_and_wide_tables_make_a_new_content_preserving_copy(self):
        from docx import Document
        spec = {"format": "docx", "title": "Report", "design": {"ink": "CCCCCC", "accent": "EEEEEE"}, "blocks": [
            {"type": "page_break"}, {"type": "paragraph", "text": "Exact evidence <tag>."},
            {"type": "page_break"}, {"type": "page_break"},
            {"type": "table", "headers": list("ABCDEFG"), "rows": [[str(n) for n in range(7)]]}, {"type": "page_break"}]}
        before = deepcopy(spec); result = propose_repairs(spec); fixed = result["spec"]
        self.assertEqual(spec, before); self.assertTrue(result["changed"])
        self.assertNotEqual(result["source_spec_sha256"], result["proposal_sha256"])
        self.assertEqual(result["source_spec_sha256"], spec_digest(validate(spec)))
        self.assertEqual([row for row in fixed["blocks"] if row["type"] != "page_break"],
                         [row for row in validate(spec)["blocks"] if row["type"] != "page_break"])
        self.assertEqual(sum(row["type"] == "page_break" for row in fixed["blocks"]), 1)
        self.assertEqual(fixed["design"]["orientation"], "landscape")
        self.assertGreaterEqual(contrast_ratio(fixed["design"]["ink"], fixed["design"]["background"]), 4.5)
        self.assertFalse(propose_repairs(fixed)["changed"])
        raw = file_bytes(fixed); inspect_export(fixed, raw)
        doc = Document(io.BytesIO(raw))
        self.assertGreater(doc.sections[0].page_width, doc.sections[0].page_height)
        self.assertIn("Exact evidence <tag>.", [p.text for p in doc.paragraphs])

    def test_dense_slides_split_only_at_existing_bullets_and_export_editable(self):
        from pptx import Presentation
        bullets = ["Item " + str(i) + ": " + "Evidence " * 35 for i in range(8)]
        spec = {"format": "pptx", "title": "Results", "slides": [
            {"title": "Findings", "layout": "bullets", "bullets": bullets, "notes": "Exact speaker note."}]}
        result = propose_repairs(spec); slides = result["spec"]["slides"]
        self.assertGreater(len(slides), 1)
        self.assertEqual([text for slide in slides for text in slide["bullets"]], bullets)
        self.assertTrue(all(slide["notes"] == "Exact speaker note." for slide in slides))
        raw = file_bytes(result["spec"]); inspect_export(result["spec"], raw)
        deck = Presentation(io.BytesIO(raw))
        self.assertEqual(len(deck.slides), len(slides))
        self.assertTrue(all(any(shape.has_text_frame for shape in slide.shapes) for slide in deck.slides))
        self.assertFalse(propose_repairs(result["spec"])["changed"])
        full = {**spec, "slides": spec["slides"] * 40}
        self.assertEqual(len(propose_repairs(full)["spec"]["slides"]), 40)

    def test_custom_text_repairs_respect_other_objects_and_background_boundaries(self):
        text = {"type": "text", "text": "Visible evidence " * 8, "x": 1, "y": 1, "width": 4,
                "height": .3, "font_size": 20, "color": "FFFFFF"}
        shape = {"type": "shape", "shape": "rectangle", "fill": "FFFFFF", "x": .5, "y": .5, "width": 5, "height": 4}
        spec = {"format": "pptx", "title": "Layout", "slides": [{"title": "Evidence", "layout": "custom", "elements": [text, shape]}]}
        result = propose_repairs(spec); fixed = result["spec"]["slides"][0]["elements"]
        self.assertEqual(fixed[0]["type"], "shape"); self.assertEqual(fixed[1]["text"], text["text"])
        self.assertGreater(fixed[1]["height"], text["height"])
        self.assertEqual(fixed[1]["font_size"], text["font_size"])
        self.assertGreaterEqual(contrast_ratio(fixed[1]["color"], shape["fill"]), 3)
        self.assertFalse(propose_repairs(result["spec"])["changed"])
        inspect_export(result["spec"], file_bytes(result["spec"]))
        other = {**text, "text": "Neighbor", "y": 1.5, "height": .3}
        spec["slides"][0]["elements"] = [text, other]
        fixed = propose_repairs(spec)["spec"]["slides"][0]["elements"]
        self.assertEqual(fixed[0]["height"], text["height"])
        spec["slides"][0]["elements"] = [{**shape, "y": .9, "height": .5}, text]
        fixed = propose_repairs(spec)["spec"]["slides"][0]["elements"]
        self.assertEqual(fixed[1]["height"], text["height"])

    def test_workbook_repair_preserves_literal_text_values_and_formulas(self):
        from openpyxl import load_workbook
        rows = [list("ABCDEFGHI")] + [["=SUM(1,2)"] + [n] * 8 for n in range(40)]
        rows.append(["Total", {"formula": "=SUM(B2:B41)"}] + [None] * 7)
        spec = {"format": "xlsx", "title": "Budget", "rows": rows, "layout": {"freeze_panes": "A1"}}
        result = propose_repairs(spec); fixed = result["spec"]
        self.assertEqual(fixed["rows"], validate(spec)["rows"])
        self.assertEqual(fixed["layout"]["orientation"], "landscape")
        self.assertEqual(fixed["layout"]["freeze_panes"], "A2")
        raw = file_bytes(fixed); inspect_export(fixed, raw)
        book = load_workbook(io.BytesIO(raw)); sheet = book.active
        self.assertEqual(sheet["A2"].data_type, "s"); self.assertEqual(sheet["B42"].data_type, "f")
        self.assertEqual(sheet.page_setup.orientation, "landscape"); book.close()

    def test_model_tool_only_accepts_a_bounded_spec_and_makes_no_visual_claim(self):
        args = {"spec_json": json.dumps({"format": "pdf", "title": "Review", "body": "Exact text."})}
        result = run_artifact_tool("propose_layout_repair", args)
        self.assertIn("layout estimates cannot certify", result["note"])
        self.assertNotIn("_image_inputs", result)
        for value in ({**args, "path": "/private/document"}, {"spec_json": "{"}, {"spec_json": "x" * 240001}):
            with self.assertRaises(ArtifactError):
                run_artifact_tool("propose_layout_repair", value)


if __name__ == "__main__":
    unittest.main()
