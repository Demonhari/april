"""Remote continuation survives interruption without widening scope or replay."""
import asyncio
import json
import unittest
import httpx
from chat import ToolBudgetReached
from remote_recovery import checkpoint_data,job_limits
from remote_worker import Worker,RemoteError,namespace
from tests import test_remote_worker as fixture

SPEC,configuration,TOKEN,KEY,PROVIDER_TOKEN=(fixture.SPEC,fixture.configuration,fixture.TOKEN,fixture.KEY,fixture.PROVIDER_TOKEN)


CALL={"namespace":"connected_github","name":"list_repositories","arguments":"{}"}
CHECKPOINT={"reason":"call_limit","summary":"Read repository list","next_step":"Inspect current source",
            "budget":{"calls_executed":1},"pending_tools":["connected_github.read_file"],
            "stateful_calls":[{"arguments":"NEVER REPLAY","tool":"execution.run"}]}


class RemoteRecoveryTests(unittest.TestCase):
    setUp=fixture.WorkerTests.setUp
    tearDown=fixture.WorkerTests.tearDown

    def paused(self,spec=None):
        async def inference(account,model,prompt,delta,**kwargs):
            kwargs["options"]["_on_tool_result"](CALL,{"source":"repository-list","text":"Read evidence"})
            delta("Incomplete finding")
            raise ToolBudgetReached(CHECKPOINT)
        self.worker.inference=inference
        job=self.worker.submit(self.owner,spec or SPEC,"paused-request")
        self.worker.run_once()
        return self.worker.detail(self.owner,job["id"])

    def test_limits_and_checkpoint_do_not_accept_tool_calls(self):
        self.assertEqual(job_limits(),{"max_minutes":15,"max_segments":1})
        for value in ({"max_minutes":True,"max_segments":1},{"max_minutes":121,"max_segments":1},
                      {"max_minutes":1,"max_segments":13},{"max_minutes":1,"max_segments":1,"execute":True}):
            with self.assertRaises(ValueError):job_limits(value)
        saved=checkpoint_data(CHECKPOINT)
        self.assertNotIn("stateful_calls",saved);self.assertNotIn("arguments",json.dumps(saved))
        self.assertEqual(saved["pending_tools"],["connected_github.read_file"])

    def test_reviewed_continuation_is_idempotent_and_keeps_original_scope(self):
        original=self.paused({**SPEC,"providers":["github"]})
        self.assertEqual(original["state"],"paused")
        review=self.worker.recovery(self.owner,original["id"])
        with self.assertRaises(RemoteError):self.worker.resume(self.owner,original["id"],"0"*64,"resume-stale")
        continued=self.worker.resume(self.owner,original["id"],review["digest"],"resume-once")
        self.assertEqual(continued["parent_id"],original["id"])
        self.assertEqual(continued["spec"],original["spec"])
        self.assertEqual(self.worker.resume(self.owner,original["id"],review["digest"],"resume-once")["id"],continued["id"])
        with self.assertRaises(RemoteError):self.worker.resume(self.owner,original["id"],review["digest"],"resume-twice")
        self.assertEqual(self.worker.detail(self.owner,original["id"])["state"],"paused")
        self.assertEqual(self.worker.recovery(self.owner,original["id"])["continuation"]["id"],continued["id"])
        with self.assertRaises(RemoteError):self.worker.recovery(namespace("other"),original["id"])

    def test_recovery_revalidates_revoked_provider_and_changed_receipt(self):
        original=self.paused({**SPEC,"providers":["github"]});review=self.worker.recovery(self.owner,original["id"])
        self.worker.accounts[self.owner]["providers"]={}
        with self.assertRaises(RemoteError):self.worker.resume(self.owner,original["id"],review["digest"],"resume-revoked")
        self.worker.accounts[self.owner]["providers"]=configuration()["accounts"][0]["providers"]
        with self.worker.db:self.worker.db.execute("UPDATE jobs SET result='Changed evidence' WHERE id=?",(original["id"],))
        with self.assertRaises(RemoteError):self.worker.resume(self.owner,original["id"],review["digest"],"resume-changed")
        self.assertEqual(len(self.worker.list_jobs(self.owner)),1)

    def test_completed_reads_survive_process_interruption_and_recovery_is_explicit(self):
        class ProcessExit(BaseException):pass
        async def interrupted(account,model,prompt,delta,**kwargs):
            kwargs["options"]["_on_tool_result"](CALL,{"text":"Evidence before exit "+TOKEN})
            kwargs["options"]["_on_pause"](CHECKPOINT)
            raise ProcessExit()
        self.worker.inference=interrupted
        job=self.worker.submit(self.owner,SPEC,"before-crash")
        with self.assertRaises(ProcessExit):self.worker.run_once()
        self.worker.db.close();seen=[]
        async def resumed(account,model,prompt,delta,**kwargs):
            seen.extend(prompt);delta("Completed using preserved observations.")
        self.worker=Worker(self.path,self.config,inference=resumed,clock=lambda:self.now)
        saved=self.worker.detail(self.owner,job["id"])
        self.assertEqual(saved["state"],"interrupted");self.assertEqual(len(saved["evidence"]),1)
        self.assertNotIn(TOKEN,json.dumps(saved));self.assertFalse(self.worker.run_once())
        plan=self.worker.recovery(self.owner,job["id"])
        child=self.worker.resume(self.owner,job["id"],plan["digest"],"after-review")
        self.worker.run_once()
        self.assertIn("Evidence before exit",json.dumps(seen));self.assertNotIn("NEVER REPLAY",json.dumps(seen))
        self.assertEqual(self.worker.detail(self.owner,child["id"])["state"],"completed")

    def test_duplicate_evidence_stops_automatic_segments(self):
        calls=[]
        async def repeats(account,model,prompt,delta,**kwargs):
            calls.append(prompt)
            kwargs["options"]["_on_tool_result"](CALL,{"source":"same","text":"Same receipt"})
            raise ToolBudgetReached(CHECKPOINT)
        self.worker.inference=repeats
        job=self.worker.submit(self.owner,{**SPEC,"limits":{"max_minutes":15,"max_segments":12}},"repeat-evidence")
        self.worker.run_once()
        self.assertEqual(self.worker.detail(self.owner,job["id"])["state"],"paused")
        self.assertEqual(len(calls),2)

    def test_reviewed_segments_continue_to_final_result_and_redact_split_secrets(self):
        calls=[]
        async def inference(account,model,prompt,delta,**kwargs):
            calls.append(prompt)
            if len(calls)==1:
                kwargs["options"]["_on_tool_result"](CALL,{"text":"Unique evidence"})
                delta("Old partial")
                raise ToolBudgetReached(CHECKPOINT)
            self.assertIn("Unique evidence",json.dumps(prompt))
            delta("Final result ");delta(KEY[:20]);delta(KEY[20:]);delta(PROVIDER_TOKEN)
        self.worker.inference=inference
        job=self.worker.submit(self.owner,{**SPEC,"limits":{"max_minutes":15,"max_segments":2}},"two-segments")
        self.worker.run_once();result=self.worker.detail(self.owner,job["id"])
        self.assertEqual(result["state"],"completed");self.assertEqual(result["segments"],2)
        self.assertNotIn("Old partial",result["result"])
        for secret in (KEY,TOKEN,PROVIDER_TOKEN):self.assertNotIn(secret,json.dumps(result))


class RecoveryClientTests(unittest.IsolatedAsyncioTestCase):
    setUp=fixture.RemoteClientTests.setUp
    tearDown=fixture.RemoteClientTests.tearDown
    handler=fixture.RemoteClientTests.handler
    connect=fixture.RemoteClientTests.connect

    async def paused_job(self):
        await self.connect()
        async def inference(account,model,prompt,delta,**kwargs):
            kwargs["options"]["_on_tool_result"](CALL,{"text":"Preserved read"})
            delta("Incomplete evidence summary")
            raise ToolBudgetReached(CHECKPOINT)
        self.worker.inference=inference
        job=await self.client.submit(fixture.OWNER,SPEC,transport=self.transport)
        await asyncio.to_thread(self.worker.run_once)
        return job

    async def test_review_and_resume_use_fixed_paths_and_import_remains_incomplete(self):
        job=await self.paused_job()
        imported=await self.client.import_result(fixture.OWNER,job["id"],self.transport)
        self.assertEqual(self.store.messages(fixture.OWNER,imported["chat_id"])[-1]["status"],"failed")
        with self.assertRaises(RemoteError):
            await self.client.import_result(fixture.OWNER,job["id"],self.transport,completed_only=True)
        review=await self.client.recovery(fixture.OWNER,job["id"],self.transport)
        child=await self.client.resume(fixture.OWNER,job["id"],review["digest"],self.transport)
        self.assertEqual(child["parent_id"],job["id"])
        self.assertEqual(child["spec"],SPEC)
        self.assertIn(("POST","/v1/jobs/"+job["id"]+"/resume"),self.calls)
        row=self.store.db.execute("SELECT kind,state,remote_id FROM remote_requests WHERE kind='continuation'").fetchone()
        self.assertEqual(tuple(row),("continuation","confirmed",child["id"]))

    async def test_uncertain_recovery_is_recorded_and_server_receipt_blocks_repetition(self):
        job=await self.paused_job()
        review=await self.client.recovery(fixture.OWNER,job["id"],self.transport)
        observed=[]
        def lost_reply(request):
            observed.append(request.url.path);self.handler(request)
            raise httpx.ReadTimeout("Response lost after acceptance")
        with self.assertRaises(RemoteError):
            await self.client.resume(fixture.OWNER,job["id"],review["digest"],httpx.MockTransport(lost_reply))
        self.assertEqual(len(observed),1)
        row=self.store.db.execute("SELECT state FROM remote_requests WHERE kind='continuation'").fetchone()
        self.assertEqual(row[0],"uncertain")
        plan=await self.client.recovery(fixture.OWNER,job["id"],self.transport)
        self.assertIsNotNone(plan["continuation"])
        with self.assertRaises(RemoteError):
            await self.client.resume(fixture.OWNER,job["id"],review["digest"],self.transport)
        self.assertEqual(len(self.worker.list_jobs(namespace(fixture.OWNER))),2)

    async def test_legacy_and_narrower_worker_limits_reject_before_submission(self):
        await self.connect();config=self.client.config(fixture.OWNER)
        config["info"].pop("recovery_supported");count=len(self.calls)
        spec={**SPEC,"limits":{"max_minutes":15,"max_segments":2}}
        with self.assertRaisesRegex(RemoteError,"Update and reconnect"):
            await self.client.submit(fixture.OWNER,spec,transport=self.transport)
        config["info"].update(recovery_supported=True,max_total_seconds=60,max_segments=1)
        with self.assertRaisesRegex(RemoteError,"advertised"):
            await self.client.submit(fixture.OWNER,spec,transport=self.transport)
        self.assertEqual(len(self.calls),count)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM remote_requests").fetchone()[0],0)


if __name__=="__main__":unittest.main()
