"""Browser contracts for joins, source-bound website releases and late results."""
from tests.test_ui_workspace import BrowserHarness
from tests.test_production_ui import UPGRADE_MOCK


MOCK = UPGRADE_MOCK + r'''
uiState.capabilities.account_scope="workflow-owner";
uiState.capabilities.datasets=[
 {id:"left",name:"Orders.csv",sha256:"a".repeat(64),row_count:5,columns:["id","amount"]},
 {id:"right",name:"Customers.csv",sha256:"b".repeat(64),row_count:3,columns:["id","region"]}
];
window.joinResult={dataset:{sha256:"c".repeat(64)},operation:"rows",columns:["left.id","right.region"],rows:[["001","<img src=x>East"]],matched_rows:5,total_rows:5,next_offset:null,coverage:"All matching rows.",join:{output_rows:5,matched_pairs:3,unmatched_left_rows:2,unmatched_right_rows:0,note:"Exact keys; blanks never match.",left:{sha256:"a".repeat(64)},right:{sha256:"b".repeat(64)}}};
window.siteResult={id:"site-one",file_count:2,bytes:1234,publish_path:"dist",source_digest:"source-hash",build_digest:"output-hash",blueprint:"services: []",note:"Captured build, not a hosted site.",files:[{path:"index<img>.html",bytes:1234,sha256:"d".repeat(64)}]};
const workflowBase=window.pywebview.api;
window.pywebview.api=new Proxy(workflowBase,{get:(target,name)=>{
 const names=["query_dataset_join","export_dataset_join_result","prepare_site_release","export_site_release","prepare_site_deployment","approve_site_deployment","site_deployment_status"];
 if(!names.includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const value=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return value;}
  if(name==="query_dataset_join")return {value:structuredClone(joinResult)};
  if(name==="prepare_site_release")return {value:structuredClone(siteResult)};
  if(name==="export_site_release")return {value:{saved:true,name:"website.zip",sha256:"e".repeat(64),next_step:"Review the exported setup before configuring hosting."}};
  if(name==="prepare_site_deployment")return {value:{id:"site-review",preview:"Existing service srv-test and exact commit "+"f".repeat(40)}};
  if(name==="approve_site_deployment")return {value:{deploy_id:"dep-test",requested_commit:"f".repeat(40),status:"build_in_progress"}};
  if(name==="site_deployment_status")return {value:{id:"dep-test",status:"live",requested_commit:"f".repeat(40),commit_matches:true,deployment_succeeded:true,site_url:"https://site.onrender.com",note:"Provider status checked; verify behavior in a browser."}};
  return {value:{saved:true}};
 };
}});
'''


class DataSiteWorkflowBrowserTests(BrowserHarness):
    EXTRA_MOCK = MOCK

    def open_join(self):
        self.page.locator("#dataset-open").click()
        self.page.locator("#dataset-join-panel > summary").click()
        self.page.locator("#dataset-join-right").select_option("right")

    def open_site(self):
        self.page.locator("#coding-open").click()
        self.page.locator("#coding-choose").click()
        self.page.wait_for_function("state.capabilities.coding.enabled && !localBusy")
        self.page.locator("#coding-publish-repo").fill("owner/repo")
        self.page.locator("#coding-site-panel > summary").click()
        self.page.locator("#coding-site-build").fill("npm ci && npm run build")

    def test_join_review_is_inert_and_export_uses_the_same_inputs(self):
        self.open_join()
        self.page.locator("#dataset-join-run").click()
        self.page.wait_for_function("document.getElementById('dataset-join-status').textContent.includes('5 joined rows') && !localBusy")
        self.assertEqual(self.page.locator("#dataset-join-output img").count(), 0)
        self.assertIn("<img src=x>East", self.page.locator("#dataset-join-output").inner_text())
        self.page.locator("#dataset-join-export").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='export_dataset_join_result') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='query_dataset_join').args"), self.page.evaluate("uiCalls.find(c=>c.name==='export_dataset_join_result').args"))
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='send')"))

    def test_join_control_change_discards_in_flight_result(self):
        self.open_join()
        self.page.evaluate("uiHoldActions.push('query_dataset_join')")
        self.page.locator("#dataset-join-run").click()
        self.page.wait_for_function("!!uiPendingActions.query_dataset_join")
        self.page.locator("#dataset-join-how").select_option("inner")
        self.page.evaluate("uiPendingActions.query_dataset_join({value:structuredClone(joinResult)})")
        self.page.wait_for_function("!localBusy")
        self.assertEqual(self.page.locator("#dataset-join-output").inner_text(), "")
        self.assertTrue(self.page.locator("#dataset-join-export").is_disabled())

    def test_join_account_switch_clears_result_and_ignores_late_output(self):
        self.open_join()
        self.page.evaluate("uiHoldActions.push('query_dataset_join')")
        self.page.locator("#dataset-join-run").click()
        self.page.wait_for_function("!!uiPendingActions.query_dataset_join")
        self.page.evaluate("uiState.capabilities.account_scope='new-owner';uiState.capabilities.datasets=[];refreshState()")
        self.page.wait_for_function("state.capabilities.account_scope==='new-owner'")
        self.page.evaluate("uiPendingActions.query_dataset_join({value:structuredClone(joinResult)})")
        self.page.wait_for_function("!localBusy")
        self.assertEqual(self.page.locator("#dataset-join-output").inner_text(), "")
        self.assertNotIn("East", self.page.locator("body").inner_text())

    def test_site_handoff_and_deployment_are_separate_and_live_requires_status_check(self):
        self.open_site()
        self.page.locator("#coding-site-prepare").click()
        self.page.wait_for_function("document.getElementById('coding-site-summary').textContent.includes('Captured build') && !localBusy")
        self.assertEqual(self.page.locator("#coding-site-files img").count(), 0)
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='approve_site_deployment')"))
        self.page.locator("#coding-site-export").click()
        self.page.wait_for_function("document.getElementById('coding-site-summary').textContent.includes('website.zip') && !localBusy")
        self.page.get_by_text("Deploy to an existing Render Static Site", exact=True).click()
        self.page.locator("#coding-site-service").fill("srv-test")
        self.page.locator("#coding-site-review").click()
        self.page.wait_for_function("!document.getElementById('coding-site-approve').hidden && !localBusy")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='approve_site_deployment')"))
        self.page.locator("#coding-site-approve").click()
        self.page.wait_for_function("document.getElementById('coding-site-deployment').textContent.includes('started') && !localBusy")
        self.assertTrue(self.page.locator("#coding-site-open").is_hidden())
        self.page.locator("#coding-site-check").click()
        self.page.wait_for_function("document.getElementById('coding-site-deployment').textContent.includes('Exact commit is live') && !localBusy")
        self.assertFalse(self.page.locator("#coding-site-open").is_hidden())
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='open_link')"))

    def test_site_scope_change_discards_late_handoff(self):
        self.open_site()
        self.page.evaluate("uiHoldActions.push('prepare_site_release')")
        self.page.locator("#coding-site-prepare").click()
        self.page.wait_for_function("!!uiPendingActions.prepare_site_release")
        self.page.evaluate("uiState.capabilities.coding.folder='/different/project';refreshState()")
        self.page.wait_for_function("state.capabilities.coding.folder==='/different/project'")
        self.page.evaluate("uiPendingActions.prepare_site_release({value:structuredClone(siteResult)})")
        self.page.wait_for_function("!localBusy")
        self.assertEqual(self.page.locator("#coding-site-summary").inner_text(), "")
        self.assertTrue(self.page.locator("#coding-site-export").is_disabled())
