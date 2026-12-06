"""Scored quality checks remain explicit observations of actual captures."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from chat import ChatError
from response_evaluation import (cases, capture_template, evaluate, compare_baseline,
                                 markdown_report, validate_human_review)
from response_evaluation_store import ResponseRuns
from workspace import WorkspaceStore


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class ResponseQualityReviewTests(unittest.TestCase):
    def fixture(self, case_id="answer_before_detail"):
        rows = [row for row in cases() if row["id"] == case_id]
        records = capture_template(rows)
        for record in records:
            record.update(model="same-model", mode="text_only" if rows[0]["kind"] == "text" else "manual",
                          response="69 items remain.")
        return rows, records

    def reviewed(self, case, record, score=4):
        return {**record, "human_review": {"notes": "Inspected this exact response.",
                  "scores": {dimension: score for dimension in case["rubric"]},
                  "verdict": "meets_criteria", "response_sha256": digest(record["response"])}}

    def test_case_catalog_distinguishes_real_manual_workflows_from_live_text(self):
        rows = cases()
        self.assertEqual(len(rows), 100)
        self.assertEqual(sum(row["live_text"] for row in rows), 40)
        self.assertEqual({row["kind"] for row in rows}, {"text", "tool", "evidence", "artifact", "memory"})
        for row in rows:
            if row["kind"] != "text":
                self.assertFalse(row["live_text"])
                self.assertTrue(row["setup"])
                self.assertTrue(row["required_evidence"])

    def test_each_score_is_human_and_bound_to_exact_complete_matching_response(self):
        rows, records = self.fixture()
        records[0] = self.reviewed(rows[0], records[0])
        report = evaluate(rows, records)
        self.assertEqual(report["summary"]["scored_captures"], 1)
        self.assertEqual(report["results"][0]["human_review_status"], "scored")
        self.assertEqual(report["model_calls"], 0)
        self.assertNotIn("parity_score", report)
        self.assertNotIn("overall_score", report)
        records[0]["response"] += " Changed after review."
        report = evaluate(rows, records)
        self.assertEqual(report["results"][0]["human_review_status"], "stale")
        self.assertEqual(report["summary"]["scored_captures"], 0)
        for change in ({"status": "stopped"}, {"status": "failed"}, {"input_sha256": "wrong"}, {"response": ""}):
            record = self.reviewed(rows[0], {**records[1], **change})
            report = evaluate(rows, [record])
            self.assertEqual(report["summary"]["scored_captures"], 0)
            self.assertEqual(report["results"][0]["human_review_status"], "capture_not_complete")

    def test_legacy_notes_unassessed_dimensions_and_invalid_scores_cannot_be_full_scores(self):
        rows, records = self.fixture()
        records[0]["human_review"] = {"notes": "Looks useful"}
        self.assertEqual(evaluate(rows, records)["results"][0]["human_review_status"], "unbound_observations")
        records[0] = self.reviewed(rows[0], records[0])
        records[0]["human_review"]["scores"]["correctness"] = None
        self.assertEqual(evaluate(rows, records)["results"][0]["human_review_status"], "partially_scored")
        for score in (True, -1, 5, 2.5, "4", float("nan")):
            records[0]["human_review"]["scores"]["correctness"] = score
            with self.assertRaises(ValueError): evaluate(rows, records)
        with self.assertRaises(ValueError): validate_human_review({"scores": {"invented_parity": 4}})

    def test_manual_comparisons_require_same_context_and_visible_evidence_coverage(self):
        rows, records = self.fixture("artifact_numeric_consistency")
        report = evaluate(rows, records)
        self.assertFalse(report["comparisons"][0]["matched_setup"])
        self.assertIn("digest", report["comparisons"][0]["limitations"][-1])
        self.assertEqual(report["summary"]["captures_missing_evidence"], 2)
        for record in records:
            record["context_sha256"] = digest("same fixture manifest")
        records[0]["evidence"] = [{"kind": "artifact", "status": "observed", "summary": "Opened and inspected the workbook.", "sha256": digest("workbook bytes")},
                                   {"kind": "render", "status": "failed", "summary": "Rendering failed."},
                                   {"kind": "observation", "status": "observed", "summary": "The actual cell total is 5500."}]
        report = evaluate(rows, records)
        self.assertTrue(report["comparisons"][0]["matched_setup"])
        self.assertEqual(report["results"][0]["evidence_coverage"]["missing"], ["render"])
        self.assertFalse(report["results"][0]["evidence_coverage"]["independently_verified"])
        self.assertIn("Missing: render", markdown_report(report))
        records[1]["context_sha256"] = digest("different fixture")
        self.assertFalse(evaluate(rows, records)["comparisons"][0]["matched_setup"])

    def test_malformed_observations_are_rejected_and_legacy_evidence_is_not_verification(self):
        rows, records = self.fixture("source_honesty")
        records[0]["evidence"] = ["The assistant claimed to inspect the repository."]
        self.assertEqual(evaluate(rows, records)["results"][0]["evidence_coverage"]["supplied"], [])
        for evidence in ({"kind": "tool_result", "status": "observed", "summary": ""},
                         {"kind": [], "status": "observed", "summary": "x"},
                         {"kind": "source", "status": "invented", "summary": "x"},
                         {"kind": "artifact", "status": "observed", "summary": "x", "sha256": "bad"}):
            records[0]["evidence"] = [evidence]
            with self.assertRaises(ValueError): evaluate(rows, records)

    def test_human_score_changes_are_not_mechanical_regressions(self):
        rows, records = self.fixture()
        before = [self.reviewed(rows[0], records[0], 4)]
        after = [self.reviewed(rows[0], records[0], 2)]
        report = compare_baseline(rows, after, before)
        self.assertFalse(report["baseline"]["regressions"])
        changes = report["baseline"]["comparisons"][0]["human_score_changes"]
        self.assertEqual(len(changes), len(rows[0]["rubric"]))
        self.assertEqual(changes[0]["before"], 4)
        self.assertEqual(changes[0]["after"], 2)
        after[0]["effort"] = "different"
        self.assertFalse(compare_baseline(rows, after, before)["baseline"]["comparisons"][0]["human_score_changes"])

    def test_manual_case_cannot_be_marked_as_a_live_text_run(self):
        rows, _ = self.fixture("source_honesty")
        rows[0]["live_text"] = True
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cases.json"
            path.write_text(json.dumps({"cases": rows}))
            with self.assertRaisesRegex(ValueError, "manual"):
                cases(path)


class ResponseReviewStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)
        self.runs = ResponseRuns(self.store)
        self.chat = self.store.create("owner")
        self.rows = [row for row in cases() if row["id"] == "answer_before_detail"]
        self.record = capture_template(self.rows)[0]
        self.record.update(response="69 items remain.", model="model", mode="text_only")
        self.run = self.runs.begin("owner", self.chat, self.rows, {}, source="imported", records=[self.record])

    def review(self, **changes):
        return {"notes": "Checked the arithmetic and wording.", "scores": {"correctness": 4, "instruction_following": 4, "usefulness": 4},
                "verdict": "meets_criteria", "expected_response_sha256": digest(self.record["response"]), **changes}

    def test_structured_review_is_account_scoped_and_response_bound(self):
        with self.assertRaises(ChatError): self.runs.review("other", self.run, self.rows[0]["id"], "april", self.review())
        with self.assertRaisesRegex(ChatError, "changed"):
            self.runs.review("owner", self.run, self.rows[0]["id"], "april", self.review(expected_response_sha256=digest("old response")))
        self.assertEqual(self.runs.get("owner", self.run)["captures"][0]["human_review"], {})
        self.runs.review("owner", self.run, self.rows[0]["id"], "april", self.review())
        report = self.runs.report("owner", self.run)["report"]
        self.assertEqual(report["summary"]["scored_captures"], 1)
        self.assertEqual(report["results"][0]["human_review"]["response_sha256"], digest(self.record["response"]))

    def test_running_review_and_invalid_scores_do_not_mutate_saved_captures(self):
        active = self.runs.begin("owner", self.chat, self.rows, {}, records=[self.record])
        with self.assertRaisesRegex(ChatError, "stop"):
            self.runs.review("owner", active, self.rows[0]["id"], "april", self.review())
        with self.assertRaises(ChatError):
            self.runs.review("owner", self.run, self.rows[0]["id"], "april", self.review(scores={"correctness": True}))
        self.assertEqual(self.runs.get("owner", self.run)["captures"][0]["human_review"], {})


if __name__ == "__main__":
    unittest.main()
