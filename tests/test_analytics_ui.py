"""Offline browser coverage for the reviewed Python workflow."""
import unittest

from tests.test_ui_workspace import BrowserHarness


MOCK = r'''
Object.assign(uiState.capabilities,{account_scope:"analytics-owner",datasets:[{id:"dataset1",name:"values.csv",row_count:2,columns:["x","y"],sha256:"d".repeat(64),bytes:12,sheet:"",sheets:[],note:""}],analytics:{available:true,reason:"Local Python ready",session:null}});
uiState.messages=[{id:41,role:"assistant",status:"complete",body:"```python\nprint(4)\n```",attachments:[],html:"<pre><code class='language-python'>print(4)</code></pre>"}];
const previousAnalyticsApi=window.pywebview.api;
window.pywebview.api=new Proxy(previousAnalyticsApi,{get:(target,name)=>{
 if(!["choose_dataset","start_analytics","run_analytics","close_analytics","analytics_code","export_analytics_artifact","export_analytics_receipts","analytics_artifact_preview"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];if(result)return result;}
  if(name==="start_analytics"){
   const session={session_id:"a".repeat(48),chat_id:args[0],active:true,cells:0,max_cells:24,remaining_seconds:900,datasets:args[1].map(id=>({id,name:"values.csv"})),artifacts:[],versions:{python:"3.12"},last_receipt:null};
   uiState.capabilities.analytics.session=session;return {value:structuredClone(session)};
  }
  if(name==="run_analytics"){
   const session=uiState.capabilities.analytics.session;
   if(!session||session.session_id!==args[1])return {error:"Session ended"};
   session.cells++;
   const artifact={artifact_id:"b".repeat(32),name:"result.csv",bytes:8,sha256:"c".repeat(64)};
   session.artifacts=[artifact];session.last_receipt={cell:session.cells,code:args[2],code_sha256:"d".repeat(64),status:"complete",elapsed_seconds:0.1,stdout:"<img id='unsafe-python-output' src=x onerror=evil()>\n4\n",stderr:"",error:"",artifacts:[artifact],stdout_truncated:false,stderr_truncated:false,artifacts_truncated:false};
   return {value:structuredClone(session.last_receipt)};
  }
  if(name==="close_analytics"){uiState.capabilities.analytics.session=null;return {value:true};}
  if(name==="analytics_code")return {value:{code:"print(4)\n"}};
  if(name==="choose_dataset")return {value:uiState.capabilities.datasets[0]};
  if(name==="export_analytics_artifact"||name==="export_analytics_receipts")return {value:{saved:true}};
  return {error:"No preview fixture"};
 };
}});
'''


class AnalyticsBrowserTests(BrowserHarness):
    EXTRA_MOCK = MOCK

    def start(self):
        self.page.locator("#analytics-open").click()
        self.page.locator("#analytics-datasets input").check()
        self.page.locator("#analytics-start").click()
        self.page.wait_for_function("!!uiState.capabilities.analytics.session && !localBusy")

    def test_selected_dataset_start_reviewed_cell_safe_output_and_native_exports(self):
        page = self.page; self.start()
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='start_analytics').args"), ["chat1", ["dataset1"]])
        page.locator("#analytics-code").fill("print(2+2)")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='run_analytics')"))
        page.locator("#analytics-run").click()
        page.wait_for_function("uiState.capabilities.analytics.session.cells===1 && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='run_analytics').args"), ["chat1", "a" * 48, "print(2+2)"])
        self.assertIn("<img id='unsafe-python-output'", page.locator("#analytics-result").inner_text())
        self.assertEqual(page.locator("#unsafe-python-output").count(), 0)
        page.get_by_role("button", name="Save file", exact=True).click()
        page.wait_for_function("uiCalls.some(c=>c.name==='export_analytics_artifact') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='export_analytics_artifact').args"), ["chat1", "a" * 48, "b" * 32])
        page.locator("#analytics-receipts").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='export_analytics_receipts') && !localBusy")

    def test_completed_code_block_opens_review_without_executing(self):
        page = self.page
        page.locator(".analytics-code-button").click()
        page.wait_for_function("document.getElementById('analytics-dialog').open && !localBusy")
        self.assertEqual(page.locator("#analytics-code").input_value(), "print(4)\n")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='analytics_code').args"), ["chat1", 41, 0])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='run_analytics'||c.name==='start_analytics')"))
        self.assertTrue(page.locator("#analytics-run").is_disabled())

    def test_model_use_is_explicit_per_turn_and_cleared_on_account_change(self):
        page = self.page; self.start()
        self.assertEqual(page.evaluate("window.aprilAnalyticsSession()"), "")
        page.get_by_role("button", name="Close panel", exact=True).click()
        page.locator("#turn-options").click(); page.locator("#analytics-use-turn").check()
        self.assertEqual(page.evaluate("genOptions().analytics"), "a" * 48)
        self.assertIn("Python analysis", page.evaluate("selectedToolLabels()"))
        page.evaluate("resetTurnTools()")
        self.assertEqual(page.evaluate("genOptions().analytics"), "")
        page.locator("#analytics-use-turn").check()
        page.evaluate("uiState.capabilities.account_scope='another-owner';uiState.capabilities.analytics.session=null;refreshState()")
        page.wait_for_function("window.aprilAnalyticsSession()===''")
        self.assertFalse(page.locator("#analytics-use-turn").is_checked())
        self.assertEqual(page.locator("#analytics-result").inner_text(), "")

    def test_stop_remains_available_during_cell_and_late_output_does_not_restore_session(self):
        page = self.page; self.start()
        page.evaluate("uiHoldActions=['run_analytics']")
        page.locator("#analytics-run").click()
        page.wait_for_function("!!uiPendingActions.run_analytics")
        self.assertFalse(page.locator("#analytics-stop").is_disabled())
        page.locator("#analytics-stop").click()
        page.wait_for_function("uiState.capabilities.analytics.session===null")
        page.evaluate("uiPendingActions.run_analytics({value:{status:'complete',stdout:'late private result'}})")
        page.wait_for_function("!localBusy")
        self.assertEqual(page.locator("#analytics-result").inner_text(), "")
        self.assertTrue(page.locator("#analytics-run").is_disabled())

    def test_dataset_selected_during_another_chat_is_not_checked_in_new_chat(self):
        page = self.page
        page.locator("#analytics-open").click(); page.evaluate("uiHoldActions=['choose_dataset']")
        page.locator("#analytics-open-data").click()
        page.wait_for_function("!!uiPendingActions.choose_dataset")
        page.evaluate("select('chat2')")
        page.wait_for_function("current==='chat2' && state.current_valid")
        # Dataset.metadata() always supplies columns and the remaining source
        # metadata. The ordinary Data analysis pane also repaints this shared
        # state, so a partial fixture would fail before exercising the race.
        page.evaluate("""() => {
          const row = {...structuredClone(uiState.capabilities.datasets[0]), id:'dataset2', name:'late.csv'};
          uiState.capabilities.datasets.push(row);
          uiPendingActions.choose_dataset({value:structuredClone(row)});
        }""")
        page.wait_for_function("!localBusy && document.querySelectorAll('#analytics-datasets input').length===2")
        self.assertFalse(page.locator("#analytics-datasets label").filter(has_text="late.csv").locator("input").is_checked())
        self.assertIn("late.csv · 2 rows · 2 columns", page.locator("#dataset-list").inner_text())

    def test_closed_panel_discards_late_raster_and_reopens_without_stale_image(self):
        page = self.page; self.start()
        page.evaluate("uiState.capabilities.analytics.session.artifacts=[{artifact_id:'c'.repeat(32),name:'chart.png',bytes:20,sha256:'d'.repeat(64)}];refreshState()")
        page.get_by_role("button", name="View chart", exact=True).wait_for()
        page.evaluate("uiHoldActions=['analytics_artifact_preview']")
        page.get_by_role("button", name="View chart", exact=True).click()
        page.wait_for_function("!!uiPendingActions.analytics_artifact_preview")
        page.get_by_role("button", name="Close panel", exact=True).click()
        page.evaluate("uiPendingActions.analytics_artifact_preview({value:{name:'late.png',data_url:'data:image/png;base64,iVBORw0KGgo='}})")
        page.wait_for_function("!localBusy")
        self.assertIsNone(page.locator("#analytics-chart").get_attribute("src"))
        page.locator("#analytics-open").click()
        self.assertTrue(page.locator("#analytics-chart").is_hidden())


if __name__ == "__main__":
    unittest.main()
