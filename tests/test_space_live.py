"""Offline collaboration with the real sharing service, native bridge and UI."""
from copy import deepcopy
import json
import sqlite3
import unittest
from unittest.mock import patch

import httpx

from chat import ChatError
from deploy.sharing.service import execute
from space_collaboration import exchange
from space_editing import transform
from space_live import merge_draft
from tests import test_capability_integration as integration
from tests.test_space_workspace import WORKBOOK, DECK
from tests.test_space_ui import MOCK
from tests.test_ui_workspace import BrowserHarness


class Drafts(unittest.TestCase):
    def test_workbook_independent_fields_and_same_cell_conflict(self):
        mine, theirs = deepcopy(WORKBOOK), deepcopy(WORKBOOK)
        my_rows = mine["sheets"][0]["rows"]
        their_rows = theirs["sheets"][0]["rows"]
        my_rows[1][1], their_rows[1][1] = 100, 150
        my_rows[2][1], their_rows[1][0] = 7, "Hosting"
        result = merge_draft("workbook", "Budget", mine,
                             {"type":"merge_live", "base":WORKBOOK, "incoming":theirs})
        self.assertEqual(result["conflicts"], [{"target":"Data · row 2, column 2", "mine":100, "shared":150}])
        rows = result["content"]["sheets"][0]["rows"]
        self.assertEqual(rows[1], ["Hosting", 100, {"formula":"=B2*2"}])
        self.assertEqual(rows[2][1], 7)
        self.assertEqual(my_rows[1][0], "Services")
        their_rows.pop()
        with self.assertRaises(ChatError):
            merge_draft("workbook", "Budget", mine, {"type":"merge_live","base":WORKBOOK,"incoming":theirs})

    def test_deck_fields_do_not_overwrite_or_follow_reordered_slides(self):
        mine, theirs = deepcopy(DECK), deepcopy(DECK)
        mine["slides"][0]["title"] = "My heading"
        theirs["slides"][0]["subtitle"] = "New subheading"
        op = {"type":"merge_live", "base":DECK, "incoming":theirs}
        merged = merge_draft("presentation", "Review", mine, op)
        self.assertEqual(merged["content"]["slides"][0],
                         dict(layout="title",title="My heading",subtitle="New subheading"))
        theirs["slides"].reverse()
        with self.assertRaises(ChatError):
            merge_draft("presentation","Review",mine,op)

    def test_exact_reviewable_mention_with_no_formula_or_prose_execution(self):
        def edit(text):
            return transform("workbook","Budget",WORKBOOK,{"type":"mention","text":text})
        r = edit("@APRIL set sheet 1 B2 = 105")
        self.assertFalse(r["saved"])
        self.assertEqual((r["receipt"]["before"],r["receipt"]["after"]), (25,105))
        self.assertEqual(edit("@APRIL set sheet 1 B2 = =A5")["receipt"]["after"], "=A5")
        for text in ("@APRIL erase everything", "@APRIL set sheet 1 B2 = 1\nrun shell",
                     "@APRIL set sheet 1 C2 = 3", "@APRIL set sheet 1 ZZ42 = 8"):
            with self.assertRaises(ChatError):
                edit(text)
        d = transform("presentation","Review",DECK,
                      {"type":"mention","text":"@APRIL set slide 2 notes = Revised note"})
        self.assertEqual(d["content"]["slides"][1]["notes"], "Revised note")


class NativeSession(unittest.TestCase):
    def setUp(self):
        controller = integration.CapabilityIntegrationTests()
        controller.setUp()
        self.addCleanup(controller.tearDown)
        self.bridge = controller.bridge
        self.dialog = self.bridge._window.create_confirmation_dialog
        self.chat = controller.chat
        self.item = self.bridge.space_save(self.chat,"workbook","Budget",WORKBOOK)["value"]["id"]
        self.db = sqlite3.connect(":memory:")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        self.host = lambda op,data,key="a"*43: execute(self.db,op,data,key,"a"*43,1000)
        _, self.page = self.host("create",dict(title="Budget",body=json.dumps(WORKBOOK),hours=1,edit=True))
        self.calls = []
        def handler(request):
            op = request.url.path[1:]
            data = json.loads(request.content)
            self.calls.append((op,data))
            code, value = self.host(op,data,request.headers["authorization"][7:])
            return httpx.Response(code,json=value)
        async def local(origin,key,op,data,**kwargs):
            return await exchange(origin,key,op,data,httpx.MockTransport(handler),**kwargs)
        self.enterContext(patch("space_live.exchange",local))
        self.prompt = self.enterContext(patch("space_live.secret_prompt",return_value="https://example.org/#"+self.page["edit"]))
        self.enterContext(patch("space_live.threading.Timer"))

    def call(self, action, **data):
        return self.bridge.space_exchange(self.chat,self.item,1,{"action":action,**data})

    def test_no_write_on_join_denial_stale_or_lost_access(self):
        self.dialog.return_value = False
        self.assertFalse(self.call("join")["value"])
        self.assertEqual(self.calls, [])
        self.dialog.return_value = True
        joined = self.call("join")["value"]
        self.assertNotIn(self.page["edit"],str(joined))
        handle = joined["handle"]
        args = dict(handle=handle,version=1)
        self.assertNotIn("content",self.call("poll",**args)["value"])
        mine = deepcopy(WORKBOOK)
        mine["sheets"][0]["rows"][1][0] = "Private edit"
        self.dialog.return_value = False
        self.assertFalse(self.call("publish",**args,content=mine)["value"])
        self.assertIn("Private edit",self.dialog.call_args.args[1])
        self.assertNotIn("Private edit",str(self.calls))
        self.dialog.return_value = True
        self.host("update",{"version":1,"body":json.dumps(WORKBOOK)},self.page["edit"])
        self.assertIn("error",self.call("publish",**args,content=mine))
        self.assertEqual(self.call("poll",**args)["value"]["version"],2)
        self.host("revoke", {"id":self.page["id"]})
        self.assertIn("error",self.call("poll",**args))
        self.assertIsNone(self.bridge._space_live)
        self.assertFalse(any(op=="update" for op,data in self.calls))

    def test_confirmed_published_changes_leave_local_copy_separate(self):
        handle = self.call("join")["value"]["handle"]
        mine = deepcopy(WORKBOOK)
        mine["sheets"][0]["rows"][1][1] = 500
        result = self.call("publish",handle=handle,version=1,content=mine)
        self.assertEqual(result["value"]["version"],2)
        self.assertEqual(self.bridge.space_get(self.item)["value"]["revision"],1)
        self.assertEqual([op for op,data in self.calls].count("update"),1)
        self.call("leave",handle=handle)
        self.assertIn("error",self.call("poll",handle=handle,version=1))
        self.prompt.return_value="https://example.org/#"+self.page["view"]
        handle = self.call("join")["value"]["handle"]
        self.assertIn("error",self.call("publish",handle=handle,version=2,content=mine))
        self.bridge._space_live.deadline=0
        self.assertIn("error",self.call("poll",handle=handle,version=2))
        self.assertIsNone(self.bridge._space_live)

    def test_markdown_is_shared_as_text_and_named_notes_need_review(self):
        self.item = self.bridge.space_save(self.chat,"page","Roadmap",{"body":"Local"})["value"]["id"]
        _, page = self.host("create",dict(title="Roadmap",body="## Prior",hours=1,edit=True))
        _, invite = self.host("invite",dict(id=page["id"],name="Sam",role="comment"))
        self.prompt.return_value = "https://example.org/#"+invite["token"]
        session = self.call("join")["value"]
        self.assertFalse(session["editable"])
        args = dict(handle=session["handle"],version=1, note="Keep the milestone")
        self.assertIn("error",self.call("publish",handle=session["handle"],version=1,content={"body":"changed"}))
        self.dialog.return_value = False
        self.assertFalse(self.call("comment",**args)["value"])
        self.assertNotIn("Keep the milestone",str(self.calls))
        self.dialog.return_value = True
        self.assertTrue(self.call("comment",**args)["value"]["posted"])
        self.assertIn("Keep the milestone",self.dialog.call_args.args[1])
        self.assertIn("Sam",self.dialog.call_args.args[1])
        self.assertEqual(self.calls[-1],("comment",{"note":"Keep the milestone","version":1}))
        self.prompt.return_value = "https://example.org/#"+page["edit"]
        session = self.call("join")["value"]
        self.assertEqual(session["notes"][0]["text"],"Keep the milestone")
        self.assertEqual(session["content"],{"body":"## Prior"})
        self.assertIn("error",self.call("comment",**{**args,"handle":session["handle"]}))
        self.assertTrue(self.call("publish",handle=session["handle"],version=1,content={"body":"## Next"}))
        self.assertEqual(self.calls[-1],("update",{"version":1,"body":"## Next"}))

    def test_uncertain_write_invalidates_live_session(self):
        handle = self.call("join")["value"]["handle"]
        def failed(op,data,key):
            if op == "update":
                raise OSError("lost response")
            return execute(self.db,op,data,key,"a"*43,1000)
        self.host = failed
        for _ in range(2):
            self.assertIn("error",self.call("publish",handle=handle,version=1,content=WORKBOOK))
        self.assertEqual([op for op,data in self.calls].count("update"),1)
        self.assertIsNone(self.bridge._space_live)


class LiveUI(BrowserHarness):
    EXTRA_MOCK = MOCK + r"""
const beforeLive = window.pywebview.api;
window.liveEvents=[];
window.pywebview.api=new Proxy(beforeLive,{get:(target,name)=>{
 if(name==="space_exchange")return async(chat,id,rev,op)=>{
  liveEvents.push(op.action);
  if(op.action==="join")return {value:{origin:"https://sharing.example.org",content:structuredClone(uiSpace.book1.content),
   version:1,handle:"local",editable:true,notes:[{name:"Kim",version:1,text:"@APRIL set sheet 1 B2 = 42"}]}};
  if(op.action==="publish")return {value:{version:2,content:structuredClone(op.content)}};
  if(op.action==="poll")return {value:{version:op.version,notes:[{name:"Kim",version:1,text:"@APRIL set sheet 1 B2 = 42"}]}};
  return {value:true};
 };
 if(name==="space_transform")return async(kind,title,content,op)=>{
  if(op.type!=="mention")throw Error("Unexpected");
  content.sheets[0].rows[1][1]=42;
  return {value:{content,saved:false,receipt:{target:"Data!B2",before:25,after:42,result_sheet:0,row:1,column:1}}};
 };
 return target[name];
}});
"""
    def test_mention_needs_preview_then_local_application_then_separate_publish(self):
        p = self.page
        p.set_default_timeout(5000)
        p.click("#space-open")
        p.click('[data-space-id="book1"]')
        p.click("#space-live summary")
        p.click("#space-live-join")
        p.get_by_role("button",name="Preview suggested edit").click()
        p.get_by_text("Data!B2 · 25 → 42").wait_for()
        self.assertEqual(p.get_by_label("Data!B2",exact=True).input_value(),"25")
        p.get_by_role("button",name="Apply to local draft").click()
        self.assertEqual(p.get_by_label("Data!B2",exact=True).input_value(),"42")
        self.assertFalse(p.evaluate("liveEvents.includes('publish')||uiCalls.some(c=>['send','space_save'].includes(c.name))"))
        p.click("#space-live-publish")
        p.wait_for_function("liveEvents.includes('publish')")
        p.click("#space-close")
        p.wait_for_function("liveEvents.includes('leave')")

    def test_poll_delivers_conflict_without_sending_changed_values_or_overwriting(self):
        page=self.page
        page.set_default_timeout(6000)
        page.evaluate("""() => {
          const original=window.pywebview.api;
          window.pywebview.api=new Proxy(original,{get(target,name) {
            if(name==="space_exchange")return async (...args)=>{
              if(args[3].action!=="poll")return original[name](...args);
              window.seenPoll=args[3];
              const content=structuredClone(uiSpace.book1.content);
              content.sheets[0].rows[1][1]=10;
              return {value:{version:2,content,notes:[]}};
            };
            if(name==="space_transform")return async(kind,title,mine,op)=>{
              mine.sheets[0].rows[1][0]="Remote update";
              return {value:{content:mine,saved:false,conflicts:[{target:"Data B2",mine:55,shared:10}]}};
            };
            return target[name];
          }});
        }""")
        page.click("#space-open")
        page.click('[data-space-id="book1"]')
        page.click("#space-live summary")
        page.click("#space-live-join")
        page.locator("#space-live-leave").wait_for()
        page.get_by_label("Data!B2",exact=True).fill("55")
        page.locator("#space-live-status").click()
        combine = page.get_by_role("button",name="Combine and keep my conflicting values")
        combine.wait_for()
        self.assertEqual(set(page.evaluate("seenPoll")), {"action","handle","version"})
        self.assertTrue(page.is_disabled("#space-live-publish"))
        self.assertEqual(page.get_by_label("Data!B2",exact=True).input_value(),"55")
        combine.click()
        self.assertEqual(page.get_by_label("Data!A2",exact=True).input_value(),"Remote update")
        self.assertEqual(page.get_by_label("Data!B2",exact=True).input_value(),"55")
        self.assertFalse(page.evaluate("liveEvents.includes('publish')||uiCalls.some(c=>c.name==='space_save')"))
