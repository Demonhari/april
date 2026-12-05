from test_ui_workspace import BrowserHarness
from test_production_ui import UPGRADE_MOCK
from test_coding_lifecycle_ui import LIFECYCLE_MOCK


ACCEPTANCE_MOCK = LIFECYCLE_MOCK + r'''
const acceptanceBase=window.pywebview.api;
window.pywebview.api=new Proxy(acceptanceBase,{get:(target,name)=>{
 if(!["code_goal_status","save_code_acceptance","observe_code_acceptance"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(name==="code_goal_status")return {value:{goal:{chat_id:"chat1",goal:"Fix parser",verification:"Check parser",repository:"owner/repo",branch:"main"},source:{head:"a",digest:"source"},changed_files:1,verification:{commands:[]},runtime:{enabled:true},acceptance:{status:"pending",passed:0,failed:0,pending:1,checks:[{id:"ui",label:"Open the screen",kind:"manual",command:"",directory:".",status:"pending",basis:"No owner observation"}],note:"Bound to source"},next_step:"Check acceptance",note:""}};
  return {value:{note:"Saved"}};
 };
}});
'''


class AcceptanceUITests(BrowserHarness):
    EXTRA_MOCK = ACCEPTANCE_MOCK

    def test_manual_acceptance_needs_explicit_observation_and_confirmation_api(self):
        self.page.locator("#coding-open").click()
        self.page.locator("#coding-choose").click()
        self.page.wait_for_function("state.capabilities.coding.enabled && !localBusy")
        self.page.locator("#coding-goal-load").click()
        self.page.wait_for_function("document.getElementById('coding-acceptance-panel').textContent.includes('No owner observation') && !localBusy")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='observe_code_acceptance')"))
        self.page.locator("#coding-acceptance-panel textarea").fill("Opened successfully on the target Mac.")
        self.page.get_by_role("button", name="Review and record observation", exact=True).click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='observe_code_acceptance') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='observe_code_acceptance').args"), ["ui", True, "Opened successfully on the target Mac."])
