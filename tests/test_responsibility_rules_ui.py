"""Share and reuse inert schedule templates. Confirm a bounded reaction."""
from test_ui_workspace import BrowserHarness
from test_personal_agent_ui import PERSONAL_MOCK


class RuleUITests(BrowserHarness):
    EXTRA_MOCK = PERSONAL_MOCK + r"""
    personalData.items[0].monitors=[{id:"check", state:"queued", enabled:true, model:"model1",
      control_digest:"current", notify_mode:"change", providers:[], scope_current:true}];
    uiState.capabilities.schedules=[{id:"s1", title:"Status", prompt:"Check", enabled:true,
      state:"queued", next_due:1200, interval_seconds:3600}];
    const apiBase=window.pywebview.api;
    window.pywebview.api=new Proxy(apiBase,{get:(target, name)=>name!=="schedule_template"?target[name]: async(...args)=>{
      uiCalls.push({name,args});
      const value={format:"april.schedule.v1",title:"Status",prompt:"Check <script>window.templateRan=1</script>",interval_seconds:3600,watch_limit:3};
      return {value:args[0]==="export"?JSON.stringify(value):value};
    }});
    """

    def test_template_populates_a_draft_with_no_permissions(self):
        page = self.page
        page.locator("#schedules").click()
        page.evaluate("""() => {document.getElementById('schedule-connector').value='github';
            document.getElementById('schedule-web').checked=true;}""")
        page.get_by_role("button", name="Prepare shareable template").click()
        page.get_by_role("button", name="Review as new schedule").click()
        page.wait_for_function("document.getElementById('schedule-title').value==='Status'")
        self.assertIn("<script>", page.locator("#schedule-prompt").input_value())
        self.assertFalse(page.evaluate("!!window.templateRan"))
        self.assertEqual(page.locator("#schedule-when").input_value(), "")
        self.assertEqual(page.locator("#schedule-connector").input_value(), "")
        self.assertFalse(page.locator("#schedule-web").is_checked())
        self.assertEqual(page.locator("#watch-limit").input_value(), "3")
        self.assertEqual(page.locator("#schedule-repeat").input_value(), "3600")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='create_schedule'||c.name==='copy_text')"))

    def test_explicit_analysis_rule_uses_current_check(self):
        page = self.page
        page.locator("#responsibilities-open").click()
        page.get_by_text("Add a follow-up rule").click()
        page.get_by_label("Follow-up action", exact=True).select_option("analyze")
        page.get_by_label("Follow-up instruction", exact=True).fill("Draft a response")
        page.get_by_label("Additional requests before pausing").fill("2")
        page.get_by_role("button", name="Review rule", exact=True).click()
        page.wait_for_function("uiCalls.some(c=>c.name==='set_responsibility_rule')")
        request = page.evaluate("uiCalls.find(c=>c.name==='set_responsibility_rule').args")
        self.assertEqual(request, ["check", "current", {"effect": "analyze", "instruction": "Draft a response", "limit": 2}])

    def test_gmail_arrivals_and_investigation_require_explicit_review(self):
        page = self.page
        page.evaluate("personalData.items[0].monitors[0].providers=['gmail','slack']")
        page.locator("#responsibilities-open").click()
        page.get_by_text("Add a follow-up rule").click()
        source = page.get_by_label("Follow-up trigger")
        self.assertEqual(source.input_value(), "evidence")
        source.select_option("gmail")
        page.get_by_label("Follow-up action", exact=True).select_option("investigate")
        page.get_by_label("Follow-up instruction", exact=True).fill("Verify launch dates")
        page.get_by_label("Triggers before pausing").fill("3")
        self.assertIn("next poll skips", page.locator(".responsibility-check").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='set_responsibility_rule')"))
        page.get_by_role("button", name="Review rule", exact=True).click()
        page.wait_for_function("uiCalls.some(c=>c.name==='set_responsibility_rule')")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='set_responsibility_rule').args"),
                         ["check", "current", {"event": "gmail", "effect": "investigate",
                          "instruction": "Verify launch dates", "limit": 3}])

    def test_gmail_and_connected_followups_hidden_on_local_only_checks(self):
        page = self.page
        page.locator("#responsibilities-open").click()
        page.get_by_text("Add a follow-up rule").click()
        self.assertEqual(page.get_by_label("Follow-up trigger").count(), 0)
        self.assertEqual(page.locator('.responsibility-check option[value="investigate"]').count(), 0)
