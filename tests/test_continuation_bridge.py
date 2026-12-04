"""Exercise the actual native bridge's pause/continue lifecycle offline."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from chat import ChatError, ToolBudgetReached
from work_continuation import call_identity, tool_budget
from tests import test_capability_integration as integration


class ContinuationBridgeTests(unittest.TestCase):
    setUp=integration.CapabilityIntegrationTests.setUp
    tearDown=integration.CapabilityIntegrationTests.tearDown
    send=integration.CapabilityIntegrationTests.send

    async def pause(self, account, model, prompt, delta, **kwargs):
        opts=kwargs["options"]
        identity=call_identity({"namespace":"execution","name":"run","arguments":'{"task":"Already implemented"}'})
        payload={"reason":"call_limit","budget":{**tool_budget("work"),"calls_executed":48,"rounds_used":12},
                 "stateful_calls":[{**identity,"outcome":"recorded"}],"pending_tools":["github.read_repository"]}
        delta("UNFINISHED ASSISTANT CLAIM")
        opts["_on_pause"](payload)
        raise ToolBudgetReached(payload)

    def test_pause_and_continue_keep_same_task_and_do_not_promote_partial_answer(self):
        self.assertTrue(self.send("Investigate and finish this task",{"mode":"work","parallel":True},self.pause)["value"])
        self.assertEqual(self.bridge.store.messages("owner",self.chat)[-1]["status"],"paused")
        self.assertTrue(self.bridge.get_resume_plan(self.chat)["value"]["can_continue"])
        observed=[]
        async def complete(account,model,prompt,delta,**kwargs):
            opts=kwargs["options"];observed.append(opts)
            self.assertEqual(opts["_continuation_segment"],2)
            self.assertEqual(len(opts["_resume_stateful_calls"]),1)
            self.assertTrue(opts["parallel"])
            self.assertFalse(any(row.get("role")=="assistant" and "UNFINISHED" in str(row.get("content")) for row in prompt))
            delta("Completed the remaining investigation.")
        with patch("app.chat_with_tools",complete),patch("app.threading.Thread",integration.ImmediateThread):
            result=self.bridge.resume_work(self.chat,"model")
        self.assertTrue(result["value"])
        self.assertEqual(len(observed),1)
        self.assertFalse(self.bridge.get_resume_plan(self.chat)["value"]["can_continue"])
        self.assertEqual(self.bridge.store.messages("owner",self.chat)[-1]["status"],"complete")

    def test_external_account_change_and_pending_composer_files_are_not_accepted(self):
        self.bridge.connections.set("owner","github",{"token":"first-account-token"})
        self.bridge.connection_state["github"]=True
        self.assertTrue(self.send("Inspect selected app",{"mode":"work","connector":"github"},self.pause)["value"])
        count=len(self.bridge.store.messages("owner",self.chat))
        self.bridge.pending_files=[{"name":"not-submitted.txt"}]
        self.assertIn("pending attachments",self.bridge.resume_work(self.chat,"model")["error"])
        self.bridge.pending_files=[]
        self.bridge.connections.set("owner","github",{"token":"different-account-token"})
        result=self.bridge.resume_work(self.chat,"model")
        self.assertIn("capabilities changed",result["error"])
        self.assertEqual(len(self.bridge.store.messages("owner",self.chat)),count)
        self.assertTrue(self.bridge.get_resume_plan(self.chat)["value"]["can_continue"])

    def test_browser_and_desktop_grants_have_unique_live_instance_identity(self):
        for name in ("browser","desktop"):
            with self.subTest(capability=name),patch("memory_work_capabilities.id",return_value=17,create=True):
                first=SimpleNamespace(owner="owner",_closed=False,close=lambda:None)
                setattr(self.bridge,name,first)
                options={name:True,"providers":(),"write_providers":()}
                before=self.bridge._continuation_scope("owner",options)
                self.assertEqual(self.bridge._continuation_scope("owner",options),before)
                self.assertRegex(first._continuation_grant_id,r"^[a-f0-9]{32}$")
                second=SimpleNamespace(owner="owner",_closed=False,close=lambda:None)
                setattr(self.bridge,name,second)
                self.assertNotEqual(self.bridge._continuation_scope("owner",options),before)
                self.assertNotEqual(first._continuation_grant_id,second._continuation_grant_id)
                second._closed=True
                with self.assertRaisesRegex(ChatError,"session has ended"):
                    self.bridge._continuation_scope("owner",options)

    def test_reconnected_or_expired_browser_cannot_resume_a_prior_grant(self):
        self.bridge.browser=SimpleNamespace(owner="owner",_closed=False,close=lambda:None,
            status=lambda:{"enabled":True})
        first=self.bridge.browser
        self.assertTrue(self.send("Continue inspecting this session",{"mode":"work","browser":True},self.pause)["value"])
        count=len(self.bridge.store.messages("owner",self.chat))
        self.bridge.browser=SimpleNamespace(owner="owner",_closed=False,close=lambda:None,
            status=lambda:{"enabled":True})
        self.assertIn("capabilities changed",self.bridge.resume_work(self.chat,"model")["error"])
        self.bridge.browser=first;first._closed=True
        self.assertIn("session has ended",self.bridge.resume_work(self.chat,"model")["error"])
        self.assertEqual(len(self.bridge.store.messages("owner",self.chat)),count)
        self.assertTrue(self.bridge.get_resume_plan(self.chat)["value"]["can_continue"])

    def test_ephemeral_folder_snapshot_survives_same_session_only(self):
        snapshot={"name":"selected","files":{"notes.txt":"Authorized content"},"limited":False}
        self.bridge.pending_workspace=snapshot
        self.assertTrue(self.send("Inspect selected folder",{"mode":"work"},self.pause)["value"])
        seen=[]
        async def complete(account,model,prompt,delta,**kwargs):
            seen.append(kwargs["options"]["workspace_snapshot"]);delta("Checked the next file.")
        with patch("app.chat_with_tools",complete),patch("app.threading.Thread",integration.ImmediateThread):
            self.assertTrue(self.bridge.resume_work(self.chat,"model")["value"])
        self.assertEqual(seen,[snapshot])
        self.bridge.pending_workspace=snapshot
        self.assertTrue(self.send("Continue reading this folder",{"mode":"work"},self.pause)["value"])
        self.bridge._work_resume_materials={}
        self.assertIn("no longer in memory",self.bridge.resume_work(self.chat,"model")["error"])

    def test_work_board_continues_the_same_paused_item_and_chat(self):
        work=self.bridge.store.work_add("owner","Long investigation","Investigate the selected sources","work")
        with patch("app.chat_with_tools",self.pause),patch("app.threading.Thread",integration.ImmediateThread):
            chat=self.bridge.run_work_item(work,"model",{})["value"]
        self.assertEqual(self.bridge.store.work_get("owner",work)["status"],"paused")
        async def finish(account,model,prompt,delta,**kwargs):
            self.assertEqual(kwargs["options"]["work_id"],work)
            self.assertEqual(kwargs["options"]["_continuation_segment"],2)
            self.assertEqual(self.bridge.store.work_get("owner",work)["status"],"running")
            delta("The remaining checks are ready for review.")
        with patch("app.chat_with_tools",finish),patch("app.threading.Thread",integration.ImmediateThread):
            result=self.bridge.run_work_item(work,"model",{})
        self.assertEqual(result["value"],chat)
        self.assertEqual(self.bridge.store.work_get("owner",work)["chat_id"],chat)
        self.assertEqual(self.bridge.store.work_get("owner",work)["status"],"awaiting_review")


if __name__=="__main__":
    unittest.main()
