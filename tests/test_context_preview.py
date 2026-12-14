"""Offline parity between draft preview and the selected context on a saved turn."""
import json
import unittest

import context_sources
from tests import test_capability_integration as integration
from tests.test_memory_work_ui import MOCK
from tests.test_ui_workspace import BrowserHarness
from work_engine import WorkLedger


class ContextPreview(unittest.TestCase):
    tearDown = integration.CapabilityIntegrationTests.tearDown

    def setUp(self):
        integration.CapabilityIntegrationTests.setUp(self)
        self.store = self.bridge.store
        self.store.save_settings("owner", self.store.settings("owner") | {"recall":True})
        context_sources.configure(self.store,"owner",True)
        self.prior = self.store.create("owner")

    def message(self, body, chat=None, status="complete", role="user"):
        with self.store.db:
            return self.store.db.execute(
                "INSERT INTO messages(chat_id,role,body,status) VALUES(?,?,?,?)",
                (chat or self.prior,role,body,status)).lastrowid

    def preview(self, query="Quartz", connector="", chat=None):
        result = self.bridge.preview_context_sources(chat or self.chat,query,connector)
        self.assertIn("value",result)
        return result["value"]["sources"]

    def test_older_matches_excerpt_and_identifier_only_receipt(self):
        message = self.message("Background "*48+"Quartz CAD design")
        for _ in range(65):
            self.message("Unrelated status update")
        self.message("Quartz password 1234")
        self.message("Do not remember Quartz")
        self.message("Quartz assistant response",role="assistant")
        self.message("Quartz draft",status="stopped")
        self.message("Quartz another account",self.store.create("other"))
        self.message("Quartz current chat",self.chat)
        archived = self.store.create("owner")
        self.message("Quartz archived",archived)
        self.store.archive("owner",archived,True)
        self.store.save_project("owner","Outside","")
        self.message("Quartz elsewhere",self.store.create("owner","Outside"))

        before = self.store.db.total_changes
        matches = self.preview()
        self.assertEqual(self.store.db.total_changes,before)
        self.assertEqual(len(matches),1)
        self.assertIn("Quartz CAD design",matches[0]["excerpt"])
        grants = context_sources.scope(self.store,"owner",self.chat,self.bridge.connections,[])
        token = context_sources.active.set(grants)
        try:
            brief = context_sources.brief(self.store,"owner",self.chat,"","Quartz")
            self.assertEqual(json.loads(brief.split("\n",1)[1]),matches)
            self.assertEqual(grants["sources"],["m"+str(message)])
            self.assertNotIn("Quartz",json.dumps(grants))
            self.store.archive("owner",self.prior,True)
            self.assertEqual(context_sources.brief(self.store,"owner",self.chat,"","Quartz"),"")
            self.assertNotIn("sources",grants)
        finally:
            context_sources.active.reset(token)

    def test_send_recomputes_identifiers_after_preview(self):
        self.message("Quartz old result")
        self.assertTrue(self.preview())
        self.store.archive("owner",self.prior,True)
        updated = self.message("Quartz new result",self.store.create("owner"))

        async def respond(account, model, prompt, delta, **kwargs):
            delta("Acknowledged.")

        sent = integration.CapabilityIntegrationTests.send(self,"Quartz",{},respond)
        self.assertIn("value",sent)
        records = self.store.db.execute(
            "SELECT evidence FROM work_steps WHERE owner='owner' AND label='Context sources'").fetchall()
        self.assertEqual([json.loads(record[0]) for record in records],[{"sources":["m"+str(updated)]}])

    def test_private_temporary_inactive_and_optout_exclusions(self):
        self.message("Quartz matched")
        self.assertEqual(self.preview("Do not remember Quartz"),[])
        self.assertEqual(self.preview(chat=self.bridge.new_chat(True)["value"]),[])
        self.bridge._private_view_chat = "private"
        self.assertEqual(self.preview(),[])
        self.bridge._private_view_chat = None
        self.store.archive("owner",self.chat,True)
        self.assertEqual(self.preview(),[])
        self.store.archive("owner",self.chat,False)
        context_sources.configure(self.store,"owner",False)
        self.assertEqual(self.preview(),[])
        context_sources.configure(self.store,"owner",True)
        self.store.save_settings("owner", self.store.settings("owner") | {"recall":False})
        self.assertEqual(self.preview(),[])

    def test_read_matches_only_selected_unchanged_connection(self):
        ledger = WorkLedger(self.store)
        self.bridge.connection_state = {"github":True}
        self.bridge.connections.set("owner","github",{"connection_id":"original"})
        scope = context_sources.scope(self.store,"owner",self.prior,self.bridge.connections,["github"])
        run = ledger.begin("owner",self.prior)
        step = ledger.step("owner",run,"read",{"summary":"Quartz FY plan"})
        context_sources.remember(self.store,scope,step,{"namespace":"connected_github"})
        ledger.finish("owner",run,"complete")
        self.assertEqual(self.preview(),[])
        self.assertEqual(self.preview(connector="github")[0]["id"],"a"+str(step))
        self.bridge.connections.set("owner","github",{"connection_id":"different"})
        self.assertEqual(self.preview(connector="all"),[])

    def test_document_retrieval_and_contextual_followup(self):
        self.store.save_project("owner","Board","")
        self.store.set_project("owner",self.chat,"Board")
        self.message("Explain Quartz budgets",self.chat)
        body = "The Quartz budgets cover markers."
        ident = self.store.library_add("owner",[{"name":"board.txt","size":len(body),
            "part":{"type":"input_text","text":body},
            "index":{"text":body,"status":"Extracted text","truncated":False,"units":1}}])[0]
        self.store.project_file_link("owner","Board",ident)
        self.assertEqual(self.preview(),[])
        self.store.set_project_retrieval("owner","Board",True)
        self.assertEqual(self.preview("Tell me more")[0]["id"],"f"+ident+"@0")
        self.store.set_project_retrieval("owner","Board",False)
        self.assertEqual(self.preview(),[])


class ContextPreviewUI(BrowserHarness):
    EXTRA_MOCK=MOCK+"""
    uiState.connections={github:true};
    window.pywebview.api=new Proxy(window.pywebview.api,{get:(target,key)=>{
      if(key!=='preview_context_sources')return target[key];
      return async (...args)=>{
        uiCalls.push({name:key,args});
        return {value:{sources:[{source:'<img src=x>',id:'m123',excerpt:'<b>Quartz</b>'}]}};
      };
    }});
    """

    def test_preview_is_text_only_and_clears_when_closed(self):
        page = self.page
        page.locator("#input").fill("Quartz")
        page.locator("#connector").evaluate("e=>e.value='github'")
        page.locator("#memory-open").click()
        page.locator("#memory-source-preview").click()
        page.wait_for_function("document.getElementById('memory-source-result').textContent.includes('Quartz') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(row=>row.name==='preview_context_sources').args"),
                         ["chat1","Quartz","github"])
        self.assertEqual(page.locator("#memory-source-result img, #memory-source-result b").count(),0)
        page.locator("#memory-dialog [data-close]").click()
        page.wait_for_function("document.getElementById('memory-source-result').textContent===''")
        self.assertEqual(page.locator("#input").input_value(),"Quartz")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))
