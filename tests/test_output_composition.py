"""Conservative presentation choices and safe local data rendering."""
import copy
import json
import unittest

from artifacts import ArtifactError
from rich import render_block, BLOCK_GUIDANCE
from rich_data import compose


class DataCompositionTests(unittest.TestCase):
    def test_automatic_choices_preserve_all_rows_and_explain_dates(self):
        spec = {"title": "Sales", "headers": ["Date", "Sales", "Comment"],
                "rows": [["2026-01-01", 10, "actual"], ["2026-03-01", 20, "actual"]]}
        original = copy.deepcopy(spec)
        result = compose(spec)
        self.assertEqual(result["chart"]["type"], "line")
        self.assertEqual(result["chart"]["series"][0]["values"], [10, 20])
        self.assertEqual(result["table"]["rows"], spec["rows"])
        self.assertEqual(result["chart"]["x_values"], [0, 59])
        self.assertIn("elapsed days", result["reason"])
        self.assertIn("1 other column", result["reason"])
        self.assertEqual(spec, original)
        spec["rows"].reverse()
        self.assertEqual(compose(spec)["chart"]["type"], "bar")

    def test_numeric_axes_use_scatter_and_explicit_series(self):
        result = compose({"headers": ["Time", "Height", "Weight"], "rows": [[2, 10, 50], [5, 20, 60]], "series": [2]})
        self.assertEqual(result["chart"]["type"], "scatter")
        self.assertEqual([(p["x"], p["y"]) for p in result["chart"]["series"][0]["points"]], [(2, 50), (5, 60)])
        self.assertEqual(result["table"]["headers"], ["Time", "Height", "Weight"])

    def test_missing_numeric_text_boolean_and_large_tables_are_not_coerced(self):
        for rows in ([["A", "12"], ["B", "20"]], [["A", 12], ["B", None]], [["A", True], ["B", False]], [[str(i), i] for i in range(251)]):
            with self.subTest(rows=rows[:2]):
                result = compose({"headers": ["Name", "Value"], "rows": rows})
                self.assertIsNone(result["chart"])
                self.assertEqual(result["table"]["rows"], rows)
        with self.assertRaises(ArtifactError):
            compose({"headers": ["Name", "Value"], "rows": [["A", None]], "presentation": "bar"})

    def test_explicit_table_can_switch_without_changing_source_values(self):
        html = render_block("april-data", json.dumps({"headers": ["Category", "Amount"], "rows": [["A", 0], ["B", -2]], "presentation": "table"}))
        self.assertIn('data-default-view="table"', html)
        self.assertIn('class="data-view-chart" hidden', html)
        self.assertIn('data-data-view="chart"', html)
        self.assertIn("-2", html)

    def test_html_is_escaped_and_layout_accepts_only_the_validated_dataset(self):
        spec = {"title": '<img src=x onerror="bad()">', "headers": ["Name", "Amount"], "rows": [["<script>bad()</script>", 2]]}
        html = render_block("april-data", json.dumps(spec))
        self.assertIsNotNone(html)
        self.assertNotIn("<script>", html)
        self.assertNotIn("<img", html)
        self.assertIn("&lt;script&gt;", html)
        layout = render_block("april-layout", json.dumps({"components": [{"kind": "april-data", "data": spec}]}))
        self.assertIn("data-presentation", layout)
        self.assertIn("april-data", BLOCK_GUIDANCE)
        for extra in ({"html": "<b>bad</b>"}, {"series": [True]}, {"series": [1, 1]}, {"x": -1}, {"presentation": "javascript"}):
            self.assertIsNone(render_block("april-data", json.dumps({**spec, **extra})))


if __name__ == "__main__":
    unittest.main()
