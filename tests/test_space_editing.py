"""Actual workbook/page draft transforms, including native export semantics."""
import copy
import io
import unittest

from openpyxl import load_workbook
from artifacts import file_bytes
from chat import ChatError
from space_editing import transform


WORKBOOK = {"format": "xlsx", "title": "Costs", "sheets": [{"name": "Data", "rows": [
    ["Team", "Cost"], ["A", {"value": 10, "number_format": "$#,##0.00"}], ["A", 20],
    ["B", "30"], ["B", {"formula": "=B2+B3"}], [None, 7], ["=literal", 5],
    [{"formula": "=A2"}, 99]]}]}


def pivot(**changes):
    return {"type": "pivot", "sheet": 0, "group_column": 0, "value_column": 1, "aggregate": "sum", "name": "Summary", **changes}


class DraftTransformationTests(unittest.TestCase):
    def test_pivot_preserves_source_and_missing_values_without_coercion(self):
        original = copy.deepcopy(WORKBOOK)
        result = transform("workbook", "Costs", WORKBOOK, pivot())
        self.assertEqual(WORKBOOK, original)
        self.assertEqual(result["content"]["sheets"][0]["rows"], original["sheets"][0]["rows"])
        self.assertEqual(result["content"]["sheets"][1]["rows"], [["Team", "Sum of Cost"], ["A", 30], ["B", None], [None, 7], ["=literal", 5]])
        self.assertEqual((result["receipt"]["excluded_group_formulas"], result["receipt"]["excluded_values"]), (1, 2))
        self.assertFalse(result["saved"])
        self.assertNotEqual(result["source_digest"], result["result_digest"])
        workbook = load_workbook(io.BytesIO(file_bytes(result["content"])))
        self.assertEqual(workbook["Summary"]["A5"].data_type, "s")
        self.assertEqual(workbook["Data"]["B5"].data_type, "f")

    def test_count_includes_literal_group_rows_and_numeric_aggregations_are_explicit(self):
        expected = {"count": [2, 2, 1, 1], "mean": [15, None, 7, 5], "min": [10, None, 7, 5], "max": [20, None, 7, 5]}
        for aggregate, values in expected.items():
            result = transform("workbook", "Costs", WORKBOOK, pivot(aggregate=aggregate))
            self.assertEqual([row[1] for row in result["content"]["sheets"][1]["rows"][1:]], values)
        typed = {"format": "xlsx", "rows": [["Type", "N"], [True, 1], [1, 2], ["1", 3]]}
        result = transform("workbook", "Types", typed, pivot())
        self.assertEqual([row[1] for row in result["content"]["sheets"][1]["rows"][1:]], [1, 2, 3])

    def test_invalid_or_oversized_pivots_do_not_mutate(self):
        for change in ({"name": "data"}, {"group_column": True}, {"value_column": 200}, {"aggregate": "eval"}, {"name": "Bad/Name"}, {"sheet": -1}):
            with self.subTest(change=change), self.assertRaises(ChatError):
                transform("workbook", "Costs", WORKBOOK, pivot(**change))
        many = {"format": "xlsx", "rows": [["Key", "Value"], *[[str(i), 1] for i in range(501)]]}
        with self.assertRaisesRegex(ChatError, "500 groups"):
            transform("workbook", "Many", many, pivot())
        overflow = {"format": "xlsx", "rows": [["Key", "Value"], ["A", 1e100], ["A", 1e100]]}
        with self.assertRaisesRegex(ChatError, "numeric range"):
            transform("workbook", "Overflow", overflow, pivot())

    def test_number_format_preserves_literal_types_and_formulas_in_export(self):
        result = transform("workbook", "Costs", WORKBOOK, {"type": "format", "sheet": 0, "range": "B2:B5", "number_format": "0.00%"})
        self.assertEqual(result["receipt"]["changed_cells"], 3)
        self.assertEqual(result["receipt"]["skipped_formulas"], 1)
        rows = result["content"]["sheets"][0]["rows"]
        self.assertEqual(rows[3][1], {"value": "30", "number_format": "0.00%"})
        self.assertEqual(rows[4][1], {"formula": "=B2+B3"})
        workbook = load_workbook(io.BytesIO(file_bytes(result["content"])))
        self.assertEqual(workbook["Data"]["B4"].value, "30")
        self.assertEqual(workbook["Data"]["B4"].data_type, "s")
        self.assertEqual(workbook["Data"]["B2"].number_format, "0.00%")
        restored = transform("workbook", "Costs", result["content"], {"type": "format", "sheet": 0, "range": "B2", "number_format": "General"})
        self.assertEqual(restored["content"]["sheets"][0]["rows"][1][1], 10)
        for reference in ("A0", "A1:C9", "B5:B2", "A1:B2:C3", "Data!B2", "A1;B2"):
            with self.subTest(reference=reference), self.assertRaises(ChatError):
                transform("workbook", "Costs", WORKBOOK, {"type": "format", "sheet": 0, "range": reference, "number_format": "0"})

    def test_replacement_targets_one_exact_occurrence_and_handles_utf16_selection(self):
        page = {"body": "😀 same / same"}
        result = transform("page", "Plan", page, {"type": "replace", "start": 10, "end": 14, "selected": "same", "replacement": "new"})
        self.assertEqual(result["content"], {"body": "😀 same / new"})
        self.assertEqual(page["body"], "😀 same / same")
        self.assertFalse(result["saved"])
        for start, end, selected in ((9, 13, "same"), (0, 1, "😀"), (10, 14, "stale"), (1, 1, "")):
            with self.subTest(start=start, end=end), self.assertRaises(ChatError):
                transform("page", "Plan", page, {"type": "replace", "start": start, "end": end, "selected": selected, "replacement": "new"})


if __name__ == "__main__":
    unittest.main()
