"""Composed UI checks for native-only unlock and immediate private-data removal."""
import unittest

from tests.test_ui_workspace import BrowserHarness


PRIVATE_MOCK = r'''
const beforePrivateAPI=window.pywebview.api;
window.uiPrivacy={configured:false,unlocked:false,generation:0,idle_seconds:300,native_relock:false,
  note:"Only new private conversations are encrypted.",native_relock_note:"Native notifications are unavailable."};
window.uiPrivateMessages=[
 {id:31,role:"user",body:"PRIVATE-UI-USER-SECRET",status:"complete",attachments:[{name:"PRIVATE-UI-FILE-SECRET.txt",size:10}]},
 {id:32,role:"assistant",body:"PRIVATE-UI-ANSWER-SECRET",html:"<p>PRIVATE-UI-ANSWER-SECRET</p>",status:"complete",attachments:[]}
];
window.uiPrivateDoc={id:"private-doc",owner:"owner",chat_id:"private-test",title:"PRIVATE-UI-DOC-TITLE",body:"PRIVATE-UI-DOC-BODY",revision:1,created:1,updated:1};
// Match draft_list/draft_history projections; draft_get alone has no character count.
const privateDocumentSummary=()=>{
 const {id,chat_id,title,revision,created,updated}=uiPrivateDoc;
 return {id,chat_id,title,revision,created,updated,characters:uiPrivateDoc.body.length};
};
window.pywebview.api=new Proxy({}, {get:(_,name)=>async(...args)=>{
 if(name==="state"){
  const value=await beforePrivateAPI.state(...args);
  value.privacy=structuredClone(uiPrivacy);
  value.private_chats=uiPrivacy.unlocked?[{id:"private-test",title:"PRIVATE-UI-TITLE-SECRET",archived:0,project:""}]:[];
  value.private_chat=false;
  if(String(args[0]||"").startsWith("private-")){
   value.private_chat=uiPrivacy.unlocked;value.current_valid=uiPrivacy.unlocked;
   value.messages=uiPrivacy.unlocked?structuredClone(uiPrivateMessages):[];
   value.capabilities.documents=uiPrivacy.unlocked?[privateDocumentSummary()]:[];
   value.pending_files=[];value.pending_workspace=null;
  }
  return value;
 }
 if(["unlock_private_chats","new_private_chat","lock_private_chats","private_chat_activity"].includes(name)){
  uiCalls.push({name,args});
  if(name==="unlock_private_chats"){uiPrivacy.configured=true;uiPrivacy.unlocked=true;uiPrivacy.generation++;}
  if(name==="lock_private_chats"){uiPrivacy.unlocked=false;uiPrivacy.generation++;}
  return {value:name==="new_private_chat"?"private-test":true};
 }
 if(name==="get_document"&&args[0]==="private-test"){
  uiCalls.push({name,args});return {value:structuredClone(uiPrivateDoc)};
 }
 if(name==="document_history"&&args[0]==="private-test"){
  const {revision,title,created,characters}=privateDocumentSummary();
  return {value:[{revision,title,created,characters}]};
 }
 return beforePrivateAPI[name](...args);
}});
'''


class PrivateChatsBrowserTests(BrowserHarness):
    EXTRA_MOCK = PRIVATE_MOCK

    def open_private(self):
        self.page.locator("#private-unlock").click()
        self.page.wait_for_function("state.privacy.unlocked && !localBusy")
        self.page.locator("#private-new").click()
        self.page.wait_for_function("current==='private-test' && state.private_chat && !localBusy")

    def test_unlock_has_no_secret_web_fields_and_private_controls_are_isolated(self):
        page = self.page
        self.assertIn("Existing chats stay unchanged", page.locator("#private-chat-note").inner_text())
        self.open_private()
        calls = page.evaluate("uiCalls.filter(c=>['unlock_private_chats','new_private_chat'].includes(c.name))")
        self.assertEqual([row["args"] for row in calls], [[], []])
        self.assertEqual(page.locator("#private-chats input").count(), 0)
        self.assertIn("PRIVATE-UI-USER-SECRET", page.locator("#messages").inner_text())
        self.assertIn("unavailable", page.locator("#private-chat-note").inner_text())
        self.assertIn("encrypted", page.locator("#chat-mode").inner_text())
        for ident in ("voice-open", "share-chat", "library", "project-sharing", "connector", "tool-execute"):
            self.assertTrue(page.locator("#" + ident).is_disabled(), ident)
        self.assertEqual(page.get_by_role("button", name="Remember", exact=True).count(), 0)
        self.assertEqual(page.get_by_role("button", name="Read aloud", exact=True).count(), 0)
        self.assertFalse(page.evaluate("genOptions().execute || genOptions().speak || genOptions().connector"))
        self.assertTrue(page.locator('#experience option[value="auto"]').is_enabled())

    def test_native_lock_immediately_clears_titles_files_editor_drafts_and_dialogs(self):
        page = self.page
        self.open_private()
        page.locator("#input").fill("PRIVATE-UI-UNSENT-DRAFT")
        page.locator("#documents").click()
        page.get_by_role("button", name="PRIVATE-UI-DOC-TITLE Revision 1", exact=False).click()
        page.wait_for_function("editor.id==='private-doc'")
        self.assertEqual(page.locator("#document-body").input_value(), "PRIVATE-UI-DOC-BODY")
        page.evaluate("uiPrivacy.unlocked=false;uiPrivacy.generation++;window.aprilPrivateLocked()")
        self.assertEqual(page.locator("#messages").inner_text(), "")
        self.assertEqual(page.locator("#private-history").inner_text(), "")
        self.assertEqual(page.locator("#document-body").input_value(), "")
        self.assertEqual(page.locator("#document-title").input_value(), "")
        self.assertEqual(page.locator("#input").input_value(), "")
        self.assertEqual(page.locator("dialog[open]").count(), 0)
        self.assertEqual(page.evaluate("draftEdits.size + draftDocuments.size + checklistEdits.size"), 0)
        page.evaluate("refreshState()")
        page.wait_for_function("!state.privacy.unlocked && current===null")
        self.assertNotIn("PRIVATE-UI-", page.locator("body").inner_text())

    def test_switch_to_normal_chat_discards_private_composer_and_restores_controls(self):
        page = self.page
        self.open_private()
        page.locator("#input").fill("PRIVATE-UI-UNSENT-DRAFT")
        page.get_by_role("button", name="Example chat", exact=True).click()
        page.wait_for_function("current==='chat1' && !state.private_chat")
        self.assertEqual(page.locator("#input").input_value(), "")
        self.assertNotIn("PRIVATE-UI-ANSWER", page.locator("#messages").inner_text())
        self.assertFalse(page.locator("#voice-open").is_disabled())
        self.assertTrue(page.locator('#experience option[value="code"]').is_enabled())
        page.locator("#private-lock").click()
        page.wait_for_function("!state.privacy.unlocked")
        self.assertNotIn("PRIVATE-UI-", page.locator("body").inner_text())


if __name__ == "__main__":
    unittest.main()
