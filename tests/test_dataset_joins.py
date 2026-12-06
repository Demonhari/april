import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from chat import ChatError
from data_analysis import DataError
from dataset_analysis import Dataset, DatasetSession, analyze, dispatch_dataset
from dataset_join import analyze_join
from experience_capabilities import ExperienceCapabilitiesMixin


def dataset(ident, columns, rows, sheet=""):
    text = json.dumps(rows)
    return Dataset(ident, ident + ".csv", hashlib.sha256(text.encode()).hexdigest(), len(text), tuple(columns), tuple(tuple(row) for row in rows), sheet=sheet)


class DatasetJoinTests(unittest.TestCase):
    def setUp(self):
        self.left = dataset("orders", ["customer", "amount"], [["001", "10"], ["001", "20"], ["2", "30"], ["", "40"], ["missing", "50"]])
        self.right = dataset("customers", ["id", "region"], [["001", "East"], ["2", "West"], ["", "Unknown"], ["1", "Other"]])
        self.spec = {"left_on": ["customer"], "right_on": ["id"], "how": "left", "relationship": "many_to_one", "query": {"operation": "rows"}}

    def test_left_join_preserves_ids_missing_semantics_and_full_aggregate_coverage(self):
        result = analyze_join(self.left, self.right, self.spec)
        self.assertEqual(result["columns"], ["left.customer", "left.amount", "right.id", "right.region"])
        self.assertEqual(result["rows"][0], ["001", "10", "001", "East"])
        self.assertEqual(result["rows"][-2], ["", "40", "", ""])
        self.assertEqual(result["join"]["matched_pairs"], 3)
        self.assertEqual(result["join"]["unmatched_left_rows"], 2)
        self.assertEqual(result["join"]["unmatched_right_rows"], 2)
        grouped = analyze_join(self.left, self.right, {**self.spec, "query": {"operation": "aggregate", "columns": ["left.amount"], "group_by": ["right.region"], "limit": 1}})
        self.assertEqual(grouped["matched_rows"], 5)
        self.assertEqual(grouped["group_count"], 3)
        self.assertEqual(grouped["groups"][0]["columns"][0]["sum"], 90)
        self.assertEqual(grouped["next_offset"], 1)

    def test_composite_full_join_never_matches_blank_key_components(self):
        left = dataset("left", ["id", "year"], [["x", "2026"], ["x", ""], ["y", "2026"]])
        right = dataset("right", ["id", "year"], [["x", "2026"], ["x", ""], ["z", "2026"]])
        result = analyze_join(left, right, {"left_on": ["id", "year"], "right_on": ["id", "year"], "how": "full", "relationship": "one_to_one"})
        self.assertEqual(result["total_rows"], 5)
        self.assertEqual(result["join"]["matched_pairs"], 1)
        self.assertEqual(result["join"]["missing_left_keys"], 1)
        self.assertEqual(result["join"]["missing_right_keys"], 1)

    def test_duplicate_cardinality_rejected_unless_explicit_and_output_bounded(self):
        repeated = dataset("duplicate", ["id"], [["001"], ["001"]])
        with self.assertRaisesRegex(DataError, "right keys are not unique"):
            analyze_join(self.left, repeated, self.spec)
        result = analyze_join(self.left, repeated, {**self.spec, "relationship": "many_to_many", "how": "inner"})
        self.assertEqual(result["total_rows"], 4)
        self.assertEqual(result["join"]["right_duplicate_key_rows"], 1)
        huge = dataset("huge", ["id"], [["001"]] * 400)
        with self.assertRaisesRegex(DataError, "exceed 100,000"):
            analyze_join(huge, huge, {"left_on": ["id"], "right_on": ["id"], "relationship": "many_to_many"})
        with patch("dataset_join.MAX_JOIN_BYTES", 3), self.assertRaisesRegex(DataError, "expanded text"):
            analyze_join(self.left, self.right, self.spec)

    def test_join_tools_require_both_selected_opaque_ids_and_reject_extra_fields(self):
        call = {"name": "datasets.join", "arguments": json.dumps({"left_id": "orders", "right_id": "customers", "join_json": json.dumps(self.spec)})}
        self.assertIn("error", dispatch_dataset({"orders": self.left}, call))
        result = dispatch_dataset({"orders": self.left, "customers": self.right}, call)
        self.assertEqual(result["total_rows"], 5)
        for bad in ({**self.spec, "sql": "select * from secrets"}, {**self.spec, "left_on": ["../private"]}, {**self.spec, "right_on": ["id", "region"]}):
            with self.assertRaises(DataError):
                analyze_join(self.left, self.right, bad)

    def test_recipe_identity_changes_with_keys_and_selected_worksheet(self):
        first = analyze_join(self.left, self.right, self.spec)["dataset"]["sha256"]
        self.assertEqual(first, analyze_join(self.left, self.right, {**self.spec, "query": {"operation": "profile"}})["dataset"]["sha256"])
        other_sheet = Dataset(**{**self.right.__dict__, "sheet": "Another sheet"})
        self.assertNotEqual(first, analyze_join(self.left, other_sheet, self.spec)["dataset"]["sha256"])

    def test_numeric_sort_paginates_stably_with_invalid_values_last(self):
        data = dataset("data", ["id", "value"], [["first", "2"], ["missing", ""], ["bad", "NaN"], ["ten", "10"], ["second", "2"]])
        spec = {"operation": "rows", "order_by": [{"column": "value", "direction": "desc", "type": "number"}], "limit": 2}
        result = analyze(data, spec)
        self.assertEqual([row[0] for row in result["rows"]], ["ten", "first"])
        next_page = analyze(data, {**spec, "offset": result["next_offset"]})
        self.assertEqual([row[0] for row in next_page["rows"]], ["second", "missing"])
        with self.assertRaises(DataError):
            analyze(data, {**spec, "operation": "aggregate"})

    def test_quality_counts_exact_duplicates_missing_and_mixed_types(self):
        data = dataset("quality", ["id", "value"], [["a", "10"], ["a", "10"], ["b", "unknown"], ["", " "], [" c ", "5"]])
        result = analyze(data, {"operation": "quality"})
        self.assertEqual(result["duplicate_rows"], 1)
        first, values = result["columns"]
        self.assertEqual(first["duplicate_present_count"], 1)
        self.assertEqual(first["missing_count"], 1)
        self.assertEqual(first["whitespace_count"], 1)
        self.assertFalse(first["unique_complete_key"])
        self.assertTrue(values["mixed_numeric_text"])
        self.assertEqual(values["numeric_count"], 3)

    def test_frequency_uses_all_present_values_and_paginates_exact_counts(self):
        data = dataset("freq", ["group", "value"], [["keep", "A"], ["keep", "A"], ["keep", "a"], ["keep", " "], ["skip", "A"]])
        spec = {"operation": "frequency", "columns": ["value"], "limit": 1,
                "filters": [{"column": "group", "operator": "eq", "value": "keep"}]}
        first = analyze(data, spec)
        self.assertEqual((first["matched_rows"], first["present_count"], first["missing_count"]), (4, 3, 1))
        self.assertEqual(first["values"], [{"value": "A", "count": 2, "fraction_of_present": 2/3}])
        second = analyze(data, {**spec, "offset": first["next_offset"]})
        self.assertEqual(second["values"][0]["value"], "a")
        self.assertIsNone(second["next_offset"])
        with self.assertRaises(DataError):
            analyze(data, {**spec, "columns": ["group", "value"]})

    def test_export_rejects_account_change_or_closed_selection_during_save(self):
        class Host(ExperienceCapabilitiesMixin):
            owner = "owner"
            def _require(self): return self.owner
            def _action(self, fn): return fn()
            def _save_bytes(self, path, raw): self.saved = raw; return True
        host = Host(); host._datasets = DatasetSession(); host.saved = None
        for source in (self.left, self.right): host._datasets.add("owner", source)
        def changed(*args, **kwargs): host.owner = "other"; return Path("/tmp/reviewed-result.json")
        host._pick = changed
        with self.assertRaisesRegex(ChatError, "account changed"):
            host.export_dataset_join_result("orders", "customers", self.spec)
        self.assertIsNone(host.saved)
        host.owner = "owner"
        def closed(*args, **kwargs): host._datasets.remove("owner", "customers"); return Path("/tmp/reviewed-result.json")
        host._pick = closed
        with self.assertRaisesRegex(DataError, "closed"):
            host.export_dataset_join_result("orders", "customers", self.spec)
        self.assertIsNone(host.saved)
