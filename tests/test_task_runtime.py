import asyncio
import threading
import time
import unittest
from unittest.mock import patch

from chat import ChatError, ToolBudgetReached
from task_runtime import TaskRegistry, automatic_continuation, remaining_seconds
from tests import test_capability_integration as integration


class RegistryTests(unittest.TestCase):
    def test_independent_chats_share_no_runtime_handles_and_resources_are_exclusive(self):
        registry=TaskRegistry()
        first=registry.start("owner","one",{"execute":True})
        second=registry.start("owner","two",{})
        self.assertNotEqual(first.id,second.id)
        with self.assertRaisesRegex(ChatError,"coding workspace"):
            registry.start("owner","three",{"execute":True})
        with self.assertRaisesRegex(ChatError,"already working"):
            registry.start("owner","one",{})
        self.assertEqual(registry.list("another-account"),[])
        registry.finish(first,"stopped")
        self.assertTrue(registry.view("owner","two")["busy"])
        self.assertFalse(registry.view("owner","one")["busy"])

    def test_continuation_stops_at_limits_uncertainty_and_repeated_evidence(self):
        options={"auto_continue":True,"max_minutes":10,"max_segments":4,"_progress_fingerprints":["source-one"]}
        checkpoint={"budget":{"calls_executed":1},"pending_tools":["github.read_repository"],"stateful_calls":[]}
        state={"started":0,"segments":set()}
        self.assertIsNone(automatic_continuation(options,checkpoint,state,now=1))
        self.assertIn("repeated",automatic_continuation(options,checkpoint,state,now=2))
        self.assertIn("time limit",automatic_continuation(options,checkpoint,state,now=601))
        self.assertIn("segment limit",automatic_continuation({**options,"_continuation_segment":4},checkpoint,state,now=1))
        self.assertIn("uncertain",automatic_continuation(options,{**checkpoint,"stateful_calls":[{"outcome":"uncertain"}]},state,now=1))
        self.assertIn("Stopped",automatic_continuation(options,checkpoint,state,cancelled=True,now=1))
        self.assertEqual(remaining_seconds(options,state,now=200),400)
        self.assertEqual(remaining_seconds(options,state,now=900),0)


class TaskBridgeTests(unittest.TestCase):
    setUp=integration.CapabilityIntegrationTests.setUp
    tearDown=integration.CapabilityIntegrationTests.tearDown

    def wait_until(self,predicate):
        deadline=time.monotonic()+3
        while not predicate() and time.monotonic()<deadline:time.sleep(.01)
        self.assertTrue(predicate())

    def test_two_real_threads_can_run_and_stopping_one_keeps_the_other(self):
        started=[threading.Event(),threading.Event()]
        finish=threading.Event()
        async def respond(account,model,prompt,delta,**kwargs):
            index=0 if prompt[-1]["content"]=="First task" else 1
            started[index].set()
            while not finish.is_set():await asyncio.sleep(.01)
            delta("Finished "+str(index))
        with patch("app.chat_with_tools",respond):
            self.assertTrue(self.bridge.send(self.chat,"First task","model",{})["value"])
            self.assertTrue(started[0].wait(2))
            other=self.bridge.new_chat()["value"]
            self.assertTrue(self.bridge.send(other,"Second task","model",{})["value"])
            self.assertTrue(started[1].wait(2))
            self.assertEqual(len(self.bridge.tasks.list("owner")),2)
            self.bridge.stop(self.chat)
            self.wait_until(lambda:not self.bridge._chat_busy(self.chat))
            self.assertTrue(self.bridge._chat_busy(other))
            self.assertEqual(self.bridge.store.messages("owner",self.chat)[-1]["status"],"stopped")
            finish.set()
            self.wait_until(lambda:not self.bridge.busy)
        self.assertEqual(self.bridge.store.messages("owner",other)[-1]["status"],"complete")

    def test_automatic_continuation_revalidates_and_keeps_partial_output_incomplete(self):
        calls=[]
        async def respond(account,model,prompt,delta,**kwargs):
            options=kwargs["options"];calls.append(options.get("_continuation_segment",1))
            if len(calls)==1:
                delta("An incomplete claim")
                payload={"budget":{"calls_executed":1},"stateful_calls":[],"pending_tools":["github.read_repository"]}
                options["_on_pause"](payload)
                raise ToolBudgetReached(payload)
            self.assertFalse(any(row.get("role")=="assistant" and "incomplete claim" in str(row.get("content")) for row in prompt))
            delta("Verified result")
        with patch("app.chat_with_tools",respond),patch("app.threading.Thread",integration.ImmediateThread):
            result=self.bridge.send(self.chat,"Finish this investigation","model",{"mode":"work","auto_continue":True,"max_segments":2})
        self.assertTrue(result["value"])
        self.assertEqual(calls,[1,2])
        rows=self.bridge.store.messages("owner",self.chat)
        self.assertEqual([row["status"] for row in rows if row["role"]=="assistant"],["paused","complete"])
        self.assertFalse(self.bridge.busy)

    def test_uncertain_action_prevents_automatic_next_segment(self):
        calls=[]
        async def respond(account,model,prompt,delta,**kwargs):
            calls.append(1)
            payload={"budget":{"calls_executed":1},"pending_tools":["images.generate"],
                     "stateful_calls":[{"key":"f"*64,"tool":"images.generate","outcome":"uncertain"}]}
            kwargs["options"]["_on_pause"](payload)
            raise ToolBudgetReached(payload)
        with patch("app.chat_with_tools",respond),patch("app.threading.Thread",integration.ImmediateThread):
            self.bridge.send(self.chat,"Continue permitted work","model",{"mode":"work","auto_continue":True})
        self.assertEqual(calls,[1])
        self.assertEqual(self.bridge.store.messages("owner",self.chat)[-1]["status"],"paused")
        self.assertTrue(self.bridge.get_resume_plan(self.chat)["value"]["can_continue"])

    def test_selected_task_deadline_interrupts_inflight_work_without_retry(self):
        calls=[]
        async def slow(account,model,prompt,delta,**kwargs):
            calls.append(1);delta("Partial evidence")
            await asyncio.sleep(30)
        with patch("app.chat_with_tools",slow),patch("app.remaining_seconds",return_value=.01),patch("app.threading.Thread",integration.ImmediateThread):
            self.bridge.send(self.chat,"Bound this task","model",{"mode":"work","auto_continue":True})
        self.assertEqual(calls,[1])
        self.assertIn("time limit",self.bridge.error)
        self.assertEqual(self.bridge.store.messages("owner",self.chat)[-1]["status"],"stopped")
        self.assertFalse(self.bridge.busy)

    def test_deadline_cannot_be_swallowed_by_an_interrupted_runtime_receipt(self):
        async def ignores_cancellation(account,model,prompt,delta,**kwargs):
            delta("Partial evidence")
            try:await asyncio.sleep(30)
            except asyncio.CancelledError:return {"status":"interrupted"}
        with patch("app.chat_with_tools",ignores_cancellation),patch("app.remaining_seconds",return_value=.01),patch("app.threading.Thread",integration.ImmediateThread):
            self.bridge.send(self.chat,"Stop at the deadline","model",{"mode":"work","auto_continue":True})
        self.assertIn("time limit",self.bridge.error)
        self.assertEqual(self.bridge.store.messages("owner",self.chat)[-1]["status"],"stopped")

    def test_failure_in_one_chat_is_not_shown_on_another_running_chat(self):
        other=self.bridge.new_chat()["value"]
        foreground=self.bridge.tasks.start("owner",other,{})
        self.bridge.busy=True
        async def failure(*args,**kwargs):raise ChatError("First task failed")
        with patch("app.chat_with_tools",failure),patch("app.threading.Thread",integration.ImmediateThread):
            self.bridge.send(self.chat,"This will fail","model",{})
        self.assertIn("First task failed",self.bridge.state(self.chat)["error"])
        self.assertEqual(self.bridge.state(other)["error"],"")
        self.assertTrue(self.bridge._chat_busy(other))
        self.bridge.tasks.finish(foreground,"complete");self.bridge.busy=False

    def test_read_aloud_cannot_replace_an_active_spoken_task(self):
        row=self.bridge.tasks.start("owner",self.chat,{"speak":True})
        with patch.object(self.bridge._speaker,"speak") as speak:
            self.assertIn("spoken task",self.bridge.speak_text("Other message")["error"])
        speak.assert_not_called();self.bridge.tasks.finish(row,"complete")

    def test_scheduled_read_can_finish_without_releasing_another_chat(self):
        from datetime import datetime,timezone
        from background import tick
        from schedules import Schedules
        foreground=self.bridge.tasks.start("owner",self.chat,{})
        self.bridge.busy=True
        when=datetime.now(timezone.utc).isoformat()
        self.bridge.schedules.add("owner","Independent report","Inspect selected sources","model",(),False,when,300)
        async def respond(account,model,prompt,delta,**kwargs):delta("Scheduled result")
        with patch("background.chat_with_tools",respond),patch("background.notify_finished"):
            self.assertTrue(tick(self.bridge,immediate=True))
        self.assertTrue(self.bridge.busy)
        self.assertTrue(self.bridge._chat_busy(self.chat))
        row=self.bridge.schedules.list("owner")[0]
        self.assertEqual(self.bridge.store.messages("owner",row["chat_id"])[-1]["status"],"complete")
        self.bridge.tasks.finish(foreground,"complete")
        self.bridge.busy=False


if __name__=="__main__":unittest.main()
