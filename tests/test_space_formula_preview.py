import copy
import unittest

from artifacts import validate
from artifact_preview import preview
from space_formula_preview import calculated_rows


class SpaceFormulaPreviewTests(unittest.TestCase):
    def test_arithmetic_aggregates_and_cross_sheet_references_are_read_only(self):
        spec = validate({"format": "xlsx", "title": "Test", "sheets": [
            {"name": "Data", "rows": [[2, 3, "=literal"], [4, {"formula": "=A1+B1*2"}, {"formula": "=SUM(A1:A2)"}]]},
            {"name": "Totals", "rows": [[{"formula": "=Data!B2+Data!C2"}, {"formula": "=AVERAGE(Data!A1:A2)"}, {"formula": "=COUNT(Data!C1)"}]]}
        ]})
        before = copy.deepcopy(spec)
        rows = calculated_rows(spec)
        self.assertEqual(rows[0]["rows"][0][2], "=literal")
        self.assertEqual(rows[0]["rows"][1][1], "=A1+B1*2 → 8")
        self.assertEqual(rows[0]["rows"][1][2], "=SUM(A1:A2) → 6")
        self.assertEqual(rows[1]["rows"][0][0], "=Data!B2+Data!C2 → 14")
        self.assertEqual(rows[1]["rows"][0][1], "=AVERAGE(Data!A1:A2) → 3")
        self.assertEqual(rows[1]["rows"][0][2], "=COUNT(Data!C1) → 0")
        self.assertEqual(spec, before)
        self.assertIn("→ 14", preview(spec, calculate=True))
        self.assertNotIn("→ 14", preview(spec))

    def test_unsupported_and_error_dependencies_never_look_like_zero(self):
        spec = validate({"format": "xlsx", "title": "Test", "rows": [
            [{"formula": "=1/0"}, {"formula": "=A1+2"}, {"formula": "=CEILING(2.5,1)"}, "<script>"]]
        })
        result = calculated_rows(spec)[0]["rows"][0]
        self.assertTrue(all("Not calculated locally" in value for value in result[:3]))
        self.assertIn("&lt;script&gt;", preview(spec, calculate=True))
        self.assertNotIn("<script>", preview(spec, calculate=True))


if __name__ == "__main__":
    unittest.main()
