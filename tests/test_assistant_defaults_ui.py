"""Interactive default/override flows, with no implicit tool enablement."""
from tests.test_ui_workspace import BrowserHarness
from tests.test_intelligence_ui import INTELLIGENCE_MOCK


MOCK = INTELLIGENCE_MOCK + r'''
uiState.capabilities.account_scope='default-owner';
window.defaultPreferences={};
window.syncDefaultMock=()=>{
 const owner=uiState.capabilities.account_scope;
 uiState.capabilities.default_assistant=structuredClone(defaultPreferences[owner]||{selection:null,revision:0,status:'none',account_scope:owner});
};
syncDefaultMock();
const defaultBase=window.pywebview.api;
window.pywebview.api=new Proxy(defaultBase,{get:(target,name)=>{
 if(!['state','set_default_assistant','save_assistant','delete_assistant'].includes(name))return target[name];
 return async(...args)=>{
  if(name==='state'){syncDefaultMock();return await target[name](...args);}
  const owner=uiState.capabilities.account_scope, prior=defaultPreferences[owner]||{selection:null,revision:0,status:'none',account_scope:owner};
  if(name==='set_default_assistant'){
   uiCalls.push({name,args});
   if(uiHoldActions.includes(name))return await new Promise(resolve=>uiPendingActions[name]=resolve);
   if(args[1]!==prior.revision)return {error:'Default changed. Reload.'};
   defaultPreferences[owner]={selection:args[0],revision:prior.revision+1,status:args[0]?'selected':'cleared',account_scope:owner};
   syncDefaultMock();return {value:structuredClone(defaultPreferences[owner])};
  }
  const result=await target[name](...args), ident=name==='save_assistant'?args[1]:args[0];
  if(result.value&&prior.selection?.id===ident){defaultPreferences[owner]={...prior,selection:null,revision:prior.revision+1,status:name==='save_assistant'?'profile_changed':'profile_removed'};syncDefaultMock();}
  return result;
 };
}});
'''


class AssistantDefaultBrowserTests(BrowserHarness):
    EXTRA_MOCK = MOCK

    def open_profile(self):
        self.page.locator("#assistants-open").click()
        self.page.wait_for_function("document.getElementById('assistant-template').options.length>1")
        self.page.locator("#assistant-list button").first.click()
        self.page.wait_for_function("document.getElementById('assistant-name').value.startsWith('Evidence')")

    def choose_default(self):
        self.open_profile()
        self.page.locator("#assistant-default-set").click()
        self.page.wait_for_function("document.getElementById('assistant-default-note').textContent.includes('is used for new messages') && !localBusy")

    def test_default_survives_reset_and_none_override_lasts_one_message(self):
        page = self.page
        self.assertIsNone(page.evaluate("aprilIntelligenceOptions().assistant"))
        self.choose_default()
        expected = {"id": "a" * 32, "revision": 1}
        self.assertEqual(page.evaluate("genOptions().assistant"), expected)
        page.evaluate("resetTurnTools()")
        self.assertEqual(page.evaluate("genOptions().assistant"), expected)
        page.locator("#assistants-dialog-close").click()
        page.locator("#turn-options").click()
        page.locator("#assistant-turn").select_option("")
        self.assertIsNone(page.evaluate("genOptions().assistant"))
        page.evaluate("resetTurnTools()")
        self.assertEqual(page.evaluate("genOptions().assistant"), expected)
        self.assertFalse(page.locator("#web").is_checked())
        self.assertFalse(page.locator("#tool-execute").is_checked())
        self.assertEqual(page.locator("#connector").input_value(), "")
        self.assertFalse(page.evaluate("uiCalls.some(row=>['send','enable_execution','create_schedule'].includes(row.name))"))

    def test_edit_clears_pinned_default_and_unsaved_revision_cannot_be_selected(self):
        page = self.page
        self.choose_default()
        page.locator("#assistant-instructions").fill("Revised instructions")
        self.assertTrue(page.locator("#assistant-default-set").is_disabled())
        page.locator("#assistant-save").click()
        page.wait_for_function("document.getElementById('assistant-default-note').textContent.includes('was edited') && !localBusy")
        self.assertIsNone(page.evaluate("genOptions().assistant"))
        page.locator("#assistant-default-set").click()
        page.wait_for_function("aprilIntelligenceOptions().assistant?.revision===2 && !localBusy")
        page.locator("#assistant-default-clear").click()
        page.wait_for_function("aprilIntelligenceOptions().assistant===null && !localBusy")

    def test_account_switch_discards_default_and_delayed_selection_result(self):
        page = self.page
        self.open_profile()
        page.evaluate("uiHoldActions.push('set_default_assistant')")
        page.locator("#assistant-default-set").click()
        page.wait_for_function("!!uiPendingActions.set_default_assistant")
        page.evaluate("uiState.capabilities.account_scope='another-owner';refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='another-owner'")
        page.evaluate("uiPendingActions.set_default_assistant({value:{selection:{id:testAssistantId,revision:1},revision:1,status:'selected',account_scope:'default-owner'}})")
        page.wait_for_function("!localBusy")
        self.assertIsNone(page.evaluate("genOptions().assistant"))
        self.assertFalse(page.locator("#assistants-dialog").evaluate("node=>node.open"))
        self.assertEqual(page.locator("#assistant-instructions").input_value(), "")
