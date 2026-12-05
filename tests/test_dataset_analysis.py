import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from data_analysis import DataError
from dataset_analysis import DatasetSession, analyze, dispatch_dataset, load_dataset


class DatasetAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def dataset(self, text="region,amount,cost\nA,10,2\nB,20,4\nA,,6\nB,no,8\nA,30,10\n"):
        path = self.root / "values.csv"
        path.write_text(text)
        return load_dataset(path)

    def test_complete_large_csv_statistics_and_source_identity(self):
        dataset = self.dataset("x,y\n" + "".join(f"{i},{i*2}\n" for i in range(5000)))
        result = analyze(dataset, {"operation": "profile", "columns": ["x"]})
        self.assertEqual(result["total_rows"], 5000)
        self.assertEqual(result["columns"][0]["sum"], sum(range(5000)))
        self.assertEqual(len(result["dataset"]["sha256"]), 64)
        (self.root / "values.csv").write_text("changed")
        self.assertEqual(analyze(dataset, {"operation":"profile", "columns":["x"]})["columns"][0]["numeric_count"], 5000)

    def test_missing_nonnumeric_and_exact_filtered_group_coverage(self):
        dataset = self.dataset()
        result = analyze(dataset, {"operation":"aggregate", "columns":["amount"], "group_by":["region"]})
        self.assertEqual(result["groups"][0]["columns"][0]["sum"], 40)
        self.assertEqual(result["groups"][0]["columns"][0]["missing_count"], 1)
        self.assertEqual(result["groups"][1]["columns"][0]["nonnumeric_count"], 1)
        result = analyze(dataset, {"operation":"profile", "columns":["cost"], "filters":[{"column":"amount", "operator":"gte", "value":"20"}]})
        self.assertEqual(result["matched_rows"], 2)
        self.assertEqual(result["columns"][0]["sum"], 14)

    def test_rows_paginate_without_omitting_results(self):
        dataset = self.dataset()
        first = analyze(dataset, {"operation":"rows", "limit":2})
        second = analyze(dataset, {"operation":"rows", "limit":2, "offset":first["next_offset"]})
        third = analyze(dataset, {"operation":"rows", "limit":2, "offset":second["next_offset"]})
        self.assertEqual(first["rows"]+second["rows"]+third["rows"], [list(row) for row in dataset.rows])
        self.assertIsNone(third["next_offset"])

    def test_output_budget_pages_actual_rows_and_rejects_single_huge_row(self):
        dataset = self.dataset("a,b,c,d\n" + "".join(",".join(["x"*30000]*4)+"\n" for _ in range(3)))
        with self.assertRaises(DataError): analyze(dataset, {"operation":"rows"})
        result = analyze(dataset, {"operation":"rows", "columns":["a", "b"]})
        self.assertEqual(len(result["rows"]), 1)
        self.assertEqual(result["next_offset"], 1)

    def test_group_pages_count_all_groups(self):
        dataset = self.dataset("group,value\na,1\nb,2\nc,3\n")
        result = analyze(dataset, {"operation":"aggregate", "group_by":["group"], "columns":["value"], "limit":1})
        self.assertEqual(result["group_count"], 3)
        self.assertEqual(result["matched_rows"], 3)
        self.assertEqual(result["next_offset"], 1)

    def test_histogram_edges_constant_and_subnormal(self):
        dataset = self.dataset("x\n0\n1\n2\n3\n4\n")
        result = analyze(dataset, {"operation":"histogram", "columns":["x"], "bins":2})
        self.assertEqual([row["count"] for row in result["bins"]], [2,3])
        self.assertTrue(result["bins"][-1]["upper_inclusive"])
        tiny = self.dataset("x\n5e-324\n1e-323\n")
        self.assertEqual(sum(row["count"] for row in analyze(tiny, {"operation":"histogram", "columns":["x"]})["bins"]), 2)

    def test_correlations_pairwise_missing_and_constant(self):
        dataset = self.dataset("a,b,c\n1,2,0\n2,4,0\n,8,0\n3,,0\n")
        result = analyze(dataset, {"operation":"correlation", "columns":["a", "b", "c"]})
        self.assertEqual(result["pairs"][0]["paired_rows"], 2)
        self.assertAlmostEqual(result["pairs"][0]["correlation"], 1)
        self.assertIsNone(result["pairs"][1]["correlation"])
        large = self.dataset("a,b\n1e99,2e99\n2e99,4e99\n3e99,6e99\n")
        self.assertAlmostEqual(analyze(large, {"operation":"correlation"})["pairs"][0]["correlation"], 1)

    def test_invalid_queries_and_unsafe_filters_fail_closed(self):
        dataset = self.dataset()
        bad = [[], {"sql":"select *"}, {"operation":"execute"}, {"columns":[{}]},
               {"columns":["amount", "amount"]}, {"group_by":[[]]}, {"offset":True}, {"bins":0},
               {"filters":[{"column":"amount", "operator":"gte", "value":"nan"}]},
               {"filters":[{"column":"missing", "operator":"eq", "value":""}]}]
        for query in bad:
            with self.subTest(query=query), self.assertRaises(DataError): analyze(dataset, query)

    def test_native_selection_rejects_symlinks_nonrectangular_and_duplicate_headers(self):
        dataset = self.dataset()
        linked = self.root / "linked.csv"
        linked.symlink_to(self.root / "values.csv")
        with self.assertRaises(DataError): load_dataset(linked)
        for text in ("a,a\n1,2", "a,b\n1,2,3", "a\n"+"x"*32769):
            with self.assertRaises(DataError): self.dataset(text)

    def test_dataset_row_limit_is_all_or_nothing(self):
        path = self.root / "bounded.csv"
        path.write_text("x\n1\n2\n3\n")
        with patch("dataset_analysis.MAX_ROWS", 2), self.assertRaises(DataError): load_dataset(path)

    def test_blank_rows_and_sparse_worksheet_indices_count_toward_scan_budget(self):
        path = self.root / "blank.csv"
        path.write_text("value\n\n\n\n1\n")
        with patch("dataset_analysis.MAX_ROWS", 2), self.assertRaisesRegex(DataError, "including blank rows"):
            load_dataset(path)
        from openpyxl import Workbook
        book = Workbook(); book.active["A1"] = "value"; book.active["A1000"] = 1
        sparse = self.root / "sparse.xlsx"; book.save(sparse); book.close()
        with patch("dataset_analysis.MAX_ROWS", 2), self.assertRaisesRegex(DataError, "including blank rows"):
            load_dataset(sparse)

    def test_xlsx_sheet_selection_cached_values_and_formula_exclusion(self):
        from openpyxl import Workbook
        path = self.root / "workbook.xlsx"
        book = Workbook(); first = book.active; first.title = "Summary"; first.append(["x", "formula"]); first.append([2, "=1+1"])
        other = book.create_sheet("Detail"); other.append(["value"]); other.append([9]); book.save(path); book.close()
        dataset = load_dataset(path)
        self.assertEqual(dataset.sheet, "Summary")
        self.assertEqual(dataset.rows, (("2", ""),))
        self.assertIn("cached", dataset.note)
        self.assertEqual(load_dataset(path, "Detail").rows, (("9",),))
        with self.assertRaises(DataError): load_dataset(path, "No sheet")

    def test_xlsx_rejects_entity_declarations(self):
        path = self.root / "bad.xlsx"
        with zipfile.ZipFile(path, "w") as archive: archive.writestr("xl/evil.xml", '<!DOCTYPE x [<!ENTITY x "bad">]><x/>')
        with self.assertRaisesRegex(DataError, "entity"): load_dataset(path)

    def test_account_scoping_revocation_and_turn_snapshot(self):
        dataset = self.dataset(); session = DatasetSession(); session.add("owner", dataset)
        turn = session.snapshots("owner", [dataset.id])
        with self.assertRaises(DataError): session.snapshots("other", [dataset.id])
        session.remove("owner", dataset.id)
        self.assertEqual(session.list("owner"), [])
        self.assertEqual(analyze(turn[dataset.id], {"operation":"rows"})["matched_rows"], 5)
        with self.assertRaises(DataError): session.snapshots("owner", [dataset.id])

    def test_model_dispatch_never_accepts_paths_or_unselected_ids(self):
        dataset = self.dataset()
        for ident in ("/etc/passwd", "other", {}, None):
            result = dispatch_dataset({dataset.id:dataset}, {"name":"datasets.analyze", "arguments":json.dumps({"dataset_id":ident, "query_json":"{}"})})
            self.assertIn("error", result)
        result = dispatch_dataset({dataset.id:dataset}, {"name":"datasets.analyze", "arguments":json.dumps({"dataset_id":dataset.id, "query_json":json.dumps({"operation":"profile", "columns":["amount"]})})})
        self.assertEqual(result["columns"][0]["sum"], 60)


if __name__ == "__main__": unittest.main()
