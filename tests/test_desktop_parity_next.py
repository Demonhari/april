"""Focused offline regression tests for the fifth desktop parity batch."""
import asyncio
import json
import threading
import unittest
from unittest.mock import patch

from connected_search import execute_search
from dataset_analysis import Dataset, analyze
from render_cache import MessageRenderCache
from rich_components import render
from semantic_recall import rerank_recall
from space_formula_preview import calculated_rows
from task_guidance import execution_plan, execution_guidance
from tool_parallel import immutable_read_key
from voice_metrics import summarize_turns


class IntentAndEvidenceTests(unittest.TestCase):
    def test_no_commit_does_not_turn_implementation_into_inspection(self):
        schemas = [{"type": "namespace", "name": "execution", "tools": [{"name": "run"}]}]
        for request in ("Fix the code and run tests. Do not commit.",
                        "Implement the repository fix; no commits."):
            plan = execution_plan(request, {}, schemas)
            self.assertIn("change", [step["phase"] for step in plan["steps"]])
            self.assertIn("publication restriction", execution_guidance(request, {}, schemas))
            self.assertFalse(plan["grants_changed"])
        plan = execution_plan("Review the repository; do not edit.", {}, schemas)
        self.assertNotIn("change", [step["phase"] for step in plan["steps"]])

    def test_cache_requires_actual_pin_and_excludes_mutable_root(self):
        def key(name, args):
            return immutable_read_key({"namespace": "github", "name": name, "arguments": json.dumps(args)})
        sha = "a" * 40
        self.assertIsNotNone(key("read_file_lines", {"ref": sha, "path": "a.py"}))
        self.assertIsNone(key("read_repository", {"ref": sha, "path": ""}))
        self.assertIsNone(key("read_file_lines", {"ref": "main", "nested": {"ref": sha}}))

    def test_duplicate_recall_passages_embed_once(self):
        calls = []
        def embed(text):
            calls.append(text)
            return [1, 0]
        rows = [{"title": "First", "body": "identical"},
                {"title": "Second", "body": "identical"}]
        result = rerank_recall("query", rows, [], embedder=embed)
        self.assertEqual(calls.count("identical"), 1)
        self.assertEqual(result["mode"], "semantic")


class AnalysisTests(unittest.TestCase):
    def dataset(self, rows):
        return Dataset("id", "data.csv", "a"*64, 20, ("x", "y"), tuple(rows))

    def test_regression_full_pairs_and_exclusions(self):
        data = self.dataset((("1","3"), ("2","5"), ("3","7"), ("","8"), ("4","bad")))
        result = analyze(data, {"operation":"regression", "columns":["x","y"]})
        self.assertEqual(result["paired_rows"], 3)
        self.assertEqual(result["excluded_rows"], 2)
        self.assertAlmostEqual(result["slope"], 2)
        self.assertAlmostEqual(result["intercept"], 1)
        self.assertAlmostEqual(result["r_squared"], 1)
        constant = analyze(self.dataset((("1","3"),("1","4"))), {"operation":"regression","columns":["x","y"]})
        self.assertIsNone(constant["slope"])
        self.assertEqual(constant["fit_status"], "constant x")

    def test_formula_preview_only_and_unsupported_remains_unavailable(self):
        spec = {"rows":[[2,4,{"formula":"=MEDIAN(A1:B1)"},{"formula":"=SQRT(B1)"},{"formula":"=ROUND(-2.5,0)"},
                        {"formula":"=POWER(A1,3)"},{"formula":"=50%"},{"formula":"=IF(1,2,3)"}]]}
        output = calculated_rows(spec)[0]["rows"][0]
        self.assertEqual([cell.split(" → ")[-1] for cell in output[2:]], ["3","2","-3","8","0.5","Not calculated locally"])
        self.assertEqual(spec["rows"][0][4], {"formula":"=ROUND(-2.5,0)"})

    def test_date_component_is_data_only(self):
        html = render("april-form", {"title":"Dates","fields":[{"id":"start","label":"Start date","type":"date"}]})
        self.assertIn('type="date"', html)
        self.assertIn("Nothing is sent automatically", html)

    def test_fast_voice_mode_is_distinct(self):
        report = summarize_turns([{"id":"one","endpointing":"fast","completion_reason":"recognizer_final","finalization_ms":50}])
        self.assertEqual(report["endpointing_modes"]["fast"]["sample_count"], 1)


class CacheTests(unittest.TestCase):
    def test_clear_invalidates_inflight_render(self):
        cache = MessageRenderCache()
        row = {"id":1,"status":"complete","body":"private"}
        entered, release = threading.Event(), threading.Event()
        def renderer(value):
            entered.set()
            if not release.wait(3):
                raise RuntimeError("test timeout")
            return value
        thread = threading.Thread(target=lambda: cache.render("owner","chat",row,renderer))
        thread.start()
        try:
            self.assertTrue(entered.wait(3))
            cache.clear()
        finally:
            release.set()
            thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(cache.bytes, 0)
        self.assertFalse(cache.entries)


class SearchBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_shared_budget_preserves_later_sources(self):
        request = {"namespace":"connected_search","name":"search","call_id":"test",
                   "arguments":json.dumps({"query":"topic","providers":["gmail","drive"],"limit":4})}
        async def execute(call):
            if call["namespace"] == "connected_gmail":
                return {"messages":[{"id":str(i),"snippet":"a"*900} for i in range(4)]}
            return {"files":[{"id":str(i),"name":"b"*300} for i in range(4)]}
        with patch("connected_search.RESULT_BUDGET", 2200):
            result = await execute_search(request, ("gmail","drive"), execute)
        self.assertTrue(all(source["shown"] >= 1 for source in result["sources"]))
        self.assertTrue(all("coverage_note" in source for source in result["sources"] if source["omitted_from_preview"]))


if __name__ == "__main__":
    unittest.main()
