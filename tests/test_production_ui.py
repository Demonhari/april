"""Offline interaction tests for the fully bundled native workspace UI."""
import re
import unittest

from test_ui_workspace import BrowserHarness


UPGRADE_MOCK = r'''
Object.assign(uiState.capabilities, {
 desktop:{enabled:false,available:true,application:""},browser_session:{enabled:false},
 coding:{available:true,enabled:false,folder:null},vault:{available:true,encrypted:false,note:"History is not encrypted yet."},
 version:"2.0.0",account_scope:"account-a",auto_sync:null,update:null,skills:[],artifact_templates:[],
 voice_preferences:{voice:"",rate:175,volume:1,silence_seconds:1.6,initial_timeout:12,locale:"en-US"}
});
window.codeSaved=0;
window.codeFileMock={path:"notes.py",body:"print('before')\n",sha256:"sha-before",bytes:16};
window.previewText="<p>Trusted document preview</p>";
const upgradeMethods=new Set(["list_desktop_apps","enable_desktop_apps","disable_desktop","clear_browser_profile",
 "voice_settings","save_voice_settings","transcribe_audio","finish_voice_utterance","enable_code_workspace","disable_code_workspace",
 "code_files","code_read","code_save","code_git","code_checkpoints","preview_document","enable_history_encryption","diagnostics","check_for_updates"]);
const baseApi=window.pywebview.api;
window.pywebview.api=new Proxy(baseApi,{get:(target,name)=>{
 if(!upgradeMethods.has(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){
   const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;
  }
  if(name==="list_desktop_apps")return {value:[{id:"native-app-id",name:"TextEdit",bundle_id:"com.apple.TextEdit"}]};
  if(name==="enable_desktop_apps"){uiState.capabilities.desktop={enabled:true,available:true,application:"TextEdit",applications:[{id:"native-app-id",name:"TextEdit"}],window:"Document"};return {value:uiState.capabilities.desktop};}
  if(name==="disable_desktop"){uiState.capabilities.desktop.enabled=false;return {value:true};}
  if(name==="clear_browser_profile"){uiState.capabilities.browser=false;uiState.capabilities.browser_session={enabled:false};return {value:true};}
  if(name==="voice_settings")return {value:{settings:structuredClone(uiState.capabilities.voice_preferences),voices:[{id:"voice-test",name:"Installed test voice",locale:"en-IN"}],locales:[{locale:"en-US",available:true},{locale:"en-IN",available:true}],audio_route:"Uses macOS Sound settings."}};
  if(name==="save_voice_settings"){uiState.capabilities.voice_preferences=structuredClone(args[0]);return {value:args[0]};}
  if(name==="transcribe_audio")return {value:{name:"selected-clip.m4a",text:"Local audio transcript",on_device:true,locale:args[0]}};
  if(name==="finish_voice_utterance"){uiState.capabilities.voice.state="finalizing";return {value:true};}
  if(name==="enable_code_workspace"){uiState.capabilities.coding={available:true,enabled:true,folder:"/selected/project"};return {value:uiState.capabilities.coding};}
  if(name==="disable_code_workspace"){uiState.capabilities.coding={available:true,enabled:false,folder:null};return {value:true};}
  if(name==="code_files")return {value:{files:[{path:"notes.py",bytes:16}],folder:uiState.capabilities.coding.folder,limited:false}};
  if(name==="code_read")return {value:structuredClone(codeFileMock)};
  if(name==="code_save"){
   if(args[2]!==codeFileMock.sha256)return {error:"File changed on disk. Reload it before saving."};
   codeSaved++;codeFileMock={path:args[0],body:args[1],sha256:"sha-after-"+codeSaved,bytes:args[1].length};return {value:structuredClone(codeFileMock)};
  }
  if(name==="code_git")return {value:{repository:true,head:"verified-head",status:" M notes.py",diff:"-before\n+after",staged_diff:"",limited:false}};
  if(name==="code_checkpoints")return {value:[{id:"checkpoint1",label:"Before saving notes.py",created:1,ready:true,limited:false}]};
  if(name==="preview_document")return {value:{html:previewText}};
  if(name==="enable_history_encryption"){uiState.capabilities.vault={available:true,encrypted:true,note:"History is encrypted."};return {value:true};}
  if(name==="diagnostics")return {value:{version:"2.0.0",platform:"test-system",chat_content_included:false}};
  if(name==="check_for_updates"){uiState.capabilities.update={note:"A release is available.",url:"https://github.com/Demonhari/april/releases"};return {value:uiState.capabilities.update};}
  return {value:true};
 };
}});
'''


class ProductionBrowserTests(BrowserHarness):
    EXTRA_MOCK = UPGRADE_MOCK

    def test_startup_does_not_request_device_permissions_or_read_private_apps(self):
        calls = set(self.page.evaluate("uiCalls.map(call=>call.name)"))
        self.assertIn("state", calls)
        # The opt-in composer reads only this account's local preference.
        self.assertLessEqual(calls, {"state", "refresh_models", "get_intelligence_preferences"})
        self.assertFalse(self.page.locator("#tool-desktop").is_checked())
        self.assertFalse(self.page.locator("#browser-remember").is_checked())
        self.assertFalse(self.page.locator("#browser-live").is_checked())

    def test_desktop_and_browser_choices_are_explicit_and_reset_after_send(self):
        page = self.page
        page.locator("#capabilities").click()
        page.locator("#desktop-refresh").click()
        page.wait_for_function("document.getElementById('desktop-app').options.length===2")
        page.locator("#desktop-app").select_option("native-app-id")
        page.locator("#desktop-enable").click()
        page.wait_for_function("state.capabilities.desktop.enabled && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(call=>call.name==='enable_desktop_apps').args"), [["native-app-id"]])
        self.assertIn("TextEdit", page.locator("#desktop-status").inner_text())
        page.locator("#browser-remember").check()
        page.locator("#browser-live").check()
        page.locator("#browser-toggle").click()
        page.wait_for_function("state.capabilities.browser && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(call=>call.name==='enable_browser').args"), [False, True, True])
        page.locator('[data-close="capabilities-dialog"]').click()
        page.locator("#turn-options").click()
        page.locator("#tool-desktop").check()
        page.locator("#tool-browser").check()
        page.locator('[data-close="turn-options-dialog"]').click()
        page.locator("#input").fill("Read the selected app and website")
        page.locator("#send").click()
        page.wait_for_function("uiCalls.some(call=>call.name==='send') && !localBusy")
        options = page.evaluate("uiCalls.find(call=>call.name==='send').args[3]")
        self.assertTrue(options["desktop"])
        self.assertTrue(options["browser"])
        self.assertFalse(page.locator("#tool-desktop").is_checked())
        self.assertFalse(page.locator("#tool-browser").is_checked())

    def test_voice_settings_and_audio_transcription_require_a_separate_send(self):
        page = self.page
        page.locator("#voice-open").click()
        page.locator("#voice-tune").click()
        page.wait_for_function("document.getElementById('voice-settings-dialog').open")
        page.locator("#voice-preferred").select_option("voice-test")
        page.locator("#voice-rate").fill("210")
        page.locator("#voice-preferred-locale").select_option("en-IN")
        page.locator("#voice-settings-save").click()
        page.wait_for_function("state.capabilities.voice_preferences.rate===210 && !localBusy")
        self.assertEqual(page.locator("#voice-locale").input_value(), "en-IN")
        page.locator("#voice-transcribe").click()
        page.wait_for_function("document.getElementById('input').value.includes('Local audio transcript') && !localBusy")
        self.assertIn("selected-clip.m4a", page.locator("#input").input_value())
        self.assertFalse(page.evaluate("uiCalls.some(call=>call.name==='send')"))

    def test_coding_editor_saves_against_the_observed_file_revision(self):
        page = self.page
        page.locator("#coding-open").click()
        page.locator("#coding-choose").click()
        page.wait_for_function("state.capabilities.coding.enabled && document.getElementById('coding-files').textContent.includes('notes.py') && !localBusy")
        page.locator("#coding-files").get_by_role("button", name="notes.py", exact=True).click()
        page.wait_for_function("document.getElementById('coding-body').value.includes('before') && !localBusy")
        page.locator("#coding-body").fill("print('after')\n")
        page.locator("#coding-save").click()
        page.wait_for_function("codeSaved===1 && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(call=>call.name==='code_save').args"), ["notes.py", "print('after')\n", "sha-before"])
        self.assertIn("rollback checkpoint", page.locator("#coding-save-status").inner_text())
        page.get_by_text("Git changes", exact=True).click()
        page.locator("#coding-git-refresh").click()
        page.wait_for_function("document.getElementById('coding-git').textContent.includes('verified-head')")

    def test_late_file_read_cannot_repopulate_another_accounts_editor(self):
        page = self.page
        page.locator("#coding-open").click()
        page.locator("#coding-choose").click()
        page.wait_for_function("document.getElementById('coding-files').textContent.includes('notes.py') && !localBusy")
        page.evaluate("uiHoldActions=['code_read']")
        page.locator("#coding-files").get_by_role("button", name="notes.py", exact=True).click()
        page.wait_for_function("!!uiPendingActions.code_read")
        page.evaluate("uiState.capabilities.account_scope='account-b';uiState.capabilities.coding={enabled:false,folder:null};refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='account-b'")
        page.evaluate("uiPendingActions.code_read({value:{path:'private.py',body:'private previous account',sha256:'old-sha',bytes:24}})")
        page.wait_for_function("!localBusy")
        self.assertEqual(page.locator("#coding-body").input_value(), "")
        self.assertNotIn("private.py", page.locator("#coding-path").inner_text())

    def test_same_email_account_switch_clears_unsaved_documents_and_private_dialogs(self):
        page = self.page
        page.locator("#input").fill("Private unsent prompt")
        page.locator("#documents").click()
        page.get_by_role("button", name=re.compile("Plan.*Revision 1")).click()
        page.wait_for_function("editor.id==='doc1' && !localBusy")
        page.locator("#document-title").fill("Private unsaved title")
        page.locator("#document-body").fill("Private unsaved document")
        page.evaluate("""() => {
          draftEdits.set('old-draft','private draft');checklistEdits.set('old-list',true);
          draftDocuments.set('old-document',{id:'doc1',chat:'chat1',revision:1});
          activeReview='old-review';activeExternalReview='old-action';
          pendingDocumentRevision={chat:'chat1',id:'doc1',revision:1};
          selectedExtensions.add('old-extension');
          uiState.capabilities.account_scope='account-b';uiState.chats=[];uiState.messages=[];
          return refreshState();
        }""")
        page.wait_for_function("state.capabilities.account_scope==='account-b' && current===null")
        self.assertEqual(page.evaluate("state.email"), "owner@example.invalid")
        self.assertEqual(page.locator("dialog[open]").count(), 0)
        for selector in ("#input", "#document-title", "#document-body"):
            self.assertEqual(page.locator(selector).input_value(), "")
        self.assertTrue(page.evaluate("editor.id===null && editor.chat===null && !pendingDocumentRevision && !activeReview && !activeExternalReview"))
        self.assertEqual(page.evaluate("draftEdits.size+checklistEdits.size+draftDocuments.size+selectedExtensions.size"), 0)
        self.assertFalse(page.evaluate("uiCalls.some(call=>call.name==='save_document')"))

    def test_late_document_read_is_discarded_after_account_switch(self):
        page = self.page
        page.locator("#documents").click()
        page.evaluate("uiHoldActions=['get_document']")
        page.get_by_role("button", name=re.compile("Plan.*Revision 1")).click()
        page.wait_for_function("!!uiPendingActions.get_document")
        page.evaluate("uiState.capabilities.account_scope='account-b';uiState.chats=[];refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='account-b' && current===null")
        # The old account's read completes with its original private document.
        page.evaluate("uiPendingActions.get_document({value:true})")
        page.wait_for_function("!localBusy && !uiPendingActions.get_document")
        self.assertTrue(page.evaluate("editor.id===null && editor.chat===null"))
        self.assertEqual(page.locator("#document-body").input_value(), "")
        self.assertFalse(page.evaluate("uiCalls.some(call=>call.name==='document_history')"))

    def test_late_preview_cannot_reappear_after_sign_out(self):
        page = self.page
        page.locator("#documents").click()
        page.get_by_role("button", name=re.compile("Plan.*Revision 1")).click()
        page.wait_for_function("editor.id==='doc1' && !localBusy")
        page.evaluate("uiHoldActions=['preview_document']")
        page.locator("#document-preview-toggle").click()
        page.wait_for_function("!!uiPendingActions.preview_document")
        page.evaluate("uiState.connected=false;uiState.email=null;refreshState()")
        page.wait_for_function("!state.connected")
        page.evaluate("uiPendingActions.preview_document({value:{html:'<p>Private prior preview</p>'}})")
        page.wait_for_function("!uiPendingActions.preview_document")
        self.assertEqual(page.locator("#document-rendered-preview").inner_text(), "")

    def test_encryption_and_diagnostics_use_explicit_native_actions(self):
        page = self.page
        page.locator("#maintenance-open").click()
        page.locator("#history-encrypt").click()
        page.wait_for_function("state.capabilities.vault.encrypted && !localBusy")
        self.assertTrue(page.locator("#history-encrypt").is_disabled())
        page.locator("#maintenance-diagnostics").click()
        page.wait_for_function("document.getElementById('maintenance-output').textContent.includes('test-system') && !localBusy")
        self.assertNotIn("owner@example.invalid", page.locator("#maintenance-output").inner_text())


if __name__ == "__main__":
    unittest.main()
