"""Exercise the complete setup and persisted publication screens offline."""
from test_ui_workspace import BrowserHarness
from test_coding_workflow_ui import WORKFLOW_MOCK


SETUP_MOCK = WORKFLOW_MOCK + r'''
let setupLastCheck=null;
const setupBase=window.pywebview.api;
window.pywebview.api=new Proxy(setupBase,{get:(target,name)=>{
 if(!["setup_overview","check_connections","provider_setup_guide","export_runtime_bootstrap","export_dependency_bootstrap","enable_code_execution","code_publications","code_publication_checks"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="setup_overview")return {value:{models_available:1,runtime:uiState.capabilities.execution,coding:uiState.capabilities.coding,providers:[{provider:"github",label:"GitHub",connected:true,last_check:setupLastCheck}]}};
  if(name==="check_connections"){setupLastCheck={provider:"github",live_verified:true,state:"ready",checked_at:100,note:"Verified read <img src=x onerror=alert(1)>"};return {value:[setupLastCheck]};}
  if(name==="provider_setup_guide")return {value:{steps:["Register a provider application","Check the connection"],read_scopes:["read"],note:"Keep tokens native."}};
  if(name==="export_runtime_bootstrap"||name==="export_dependency_bootstrap")return {value:{saved:true,name:"april-setup.py",next_step:"Review and run the saved program in Terminal."}};
  if(name==="enable_code_execution"){uiState.capabilities.execution.enabled=true;uiState.capabilities.execution.workspace="/selected/project";return {value:true};}
  if(name==="code_publications")return {value:[{id:"saved-publication",chat_id:"chat1",repository:"owner/repository",branch:"april/review-saved",commit:"published-exact-sha",created:100}]};
  if(name==="code_publication_checks")return {value:{commit:"published-exact-sha",ci_state:"incomplete",checked_at:100,checks:[{name:"Unit tests",state:"success"}],errors:{checks:"Missing Checks permission"},pull_requests:[],note:"Evidence is incomplete."}};
  return {value:true};
 };
}});
'''


class SetupBrowserTests(BrowserHarness):
    EXTRA_MOCK = SETUP_MOCK

    def open_setup(self):
        self.page.locator("#setup-open").click()
        self.page.wait_for_function("document.getElementById('setup-provider-status').textContent.includes('live check pending')")

    def test_opening_setup_does_not_make_provider_requests_but_check_button_does(self):
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='check_connections')"))
        self.open_setup()
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='check_connections')"))
        self.page.locator("#setup-provider-check").click()
        self.page.wait_for_function("document.getElementById('setup-provider-status').textContent.includes('Last read succeeded')")
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='check_connections').map(c=>c.args)"), [[["github"]]])
        self.assertEqual(self.page.locator("#setup-provider-status img").count(), 0)

    def test_export_requires_project_selection_and_never_starts_execution(self):
        self.open_setup()
        self.assertTrue(self.page.locator("#setup-dependencies").is_disabled())
        self.page.locator("#setup-choose-project").click()
        self.page.wait_for_function("state.capabilities.coding.enabled && !localBusy")
        self.page.locator("#setup-dependencies").click()
        self.page.wait_for_function("document.getElementById('setup-runtime-result').textContent.includes('Terminal') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='export_dependency_bootstrap').args"), [False])
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='run_code_task')"))
        self.page.locator("#setup-install-scripts").check()
        self.page.locator("#setup-dependencies").click()
        self.page.wait_for_function("uiCalls.filter(c=>c.name==='export_dependency_bootstrap').length===2 && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='export_dependency_bootstrap')[1].args"), [True])

    def test_account_switch_clears_setup_results_and_script_permission(self):
        self.open_setup()
        self.page.locator("#setup-install-scripts").check()
        self.page.locator("#setup-runtime-install").click()
        self.page.wait_for_function("document.getElementById('setup-runtime-result').textContent.includes('Saved') && !localBusy")
        self.page.evaluate("uiState.capabilities.account_scope='other-account';uiState.email='other@example.invalid';refreshState();")
        self.page.wait_for_function("state.capabilities.account_scope==='other-account'")
        self.assertEqual(self.page.locator("#setup-runtime-result").inner_text(), "")
        self.assertFalse(self.page.locator("#setup-install-scripts").is_checked())

    def test_publication_history_restores_exact_commit_and_checks_without_model_call(self):
        self.page.locator("#coding-open").click()
        self.page.locator("#coding-publications-refresh").click()
        self.page.wait_for_function("document.getElementById('coding-publications').textContent.includes('published-exact-sha')")
        self.page.get_by_role("button", name="Select publication", exact=True).click()
        self.page.locator("#coding-publish-checks").click()
        self.page.wait_for_function("document.getElementById('coding-publish-check-result').textContent.includes('Missing Checks permission')")
        self.assertIn("Some check evidence is unavailable", self.page.locator("#coding-publish-check-result").inner_text())
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='code_publish_followup')"))
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='code_publication_checks').args"), ["saved-publication"])
