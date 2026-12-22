import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from response_evaluation import cases, capture_template, evaluate, compare_baseline, markdown_report
from response_evaluation_store import ResponseRuns
from workspace import WorkspaceStore
from chat import ChatError


class RegressionTests(unittest.TestCase):
    def test_desktop_cli_requires_evidence_and_review_even_for_complete_pairs(self):
        command = [sys.executable, str(Path(__file__).resolve().parents[1] / "scripts/evaluate_responses.py")]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.jsonl"
            subprocess.run([*command, "--desktop", "--template", "--output", str(path)], check=True)
            entries = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(len(entries), 188)
            self.assertFalse(any(r["case_id"].startswith(("realtime_", "real_time_audio_")) for r in entries))
            for row in entries:
                row.update(model="fixture", response="Offline test fixture")
            path.write_text("\n".join(json.dumps(r) for r in entries))
            result = subprocess.run([*command, "--desktop", "--input", str(path), "--require-reviewed"],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            summary = json.loads(result.stdout)["summary"]
            self.assertEqual((summary["complete_captures"], summary["reviewed_case_pairs"]), (188, 0))

    def captured(self):
        rows = [row for row in cases() if row["id"] == "answer_before_detail"]
        baseline = [capture_template(rows)[0]]
        baseline[0].update(model="model", response="69 items remain.", mode="text_only", guidance_sha256="old")
        return rows, baseline

    def test_real_matched_failure_is_flagged_but_wording_or_setting_change_is_not(self):
        rows, baseline = self.captured()
        current = [{**baseline[0], "response": "There are 69 items remaining.", "guidance_sha256": "new"}]
        report = compare_baseline(rows, current, baseline)
        self.assertFalse(report["baseline"]["regressions"])
        self.assertTrue(report["baseline"]["comparisons"][0]["app_guidance_changed"])
        current[0]["response"] = "70 items remain."
        report = compare_baseline(rows, current, baseline)
        self.assertEqual(report["baseline"]["regressions"][0]["check"], "contains '69'")
        current[0]["model"] = "different"
        self.assertFalse(compare_baseline(rows, current, baseline)["baseline"]["regressions"])
        self.assertFalse(compare_baseline(rows, current, baseline)["baseline"]["comparisons"][0]["comparable"])

    def test_partial_output_is_not_a_passing_capture_and_reports_include_human_criteria(self):
        rows, baseline = self.captured()
        partial = [{**baseline[0], "status": "stopped"}]
        report = evaluate(rows, partial)
        self.assertEqual(report["summary"]["complete_captures"], 0)
        self.assertEqual(report["results"][0]["mechanical_checks"], [])
        output = markdown_report(report)
        self.assertIn("capture_stopped", output)
        self.assertIn("correct answer directly", output)
        for invalid in (float("nan"), -1, "2"):
            with self.assertRaises(ValueError):
                evaluate(rows, [{**baseline[0], "elapsed_seconds": invalid}])

    def test_cli_regression_gate_and_no_overwrites(self):
        rows, baseline = self.captured()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "cases.json").write_text(json.dumps({"cases": rows}))
            (root / "baseline.jsonl").write_text(json.dumps(baseline[0]) + "\n")
            (root / "current.jsonl").write_text(json.dumps({**baseline[0], "response": "Incorrect answer"}) + "\n")
            command = [sys.executable, str(Path(__file__).resolve().parents[1] / "scripts/evaluate_responses.py"),
                       "--cases", str(root / "cases.json"), "--input", str(root / "current.jsonl"),
                       "--baseline", str(root / "baseline.jsonl"), "--fail-on-regression", "--format", "markdown"]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn("Baseline regressions", result.stdout)
            result = subprocess.run([*command, "--output", str(root / "current.jsonl")], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("Incorrect answer", (root / "current.jsonl").read_text())

    def test_saved_captures_are_account_scoped_and_restart_never_replays(self):
        rows, baseline = self.captured()
        store = WorkspaceStore(":memory:")
        try:
            chat = store.create("owner")
            runs = ResponseRuns(store)
            ident = runs.begin("owner", chat, rows, {"model": "model"})
            runs.capture("owner", ident, baseline[0])
            self.assertEqual(len(runs.list("owner")), 1)
            self.assertEqual(runs.list("other"), [])
            with self.assertRaises(ChatError): runs.get("other", ident)
            restarted = ResponseRuns(store)
            self.assertEqual(restarted.get("owner", ident)["status"], "stopped")
            self.assertEqual(restarted.get("owner", ident)["captures"][0]["response"], "69 items remain.")
            with self.assertRaises(ChatError): restarted.capture("owner", ident, baseline[0])
            restarted.review("owner", ident, rows[0]["id"], "april", "Correct and clear.")
            self.assertEqual(restarted.report("owner", ident)["report"]["summary"]["reviewed_captures"], 1)
        finally:
            store.db.close()


if __name__ == "__main__": unittest.main()
