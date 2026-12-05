"""User steering, durable recovery and real concurrent read boundaries."""
import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from chat import chat_with_tools
from execution import ExecutionError
from task_followups import FollowupQueue
from tests import test_capability_integration as integration
from tests import test_execution as execution_tests
from tool_parallel import read_batch


class FollowupBridgeTests(unittest.TestCase):
    setUp=integration.CapabilityIntegrationTests.setUp
    tearDown=integration.CapabilityIntegrationTests.tearDown
    send=integration.CapabilityIntegrationTests.send

    def test_followup_changes_current_task_and_preserves_partial_history(self):
        async def response(account, model, prompt, delta, **kwargs):
            delta("An unfinished first approach")
            queued=self.bridge.send(self.chat,"Keep the existing API compatible.","model",{})
            self.assertTrue(queued["value"]["queued"])
            self.assertEqual(len(self.bridge.state(self.chat)["queued_followups"]),1)
            updates=kwargs["options"]["_drain_followups"]()
            self.assertIn("existing API",updates[0]["content"])
            delta("Updated the approach and checked compatibility.")
        self.assertTrue(self.send("Investigate the implementation",{},response)["value"])
        rows=self.bridge.store.messages("owner",self.chat)
        self.assertEqual([(r["role"],r["status"]) for r in rows],
            [("user","complete"),("assistant","stopped"),("user","complete"),("assistant","complete")])
        self.assertEqual(rows[1]["body"],"An unfinished first approach")
        self.assertEqual(self.bridge.task_followups(self.chat)["value"],[])

    def test_pending_inputs_survive_task_failure_without_automatic_execution(self):
        async def response(account, model, prompt, delta, **kwargs):
            self.bridge.send_followup(self.chat,"Check the exported PDF too.")
            raise RuntimeError("simulated offline failure")
        self.send("Create the report",{},response)
        queue=FollowupQueue(self.bridge.store)
        pending=queue.list("owner",self.chat)
        self.assertEqual([row["body"] for row in pending],["Check the exported PDF too."])
        self.assertFalse(self.bridge.tasks.active())
        self.assertTrue(self.bridge.discard_followup(self.chat,pending[0]["id"])["value"])
        self.assertFalse(queue.list("owner",self.chat))

    def test_closed_or_foreign_task_cannot_accept_input(self):
        async def response(account, model, prompt, delta, **kwargs):
            kwargs["options"]["_drain_followups"](final=True)
            self.assertIn("finishing",self.bridge.send_followup(self.chat,"Late update")["error"])
            delta("Finished")
        self.send("Finish",{},response)
        self.bridge.owner="someone-else"
        self.assertIn("error",self.bridge.task_followups(self.chat))
        self.assertIn("error",self.bridge.send_followup(self.chat,"Foreign update"))

    def test_progress_does_not_stop_or_run_another_model_request(self):
        async def response(account, model, prompt, delta, **kwargs):
            value=self.bridge.task_progress(self.chat)["value"]
            self.assertTrue(value["task"]["busy"])
            self.assertFalse(kwargs["options"]["_task_state"].cancelled)
            delta("Result")
        self.send("Inspect",{},response)

    def test_memory_failure_cannot_partly_apply_or_requeue_followups(self):
        store=self.bridge.store
        mid,_,_=store.begin_turn("owner",self.chat,"Initial task")
        queue=FollowupQueue(store)
        for text in ("Keep the old API.","Also preserve the exported format."):
            queue.add("owner",self.chat,"run-one",text)
        extraction_state=[]
        def failed_extraction(*_args):
            extraction_state.append((store.db.in_transaction,
                len(store.messages("owner",self.chat)),len(queue.list("owner",self.chat))))
            raise RuntimeError("Optional memory is unavailable")
        with patch.object(store,"memory_extract",side_effect=failed_extraction):
            new_mid,applied=queue.apply("owner",self.chat,"run-one",mid,"Partial approach")
        self.assertEqual(extraction_state,[(False,5,0),(False,5,0)])
        self.assertEqual(len(applied),2)
        rows=store.messages("owner",self.chat)
        self.assertEqual([(row["role"],row["status"]) for row in rows],
            [("user","complete"),("assistant","stopped"),("user","complete"),
             ("user","complete"),("assistant","streaming")])
        self.assertEqual(rows[1]["body"],"Partial approach")
        self.assertEqual(rows[-1]["id"],new_mid)
        self.assertEqual(queue.apply("owner",self.chat,"run-one",new_mid,""),(new_mid,[]))
        self.assertEqual(len(store.messages("owner",self.chat)),5)

    def test_automatic_steering_is_uncertain_before_dispatch_and_late_ack_is_saved(self):
        store=self.bridge.store
        mid,_,_=store.begin_turn("owner",self.chat,"Initial coding task")
        running=self.bridge.tasks.start("owner",self.chat,{"execute":True})
        queue=self.bridge._followups_for(store)
        target=object();consumed=[]
        async def steer(owner,text,*,expected=None):
            self.assertEqual((owner,text),("owner","Preserve the public API."))
            self.assertIs(expected,target)
            self.assertEqual(queue.list(owner,self.chat)[0]["forwarded"],2)
            _,rows=queue.apply(owner,self.chat,running.id,mid,"Coding is in progress")
            consumed.extend(rows)
            return True
        self.bridge.execution=SimpleNamespace(steering_target=Mock(return_value=target),
            steer=steer,revoke=Mock(),cancel=Mock())
        with patch("task_followups.threading.Thread",integration.ImmediateThread):
            result=self.bridge.send_followup(self.chat,"Preserve the public API.")
        ident=result["value"]["id"]
        self.assertEqual(consumed[0]["forwarded"],2)
        row=store.db.execute("SELECT status,forwarded FROM task_followups WHERE id=?",(ident,)).fetchone()
        self.assertEqual(tuple(row),("applied",1))
        self.assertFalse(queue.mark_forwarding("owner",ident))
        self.assertEqual(queue.list("owner",self.chat),[])
        self.bridge.tasks.finish(running,"complete")


class PinnedSteeringTests(unittest.IsolatedAsyncioTestCase):
    setUp=execution_tests.ExecutionTests.setUp

    def tearDown(self):
        self.agent._running=False
        self.agent._rpc=self.agent._loop=self.agent._turn=None
        execution_tests.ExecutionTests.tearDown(self)

    def active_runtime(self):
        self.agent._cancel.clear()
        self.agent._running=True
        self.agent._loop=asyncio.get_running_loop()
        self.agent._thread="original-thread"
        self.agent._turn="original-turn"
        self.agent._rpc=SimpleNamespace(external_request=AsyncMock(return_value={}),waiters={})
        return self.agent._rpc

    async def test_changed_runtime_never_receives_old_direction(self):
        mutations={
            "turn":lambda:setattr(self.agent,"_turn","new-turn"),
            "thread":lambda:setattr(self.agent,"_thread","new-thread"),
            "process":lambda:setattr(self.agent,"_rpc",SimpleNamespace(external_request=AsyncMock())),
            "grant":lambda:setattr(self.agent,"_generation",self.agent._generation+1),
            "stopped":lambda:setattr(self.agent,"_running",False),
            "cancelled":self.agent._cancel.set,
        }
        for name,change in mutations.items():
            with self.subTest(name=name):
                rpc=self.active_runtime()
                target=self.agent.steering_target("alice")
                change()
                with self.assertRaisesRegex(ExecutionError,"changed"):
                    await self.agent.steer("alice","Old task correction",expected=target)
                rpc.external_request.assert_not_awaited()

    async def test_target_is_rechecked_after_enqueue_before_dispatch(self):
        rpc=self.active_runtime()
        target=self.agent.steering_target("alice")
        loop=asyncio.get_running_loop();create=loop.create_task
        def queue_then_change(request,*args,**kwargs):
            pending=create(request,*args,**kwargs)
            self.agent._turn="replacement-turn"
            return pending
        with patch.object(loop,"create_task",side_effect=queue_then_change):
            with self.assertRaisesRegex(ExecutionError,"changed"):
                await self.agent.steer("alice","Old task correction",expected=target)
        rpc.external_request.assert_not_awaited()

    async def test_cross_thread_delivery_uses_the_captured_runtime(self):
        rpc=self.active_runtime()
        target=self.agent.steering_target("alice")
        self.assertTrue(await asyncio.to_thread(
            lambda:asyncio.run(self.agent.steer("alice","Keep the API",expected=target))))
        rpc.external_request.assert_awaited_once_with("turn/steer",{
            "threadId":"original-thread","expectedTurnId":"original-turn",
            "input":[{"type":"text","text":"Keep the API"}]})

    async def test_explicit_steer_remains_compatible_and_account_bound(self):
        rpc=self.active_runtime()
        self.assertTrue(await self.agent.steer("alice","Check the tests"))
        self.assertEqual(rpc.external_request.await_count,1)
        with self.assertRaises(ExecutionError):
            await self.agent.steer("another-owner","Foreign direction")
        self.assertEqual(rpc.external_request.await_count,1)


class ToolCoordinationTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_input_cancels_unstarted_action_before_replanning(self):
        calls=[];prompts=[];rounds=0;checks=0
        def followups(final=False):
            nonlocal checks
            checks+=1
            return [{"role":"user","content":"Do not make that change."}] if checks==2 else []
        async def stream(token,model,prompt,delta,*args,**kwargs):
            nonlocal rounds
            rounds+=1;prompts.append(list(prompt))
            if rounds==1:
                return [{"type":"function_call","namespace":"extensions","name":"call","call_id":"action1","arguments":"{}"}],0
            delta("Kept the existing state.")
            return [{"type":"message","role":"assistant","content":[{"type":"output_text","text":"Kept the existing state."}]}],24
        async def execute(call):calls.append(call);return {"changed":True}
        account=integration.Account()
        with patch("chat._stream_round",stream):
            await chat_with_tools(account,"model",[{"role":"user","content":"Help with this task"}],lambda _:None,
                execute=execute,options={"_drain_followups":followups})
        self.assertEqual(calls,[])
        outputs=[item for item in prompts[1] if item.get("type")=="function_call_output"]
        self.assertTrue(json.loads(outputs[0]["output"])["cancelled"])
        self.assertEqual(prompts[1][-1]["content"],"Do not make that change.")

    async def test_read_calls_overlap_but_actions_wait_for_prior_reads(self):
        active=0;peak=0;completed=[];rounds=0;both=asyncio.Event()
        async def execute(call):
            nonlocal active,peak
            ident=call["call_id"]
            if call["namespace"]=="github":
                active+=1;peak=max(peak,active)
                if active==2:both.set()
                await asyncio.wait_for(both.wait(),1)
                await asyncio.sleep(0)
                active-=1;completed.append(ident)
                return {"source":ident}
            self.assertEqual(active,0)
            self.assertEqual(set(completed),{"read1","read2"})
            completed.append(ident);return {"status":"completed"}
        async def stream(token,model,prompt,delta,*args,**kwargs):
            nonlocal rounds
            rounds+=1
            if rounds==1:
                return [{"type":"function_call","namespace":namespace,"name":name,"call_id":ident,"arguments":json.dumps({"id":ident})}
                    for namespace,name,ident in [("github","read_repository","read1"),("github","read_repository","read2"),("execution","run","action")]],0
            delta("Done");return [],4
        with patch("chat._stream_round",stream):
            await chat_with_tools(integration.Account(),"model",[{"role":"user","content":"Inspect the selected evidence"}],lambda _:None,execute=execute)
        self.assertEqual(peak,2)
        self.assertEqual(completed[-1],"action")

    async def test_cancelling_parallel_batch_joins_every_child(self):
        began=asyncio.Event();finished=[];active=0
        async def execute(call):
            nonlocal active
            active+=1
            if active==2:began.set()
            try:await asyncio.Event().wait()
            finally:finished.append(call["id"])
        running=asyncio.create_task(read_batch([{"id":1},{"id":2}],execute))
        await asyncio.wait_for(began.wait(),1)
        running.cancel()
        with self.assertRaises(asyncio.CancelledError):await running
        self.assertEqual(set(finished),{1,2})

    async def test_duplicate_and_cached_reads_are_never_prefetched_again(self):
        rounds=0;executed=[];prompts=[]
        batches=[[("a1","alpha"),("a2","alpha"),("b1","beta")],
                 [("a3","alpha"),("c1","gamma"),("b2","beta"),("d1","delta")]]
        async def stream(token,model,prompt,delta,*args,**kwargs):
            nonlocal rounds
            prompts.append(list(prompt));rounds+=1
            if rounds<=len(batches):
                return [{"type":"function_call","namespace":"workspace","name":"read_file",
                    "call_id":ident,"arguments":json.dumps({"path":path})}
                    for ident,path in batches[rounds-1]],0
            delta("Compared all four sources.");return [],26
        async def execute(call):
            path=json.loads(call["arguments"])["path"]
            executed.append(path)
            return {"path":path,"text":"Verified source "+path}
        with patch("chat._stream_round",stream):
            await chat_with_tools(integration.Account(),"model",
                [{"role":"user","content":"Compare these selected files"}],lambda _:None,execute=execute)
        self.assertEqual(executed,["alpha","beta","gamma","delta"])
        outputs=[item for item in prompts[-1] if item.get("type")=="function_call_output"]
        self.assertEqual([(row["call_id"],json.loads(row["output"])["path"]) for row in outputs],
            [item for batch in batches for item in batch])
