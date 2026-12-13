"""Offline exact-text Office operations and local numerical review."""
import unittest

from artifacts import ArtifactError, validate
from chat import ChatError
from document_structure import apply_operation, validate_operation
from space_formula_preview import analyze_columns, calculation_report
from tests import test_capability_integration as integration


class LocalRegressionTests(unittest.TestCase):
    def test_pairs_exclude_text_booleans_and_missing_values_together(self):
        functions = ["CORREL", "RSQ", "SLOPE", "INTERCEPT", "FORECAST", "FORECAST.LINEAR"]
        formulas = [{"formula":"="+name+"("+("8," if name.startswith("FORECAST") else "")+"B2:B7,A2:A7)"}
                    for name in functions]
        data = [["X","Y"], [1,3], [2,5], ["3",10], [True,10], [0,1], [20,None]]
        cells = validate({"format":"xlsx","title":"Analysis","sheets":[{"name":"Data","rows":[
            row+[None]*4 for row in data]+[formulas]}]})
        results = calculation_report(cells)
        self.assertEqual(results["unavailable"],0)
        for item,expected in zip(results["cells"],[1,1,2,1,17,17]):
            self.assertAlmostEqual(item["value"],expected)
        result = analyze_columns(cells,0,0,1,2)
        self.assertEqual(result["count"],4)
        self.assertEqual(result["excluded"],3)

    def test_invalid_ranges_and_constant_values_are_explicit(self):
        book = validate({"format":"xlsx","title":"Analysis","rows":[[0,1],[0,2],
            [{"formula":"=RSQ(A1:A2,B1:B2)"},{"formula":"=SLOPE(B1:B2,A1:A2)"}],
            [{"formula":"=CORREL(A1:A2,B1)"},{"formula":"=IFERROR(INTERCEPT(B1:B2,A1:A2),99)"}]]})
        results = calculation_report(book)
        self.assertEqual(results["unavailable"],3)
        self.assertEqual(results["cells"][-1]["value"],99)
        for args in [(0,0,1,1),(0,0,0,1),(False,0,1,1),(0,0,1,0)]:
            with self.assertRaises(ChatError):
                analyze_columns(book,*args)


class ColumnTests(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown

    def test_local_analysis_supports_typed_formulas_no_text_coercion(self):
        content = {"sheets":[{"name":"Summary","rows":[["X","Y"],[1,{"formula":"=A2*3"}],
                      ["2",6],[3,9],[4,12],[None,15]]}]}
        result = self.bridge.space_analyze("Report",content,0,0,1,2)["value"]
        self.assertEqual(result["points"],[[1,3],[3,9],[4,12]])
        self.assertEqual(result["excluded"],2)
        self.assertAlmostEqual(result["slope"],3)
        self.assertAlmostEqual(result["rsq"],1)
        self.assertEqual(content["sheets"][0]["rows"][1][1],{"formula":"=A2*3"})


class DocumentTests(unittest.TestCase):
    def test_replace_span_keeps_outside_text_and_style_and_rejects_ambiguity(self):
        from docx import Document
        doc = Document()
        p = doc.add_paragraph("Hello ")
        p.add_run("old").bold = True
        p.add_run(" release").italic = True
        p.add_run(" date today").underline = True
        change = validate_operation("docx",dict(operation="replace_phrase",paragraph=1,
                                                  expected="old release date",replacement="new plan"))
        apply_operation(doc,"docx",change)
        self.assertEqual(p.text,"Hello new plan today")
        self.assertEqual(p.runs[1].text,"new plan")
        self.assertTrue(p.runs[1].bold)
        self.assertEqual(p.runs[-1].text," today")
        self.assertTrue(p.runs[-1].underline)
        with self.assertRaises(ArtifactError):
            apply_operation(doc,"docx",change)
        for text in ["old release date old release date","old release date\tfield"]:
            p.text = text
            with self.assertRaises(ArtifactError):
                apply_operation(doc,"docx",change)
            self.assertEqual(p.text,text)

    def test_distribute_by_gap_preserves_sizes_and_anchored_ends(self):
        from pptx import Presentation
        doc = Presentation()
        slide = doc.slides.add_slide(doc.slide_layouts[1])
        slide.shapes.title.text = "Plan"
        shapes = []
        for x,w,label in [(100,40,"A"),(200,100,"B"),(400,10,"C")]:
            shape = slide.shapes.add_textbox(x,70,w,120)
            shape.text = label
            shapes.append(shape)
        change = validate_operation("pptx",dict(operation="distribute_text",slide=1,
                                   expected_title="Plan",texts=["C","A","B"],axis="horizontal"))
        apply_operation(doc,"pptx",change)
        self.assertEqual([s.left for s in shapes],[100,220,400])
        self.assertEqual([s.width for s in shapes],[40,100,10])
        shapes[1].width = 400
        with self.assertRaises(ArtifactError):
            apply_operation(doc,"pptx",change)
