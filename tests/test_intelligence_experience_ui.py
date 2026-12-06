"""Composed offline UI checks for private predictions and memory restoration."""
from tests.test_ui_workspace import BrowserHarness
from tests.test_memory_work_ui import MOCK as MEMORY_MOCK


MOCK = MEMORY_MOCK + r'''
window.intelligencePreferences={};window.timelineRestored=false;
const intelligenceExperienceBase=window.pywebview.api;
window.pywebview.api=new Proxy(intelligenceExperienceBase,{get:(target,name)=>{
 const own=["get_intelligence_preferences","set_composer_predictions","predict_composer","inspect_request_context","get_memory_timeline","restore_memory_revision"];
 if(!own.includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  const owner=uiState.capabilities.account_scope;
  if(name==="get_intelligence_preferences")return {value:intelligencePreferences[owner]||{composer_predictions:false,revision:0}};
  if(name==="set_composer_predictions"){intelligencePreferences[owner]={composer_predictions:args[0],revision:args[1]+1};return {value:intelligencePreferences[owner]};}
  if(name==="predict_composer")return {value:{enabled:true,suggestions:[{suffix:" this step by step.",text:args[1]+" this step by step.",method:"local writing suggestion"}]}};
  if(name==="inspect_request_context")return {value:{note:"Local review, not a model quality score.",request:{items:[{kind:"constraint",quote:"Use <img src=x onerror=alert(1)> literally"}],truncated:false},followup:{used_history:true},history:[{message_id:1,excerpt:"Keep the earlier source requirement"}],memory:{records:[{memory_key:"style",content:"Use precise wording"}],confidence_note:"Approval does not prove truth."}}};
  if(name==="get_memory_timeline")return {value:{events:[{id:11,memory_id:"m1",revision:1,current_revision:3,event:"created",memory_key:"response style",content:"Earlier approved wording <img src=x onerror=alert(1)>",state:"active",scope_project:"Work",pinned:false,expires_at:null,recorded:1900000000,can_restore:!timelineRestored,source_available:true,source_chat:"chat1",source_quote:"Original user wording"}],next_before:null,retained_events:1,history_note:"Up to 40 recorded revisions per memory."}};
  if(name==="restore_memory_revision"){timelineRestored=true;return {value:"m1"};}
 };
}});
'''


class IntelligenceExperienceBrowserTests(BrowserHarness):
    EXTRA_MOCK = MOCK

    def enable_predictions(self):
        self.page.locator("#turn-options").click()
        self.page.locator("#composer-predictions-enabled").check()
        self.page.wait_for_function("document.getElementById('composer-preference-status').textContent.includes('enabled')")
        self.page.locator('[data-close="turn-options-dialog"]').click()

    def test_predictions_are_opt_in_and_tab_only_edits_the_draft(self):
        self.page.locator("#input").fill("Explain")
        self.page.wait_for_timeout(300)
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='predict_composer')"))
        self.enable_predictions()
        self.page.locator("#input").fill("Explain")
        self.page.wait_for_selector("#composer-prediction:not([hidden])")
        self.page.locator("#input").press("Tab")
        self.assertEqual(self.page.locator("#input").input_value(), "Explain this step by step.")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>['send','enable_execution','enable_browser'].includes(c.name))"))
        self.assertFalse(self.page.locator("#web").is_checked())
        self.assertEqual(self.page.locator("#connector").input_value(), "")

    def test_delayed_predictions_are_discarded_after_draft_and_account_change(self):
        self.enable_predictions()
        self.page.evaluate("uiHoldActions=['predict_composer']")
        self.page.locator("#input").fill("Explain")
        self.page.wait_for_function("!!uiPendingActions.predict_composer")
        self.page.locator("#input").fill("No")
        self.page.evaluate("uiPendingActions.predict_composer({value:{enabled:true,suggestions:[{suffix:' private old wording',text:'Explain private old wording'}]}})")
        self.page.wait_for_function("!uiPendingActions.predict_composer")
        self.assertTrue(self.page.locator("#composer-prediction").is_hidden())
        self.assertEqual(self.page.locator("#input").input_value(), "No")
        self.page.locator("#input").fill("Explain")
        self.page.wait_for_function("!!uiPendingActions.predict_composer")
        self.page.evaluate("uiState.capabilities.account_scope='another-owner';refreshState()")
        self.page.wait_for_function("state.capabilities.account_scope==='another-owner'")
        self.page.evaluate("uiPendingActions.predict_composer({value:{enabled:true,suggestions:[{suffix:' private old wording',text:'Explain private old wording'}]}})")
        self.page.wait_for_function("!uiPendingActions.predict_composer")
        self.assertTrue(self.page.locator("#composer-prediction").is_hidden())
        self.assertFalse(self.page.locator("#composer-predictions-enabled").is_checked())
        self.assertNotIn("private old wording", self.page.locator("#composer-prediction").text_content())

    def test_context_preview_uses_text_nodes_and_closes_on_account_change(self):
        self.page.locator("#input").fill("Continue those changes")
        self.page.locator("#turn-options").click()
        self.page.locator("#request-context-open").click()
        self.page.wait_for_function("document.getElementById('request-context-dialog').textContent.includes('earlier source')")
        self.assertEqual(self.page.locator("#request-context-dialog img").count(), 0)
        self.assertIn("<img", self.page.locator("#request-context-dialog").text_content())
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='inspect_request_context').args"), ["chat1", "Continue those changes"])
        self.page.evaluate("uiState.capabilities.account_scope='another-owner';refreshState()")
        self.page.wait_for_function("!document.getElementById('request-context-dialog').open")
        self.assertNotIn("earlier source", self.page.locator("#request-context-dialog").text_content())

    def test_timeline_restores_exact_reviewed_revision_without_rendering_html(self):
        self.page.locator("#memory-open").click()
        self.page.locator("#memory-timeline-open").click()
        self.page.wait_for_selector("[data-memory-event='11']")
        self.assertEqual(self.page.locator("#memory-timeline-events img").count(), 0)
        self.assertIn("Earlier approved wording <img", self.page.locator("#memory-timeline-events").text_content())
        self.page.get_by_role("button", name="Restore this approved revision").click()
        self.page.wait_for_function("timelineRestored && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='restore_memory_revision').args"), ["m1", 11, 3])
        self.page.evaluate("uiState.capabilities.account_scope='another-owner';refreshState()")
        self.page.wait_for_function("!document.getElementById('memory-timeline-dialog').open")
        self.assertEqual(self.page.locator("#memory-timeline-events").text_content(), "")
