"""Observed results and bounded recovery, including real orchestration paths."""
import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from chat import ChatError, chat_with_tools
from task_observations import TaskMeasurements
from tool_parallel import ReadFailureGuard
from work_engine import WorkLedger
from work_review import review_run
from workspace import WorkspaceStore


class MeasurementTests(unittest.TestCase):
    def test_measurements_are_observed_content_free_and_first_output_is_once(self):
        now = [10.0]
        meter = TaskMeasurements(lambda: now[0])
        now[0] += .25
        meter.output("private prompt and password=secret")
        now[0] += .25
        meter.output("second chunk")
        meter.record("tool", .3, failed=True)
        meter.record("model", .2)
        meter.record("cache")
        meter.record("read_suppressed")
        result = meter.snapshot()
        self.assertEqual(result["first_output_ms"], 250)
        self.assertEqual(result["elapsed_ms"], 500)
        self.assertEqual(result["tool_errors"], 1)
        self.assertEqual(result["repeated_reads_avoided"], 1)
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn("private", json.dumps(result))


class OutcomeReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = WorkspaceStore(Path(self.temp.name) / "history.db")
        self.chat = self.store.create("owner")
        self.ledger = WorkLedger(self.store)
        self.run = self.ledger.begin("owner", self.chat)

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def test_acceptance_check_uses_real_receipts_and_retains_uncertain_actions(self):
        plan = self.ledger.plans.save("owner", self.run, "Inspect sources", [{"id":"read", "title":"Inspect the source", "depends_on":[], "acceptance":"Read the actual source", "evidence_required":True}], 0)
        initial = self.ledger.run_tool("owner", self.run, "review", {})
        self.assertEqual(len(initial["unfinished_steps"]), 1)
        receipt = self.ledger.step("owner", self.run, "github.read_file_lines", {"content":"actual evidence"})
        self.ledger.plans.update("owner", self.run, "read", plan["revision"], "ready_for_review", "Read saved source", [receipt])
        result = review_run(self.ledger, "owner", self.run)
        self.assertEqual(result["unfinished_steps"], [])
        self.assertEqual(result["status"], "awaiting_review")
        self.assertFalse(result["verified_complete"])
        self.ledger.receipt("owner", self.chat, "github", "publish", "uncertain", {}, {})
        result = review_run(self.ledger, "owner", self.run)
        self.assertEqual(result["unresolved_actions"]["count"], 1)
        self.assertEqual(result["status"], "needs_review")
        with self.assertRaises(ChatError):review_run(self.ledger, "other", self.run)

    def test_no_plan_does_not_claim_completion_and_measurements_are_visible(self):
        self.ledger.step("owner", self.run, "Unsuccessful lookup", {"error":"not available"}, status="failed")
        self.ledger.step("owner", self.run, "Observed task performance", TaskMeasurements().snapshot(), kind="performance")
        self.ledger.finish("owner", self.run, "awaiting_review")
        result = self.ledger.detail("owner", self.chat)["runs"][0]["outcome_review"]
        self.assertEqual(result["plan_steps"], 0)
        self.assertEqual(result["receipt_counts"]["failed"], 1)
        self.assertIsNotNone(result["measurements"])
        self.assertFalse(result["verified_complete"])

    def test_counts_are_complete_when_detailed_evidence_window_is_limited(self):
        failure=self.ledger.step("owner",self.run,"github.failed_read",{"error":"unavailable"},status="failed")
        for index in range(310):self.ledger.step("owner", self.run, "github.read", {"index":index})
        result = review_run(self.ledger, "owner", self.run)
        self.assertEqual(result["receipt_counts"]["complete"], 310)
        self.assertTrue(result["evidence_window_truncated"])
        self.assertEqual(result["status"],"needs_review")
        self.assertEqual(result["failed_attempts"][0]["id"],failure)


class ReadRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def call(self, ident, query="missing"):
        return {"type":"function_call", "namespace":"github", "name":"search_repository", "call_id":ident,
                "arguments":json.dumps({"query":query})}

    async def test_loop_suppresses_third_identical_failed_read_and_allows_changed_query(self):
        account = SimpleNamespace(access_token=AsyncMock(return_value="offline"))
        execute = AsyncMock(side_effect=lambda call: {"error":"Source unavailable"} if "missing" in call["arguments"] else {"content":"source"})
        rounds = [([self.call("a"), self.call("b"), self.call("c"), self.call("d", "different")],0),([],5)]
        receipts=[]
        meter=TaskMeasurements()
        with patch("chat._stream_round", AsyncMock(side_effect=rounds)):
            await chat_with_tools(account,"model",[{"role":"user","content":"Investigate source"}],lambda value:None,
                execute=execute,options={"_on_tool_result":lambda call,result:receipts.append(result),"_observe_performance":meter.record})
        self.assertEqual(execute.await_count, 3)
        self.assertTrue(receipts[2]["not_executed"])
        self.assertEqual(receipts[3]["content"], "source")
        self.assertEqual(meter.snapshot()["repeated_reads_avoided"],1)
        self.assertEqual(meter.snapshot()["tool_calls"],3)

    def test_guard_resets_on_success_or_followup_and_does_not_touch_actions(self):
        guard=ReadFailureGuard()
        call=self.call("x")
        for _ in range(2):guard.observe(call,{"error":"Unavailable"})
        self.assertTrue(guard.blocked(call))
        guard.reset()
        self.assertFalse(guard.blocked(call))
        guard.observe(call,{"error":"Transient"})
        guard.observe(call,{"content":"Current source"})
        guard.observe(call,{"error":"Transient"})
        self.assertFalse(guard.blocked(call))
        action={**call,"namespace":"browser","name":"click"}
        for _ in range(3):guard.observe(action,{"error":"unknown outcome"})
        self.assertFalse(guard.blocked(action))

    async def test_all_failed_unified_searches_are_bounded_but_partial_sources_stay_useful(self):
        from tests.test_connected_search import request
        account=SimpleNamespace(access_token=AsyncMock(return_value="offline"))
        execute=AsyncMock(return_value={"error":"Unavailable"})
        receipts=[]
        rounds=[([request(["gmail","drive"],ident=str(index)) for index in range(3)],0),([],3)]
        with patch("chat._stream_round",AsyncMock(side_effect=rounds)):
            await chat_with_tools(account,"model",[{"role":"user","content":"Find the project brief"}],lambda value:None,
                execute=execute,options={"providers":["gmail","drive"],"_on_tool_result":lambda call,result:receipts.append(result)})
        self.assertEqual(execute.await_count,4)
        self.assertEqual(receipts[0]["coverage"]["searched"],[])
        self.assertTrue(receipts[2]["not_executed"])
        guard=ReadFailureGuard(["gmail","drive"])
        call=request(["gmail","drive"])
        for _ in range(3):guard.observe(call,{"coverage":{"searched":["gmail"],"failed":["drive"]}})
        self.assertFalse(guard.blocked(call))


if __name__ == "__main__":unittest.main()
