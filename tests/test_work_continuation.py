"""Bounded continuation persists evidence and never replays prior writes."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from chat import ChatError, ToolBudgetReached, chat_with_tools
from work_continuation import call_identity, safe_options, tool_budget
from work_engine import WorkLedger
from workspace import WorkspaceStore


class Account:
    async def access_token(self):
        return "plan-token-for-offline-test"


def call(namespace,name,arguments,ident):
    return {"type":"function_call","namespace":namespace,"name":name,"arguments":json.dumps(arguments),"call_id":ident}


class ContinuationLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/"history.db"
        self.store=WorkspaceStore(self.path);self.store.save_project("a","One","");self.store.save_project("a","Two","")
        self.chat=self.store.create("a","One");self.ledger=WorkLedger(self.store)
        self.options={"mode":"work","web":True,"providers":("github",),"connector":"github",
                      "write_providers":(),"_resume_scope":"selected-resources"}

    def tearDown(self):
        self.store.db.close();self.temp.cleanup()

    def pause(self,**overrides):
        run=self.ledger.begin("a",self.chat)
        self.ledger.checkpoint("a",run,{"summary":"Compared sources","next_step":"Check deployment","steps":["Read code"],"sources":["README.md"]})
        self.ledger.pause("a",run,{"reason":"call_limit","budget":{**tool_budget("work"),"calls_executed":48,"rounds_used":10},"pending_tools":["github.read_repository"],"stateful_calls":[],**overrides},self.options)
        return run

    def test_resume_is_durable_one_use_and_keeps_account_project_and_selections(self):
        run=self.pause()
        self.store.db.close();self.store=WorkspaceStore(self.path);self.ledger=WorkLedger(self.store)
        plan=self.ledger.resume_plan("a",self.chat)
        self.assertTrue(plan["can_continue"]);self.assertEqual(plan["status"],"paused")
        with self.assertRaises(ChatError):self.ledger.continuation("b",self.chat,run)
        for changed in ({**self.options,"web":False},{**self.options,"providers":("github","gmail")},
                        {**self.options,"write_providers":("github",)}):
            with self.assertRaisesRegex(ChatError,"capabilities changed"):
                self.ledger.claim_continuation("a",self.chat,run,changed,"selected-resources")
        self.assertEqual(self.ledger.claim_continuation("a",self.chat,run,self.options,"selected-resources")["segment"],2)
        with self.assertRaises(ChatError):self.ledger.claim_continuation("a",self.chat,run,self.options,"selected-resources")
        self.ledger.restore_continuation("a",self.chat,run)
        with self.store.db:self.store.db.execute("UPDATE chats SET project='Two' WHERE id=?",(self.chat,))
        with self.assertRaisesRegex(ChatError,"moved projects"):self.ledger.continuation("a",self.chat,run)

    def test_fingerprints_over_one_hundred_are_preserved_without_raw_arguments(self):
        items=[{"key":hashlib.sha256(str(i).encode()).hexdigest(),"tool":"images.generate","outcome":"recorded"} for i in range(150)]
        run=self.pause(stateful_calls=items)
        self.assertEqual(self.ledger.continuation("a",self.chat,run)["checkpoint"]["stateful_calls"],items)
        self.assertNotIn("_resume_scope",safe_options({**self.options,"access_token":"never-persist-me"}))
        self.assertNotIn("access_token",self.store.db.execute("SELECT options FROM work_continuations WHERE run_id=?",(run,)).fetchone()[0])

    def test_extended_checkpoint_binds_original_segment_limit(self):
        self.options.update(auto_continue=True,long_session=True,max_segments=24,max_minutes=240,
                            _continuation_segment=12)
        run=self.pause()
        plan=self.ledger.resume_plan("a",self.chat)
        self.assertEqual(plan["max_segments"],24)
        self.assertTrue(plan["can_continue"])
        with self.assertRaises(ChatError):
            self.ledger.claim_continuation("a",self.chat,run,self.options|{"max_segments":96},"selected-resources")
        self.assertEqual(self.ledger.claim_continuation("a",self.chat,run,self.options,"selected-resources")["segment"],13)
        self.options["_continuation_segment"]=24
        run=self.pause()
        self.assertFalse(self.ledger.resume_plan("a",self.chat)["can_continue"])
        with self.assertRaisesRegex(ChatError,"24"):
            self.ledger.claim_continuation("a",self.chat,run,self.options,"selected-resources")

    def test_completed_and_uncertain_receipts_remain_visible_and_max_segments_stop(self):
        self.options["_continuation_segment"]=12
        run=self.pause()
        self.ledger.receipt("a",self.chat,"github","create_pr","succeeded",{}, {"number":3})
        self.ledger.receipt("a",self.chat,"gmail","send","uncertain",{}, {"note":"No receipt"})
        plan=self.ledger.resume_plan("a",self.chat)
        self.assertFalse(plan["can_continue"])
        self.assertEqual(plan["completed_actions"][0]["action"],"create_pr")
        self.assertEqual(plan["needs_provider_check"][0]["action"],"send")
        with self.assertRaisesRegex(ChatError,"twelve"):
            self.ledger.claim_continuation("a",self.chat,run,self.options,"selected-resources")


class ToolContinuationTests(unittest.IsolatedAsyncioTestCase):
    async def test_call_budget_pauses_before_executing_pending_batch(self):
        batches=[[call("april","calculate",{"expression":str(i)},"a"+str(i)) for i in range(25)],
                 [call("april","calculate",{"expression":str(i+25)},"b"+str(i)) for i in range(25)]]
        execute=AsyncMock(return_value={"value":1});pauses=[];text=[]
        with patch("chat._stream_round",side_effect=[(batches[0],0),(batches[1],0)]):
            with self.assertRaises(ToolBudgetReached):
                await chat_with_tools(Account(),"model",[{"role":"user","content":"Calculate these values"}],text.append,
                    execute=execute,options={"mode":"work","_on_pause":pauses.append})
        self.assertEqual(execute.await_count,25)
        self.assertEqual(pauses[0]["budget"]["call_limit"],48)
        self.assertEqual(pauses[0]["budget"]["calls_executed"],25)
        self.assertEqual(pauses[0]["reason"],"call_limit")
        self.assertIn("Work paused","".join(text))
        self.assertNotIn("arguments",json.dumps(pauses))

    async def test_completed_or_uncertain_stateful_requests_are_not_replayed(self):
        original=call("execution","run",{"task":"Implement the approved change"},"first")
        identity=call_identity(original)
        for outcome in ("recorded","uncertain"):
            executed=AsyncMock(return_value={"status":"completed"});observed=[]
            with patch("chat._stream_round",side_effect=[([{**original,"call_id":"resumed"}],0),([],2)]):
                await chat_with_tools(Account(),"model",[{"role":"user","content":"Continue"}],lambda _:None,
                    execute=executed,options={"mode":"work","execute":True,
                        "_resume_stateful_calls":[{**identity,"outcome":outcome}],"_on_tool_result":lambda c,r:observed.append(r)})
            executed.assert_not_awaited()
            self.assertIn("not replayed",observed[0]["error"])

    async def test_context_listings_and_selections_repeat_but_mutations_do_not(self):
        context_calls=[("browser","tabs",{}),("browser","frames",{}),
                       ("browser","select_tab",{"tab":1}),("browser","select_frame",{"frame":1}),
                       ("desktop","applications",{}),("desktop","select_application",{"application":"granted-app"}),
                       ("desktop","select_window",{"window":1})]
        mutation_calls=[("browser","click",{"element":4}),
                        ("desktop","act",{"snapshot":"fresh-snapshot","element":2,"action":"AXPress"})]
        first=[call(*item,"first-"+str(index)) for index,item in enumerate(context_calls+mutation_calls)]
        second=[call(*item,"second-"+str(index)) for index,item in enumerate(context_calls+mutation_calls)]
        for request in first[:len(context_calls)]:
            self.assertIsNone(call_identity(request))
        for request in first[len(context_calls):]:
            self.assertIsNotNone(call_identity(request))
        executed=AsyncMock(return_value={"value":True});observed=[]
        with patch("chat._stream_round",side_effect=[(first,0),(second,0),([],2)]):
            await chat_with_tools(Account(),"model",[{"role":"user","content":"Inspect the selected browser and apps"}],lambda _:None,
                execute=executed,options={"mode":"work","browser":True,"desktop":True,
                    "_on_tool_result":lambda request,result:observed.append((request["call_id"],result))})
        self.assertEqual(executed.await_count,len(context_calls)*2+len(mutation_calls))
        for index in range(len(context_calls)):
            self.assertIn("second-"+str(index),[entry.args[0]["call_id"] for entry in executed.await_args_list])
        errors=[(ident,result["error"]) for ident,result in observed if "error" in result]
        self.assertEqual([ident for ident,_ in errors],["second-7","second-8"])
        self.assertTrue(all("not replayed" in error for _,error in errors))

    async def test_generated_pixels_reach_enabled_model_context_but_never_evidence(self):
        image="data:image/jpeg;base64,YWJj"
        request=call("images","generate",{"prompt":"A tree"},"image-call")
        contexts=[];observed=[]
        async def stream(token,model,context,on_delta,*args):
            contexts.append(list(context))
            return ([request],0) if len(contexts)==1 else ([],2)
        with patch("chat._stream_round",stream):
            await chat_with_tools(Account(),"model",[{"role":"user","content":"Make an image"}],lambda _:None,
                execute=AsyncMock(return_value={"image_id":"saved-image","_image_inputs":[image]}),
                options={"images":True,"_on_tool_result":lambda c,r:observed.append(r)})
        self.assertEqual(observed,[{"image_id":"saved-image"}])
        self.assertTrue(any(isinstance(row.get("content"),list) and any(part.get("image_url")==image for part in row["content"]) for row in contexts[-1]))
        self.assertNotIn("_image_inputs",json.dumps(observed))


if __name__=="__main__":
    unittest.main()
