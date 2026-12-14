"""Native publication review interactions with account-switch regressions."""
from pathlib import Path

from test_ui_workspace import BrowserHarness
from test_production_ui import UPGRADE_MOCK


WORKFLOW_MOCK=UPGRADE_MOCK+r'''
const workflowBase=window.pywebview.api;
window.pywebview.api=new Proxy(workflowBase,{get:(target,name)=>{
 if(!["code_publication_checks","code_readiness","prepare_code_publish","approve_code_publish","code_publish_followup"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="code_publication_checks")return {value:{ci_state:"pending",commit:"published-sha",checked_at:50,note:"Checking commit"}};
  if(name==="code_readiness")return {value:{runtime:{protocol_compatible:true,next_step:"Run a small live check."},same_workspace:true,github_reviewed_writes:true,source:{file_count:2,changed_files:1,head:"base-sha"},setup:[{name:"JavaScript dependencies",command:"npm ci",present:false,note:"Run outside APRIL; this is not executed automatically."}]}};
  if(name==="prepare_code_publish")return {value:{id:"review1",repository:args[0],base_sha:"base-sha",branch:"april/review-example",message:args[2],source_digest:"source-digest",files:[{path:"notes.py"}],diff:"-before\n+actual disk contents <img src=x onerror=alert(1)>",verification:{note:"One matching command receipt.",scope_note:"Eligible source only.",commands:[{command:"python -m unittest",exit_code:0,output:"All tests passed"}]}}};
  if(name==="approve_code_publish")return {value:{id:"published1",branch:"april/review-example",commit:"published-sha"}};
  return {value:true};
 };
}});
'''


class CodingWorkflowBrowserTests(BrowserHarness):
    EXTRA_MOCK=WORKFLOW_MOCK

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Also exercise this module before the root integration adds it to the bundle.
        source=Path(__file__).resolve().parents[1].joinpath("coding_workflow_ui.js").read_text().replace("</script","<\\/script")
        html=cls.ui_file.read_text()
        if source not in html:cls.ui_file.write_text(html.replace("</body>","<script>\n"+source+"\n</script></body>"))

    def open_workspace(self):
        self.page.locator("#coding-open").click()
        self.page.locator("#coding-choose").click()
        self.page.wait_for_function("state.capabilities.coding.enabled && !localBusy")

    def prepare(self):
        self.page.locator("#coding-publish-repo").fill("owner/repository")
        self.page.locator("#coding-publish-message").fill("Fix actual behavior")
        self.page.locator("#coding-publish-prepare").click()
        self.page.wait_for_function("document.getElementById('coding-publish-dialog').open && !localBusy")

    def test_direct_target_is_one_review_only(self):
        self.open_workspace()
        selector=self.page.locator("#coding-destination")
        self.assertEqual(selector.input_value(),"new")
        selector.select_option("direct")
        self.prepare()
        self.assertTrue(self.page.evaluate("uiCalls.find(c=>c.name==='prepare_code_publish').args[5]"))
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='approve_code_publish')"))
        self.assertEqual(selector.input_value(),"new")

    def test_exact_disk_diff_is_reviewed_before_one_use_publication_and_ci_followup(self):
        self.open_workspace();self.prepare()
        self.assertIn("actual disk contents",self.page.locator("#coding-publish-diff").inner_text())
        self.assertEqual(self.page.locator("#coding-publish-diff img").count(),0)
        self.assertIn("python -m unittest",self.page.locator("#coding-publish-evidence").inner_text())
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='approve_code_publish')"))
        self.page.locator("#coding-publish-approve").click()
        self.page.wait_for_function("document.getElementById('coding-publish-result').textContent.includes('published-sha') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='approve_code_publish').length"),1)
        self.page.locator("#coding-publish-followup").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='code_publish_followup') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='code_publish_followup').args[0]"),"published1")

    def test_publication_watch_is_explicit_read_only_and_ends_on_close(self):
        self.open_workspace();self.prepare()
        page=self.page
        page.locator("#coding-publish-approve").click()
        page.wait_for_function("!document.getElementById('coding-watch-ci').hidden && !localBusy")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='code_publication_checks')"))
        page.locator("#coding-watch-ci").click()
        page.wait_for_function("document.getElementById('coding-publish-check-result').textContent.includes('pending')",timeout=5000)
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='code_publication_checks').args[0]"),"published1")
        page.evaluate("document.getElementById('coding-dialog').close()")
        page.wait_for_function("document.getElementById('coding-watch-ci').textContent.startsWith('Watch CI')",timeout=5000)

    def test_readiness_displays_setup_without_running_a_command(self):
        self.open_workspace()
        self.page.locator("#coding-readiness").click()
        self.page.wait_for_function("document.getElementById('coding-readiness-result').textContent.includes('npm ci') && !localBusy")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='run_code_task')"))
        self.page.locator("#coding-readiness-result summary").click()
        self.assertIn("not executed",self.page.locator("#coding-readiness-result").inner_text())

    def test_account_switch_discards_the_pending_diff(self):
        self.open_workspace();self.prepare()
        self.page.evaluate("uiState.capabilities.account_scope='another-account';uiState.email='other@example.invalid';refreshState();")
        self.page.wait_for_function("state.capabilities.account_scope==='another-account' && !document.getElementById('coding-publish-dialog').open")
        self.assertEqual(self.page.locator("#coding-publish-diff").inner_text(),"")
        self.assertEqual(self.page.locator("#coding-publish-repo").input_value(),"")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='approve_code_publish')"))
