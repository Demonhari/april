"""Task hints remain optional; rendering and manual handoff preserve scope."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from chat import ChatError, ToolBudgetReached, chat_with_tools
from generation import generation_options
from reasoning_profile import choose_effort
from render_cache import MessageRenderCache
from task_runtime import automatic_continuation
from tests import test_capability_integration as integration


class EffortTests(unittest.TestCase):
    def test_manual_and_catalog_choices_take_precedence(self):
        model={"slug":"model","supported_reasoning_levels":["low","medium","high","max"]}
        self.assertEqual(choose_effort(model,"Debug this program",{})["effort"],"auto")
        self.assertEqual(choose_effort(model,"Hello",{"adaptive_effort":True,"effort":"max"})["source"],"owner")
        self.assertEqual(choose_effort(model,"Fix the broken code and run its tests",{"adaptive_effort":True,"mode":"code"})["effort"],"high")
        restricted={"slug":"model","supported_reasoning_levels":["low","medium"]}
        self.assertEqual(choose_effort(restricted,"Debug this",{"adaptive_effort":True,"mode":"code"})["effort"],"medium")
        self.assertEqual(choose_effort({"slug":"unknown"},"Debug",{"adaptive_effort":True})["effort"],"auto")
        with self.assertRaises(Exception):generation_options({"adaptive_effort":1})
        with self.assertRaises(Exception):generation_options({"_effective_effort":"max"})


class RenderCacheTests(unittest.TestCase):
    def test_repoll_reuses_completed_render_but_change_and_owner_do_not(self):
        cache=MessageRenderCache();render=Mock(side_effect=lambda text:"<p>"+text+"</p>")
        row={"id":1,"body":"Hello","status":"complete"}
        self.assertEqual(cache.render("one","chat",row,render),"<p>Hello</p>")
        cache.render("one","chat",row,render);self.assertEqual(render.call_count,1)
        cache.render("other","chat",row,render)
        cache.render("one","other",row,render)
        cache.render("one","chat",{**row,"body":"Changed"},render)
        self.assertEqual(render.call_count,4)
        cache.clear();self.assertEqual(cache.bytes,0)
        cache.render("one","chat",row,render);self.assertEqual(render.call_count,5)

    def test_streaming_and_byte_limits_never_reuse_stale_html(self):
        cache=MessageRenderCache(max_entries=2,max_bytes=8);render=Mock(side_effect=lambda text:text)
        for ident,text in ((1,"aaaa"),(2,"bbbb"),(3,"cccc")):
            cache.render("owner","chat",{"id":ident,"body":text,"status":"complete"},render)
        self.assertEqual(cache.bytes,8);self.assertNotIn(("owner","chat",1),cache.entries)
        cache.render("owner","chat",{"id":4,"body":"large-output","status":"complete"},render)
        self.assertNotIn(("owner","chat",4),cache.entries)
        for _ in range(2):cache.render("owner","chat",{"id":2,"body":"stream","status":"running"},render)
        self.assertEqual(render.call_count,6)


class TaskAssistanceBridgeTests(unittest.TestCase):
    setUp=integration.CapabilityIntegrationTests.setUp
    tearDown=integration.CapabilityIntegrationTests.tearDown

    def test_preview_has_no_grants_and_native_execution_accepts_auto_effort(self):
        self.bridge.models=[{"slug":"model","reasoning_levels":["low","medium","high"]}]
        result=self.bridge.preview_task_settings("Fix and test this code","model",{"adaptive_effort":True,"mode":"code"})["value"]
        self.assertFalse(result["grants_changed"]);self.assertTrue(result["local_only"])
        self.assertEqual(result["reasoning"]["effort"],"high")
        self.assertEqual(self.bridge.store.messages("owner",self.chat),[])
        run=AsyncMock(return_value={"thread_id":"thread","status":"completed","text":"Checked"})
        self.bridge.execution=SimpleNamespace(status=lambda:{"enabled":True,"running":False},
            stage_attachments=lambda owner,files:[],run=run,revoke=Mock(),cancel=Mock())
        async def respond(account,model,prompt,delta,**kwargs):
            result=await kwargs["execute"]({"namespace":"execution","name":"run","arguments":'{"task":"Run the selected tests"}'})
            self.assertEqual(result["status"],"completed");delta("Checked selected tests.")
        with patch("app.chat_with_tools",respond),patch("app.threading.Thread",integration.ImmediateThread):
            outcome=self.bridge.send(self.chat,"Fix and test code","model",{"mode":"code","execute":True,"adaptive_effort":True})
        self.assertIn("value",outcome);run.assert_awaited_once()
        self.assertEqual(run.await_args.kwargs["effort"],"high")
        steps=self.bridge.work_details(self.chat)["value"]["runs"][0]["steps"]
        self.assertTrue(any(row["kind"]=="configuration" for row in steps))

    def test_native_browser_resume_is_bound_to_current_owner(self):
        resume=AsyncMock(return_value={"status":"resumed"})
        self.bridge.browser=SimpleNamespace(owner="other",resume_handoff=resume,close=Mock())
        self.assertIn("error",self.bridge.resume_browser_handoff("ticket"));resume.assert_not_awaited()
        self.bridge.browser.owner="owner"
        self.assertEqual(self.bridge.resume_browser_handoff("ticket")["value"]["status"],"resumed")
        resume.assert_awaited_once_with("owner","ticket")


class HandoffTurnTests(unittest.IsolatedAsyncioTestCase):
    async def test_handoff_without_a_ledger_reports_the_actual_manual_boundary(self):
        call={"type":"function_call","namespace":"browser","name":"handoff","arguments":'{"reason":"Sign in"}',"call_id":"one"}
        account=SimpleNamespace(access_token=AsyncMock(return_value="offline-token"))
        execute=AsyncMock(return_value={"requires_user_input":True,"status":"awaiting_user"})
        with patch("chat._stream_round",AsyncMock(return_value=([call],0))):
            with self.assertRaisesRegex(ChatError,"manual step"):
                await chat_with_tools(account,"model",[{"role":"user","content":"Continue this page"}],lambda _:None,
                    execute=execute,options={"browser":True})
        execute.assert_awaited_once()

    async def test_handoff_stops_the_batch_and_automatic_continuation(self):
        calls=[{"type":"function_call","namespace":"browser","name":name,
                "arguments":json.dumps(args),"call_id":"call"+str(index)} for index,(name,args) in enumerate(
                    (("handoff",{"reason":"Sign in using the visible browser"}),("snapshot",{})))]
        execute=AsyncMock(return_value={"requires_user_input":True,"status":"awaiting_user"})
        pauses=[];deltas=[]
        account=SimpleNamespace(access_token=AsyncMock(return_value="offline-token"))
        with patch("chat._stream_round",AsyncMock(return_value=(calls,0))):
            with self.assertRaises(ToolBudgetReached):
                await chat_with_tools(account,"model",[{"role":"user","content":"Open the selected page"}],deltas.append,
                    execute=execute,options={"browser":True,"auto_continue":True,"_on_pause":pauses.append})
        execute.assert_awaited_once();self.assertEqual(pauses[0]["reason"],"browser_handoff")
        self.assertEqual(pauses[0]["pending_tools"],["browser.snapshot"])
        self.assertIn("Waiting for your browser step","".join(deltas))
        self.assertIn("additional input",automatic_continuation({"auto_continue":True},pauses[0],{"started":0,"segments":set()},now=1))


if __name__=="__main__":unittest.main()
