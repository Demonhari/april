"""Real composed-UI task hints never grant tools or revive stale previews."""
from tests.test_ui_workspace import BrowserHarness


TASK_MOCK=r'''
const taskAssistanceBase=window.pywebview.api;
window.pywebview.api=new Proxy(taskAssistanceBase,{get:(target,name)=>{
 if(name!=="preview_task_settings")return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  return {value:{intents:["research"],reasoning:{effort:"high",reason:"Local investigation hint"},matching:"lexical",semantic:{reason:"On-device model unavailable"},grants_changed:false}};
 };
}});
'''


class TaskAssistanceBrowserTests(BrowserHarness):
    EXTRA_MOCK=TASK_MOCK

    def open_options(self):
        self.page.locator("#input").fill("Compare this repository and explain the missing tests")
        self.page.evaluate("document.getElementById('turn-options-dialog').showModal()")

    def test_preview_uses_current_request_and_leaves_tools_unselected(self):
        self.open_options()
        self.page.locator("#task-semantic").check();self.page.locator("#task-effort").check()
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='preview_task_settings')"))
        self.page.locator("#task-preview").click()
        self.page.wait_for_function("document.getElementById('task-preview-result').textContent.includes('Thinking: high')")
        call=self.page.evaluate("uiCalls.find(c=>c.name==='preview_task_settings')")
        self.assertTrue(call["args"][2]["semantic_planning"]);self.assertTrue(call["args"][2]["adaptive_effort"])
        self.assertTrue(call["args"][0].startswith("Compare this repository"))
        self.assertFalse(self.page.locator("#web").is_checked())
        self.assertEqual(self.page.locator("#connector").input_value(),"")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>['send','enable_execution','enable_browser'].includes(c.name))"))

    def test_changed_request_or_account_discards_delayed_preview(self):
        self.open_options();self.page.evaluate("uiHoldActions=['preview_task_settings']")
        self.page.locator("#task-preview").click()
        self.page.wait_for_function("!!uiPendingActions.preview_task_settings")
        self.page.locator("#task-effort").check()
        self.page.evaluate("uiPendingActions.preview_task_settings({value:{intents:['private prior request'],reasoning:{effort:'high',reason:'Old preview'},matching:'lexical',semantic:{}}})")
        self.page.wait_for_function("!uiPendingActions.preview_task_settings")
        self.assertEqual(self.page.locator("#task-preview-result").text_content(),"")
        self.page.evaluate("uiState.capabilities.account_scope='another-owner';refreshState()")
        self.page.wait_for_function("state.capabilities.account_scope==='another-owner'")
        self.assertFalse(self.page.locator("#task-effort").is_checked())
