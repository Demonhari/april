"""Typed workbook calculations, editable ranges and truthful chart geometry."""
import copy
import csv
import io
import re
import unittest

from openpyxl import load_workbook
from pptx import Presentation

from artifact_preview import preview
from artifacts import ArtifactError, file_bytes, validate
from chart_render import _csv, render_chart, validate_chart
from chat import ChatError
from rich_data import compose
from space_editing import transform
from space_formula_preview import calculation_report


DATA = [["Team", "Qty", "Price", "Active"], ["A", 2, 10, True],
        ["A", 3, 5, False], ["B", 4, 7, True], ["001", 5, "=literal", False]]


def formulas(expressions):
    return validate({"format": "xlsx", "title": "Calculations", "sheets": [
        {"name": "Data", "rows": copy.deepcopy(DATA)},
        {"name": "Results", "rows": [[{"formula": expression} for expression in expressions]]}]})


class TypedFormulaPreviewTests(unittest.TestCase):
    def test_conditions_comparisons_text_and_exact_lookups_preserve_exported_formulas(self):
        cases = {
            '=IF(Data!B2>1,"yes","no")': "yes",
            '=IF(FALSE,1/0,3)': 3,
            '=IF(TRUE,Data!A2,1/0)': "A",
            '=IFERROR(1/0,"missing")': "missing",
            '=IFERROR(SQRT(-1),0)': 0,
            '=AND(Data!D2,NOT(Data!D3))': True,
            '=OR(FALSE,Data!B3>=3)': True,
            '=Data!A2&"-"&Data!B2': "A-2",
            '=VLOOKUP("b",Data!A2:C5,2,FALSE)': 4,
            '=HLOOKUP("Price",Data!A1:D5,3,FALSE)': 5,
            '=INDEX(Data!A2:C5,3,2)': 4,
            '=INDEX(Data!A2:A5,4)': "001",
            '=MATCH("b",Data!A2:A5,0)': 3,
            '=IFERROR(VLOOKUP("missing",Data!A2:C5,2,FALSE),"unavailable")': "unavailable",
            '=VLOOKUP("001",Data!A2:C5,3,FALSE)': "=literal",
            '=TRIM("  alpha   beta ")': "alpha beta",
            '=LEFT(UPPER("alpha"),2)&RIGHT("beta",2)': "ALta",
            '=MID("abcdef",2,3)': "bcd",
            '=ROUNDUP(-1.21,1)': -1.3,
            '=ROUNDDOWN(-1.29,1)': -1.2,
            '=2^3^2': 64,
            '="2"=2': False,
        }
        spec = formulas(list(cases))
        original = copy.deepcopy(spec)
        report = calculation_report(spec)
        self.assertEqual(report["calculated"], len(cases))
        for cell in report["cells"]:
            with self.subTest(formula=cell["formula"]):
                self.assertEqual(cell["value"], cases[cell["formula"]])
        self.assertFalse(report["saved_values_changed"])
        self.assertEqual(spec, original)
        exported = load_workbook(io.BytesIO(file_bytes(spec)), data_only=False)
        self.assertEqual([cell.value for cell in exported["Results"][1]], list(cases))
        self.assertTrue(all(cell.data_type == "f" for cell in exported["Results"][1]))

    def test_conditional_aggregates_use_matching_rectangles_without_numeric_text_coercion(self):
        cases = {
            '=COUNTIF(Data!A2:A5,"a")': 2,
            '=SUMIF(Data!A2:A5,"A",Data!B2:B5)': 5,
            '=AVERAGEIF(Data!A2:A4,"A",Data!C2:C4)': 7.5,
            '=SUMIFS(Data!C2:C4,Data!A2:A4,"A",Data!B2:B4,">=3")': 5,
            '=AVERAGEIFS(Data!C2:C4,Data!A2:A4,"A")': 7.5,
            '=COUNTIFS(Data!A2:A4,"A",Data!B2:B4,">=3")': 1,
            '=COUNTIF(Data!A2:A5,1)': 0,
            '=COUNTA(Data!A2:D5)': 16,
            '=COUNT(Data!A2:D5)': 7,
        }
        report = calculation_report(formulas(list(cases)))
        self.assertEqual([cell.get("value") for cell in report["cells"]], list(cases.values()))
        bad = calculation_report(formulas(['=SUMIF(Data!A2:A5,"A",Data!B2:B4)']))
        self.assertEqual(bad["cells"][0]["status"], "unavailable")

    def test_lazy_conditions_cannot_hide_unsupported_dependencies_or_resource_limits(self):
        report = calculation_report(formulas(['=IF(FALSE,SUM(Data!B2:B5),99)']), reference_budget=1)
        self.assertEqual(report["cells"][0]["value"], 99)
        self.assertEqual(report["references_used"], 0)
        limited = calculation_report(formulas(['=IFERROR(SUM(Data!B2:B5),0)']), reference_budget=1)
        self.assertEqual(limited["cells"][0]["reason"], "reference_limit")
        unsupported = calculation_report(formulas(['=IFERROR(CEILING(2.5,1),0)', '=IFERROR(CEILING(1/0,1),0)',
                                                   '=VLOOKUP("A",Data!A2:C5,2,TRUE)',
                                                   '=MATCH("A",Data!A2:A5,1)',
                                                   '=VLOOKUP("*",Data!A2:C5,2,FALSE)']))
        self.assertEqual(unsupported["calculated"], 0)
        self.assertTrue(all(cell["reason"] == "unsupported_expression" for cell in unsupported["cells"]))
        dependency = validate({"format": "xlsx", "title": "Dependencies", "rows": [
            [{"formula": "=CEILING(2.5,1)"}, {"formula": "=IFERROR(A1,0)"}]]})
        self.assertEqual(calculation_report(dependency)["cells"][1]["reason"], "dependency_unavailable")
        html = preview(formulas(['=IF(TRUE,"<script>alert(1)</script>","no")']), calculate=True)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)


class BoundedWorksheetPasteTests(unittest.TestCase):
    def setUp(self):
        self.spec = {"format": "xlsx", "title": "Paste", "sheets": [{"name": "Data", "rows": [
            ["ID", "Amount", "Note"], ["old", {"value": 1, "number_format": "0.00"}, {"formula": "=B2*2"}],
            [None, False, "keep"]]}]}

    def paste(self, text, **changes):
        return transform("workbook", "Paste", self.spec, {"type": "paste", "sheet": 0, "start": "A2", "text": text, "mode": "text", **changes})

    def test_bulk_paste_is_a_read_only_draft_with_literal_text_and_native_export(self):
        before = copy.deepcopy(self.spec)
        result = self.paste('001\t=SUM(A1:A2)\t"quoted\nline"\n=literal\tTRUE\tlast\n')
        rows = result["content"]["sheets"][0]["rows"]
        self.assertEqual(rows[1], ["001", {"value": "=SUM(A1:A2)", "number_format": "0.00"}, "quoted\nline"])
        self.assertEqual(rows[2], ["=literal", "TRUE", "last"])
        self.assertEqual(result["receipt"]["replaced_formulas"], 1)
        self.assertFalse(result["saved"])
        self.assertEqual(self.spec, before)
        exported = load_workbook(io.BytesIO(file_bytes(result["content"])))
        self.assertEqual(exported["Data"]["B2"].data_type, "s")
        self.assertEqual(exported["Data"]["B2"].number_format, "0.00")
        self.assertEqual(exported["Data"]["A3"].data_type, "s")

    def test_opt_in_types_keep_identifiers_precision_and_formula_text(self):
        result = self.paste("001\t12.5\t=1+1\n9007199254740993\tTRUE\t", mode="values")
        rows = result["content"]["sheets"][0]["rows"]
        self.assertEqual(rows[1], ["001", {"value": 12.5, "number_format": "0.00"}, "=1+1"])
        self.assertEqual(rows[2], ["9007199254740993", True, None])
        self.assertEqual(result["receipt"]["converted_values"], 3)
        result = self.paste("1e-400\t0.123456789012345678901\t+2", mode="values")
        self.assertEqual(result["content"]["sheets"][0]["rows"][1], ["1e-400", {"value": "0.123456789012345678901", "number_format": "0.00"}, "+2"])

    def test_invalid_or_outside_ranges_never_partially_change_source(self):
        before = copy.deepcopy(self.spec)
        for text, changes in [("a\tb\nc", {}), ("a\tb\tc\td", {}), ("x", {"start": "A4"}),
                              ("x", {"start": "A1:B2"}), ("x", {"mode": "formula"}),
                              ('"unterminated', {}), ("", {}), ("x" * 100001, {})]:
            with self.subTest(changes=changes), self.assertRaises(ChatError):
                self.paste(text, **changes)
        self.assertEqual(self.spec, before)

    def test_expansion_is_explicit_rectangular_bounded_and_draft_only(self):
        original = copy.deepcopy(self.spec)
        result = self.paste("new\t4\t5\nnext\t6\t7", start="B3", mode="values", expand=True)
        rows = result["content"]["sheets"][0]["rows"]
        self.assertEqual([len(row) for row in rows], [4, 4, 4, 4])
        self.assertEqual(rows[0], ["ID", "Amount", "Note", None])
        self.assertEqual(rows[2], [None, "new", 4, 5])
        self.assertEqual(rows[3], [None, "next", 6, 7])
        self.assertEqual((result["receipt"]["added_rows"], result["receipt"]["added_columns"]), (1, 1))
        self.assertEqual(self.spec, original)
        for change in ({"start": "A20001", "expand": True}, {"start": "CW1", "expand": True}, {"expand": 1}):
            with self.subTest(change=change), self.assertRaises(ChatError):
                self.paste("x", **change)


class SlideArrangementTests(unittest.TestCase):
    def setUp(self):
        self.spec = {"format": "pptx", "title": "Design", "slides": [{"layout": "custom", "title": "Review", "notes": "Keep notes", "elements": [
            {"type": "text", "x": 1, "y": 1, "width": 2, "height": 1, "text": "First"},
            {"type": "text", "x": 5, "y": 3, "width": 1, "height": 2, "text": "Second"},
            {"type": "shape", "shape": "rectangle", "x": 10, "y": 5, "width": 2, "height": 1, "fill": "287D86"}]}]}

    def arrange(self, action, elements=None):
        return transform("presentation", "Design", self.spec, {"type": "arrange", "slide": 0, "elements": elements or [0, 1, 2], "action": action})

    def test_align_distribute_and_match_dimensions_keep_other_fields_and_native_shapes(self):
        original = copy.deepcopy(self.spec)
        result = self.arrange("top")
        elements = result["content"]["slides"][0]["elements"]
        self.assertEqual([e["y"] for e in elements], [1, 1, 1])
        self.assertEqual([e["x"] for e in elements], [1, 5, 10])
        distributed = self.arrange("horizontal")["content"]["slides"][0]["elements"]
        self.assertEqual([e["x"] for e in distributed], [1, 6, 10])
        matched = self.arrange("size", [0, 1])["content"]["slides"][0]["elements"]
        self.assertEqual([(e["width"], e["height"]) for e in matched], [(2, 1), (2, 1), (2, 1)])
        self.assertEqual(self.spec, original)
        self.assertFalse(result["saved"])
        deck = Presentation(io.BytesIO(file_bytes(result["content"])))
        # Custom components remain editable shapes with their original text.
        texts = [shape for shape in deck.slides[0].shapes if shape.has_text_frame and shape.text in {"First", "Second"}]
        self.assertEqual([shape.text for shape in texts], ["First", "Second"])
        self.assertTrue(all(abs(shape.top.inches - 1) < .001 for shape in texts))
        self.assertIn("Keep notes", deck.slides[0].notes_slide.notes_text_frame.text)

    def test_layering_keeps_selected_and_unselected_relative_order(self):
        front = self.arrange("front", [0])["content"]["slides"][0]["elements"]
        self.assertEqual([e.get("text", "shape") for e in front], ["Second", "shape", "First"])
        back = self.arrange("back", [1, 2])["content"]["slides"][0]["elements"]
        self.assertEqual([e.get("text", "shape") for e in back], ["Second", "shape", "First"])

    def test_invalid_selection_and_overflow_fail_without_mutating(self):
        original = copy.deepcopy(self.spec)
        for action, indices in [("left", [0]), ("horizontal", [0, 1]), ("front", [0, 0]), ("top", [0, True]), ("evaluate", [0, 1])]:
            with self.subTest(action=action, indices=indices), self.assertRaises(ChatError):
                self.arrange(action, indices)
        self.assertEqual(self.spec, original)
        self.spec["slides"][0]["elements"][0]["width"] = 10
        with self.assertRaisesRegex(ChatError, "outside the slide"):
            self.arrange("width", [0, 2])


class ProportionalLineChartTests(unittest.TestCase):
    def test_irregular_dates_use_actual_elapsed_days_with_original_table_and_csv(self):
        source = {"headers": ["Date", "Measurement"], "rows": [["2024-02-28", 2], ["2024-02-29", 3], ["2024-03-09", 4]]}
        original = copy.deepcopy(source)
        chart = compose(source)["chart"]
        self.assertEqual(chart["x_values"], [0, 1, 10])
        self.assertEqual(chart["labels"], [row[0] for row in source["rows"]])
        html = render_chart(chart)
        xs = [float(value) for value in re.findall(r'<circle cx="([0-9.]+)"', html)]
        self.assertAlmostEqual((xs[1] - xs[0]) / (xs[2] - xs[0]), .1)
        rows = list(csv.reader(io.StringIO(_csv(chart))))
        self.assertEqual(rows[0], ["Date", "Days since 2024-02-28", "Measurement"])
        self.assertEqual(rows[2], ["2024-02-29", "1", "3"])
        self.assertEqual(source, original)

    def test_numeric_lines_use_proportional_positions_and_keep_every_point(self):
        chart = compose({"headers": ["Seconds", "Height"], "rows": [[0, 1], [2, 3], [20, 4]], "presentation": "line"})["chart"]
        self.assertEqual(chart["x_values"], [0, 2, 20])
        self.assertEqual(render_chart(chart).count("<circle"), 3)
        singleton = validate_chart({"type": "line", "labels": ["Only"], "values": [5], "x_values": [20]})
        self.assertIn('cx="421.000"', render_chart(singleton))

    def test_unsorted_dates_timestamps_and_timezone_strings_are_not_inferred(self):
        for dates in (["2026-03-01", "2026-01-01"], ["2026-01-01", "2026-01-01"],
                      ["2026-02-30", "2026-03-01"], ["2026-01-01T00:00:00Z", "2026-01-02T00:00:00+05:30"]):
            chart = compose({"headers": ["Date", "N"], "rows": [[day, i] for i, day in enumerate(dates)]})["chart"]
            self.assertEqual(chart["type"], "bar")
            self.assertNotIn("x_values", chart)
        with self.assertRaises(ArtifactError):
            compose({"headers": ["Seconds", "Height"], "rows": [[2, 1], [1, 3]], "presentation": "line"})

    def test_coordinates_are_bounded_typed_and_restricted_to_line_charts(self):
        base = {"type": "line", "labels": ["A", "B"], "values": [1, 2], "x_values": [0, 1]}
        for change in ({"x_values": [1, 0]}, {"x_values": [0, 0]}, {"x_values": [0]}, {"x_values": [False, 1]},
                       {"x_values": [0, float("nan")]}, {"x_coordinate_label": ""}, {"type": "bar"}, {"type": "pie"}):
            with self.subTest(change=change), self.assertRaises(ArtifactError):
                validate_chart({**base, **change})
        with self.assertRaises(ArtifactError):
            validate_chart({"type": "scatter", "series": [{"name": "S", "points": [[0, 1]]}], "x_values": [0]})
        with self.assertRaises(ArtifactError):
            validate_chart({"type": "line", "labels": ["A"], "values": [1], "x_coordinate_label": "Unused"})
        escaped = render_chart({**base, "x_coordinate_label": "<img src=x onerror=alert(1)>"})
        self.assertNotIn("<img", escaped)
        self.assertIn("&lt;img", escaped)


if __name__ == "__main__":
    unittest.main()
