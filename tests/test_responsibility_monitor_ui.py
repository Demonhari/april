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


if __name__ == "__main__":
    import unittest
    unittest.main()
