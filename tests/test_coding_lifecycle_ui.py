"""Composed lifecycle UI never substitutes a saved goal for real evidence."""
from test_ui_workspace import BrowserHarness
from test_production_ui import UPGRADE_MOCK


LIFECYCLE_MOCK = UPGRADE_MOCK + r'''
const lifecycleBase=window.pywebview.api;
window.pywebview.api=new Proxy(lifecycleBase,{get:(target,name)=>{
 if(!["save_code_goal","code_goal_status","run_code_goal","export_repository_bootstrap"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="save_code_goal")return {value:{chat_id:args[0],goal:args[1],verification:args[2],repository:args[3],branch:args[4]}};
  if(name==="code_goal_status")return {value:{goal:{chat_id:"chat1",goal:"Fix the parser",verification:"Run parser regression tests",repository:"owner/repo",branch:"main"},source:{head:"base-sha",digest:"actual-source-digest"},changed_files:2,verification:{successful_commands:1,failed_commands:1,commands:[{command:"test parser",exit_code:1,output:"Real failing test <img src=x onerror=alert(1)>"}]},runtime:{enabled:true},publication:null,ci:null,next_step:"Inspect the failed command.",note:"Successful commands alone are not certification."}};
  return {value:true};
 };
}});
'''


class LifecycleBrowserTests(BrowserHarness):
    EXTRA_MOCK = LIFECYCLE_MOCK

    def open_workspace(self):
        self.page.locator("#coding-open").click()
        self.page.locator("#coding-choose").click()
        self.page.wait_for_function("state.capabilities.coding.enabled && !localBusy")

    def test_saved_goal_restores_real_failure_and_source_without_running_it(self):
        self.open_workspace()
        self.page.locator("#coding-goal-load").click()
        self.page.wait_for_function("document.getElementById('coding-goal-message').textContent.includes('failed command') && !localBusy")
        self.assertEqual(self.page.locator("#coding-goal").input_value(), "Fix the parser")
        self.assertEqual(self.page.locator("#coding-publish-repo").input_value(), "owner/repo")
        evidence = self.page.locator("#coding-goal-evidence").inner_text()
        self.assertIn("1 successful and 1 failed", evidence)
        self.assertIn("No publication matches", evidence)
        self.assertEqual(self.page.locator("#coding-goal-evidence img").count(), 0)
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='run_code_goal')"))

    def test_account_switch_drops_late_goal_and_evidence(self):
        self.open_workspace()
        self.page.evaluate("uiHoldActions.push('code_goal_status')")
        self.page.locator("#coding-goal-load").click()
        self.page.wait_for_function("!!uiPendingActions.code_goal_status")
        self.page.evaluate("uiState.capabilities.account_scope='other-account';uiState.email='other@example.invalid';refreshState()")
        self.page.wait_for_function("state.capabilities.account_scope==='other-account'")
        self.page.evaluate("uiPendingActions.code_goal_status({value:{goal:{goal:'PRIVATE OLD GOAL',verification:'Old tests'}}})")
        self.page.wait_for_function("!localBusy")
        self.assertEqual(self.page.locator("#coding-goal").input_value(), "")
        self.assertNotIn("PRIVATE OLD GOAL", self.page.locator("body").inner_text())
