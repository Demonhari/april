"""Whole-draft validation for copied and repeated relative formulas."""
import copy
import io
import unittest

from openpyxl import load_workbook
from artifacts import file_bytes
from chat import ChatError
from space_editing import transform


class FormulaFillTests(unittest.TestCase):
    def setUp(self):
        self.book = {"format": "xlsx", "title": "Fill", "sheets": [{"name": "Data", "rows": [
            [5, 1, {"formula": "=$A$1+B1"}, None],
            [6, 2, None, None], [7, 3, None, None], [8, 4, None, None]]}]}

    def fill(self, source, destination):
        return transform("workbook", "Fill", self.book, {"type": "fill", "sheet": 0, "source": source, "destination": destination})

    def test_fill_translates_relative_references_preserves_absolute_and_exports_formulas(self):
        old = copy.deepcopy(self.book)
        result = self.fill("C1", "C2:C4")
        rows = result["content"]["sheets"][0]["rows"]
        self.assertEqual([row[2] for row in rows], [{"formula": "=$A$1+B" + str(i)} for i in range(1, 5)])
        self.assertEqual(result["receipt"]["translated_formulas"], 3)
        self.assertFalse(result["saved"])
        self.assertEqual(self.book, old)
        exported = load_workbook(io.BytesIO(file_bytes(result["content"])))
        self.assertEqual(exported["Data"]["C4"].value, "=$A$1+B4")
        self.assertEqual(exported["Data"]["C4"].data_type, "f")

    def test_overlapping_range_snapshots_and_tiling_preserve_literal_values_and_types(self):
        self.book["sheets"][0]["rows"][0][0] = {"value": "=literal", "number_format": "0.00"}
        result = self.fill("A1:B2", "A2:B3")
        rows = result["content"]["sheets"][0]["rows"]
        self.assertEqual(rows[1][:2], [{"value": "=literal", "number_format": "0.00"}, 1])
        self.assertEqual(rows[2][:2], [6, 2])
        result = self.fill("A1:B1", "A2:B4")
        self.assertTrue(all(row[:2] == [{"value": "=literal", "number_format": "0.00"}, 1] for row in result["content"]["sheets"][0]["rows"][1:]))

    def test_outside_translated_bounds_and_cycles_reject_all_changes(self):
        old = copy.deepcopy(self.book)
        for source, destination in (("A1:B2", "A2:B4"), ("C1", "D20"), ("C1", "A1")):
            with self.subTest(source=source, destination=destination), self.assertRaises(ChatError):
                self.fill(source, destination)
            self.assertEqual(self.book, old)
        self.book["sheets"][0]["rows"][0][2] = {"formula": "=$D$1"}
        with self.assertRaises(ChatError):
            self.fill("C1", "D1")
