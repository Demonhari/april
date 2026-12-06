import io
import unittest

from artifact_design import PRESETS, contrast_ratio, design, quality_warnings
from artifact_preview import preview, template, templates
from artifacts import ArtifactError, file_bytes, validate


class ArtifactPresetDashboardTests(unittest.TestCase):
    def test_presets_are_canonical_editable_styles_with_overrides(self):
        for name in PRESETS:
            value = design({"preset": name})
            self.assertNotIn("preset", value)
            self.assertGreaterEqual(contrast_ratio(value["ink"], value["background"]), 4.5)
            self.assertGreaterEqual(contrast_ratio(value["accent"], value["background"]), 3)
            self.assertEqual(design(value), value)
        result = design({"preset": "executive", "accent": "123456", "font": "Georgia"})
        self.assertEqual(result["accent"], "123456")
        self.assertEqual(result["font"], "Georgia")
        for bad in ({"preset": "remote-template"}, {"preset": {}}, {"preset": "executive", "url": "https://example.com"}):
            with self.assertRaises(ArtifactError):
                design(bad)

    def test_dashboard_export_is_native_editable_and_preserves_supplied_facts(self):
        from pptx import Presentation
        spec = {"format": "pptx", "title": "Results", "design": {"preset": "research"}, "slides": [
            {"title": "Measured outcomes", "layout": "dashboard", "metrics": [
                {"label": "Users", "value": "4,320", "detail": "Reported monthly active users."},
                {"label": "Revenue", "value": "Not supplied", "detail": "No data supplied."},
                {"label": "Retention", "value": "65%", "detail": "Stated cohort measurement."},
                {"label": "Period", "value": "Q4 2026"}], "insight": "Two measured metrics and one explicit evidence gap.", "notes": "Preserve the supplied definitions."}]}
        deck = Presentation(io.BytesIO(file_bytes(spec)))
        slide = deck.slides[0]
        visible = [shape.text for shape in slide.shapes if shape.has_text_frame]
        self.assertIn("4,320", visible)
        self.assertIn("Not supplied", visible)
        self.assertIn("65%", visible)
        self.assertTrue(all(shape.shape_type != 13 for shape in slide.shapes))
        self.assertEqual(slide.notes_slide.notes_text_frame.text, "Preserve the supplied definitions.")
        self.assertIn("Two measured metrics", preview(spec))
        self.assertEqual(validate(validate(spec)), validate(spec))
        self.assertEqual(quality_warnings(validate(spec)), [])
        for shape in slide.shapes:
            self.assertGreaterEqual(shape.left, 0)
            self.assertGreaterEqual(shape.top, 0)
            self.assertLessEqual(shape.left+shape.width, deck.slide_width+10)
            self.assertLessEqual(shape.top+shape.height, deck.slide_height+10)

    def test_dashboards_reject_empty_overlong_or_injected_data(self):
        base = {"format": "pptx", "title": "Dashboard", "slides": [{"title": "Metrics", "layout": "dashboard", "metrics": [{"label": "Count", "value": "42"}]}]}
        for metrics in ([], [{"label": "", "value": "42"}], [{"label": "Count", "value": 42}],
                        [{"label": "Count", "value": "x"*41}], [{"label": "Count", "value": "42", "url": "file:///private"}],
                        [{"label": "Count", "value": "42"}]*7):
            with self.assertRaises(ArtifactError):
                validate({**base, "slides": [{**base["slides"][0], "metrics": metrics}]})

    def test_templates_are_ready_for_preview_and_real_native_exports(self):
        from docx import Document
        from pptx import Presentation
        available = {item["id"] for item in templates()}
        self.assertTrue({"executive-dashboard", "decision-brief"} <= available)
        dashboard = template("executive-dashboard")
        self.assertEqual(len(Presentation(io.BytesIO(file_bytes(dashboard))).slides), 3)
        self.assertIn("Not assessed", preview(dashboard))
        brief = template("decision-brief")
        document = Document(io.BytesIO(file_bytes(brief)))
        self.assertEqual(document.styles["Normal"].font.name, "Georgia")
        self.assertIn("Counterevidence and uncertainty", [paragraph.text for paragraph in document.paragraphs])
        self.assertEqual(len(document.tables), 2)

    def test_quality_checks_flag_contrast_overlap_and_overflow_without_claiming_review(self):
        spec = validate({"format": "pptx", "title": "Quality", "design": {"ink": "FFFFFF", "background": "FFFFFF"},
            "slides": [{"title": "Dense", "layout": "custom", "elements": [
                {"type": "shape", "shape": "rectangle", "x": 1, "y": 1, "width": 5, "height": 3, "fill": "000000"},
                {"type": "text", "text": "long text "*80, "font_size": 32, "x": 1, "y": 1, "width": 4, "height": 1, "color": "000000"},
                {"type": "text", "text": "Overlapping", "font_size": 10, "x": 1.1, "y": 1.1, "width": 4, "height": 1}]}]})
        checks = " ".join(row["check"] for row in quality_warnings(spec))
        self.assertIn("Body text has low palette contrast", checks)
        self.assertIn("may overflow", checks)
        self.assertIn("Text boxes overlap", checks)
        self.assertIn("known background", checks)
        self.assertIn("Small custom text", checks)
        self.assertNotIn("review passed", checks)
        self.assertFalse(any("contrast" in row["check"] for row in quality_warnings(template("custom-story"))))


if __name__ == "__main__":
    unittest.main()
