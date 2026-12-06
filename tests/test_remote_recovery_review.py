"""Recovery must retain bounded source evidence without unlocking repeat work."""
import json
from pathlib import Path
import tempfile
import unittest

from chat import ToolBudgetReached
from remote_recovery import evidence_window, resume_context
from remote_worker import Worker, RemoteError, namespace
from tests.test_remote_worker import OWNER, SPEC, TOKEN, configuration


class EvidenceWindowTests(unittest.TestCase):
    def test_oversized_receipt_does_not_hide_later_receipts_or_change_array_shape(self):
        recent = {"tool": "read", "result": {"text": "പരിശോധന" * 2}}
        rows, omitted = evidence_window([
            {"result": {"text": "x" * 1000}}, recent,
            {"result": {"text": "x" * 1000}},
        ], budget=250, limit=4, omitted=3)
        self.assertEqual(rows, [recent])
        self.assertEqual(omitted, 5)
        self.assertLessEqual(len(json.dumps(rows, ensure_ascii=False).encode()), 250)

    def test_legacy_truncation_envelope_reports_missing_receipts(self):
        context = resume_context({"id": "old", "state": "paused",
                                  "evidence": {"truncated": True, "excerpt": "partial JSON"}})
        self.assertEqual(context["evidence"], [])
        self.assertEqual(context["evidence_omitted"], 1)
        self.assertFalse(context["evidence_omission_count_known"])

    def test_inherited_observations_remain_source_bound_with_explicit_omissions(self):
        context = resume_context({"id": "child", "state": "paused", "evidence_omitted": 2,
                                  "evidence": [{"tool": "read", "result": {"value": "child result"}}]},
                                 {"source_job": "parent", "evidence_omitted": 3,
                                  "evidence": [{"source_job": "parent", "tool": "read", "result": {"value": "parent result"}}]})
        self.assertEqual([row["source_job"] for row in context["evidence"]], ["parent", "child"])
        self.assertEqual(context["evidence_omitted"], 5)


class RecoveryPersistenceReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "worker.sqlite"
        self.owner = namespace(OWNER)
        self.worker = Worker(self.path, configuration())
        self.addCleanup(lambda: self.worker.db.close())

    def paused(self, key="original-parent", *, evidence=None, segments=2):
        job = self.worker.submit(self.owner, {**SPEC, "limits": {"max_minutes": 15, "max_segments": segments}}, key)
        with self.worker.db:
            self.worker.db.execute("UPDATE jobs SET state='paused',evidence=? WHERE id=?",
                (json.dumps(evidence or [{"namespace": "connected_github", "tool": "read_file", "result": {"text": "parent source evidence"}}]), job["id"]))
        return self.worker.detail(self.owner, job["id"])

    def test_repeated_identical_receipts_do_not_extend_the_work_budget(self):
        segments = []
        async def inference(account, model, prompt, delta, **kwargs):
            segments.append(prompt)
            kwargs["options"]["_on_tool_result"]({"namespace": "connected_github", "name": "read_file"}, {"text": "same result"})
            delta("Unfinished observation")
            raise ToolBudgetReached({"summary": "More evidence needed"})
        self.worker.inference = inference
        job = self.worker.submit(self.owner, {**SPEC, "limits": {"max_minutes": 15, "max_segments": 12}}, "same-evidence")
        self.worker.run_once()
        result = self.worker.detail(self.owner, job["id"])
        self.assertEqual(len(segments), 2)
        self.assertEqual(result["segments"], 2)
        self.assertEqual(result["state"], "paused")

    def test_error_receipts_are_saved_but_do_not_count_as_progress(self):
        async def inference(account, model, prompt, delta, **kwargs):
            kwargs["options"]["_on_tool_result"]({"name": "read_file"}, {"error": "Source not available"})
            raise ToolBudgetReached({"summary": "Permission unavailable"})
        self.worker.inference = inference
        job = self.worker.submit(self.owner, {**SPEC, "limits": {"max_minutes": 15, "max_segments": 12}}, "error-evidence")
        self.worker.run_once()
        result = self.worker.detail(self.owner, job["id"])
        self.assertEqual(result["segments"], 1)
        self.assertEqual(len(result["evidence"]), 1)
        self.assertEqual(result["state"], "paused")

    def test_continuation_uses_rotated_account_configuration_and_redacts_both_tokens(self):
        rotated = "rotated-plan-access-token-" + "z" * 40
        observed = []
        async def inference(account, model, prompt, delta, **kwargs):
            observed.append(await account.access_token())
            if len(observed) == 1:
                kwargs["options"]["_on_tool_result"]({"name": "read_file"}, {"text": "New source evidence"})
                self.worker.accounts[self.owner] = {**self.worker.accounts[self.owner], "chatgpt_access_token": rotated}
                raise ToolBudgetReached({"summary": "One source remains"})
            delta("Completed " + TOKEN + " " + rotated)
        self.worker.inference = inference
        job = self.worker.submit(self.owner, {**SPEC, "limits": {"max_minutes": 15, "max_segments": 2}}, "rotate-account")
        self.worker.run_once()
        result = self.worker.detail(self.owner, job["id"])
        self.assertEqual(observed, [TOKEN, rotated])
        self.assertEqual(result["state"], "completed")
        for secret in (TOKEN, rotated):
            self.assertNotIn(secret, json.dumps(result))

    def test_revoked_model_stops_before_another_segment(self):
        segments = []
        async def inference(account, model, prompt, delta, **kwargs):
            segments.append(True)
            kwargs["options"]["_on_tool_result"]({"name": "read_file"}, {"text": "New source evidence"})
            self.worker.accounts[self.owner] = {**self.worker.accounts[self.owner], "models": ["other-model"]}
            raise ToolBudgetReached({"summary": "One source remains"})
        self.worker.inference = inference
        job = self.worker.submit(self.owner, {**SPEC, "limits": {"max_minutes": 15, "max_segments": 2}}, "revoke-model")
        self.worker.run_once()
        result = self.worker.detail(self.owner, job["id"])
        self.assertEqual(len(segments), 1)
        self.assertEqual(result["state"], "failed")

    def test_durable_receipt_array_preserves_recent_data_with_omission_count(self):
        async def inference(account, model, prompt, delta, **kwargs):
            for index in range(25):
                kwargs["options"]["_on_tool_result"]({"name": "read_file"}, {"index": index, "text": "x" * 9000})
            delta("Reviewed bounded sources")
        self.worker.inference = inference
        job = self.worker.submit(self.owner, SPEC, "large-evidence")
        self.worker.run_once()
        result = self.worker.detail(self.owner, job["id"])
        self.assertIsInstance(result["evidence"], list)
        self.assertEqual(len(result["evidence"]) + result["evidence_omitted"], 25)
        self.assertGreater(result["evidence_omitted"], 0)
        self.assertEqual(result["evidence"][-1]["result"]["index"], 24)
        raw = self.worker.db.execute("SELECT evidence FROM jobs WHERE id=?", (job["id"],)).fetchone()[0]
        self.assertLessEqual(len(raw.encode()), 150000)
        self.assertIsInstance(json.loads(raw), list)

    def test_parent_evidence_survives_automatic_segments_and_chained_recovery(self):
        parent = self.paused()
        plan = self.worker.recovery(self.owner, parent["id"])
        child = self.worker.resume(self.owner, parent["id"], plan["digest"], "continue-parent")
        prompts = []
        async def inference(account, model, prompt, delta, **kwargs):
            prompts.append(prompt)
            self.assertIn("parent source evidence", json.dumps(prompt))
            kwargs["options"]["_on_tool_result"]({"name": "read_file"}, {"text": "child source " + str(len(prompts))})
            delta("Partial observations")
            raise ToolBudgetReached({"summary": "Additional comparison required"})
        self.worker.inference = inference
        self.worker.run_once()
        self.assertEqual(len(prompts), 2)
        self.assertIn("child source 1", json.dumps(prompts[-1]))
        plan = self.worker.recovery(self.owner, child["id"])
        grandchild = self.worker.resume(self.owner, child["id"], plan["digest"], "continue-child")
        stored = json.loads(self.worker.db.execute("SELECT recovery FROM jobs WHERE id=?", (grandchild["id"],)).fetchone()[0])
        self.assertIn("parent source evidence", json.dumps(stored))
        self.assertIn("child source 2", json.dumps(stored))
        self.assertEqual({row["source_job"] for row in stored["evidence"]}, {parent["id"], child["id"]})

    def test_removing_child_receipt_does_not_unlock_parent_replay_after_restart(self):
        parent = self.paused()
        plan = self.worker.recovery(self.owner, parent["id"])
        child = self.worker.resume(self.owner, parent["id"], plan["digest"], "continue-once")
        self.worker.cancel(self.owner, child["id"])
        self.worker.remove_job(self.owner, child["id"])
        self.worker.db.close()
        self.worker = Worker(self.path, configuration())
        review = self.worker.recovery(self.owner, parent["id"])
        self.assertEqual(review["continuation"], {"id": child["id"], "state": "removed"})
        for key in ("continue-once", "continue-again"):
            with self.assertRaisesRegex(RemoteError, "already has a continuation"):
                self.worker.resume(self.owner, parent["id"], review["digest"], key)
        self.assertFalse(self.worker.run_once())


if __name__ == "__main__":
    unittest.main()
