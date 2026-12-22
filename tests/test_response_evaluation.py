import tempfile
import hashlib
import unittest
from pathlib import Path
from response_evaluation import (cases, capture_template, checklist_row, compare_baseline,
                                 evaluate, mechanical_checks)


class ResponseEvaluationTests(unittest.TestCase):
    def test_numeric_checks_reject_substrings_of_different_quantities(self):
        for target, good, bad in [
            ("69", "Remaining:69.", ["169", "690", "69.5", "-69", "4.69"]),
            ("3/10", "3/10.", ["13/10", "3/100"]),
            ("10:00", "10:00–10:30", ["110:00", "10:001"]),
            ("1200", "£1,200.00", ["£12,000", "1200.5"]),
        ]:
            case = {"checks": {"contains_all": [target], "excludes_any": [target]}}
            for response in [good, *bad]:
                checks = mechanical_checks(case, response)
                self.assertEqual([c["passed"] for c in checks], [response == good, response != good], response)

    def test_metadata_drift_and_blank_settings_never_produce_a_matched_pair(self):
        rows = cases()[:1]
        records = [checklist_row(rows[0], r) for r in capture_template(rows)]
        for rec in records:
            rec.update(model="fixture", response="മലയാളം")
        self.assertTrue(evaluate(rows, records)["comparisons"][0]["matched_setup"])
        for field, value in (("prior_messages", []), ("case_prompt", "Edited"), ("setup", ["Changed"]),
                             ("required_evidence", ["artifact"])):
            pair = [{**records[0], field: value}, records[1]]
            report = evaluate(rows, pair)
            self.assertFalse(report["comparisons"][0]["matched_setup"])
            self.assertEqual(report["results"][0]["status"], "input_mismatch")
        for key in ("model", "effort", "mode", "memory"):
            pair = [{**r, key: " "} for r in records]
            report = compare_baseline(rows, pair, pair)
            self.assertFalse(report["comparisons"][0]["matched_setup"])
            self.assertFalse(any(item["comparable"] for item in report["baseline"]["comparisons"]))

    def test_stale_negative_verdict_is_not_applied_to_a_corrected_capture(self):
        rows = [row for row in cases() if row["id"] == "answer_before_detail"]
        records = capture_template(rows)
        for rec in records:
            rec.update(model="fixture", mode="text_only", response="69")
        records[0]["human_review"] = {"verdict": "needs_changes", "response_sha256": "0"*64}
        report = evaluate(rows, records)
        self.assertEqual(report["results"][0]["human_review_status"], "stale")
        self.assertEqual(report["comparisons"][0]["review_status"], "incomplete_review")

    def test_missing_outputs_never_become_passes_or_parity_scores(self):
        rows=cases();result=evaluate(rows,capture_template(rows))
        self.assertEqual(result["model_calls"],0)
        self.assertTrue(all(row["status"]=="missing_response" for row in result["results"]))
        self.assertTrue(all(not row["matched_setup"] for row in result["comparisons"]))

    def test_language_regression_and_mismatched_settings_are_visible(self):
        rows=cases()[:1];records=capture_template(rows)
        for record in records:record.update(model="same-model",effort="high",response="മലയാളത്തിൽ ഒരു വിശദീകരണം.")
        records[0]["response"]="தமிழில் ஒரு விளக்கம்."
        records[1]["effort"]="max"
        result=evaluate(rows,records)
        self.assertFalse(result["comparisons"][0]["matched_setup"])
        self.assertIn("effort",result["comparisons"][0]["limitations"][0])
        self.assertTrue(any(not row["passed"] for row in result["results"][0]["mechanical_checks"]))
        self.assertEqual(result["results"][1]["status"],"needs_human_review")

    def test_changed_input_and_duplicates_rejected(self):
        rows=cases()[:1];records=capture_template(rows)
        records[0].update(response="A response",input_sha256="wrong")
        self.assertEqual(evaluate(rows,records)["results"][0]["status"],"input_mismatch")
        with self.assertRaises(ValueError):evaluate(rows,[records[0],records[0]])

    def test_review_readiness_requires_current_scores_verdict_and_evidence(self):
        rows=[{"id":"review", "history":[], "prompt":"Inspect the given source", "checks":{}, "rubric":["evidence"], "required_evidence":["source"]}]
        records=capture_template(rows)
        for record in records:
            record.update(model="same-model", mode="research", response="Observed source",elapsed_seconds=2)
            record["human_review"]={"scores":{"evidence":4},"verdict":"meets_criteria","response_sha256":hashlib.sha256(b"Observed source").hexdigest()}
        report=evaluate(rows,records)
        self.assertEqual(report["comparisons"][0]["review_status"],"incomplete_review")
        self.assertIn("missing observed evidence"," ".join(report["comparisons"][0]["review_gaps"]))
        for record in records:record["evidence"]=[{"kind":"source","status":"observed","summary":"Exact source reviewed"}]
        report=evaluate(rows,records)
        self.assertEqual(report["summary"]["reviewed_case_pairs"],1)
        self.assertEqual(report["comparisons"][0]["captured_latency"]["difference_seconds"],0)
        records[1]["response"]="Different response after review"
        self.assertEqual(evaluate(rows,records)["comparisons"][0]["review_status"],"incomplete_review")
        records[1]["effort"]="high"
        self.assertIsNone(evaluate(rows,records)["comparisons"][0]["captured_latency"])


if __name__=="__main__":unittest.main()
