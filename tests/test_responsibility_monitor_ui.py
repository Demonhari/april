"""Recurring checks require an explicit settings form and scoped native action."""
from test_ui_workspace import BrowserHarness
from test_personal_agent_ui import PERSONAL_MOCK


MONITOR_MOCK = PERSONAL_MOCK + r'''
const monitorBase=window.pywebview.api;
window.pywebview.api=new Proxy(monitorBase,{get:(target,name)=>name!=="monitor_responsibility"?target[name]:async(...args)=>{
 uiCalls.push({name,args});
 if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>uiPendingActions[name]=resolve);delete uiPendingActions[name];return result;}
 return {value:{schedule_id:"monitor1",responsibility_id:args[0],note:"Read-only check scheduled and linked."}};
}});
'''


class ResponsibilityMonitorUITests(BrowserHarness):
    EXTRA_MOCK = MONITOR_MOCK

    def open_monitor(self):
        page = self.page
        page.locator("#responsibilities-open").click()
        page.wait_for_function("document.querySelectorAll('#responsibilities-list .section-card').length===1")
        page.locator("#responsibilities-list").get_by_role("button", name="Schedule read-only check").click()

    def test_settings_are_reviewed_without_inheriting_composer_grants(self):
        page = self.page
        page.evaluate("document.getElementById('connector').value='github';document.getElementById('web').checked=true")
        self.open_monitor()
        self.assertEqual(page.locator("#responsibility-monitor-apps").input_value(), "")
        self.assertFalse(page.locator("#responsibility-monitor-web").is_checked())
        self.assertIn("24 hours", page.locator("#responsibility-monitor-cadence").inner_text())
        self.assertIn("<script>", page.locator("#responsibility-monitor-objective").inner_text())
        self.assertFalse(page.evaluate("!!window.goalRan"))
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='monitor_responsibility')"))
        page.locator("#responsibility-monitor-apps").select_option("github")
        page.locator("#responsibility-monitor-create").click()
        page.wait_for_function("uiCalls.some(row=>row.name==='monitor_responsibility') && !localBusy")
        args = page.evaluate("uiCalls.find(row=>row.name==='monitor_responsibility').args")
        self.assertEqual(args[:6], ["responsibility1", 1, "review-one", "model1", "github", False])
        self.assertTrue(args[6].endswith("Z"))
        self.assertIn("scheduled and linked", page.locator("#responsibility-monitor-result").inner_text())

    def test_cancel_does_not_create_a_schedule(self):
        self.open_monitor()
        self.page.locator("#responsibility-monitor-close").click()
        self.assertFalse(self.page.evaluate("uiCalls.some(row=>row.name==='monitor_responsibility')"))
        self.assertFalse(self.page.locator("#responsibility-monitor-dialog").evaluate("node=>node.open"))

    def test_named_subset_keeps_other_connected_apps_out_of_the_request(self):
        page = self.page
        page.evaluate("uiState.connections={github:true,gmail:true,slack:true};refreshState()")
        page.wait_for_function("document.querySelector('#connector option[value=gmail]')")
        self.open_monitor()
        select = page.locator("#responsibility-monitor-apps")
        select.select_option(["gmail", "all"])
        page.locator("#responsibility-monitor-create").click()
        self.assertIn("separately", page.locator("#responsibility-monitor-result").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='monitor_responsibility')"))
        select.select_option(["slack", "gmail"])
        page.locator("#responsibility-monitor-create").click()
        page.wait_for_function("uiCalls.some(row=>row.name==='monitor_responsibility') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(row=>row.name==='monitor_responsibility').args[4]"),
                         "apps:gmail,slack")

    def test_failed_check_shows_source_scope_and_requires_explicit_resume(self):
        page = self.page
        page.evaluate("""personalData.items[0].monitors=[{id:'check1',state:'interrupted',enabled:false,model:'model1',providers:['github'],web:false,scope_current:true,scope_note:'Reviewed source IDs only',last_error:'Review the partial result before continuing.',chat_id:'chat1',control_digest:'exact-monitor-state'}]""")
        page.locator("#responsibilities-open").click()
        page.wait_for_function("document.querySelector('#responsibilities-list .responsibility-check') && !localBusy")
        self.assertIn("interrupted", page.locator(".responsibility-check").text_content())
        self.assertIn("Review the partial result", page.locator(".responsibility-check").text_content())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='set_responsibility_monitor')"))
        page.get_by_role("button", name="Review and resume check", exact=True).click()
        page.wait_for_function("uiCalls.some(c=>c.name==='set_responsibility_monitor') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='set_responsibility_monitor').args"), ["check1", "exact-monitor-state", True])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='run_work_item')"))


if __name__ == "__main__":
    import unittest
    unittest.main()
