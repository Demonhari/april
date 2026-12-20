from tests.test_ui_workspace import BrowserHarness
from tests import test_data_site_workflow_ui as foundation


MOCK = foundation.MOCK + r'''
uiState.capabilities.browser=true;
window.observedSite={all_matched:false,commit:"f".repeat(40),note:"Visible text only.",checks:[{path:"/",text:"<img src=x onerror=alert(1)>",matched:false}]};
const siteObservationBase=window.pywebview.api;
window.pywebview.api=new Proxy(siteObservationBase,{get:(target,name)=>{
 if(name!=="check_site_pages")return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const value=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return value;}
  return {value:structuredClone(observedSite)};
 };
}});
'''


class SiteAcceptanceUITests(BrowserHarness):
    EXTRA_MOCK = MOCK
    open_site = foundation.DataSiteWorkflowBrowserTests.open_site

    def deploy(self):
        self.open_site()
        self.page.locator("#coding-site-prepare").click()
        self.page.wait_for_function("!document.getElementById('coding-site-review').disabled && !localBusy")
        self.page.get_by_text("Deploy to an existing Render Static Site", exact=True).click()
        self.page.locator("#coding-site-service").fill("srv-test")
        self.page.locator("#coding-site-review").click()
        self.page.wait_for_function("!document.getElementById('coding-site-approve').hidden && !localBusy")
        self.page.locator("#coding-site-approve").click()
        self.page.wait_for_function("!document.getElementById('coding-site-check').hidden && !localBusy")
        self.page.locator("#coding-site-check").click()
        self.page.wait_for_function("document.getElementById('coding-site-deployment').textContent.includes('Exact commit is live') && !localBusy")

    def test_exact_checks_are_sent_once_and_observation_output_is_inert(self):
        self.deploy()
        self.page.evaluate("observedSite.checks.push({path:'/about',kind:'button',text:'Submit',matched:false,controls_incomplete:true})")
        self.page.locator("#coding-site-page-checks").fill("/ | Welcome\n/about | Our team")
        self.page.locator("#coding-site-observe").click()
        self.page.wait_for_function("document.getElementById('coding-site-observation-status').textContent.includes('not observed') && !localBusy")
        args = self.page.evaluate("uiCalls.find(c=>c.name==='check_site_pages').args")
        self.assertEqual(args, ["dep-test", [{"path": "/", "text": "Welcome"}, {"path": "/about", "text": "Our team"}]])
        self.assertIn("<img src=x", self.page.locator("#coding-site-observations").inner_text())
        self.assertIn("Partial control list", self.page.locator("#coding-site-observations").inner_text())
        self.assertEqual(self.page.locator("#coding-site-observations img").count(), 0)
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='check_site_pages').length"), 1)

    def test_watch_checks_status_only_and_stops_on_exact_live_commit(self):
        self.deploy()
        self.page.locator("#coding-site-watch").click()
        self.page.wait_for_function("uiCalls.filter(c=>c.name==='site_deployment_status').length===2 && !localBusy")
        self.assertIn("Watch for", self.page.locator("#coding-site-watch").text_content())
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='approve_site_deployment').length"), 1)
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='check_site_pages')"))

    def test_changed_checks_or_account_cannot_display_a_late_result(self):
        self.deploy()
        self.page.locator("#coding-site-page-checks").fill("/ | Welcome")
        self.page.evaluate("uiHoldActions.push('check_site_pages')")
        self.page.locator("#coding-site-observe").click()
        self.page.wait_for_function("!!uiPendingActions.check_site_pages")
        self.page.locator("#coding-site-page-checks").fill("/about | Our team")
        self.page.evaluate("uiPendingActions.check_site_pages({value:structuredClone(observedSite)})")
        self.page.wait_for_function("!localBusy")
        self.assertEqual(self.page.locator("#coding-site-observations").inner_text(), "")
        self.page.locator("#coding-site-observe").click()
        self.page.wait_for_function("!!uiPendingActions.check_site_pages")
        self.page.evaluate("uiState.capabilities.account_scope='different-owner';refreshState()")
        self.page.wait_for_function("state.capabilities.account_scope==='different-owner'")
        self.page.evaluate("uiPendingActions.check_site_pages({value:structuredClone(observedSite)})")
        self.page.wait_for_function("!localBusy")
        self.assertEqual(self.page.locator("#coding-site-observations").inner_text(), "")
        self.assertEqual(self.page.locator("#coding-site-page-checks").input_value(), "")
        self.assertTrue(self.page.locator("#coding-site-observe").is_disabled())
