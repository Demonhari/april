"""Real workbook forward references, bounded dependency graphs and export guards."""
import copy
import io
import unittest

from artifacts import ArtifactError, file_bytes, validate
from formula_dependencies import FormulaDependencyError, formula_graph
from openpyxl import load_workbook
from space_formula_preview import calculation_report, calculated_rows


class FormulaDependencyTests(unittest.TestCase):
    def test_forward_cells_and_later_worksheets_calculate_and_export_original_expressions(self):
        spec = validate({"format": "xlsx", "title": "Forecast", "sheets": [
            {"name": "Totals", "rows": [[{"formula": "='Input Data'!B2+SUM(B1:C1)"}, {"formula": "=C1*2"}, 3]]},
            {"name": "Input Data", "rows": [["Units", "Total"], [2, {"formula": "=A3*B3"}], [4, 5]]},
        ]})
        before = copy.deepcopy(spec)
        report = calculation_report(spec)
        self.assertEqual([cell["value"] for cell in report["cells"]], [29., 6., 20.])
        self.assertEqual(report["calculated"], 3)
        self.assertFalse(report["saved_values_changed"])
        self.assertEqual(spec, before)
        book = load_workbook(io.BytesIO(file_bytes(spec)))
        self.addCleanup(book.close)
        self.assertEqual(book["Totals"]["A1"].value, "='Input Data'!B2+SUM(B1:C1)")
        self.assertEqual(book["Input Data"]["B2"].value, "=A3*B3")

    def test_long_chain_uses_topological_iteration_not_python_recursion(self):
        count = 1500
        rows = [[{"formula": "=$A$%d+1" % (index + 2)}] for index in range(count - 1)] + [[1]]
        spec = validate({"format": "xlsx", "title": "Chain", "rows": rows})
        report = calculation_report(spec)
        self.assertEqual(report["calculated"], count - 1)
        self.assertEqual(report["cells"][0]["value"], float(count))
        self.assertEqual(report["references_used"], count - 1)

    def test_self_range_transitive_and_cross_sheet_cycles_are_rejected_before_export(self):
        invalid = [
            {"rows": [[{"formula": "=A1+1"}]]},
            {"rows": [[{"formula": "=B1"}, {"formula": "=A1"}]]},
            {"rows": [[{"formula": "=SUM(A2:A3)"}], [{"formula": "=A1"}], [2]]},
            {"sheets": [{"name": "One", "rows": [[{"formula": "=Two!A1"}]]},
                        {"name": "Two", "rows": [[{"formula": "=One!A1"}]]}]},
        ]
        for payload in invalid:
            with self.subTest(payload=payload):
                with self.assertRaisesRegex(ArtifactError, "Circular"):
                    validate({"format": "xlsx", "title": "Cycle", **payload})

    def test_unvalidated_cycle_preview_labels_cycle_dependents_without_hiding_independent_values(self):
        spec = {"rows": [[{"formula": "=B1"}, {"formula": "=A1"},
                          {"formula": "=B1+1"}, {"formula": "=2+3"}]]}
        report = calculation_report(spec)
        self.assertEqual([cell.get("reason") for cell in report["cells"][:3]], ["circular_dependency"] * 3)
        self.assertEqual(report["cells"][3]["value"], 5.)
        self.assertIn("circular dependency", report["sheets"][0]["rows"][0][0])
        self.assertEqual(report["unavailable"], 3)

    def test_dependency_and_reference_work_limits_fail_explicitly(self):
        sheets = [{"name": "Data", "rows": [[{"formula": "=SUM(B1:C1)"}, {"formula": "=1+2"}, {"formula": "=3+4"}]]}]
        with self.assertRaisesRegex(FormulaDependencyError, "dependency analysis limit"):
            formula_graph(sheets, max_edges=1)
        with self.assertRaises(FormulaDependencyError):
            formula_graph(sheets, max_scans=0)
        spec = validate({"format": "xlsx", "title": "Budget", "rows": [
            [1, 2, 3], [{"formula": "=SUM(A1:C1)"}, {"formula": "=1+2"}, {"formula": "=A2+1"}]]})
        report = calculation_report(spec, reference_budget=2)
        self.assertEqual(report["cells"][0]["reason"], "reference_limit")
        self.assertEqual(report["cells"][1]["value"], 3.)
        self.assertEqual(report["cells"][2]["reason"], "dependency_unavailable")
        self.assertLessEqual(report["references_used"], 2)
        for budget in (True, 0, 100001):
            with self.assertRaises(ValueError): calculation_report(spec, reference_budget=budget)

    def test_constant_ranges_do_not_expand_the_dependency_graph(self):
        rows = [[1, None] for _ in range(1000)]
        rows[0][1] = {"formula": "=SUM(A1:A1000)"}
        spec = validate({"format": "xlsx", "title": "Range", "rows": rows})
        graph = formula_graph([{"name": "Data", "rows": rows}], max_edges=0)
        self.assertEqual(graph["edges_examined"], 0)
        self.assertEqual(calculation_report(spec)["cells"][0]["value"], 1000.)

    def test_unsupported_later_dependencies_never_become_numeric_zero(self):
        spec = validate({"format": "xlsx", "title": "Unsupported", "rows": [
            [{"formula": "=SUM(B1:B2)"}, {"formula": "=CEILING(2.5,1)"}],
            ["=WEBSERVICE(\"https://example.invalid\")", 3]]})
        report = calculation_report(spec)
        self.assertEqual(report["cells"][0]["reason"], "dependency_unavailable")
        self.assertEqual(report["cells"][1]["reason"], "unsupported_expression")
        self.assertEqual(report["sheets"][0]["rows"][1][0], spec["rows"][1][0])
        self.assertEqual(report["calculated"], 0)

    def test_forward_reference_support_preserves_external_dynamic_and_bounds_guards(self):
        for formula in ("='[outside.xlsx]Data'!A1", "=INDIRECT(\"B1\")", "=OFFSET(B1,1,0)",
                        "=WEBSERVICE(\"https://example.invalid\")", "=A3", "=Data!Z1"):
            with self.subTest(formula=formula):
                with self.assertRaises(ArtifactError):
                    validate({"format": "xlsx", "title": "Invalid", "rows": [[{"formula": formula}, 2]]})
        with self.assertRaises(FormulaDependencyError):
            formula_graph([{"name": "Data", "rows": [[{"formula": "=[outside]A1"}]]}])

    def test_typed_display_values_are_copies(self):
        spec = {"rows": [[{"value": 3, "number_format": "0.00"}, {"formula": "=A1*2"}]]}
        output = calculated_rows(spec)
        output[0]["rows"][0][0]["value"] = 100
        self.assertEqual(spec["rows"][0][0]["value"], 3)


if __name__ == "__main__":
    unittest.main()
