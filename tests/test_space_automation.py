"""End-to-end Space scheduling and shared draft tests with no provider access."""
import copy
from datetime import datetime, timezone
import json
import time
import unittest
from unittest.mock import patch

from background import run_job
from chat import ChatError
from space_live import merge_draft
from space_updates import capture, draft
from tests import test_capability_integration as integration
from tests.test_space_ui import MOCK
from tests.test_space_workspace import WORKBOOK, DECK
from tests.test_ui_workspace import BrowserHarness


class ScheduledDrafts(unittest.TestCase):
    def setUp(self):
        controller = integration.CapabilityIntegrationTests()
        controller.setUp()
        self.addCleanup(controller.tearDown)
        self.bridge = b = controller.bridge
        self.confirm = b._window.create_confirmation_dialog
        self.chat = controller.chat
        self.page = b.space_save(self.chat,"page","Report",{"body":"Original"})["value"]["id"]
        self.schedule = b.schedules.add("owner","Inbox","Summarize today's inbox.","model",
            ["gmail"],False,datetime.now(timezone.utc).isoformat(),300)
        self.connection = self.enterContext(patch.object(b.connections,"get",return_value={"connection_id":"gmail-id"}))
        self.request = dict(action="bind",grant_id=None,schedule=self.schedule,limit=2,target="append")
        self.enterContext(patch.object(b,"_record_completion"))

    def updates(self,op=None,rev=1):
        return self.bridge.space_updates(self.chat,self.page,rev,op)

    def bind(self):
        return self.updates(self.request)["value"]["binding"]["grant_id"]

    def complete(self,answer,failed=False):
        async def reply(account,model,prompt,delta,**kwargs):
            delta(answer)
            if failed:
                raise ChatError("No more data")
        job = self.bridge.schedules.claim("owner", time.time()+1200)
        with patch("background.chat_with_tools",reply):
            run_job(self.bridge,job)
        return self.bridge.schedules.list("owner")[0]["chat_id"]

    def test_confirmed_schedule_updates_latest_draft_only_once_without_overwriting(self):
        grant = self.bind()
        self.assertIn("gmail",self.confirm.call_args.args[1])
        chat = self.complete("Version 1")
        view = self.updates()["value"]["binding"]
        self.assertEqual((view["status"],view["remaining"]),("ready",1),self.bridge.error)
        self.assertTrue(self.bridge.space_list(self.chat)["value"]["items"][0]["scheduled_draft"])
        mid = self.bridge.store.messages("owner",chat)[-1]["id"]
        capture(self.bridge,"owner",self.schedule,chat,mid)
        self.assertEqual(self.updates()["value"]["binding"]["remaining"],1)
        self.complete("Version 2")
        self.complete("Version 3")
        request = {"action":"draft","grant_id":grant}
        self.assertEqual(self.updates(request)["value"]["content"]["body"],"Original\n\nVersion 2")
        self.assertEqual(self.bridge.space_get(self.page)["value"]["content"]["body"],"Original")
        self.bridge.space_save(self.chat,"page","Report",{"body":"Revised"},self.page,1)
        self.assertIsNone(self.updates(rev=2)["value"]["binding"])
        self.assertIn("error",self.updates(request))
        self.assertIn("error",self.updates(request,rev=2))

    def test_previous_completion_cannot_be_used_after_a_late_link(self):
        chat = self.complete("Before review")
        mid = self.bridge.store.messages("owner",chat)[-1]["id"]
        self.bind()
        capture(self.bridge,"owner",self.schedule,chat,mid)
        self.assertEqual(self.updates()["value"]["binding"]["status"],"waiting")

    def test_changed_or_archived_source_is_not_offered_as_a_draft(self):
        grant = self.bind()
        chat = self.complete("Verified")
        request = {"action":"draft","grant_id":grant}
        self.bridge.store.archive("owner",chat,True)
        self.assertIn("error",self.updates(request))
        self.bridge.store.archive("owner",chat,False)
        with self.bridge.store.db as db:
            db.execute("UPDATE messages SET body='Replacement' WHERE role='assistant' AND chat_id=?",(chat,))
        self.assertIn("error",self.updates(request))

    def test_changes_after_review_and_cancelled_approvals_do_not_authorize(self):
        self.confirm.return_value = False
        self.assertFalse(self.updates(self.request)["value"])
        self.assertIsNone(self.updates()["value"]["binding"])
        def switch(*_):
            self.connection.return_value = {"connection_id":"other-account"}
            return True
        self.confirm.side_effect = switch
        self.assertIn("error",self.updates(self.request))
        self.assertIsNone(self.updates()["value"]["binding"])
        self.confirm.side_effect = None
        self.confirm.return_value = True
        self.bind()
        self.connection.return_value = {"connection_id":"third-account"}
        self.complete("New account content")
        self.assertEqual(self.updates()["value"]["binding"]["status"],"review")
        self.assertIn("error",self.updates({**self.request,"limit":False}))

    def test_remove_and_deleted_report_revoke_access(self):
        grant = self.bind()
        chat = self.complete("First draft")
        self.bridge.store.delete("owner",chat)
        self.assertEqual(self.updates()["value"]["binding"]["status"],"removed")
        self.assertIn("error",self.updates(dict(action="draft",grant_id=grant)))
        self.assertIn("error",self.updates(dict(action="remove",grant_id="stale")))
        self.assertIsNone(self.updates(dict(action="remove",grant_id=grant))["value"]["binding"])
        self.assertTrue(self.bridge.schedules.list("owner")[0]["enabled"])

    def test_unfinished_result_wrong_owner_and_unlinked_source_are_unavailable(self):
        grant = self.bind()
        self.complete("Incomplete",failed=True)
        self.assertEqual(self.updates()["value"]["binding"]["status"],"waiting")
        self.assertIn("error",self.updates(dict(action="draft",grant_id=grant)))
        with patch.object(self.bridge,"owner","unrelated"):
            self.assertIn("error",self.updates())
        self.bridge.schedules.update("owner",self.schedule,delete=True)
        self.assertIsNone(self.updates()["value"]["binding"])

    def test_office_artifact_requires_exactly_one_matching_block_and_retains_local_title(self):
        def block(data):
            return "```april-artifact\n"+json.dumps(data)+"\n```\n"
        deck = {"content":DECK,"kind":"presentation","title":"Saved title"}
        valid = block(DECK)
        self.assertEqual(draft(deck,"artifact",valid)["title"],"Saved title")
        for text in (valid+valid,block(WORKBOOK),block({**DECK,"assets":["image"]}),
                     block({**DECK,"slides":[{"layout":"image","attachment":0}]}),
                     block({**DECK,"slides":[{"layout":"custom","elements":[]}]})):
            with self.assertRaises(ChatError):
                draft(deck,"artifact",text)
        book = {"content":WORKBOOK,"kind":"workbook","title":"Budget"}
        malicious = copy.deepcopy(WORKBOOK)
        malicious["sheets"][0]["rows"][2][2]={"formula":'=WEBSERVICE("http://example.com/")'}
        with self.assertRaises(ChatError):
            draft(book,"artifact",block(malicious))

    def test_structured_reports_are_literal_and_bounded(self):
        book = {"content":WORKBOOK,"kind":"workbook","title":"Budget"}
        content = draft(book,"sheet","=malicious()\nSecond")
        self.assertEqual(content["sheets"][-1]["rows"][1],["=malicious()"])
        self.assertEqual(len(WORKBOOK["sheets"]),1)
        deck = {"content":DECK,"kind":"presentation","title":"Review"}
        self.assertEqual(draft(deck,"1","Notes")["slides"][1]["notes"],"Notes")
        with self.assertRaises(ChatError):
            draft(deck,"1","X"*5001)


class LiveFields(unittest.TestCase):
    def test_pages_keep_non_overlapping_edits_and_identify_collisions(self):
        def merge(left,right):
            return merge_draft("page","Plan",{"body":left},{"type":"merge_live",
                "base":{"body":"First\nSecond\nThird"},"incoming":{"body":right}})
        result = merge("My first\nSecond\nThird","First\nSecond\nLast")
        self.assertEqual(result["content"]["body"],"My first\nSecond\nLast")
        result = merge("My first\nSecond\nThird","Other first\nSecond\nLast")
        self.assertEqual(result["content"]["body"],"My first\nSecond\nLast")
        self.assertEqual(result["conflicts"][0]["shared"],"Other first\n")
        self.assertTrue(merge("Intro\nFirst\nSecond\nThird","Another intro\nFirst\nSecond\nThird")["conflicts"])

    def test_conflicting_cells_can_be_selected_individually(self):
        mine, other = copy.deepcopy(WORKBOOK), copy.deepcopy(WORKBOOK)
        mine["sheets"][0]["rows"][1][:2] = ["New",100]
        other["sheets"][0]["rows"][1][:2] = ["Service",200]
        op = {"type":"merge_live","base":WORKBOOK,"incoming":other,"shared_conflicts":[1]}
        result = merge_draft("workbook","Budget",mine,op)
        self.assertEqual(result["content"]["sheets"][0]["rows"][1][:2], ["New",200])
        for invalid in ([True],[3],[1,1],["rows"]):
            with self.assertRaises(ChatError):
                merge_draft("workbook","Budget",mine,{**op,"shared_conflicts":invalid})

    def test_custom_layout_and_data_chart_merge_are_checked(self):
        base = {"slides":[{"layout":"custom","title":"Team","elements":[
            {"type":"text","text":"Hello","x":1,"y":1,"width":3,"height":2}]},
            {"layout":"chart","title":"Progress","chart":{"type":"bar","labels":["A","B"],"values":[2,7]}}]}
        mine = copy.deepcopy(base)
        other = copy.deepcopy(base)
        mine["slides"][0]["elements"][0]["x"] = 5
        other["slides"][0]["elements"][0]["text"] = "New"
        mine["slides"][1]["chart"]["values"][0] = 3
        other["slides"][1]["chart"]["values"][1] = 10
        op = {"type":"merge_live","base":base,"incoming":other}
        result = merge_draft("presentation","Deck",mine,op)
        box,graph = result["content"]["slides"]
        self.assertEqual((box["elements"][0]["x"],box["elements"][0]["text"]),(5,"New"))
        self.assertEqual(graph["chart"]["series"][0]["values"],[3,10])
        other["slides"][0]["elements"][0]["width"] = 12
        with self.assertRaises(ChatError):
            merge_draft("presentation","Deck",mine,op)


class UpdateUI(BrowserHarness):
    EXTRA_MOCK = MOCK + r"""
const initialSpaceApi=window.pywebview.api;
window.spaceLink=null;
window.pywebview.api=new Proxy(initialSpaceApi,{get:(target,name)=>{
  if (name!=="space_updates")return target[name];
  return async(chat,id,revision,op)=>{
    if (op?.action==="bind") {
      window.sentBinding=op;
      spaceLink={grant_id:"grant",title:"Read inbox",remaining:4,target:"append",status:"ready"};
    }
    if (op?.action==="draft")return {value:{updated:3,content:{body:"Original paragraph\n\n<img id=unsafe-report>"}}};
    return {value:{jobs:[{id:"task1",title:"Read inbox"}],targets:{append:"Append report"},binding:spaceLink}};
  };
}});
"""
    def test_scheduled_draft_is_local_until_saved(self):
        p = self.page
        p.set_default_timeout(5000)
        p.click("#space-open")
        p.click('[data-space-id="page1"]')
        p.click("#space-updates summary")
        p.click("#space-update-load")
        p.click("#space-update-bind")
        p.click("#space-update-apply")
        self.assertEqual(p.evaluate("sentBinding"),
            {"action":"bind","grant_id":None,"target":"append","schedule":"task1","limit":5})
        self.assertIn("<img",p.get_by_label("Page text (Markdown)").input_value())
        self.assertEqual(p.locator("#unsafe-report").count(),0)
        self.assertFalse(p.evaluate("uiCalls.some(c=>['space_save','send','space_exchange'].includes(c.name))"))
        p.click("#space-discard")
        self.assertEqual(p.get_by_label("Page text (Markdown)").input_value(),"Original paragraph")
