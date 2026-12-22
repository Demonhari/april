"""Explicit evaluation UI never runs on open and drops late account results."""
from test_ui_workspace import BrowserHarness


EVALUATION_MOCK = r'''
const evaluationBase=window.pywebview.api;
window.pywebview.api=new Proxy(evaluationBase,{get:(target,name)=>{
 if(!["desktop_comparison","response_evaluation_cases","response_evaluation_runs","run_response_evaluation","response_evaluation_report","save_response_review"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="desktop_comparison")return {value:{matched:2,total:94,reviewed:0,failed_checks:0,excluded:0,missing:{april:["math_case"],chatgpt:[]},mismatched:[],needs_changes:[],missing_text:1,next_batch:["math_case"]}};
  if(name==="response_evaluation_cases")return {value:{cases:[{id:"math_case",prompt:"12 times 8 minus 27",history:[],review:["Correct answer"],live_text:true},{id:"tool_case",prompt:"Inspect a repository",history:[],review:[],live_text:false}]}};
  if(name==="response_evaluation_runs")return {value:[{id:"run-one",chat_id:"eval-chat",created:100,status:"complete",source:"live_text",captured:1,settings:{model:"model1"}}]};
  if(name==="run_response_evaluation")return {value:{id:"run-new",chat_id:"eval-new",cases:args[0].length}};
  if(name==="response_evaluation_report")return {value:{run:{id:args[0],status:"complete",captures:[{case_id:"math_case",surface:"april",response:"69 <img src=x onerror=alert(1)>",elapsed_seconds:1.5,human_review:{}}]},report:{summary:{complete_captures:1,mechanical_checks:1,failed_checks:0},results:[{case_id:"math_case",surface:"april",status:"needs_human_review",mechanical_checks:[{check:"contains 69",passed:true}],review_criteria:["Correct answer"]}],limitations:["No parity score"]}}};
  return {value:true};
 };
}});
'''


class EvaluationUITests(BrowserHarness):
    EXTRA_MOCK = EVALUATION_MOCK

    def test_stale_scores_are_visible_as_history_but_not_rebound_on_save(self):
        page = self.page
        page.locator("#response-eval-open").click()
        page.evaluate("uiHoldActions.push('response_evaluation_report')")
        page.get_by_role("button", name="Review responses", exact=True).click()
        page.wait_for_function("!!uiPendingActions.response_evaluation_report")
        page.evaluate("""uiPendingActions.response_evaluation_report({value:{
            run:{status:'complete',captures:[{case_id:'math_case',surface:'april',response:'69',
              human_review:{scores:{correctness:0},notes:'Previous version',verdict:'needs_changes'}}]},
            report:{results:[{case_id:'math_case',surface:'april',status:'needs_human_review',
              mechanical_checks:[],review_criteria:[],response_sha256:'a'.repeat(64),human_review_status:'stale',
              rubric:[{id:'correctness',label:'Correctness'}]}]}}})""")
        page.get_by_text("Earlier review does not apply", exact=False).wait_for()
        self.assertEqual(page.get_by_label("Correctness score").input_value(), "")
        self.assertEqual(page.get_by_label("Human review verdict").input_value(), "unreviewed")
        self.assertEqual(page.locator("#response-eval-report textarea").input_value(), "")
        self.assertIn("Previous version", page.locator("#response-eval-report details").text_content())

    def test_combining_known_runs_only_selects_missing_cases_until_reviewed(self):
        page = self.page
        page.locator("#response-eval-open").click()
        page.get_by_label("Include in comparison").check()
        page.get_by_role("button", name="Select missing text cases").click()
        page.get_by_text("2 of 94 pairs match", exact=False).wait_for()
        self.assertTrue(page.locator('#response-eval-cases input[value="math_case"]').is_checked())
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='desktop_comparison').args"), [["run-one"], "coverage"])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='run_response_evaluation')"))

    def test_nonvoice_catalogue_and_filter_deselects_hidden_cases(self):
        from response_evaluation import cases
        self.page.evaluate("uiHoldActions.push('response_evaluation_cases')")
        self.page.locator("#response-eval-open").click()
        self.page.wait_for_function("!!uiPendingActions.response_evaluation_cases")
        self.page.evaluate("rows=>uiPendingActions.response_evaluation_cases({value:{cases:rows}})", cases())
        self.page.wait_for_function("document.querySelector('#response-eval-count').textContent.includes('94 cases') && !localBusy")
        batch = self.page.locator("#response-eval-batch")
        selected = self.page.locator("#response-eval-cases input:checked")
        batch.click()
        self.assertEqual(selected.count(), 10)
        first = selected.first.input_value()
        batch.click()
        self.assertEqual(selected.count(), 10)
        self.assertNotEqual(first, selected.first.input_value())
        self.page.locator("#response-eval-filter").select_option("memory")
        self.assertEqual(selected.count(), 0)
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='run_response_evaluation')"))

    def test_open_is_read_only_and_live_case_selection_is_explicit(self):
        self.page.locator("#response-eval-open").click()
        self.page.wait_for_function("document.querySelector('#response-eval-cases input') && !localBusy")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='run_response_evaluation')"))
        self.assertTrue(self.page.locator('#response-eval-cases input[value="tool_case"]').is_disabled())
        self.page.locator('#response-eval-cases input[value="math_case"]').check()
        self.page.locator("#response-eval-run").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='run_response_evaluation') && !localBusy")
        call = self.page.evaluate("uiCalls.find(c=>c.name==='run_response_evaluation').args")
        self.assertEqual(call[:2], [["math_case"], "model1"])

    def test_report_is_safe_text_and_review_stays_distinct_from_mechanical_checks(self):
        self.page.locator("#response-eval-open").click()
        self.page.get_by_role("button", name="Review responses", exact=True).click()
        self.page.wait_for_function("document.getElementById('response-eval-report').textContent.includes('69') && !localBusy")
        self.assertEqual(self.page.locator("#response-eval-report img").count(), 0)
        self.assertIn("needs_human_review", self.page.locator("#response-eval-report").inner_text())
        self.page.locator("#response-eval-report textarea").fill("Correct, but markup is unnecessary.")
        self.page.get_by_role("button", name="Save human review", exact=True).click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='save_response_review') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='save_response_review').args"), ["run-one", "math_case", "april", "Correct, but markup is unnecessary."])

    def test_late_report_cannot_cross_account_switch(self):
        self.page.locator("#response-eval-open").click()
        self.page.wait_for_function("document.getElementById('response-eval-runs').textContent.includes('Review responses')")
        self.page.evaluate("uiHoldActions.push('response_evaluation_report')")
        self.page.get_by_role("button", name="Review responses", exact=True).click()
        self.page.wait_for_function("!!uiPendingActions.response_evaluation_report")
        self.page.evaluate("uiState.capabilities.account_scope='different';uiState.email='other@example.invalid';refreshState()")
        self.page.wait_for_function("state.capabilities.account_scope==='different'")
        self.page.evaluate("uiPendingActions.response_evaluation_report({value:{run:{captures:[{response:'PRIVATE PREVIOUS RESULT'}]},report:{}}})")
        self.page.wait_for_function("!localBusy")
        self.assertNotIn("PRIVATE PREVIOUS RESULT", self.page.locator("body").inner_text())
