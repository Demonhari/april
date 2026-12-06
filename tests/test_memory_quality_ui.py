"""Offline browser checks for explicit reconciliation and bound rubric reviews."""
from tests.test_memory_selection_ui import MOCK as MEMORY_MOCK
from tests.test_response_eval_ui import EVALUATION_MOCK
from tests.test_ui_workspace import BrowserHarness


MEMORY_REVIEW_MOCK = MEMORY_MOCK + r'''
memoryRows[0].state="active";
memoryRows.push({...memoryRows[0],id:"m2",memory_key:"device",content:"My laptop runs macOS",revision:3});
window.memoryReviewedHistory=[];window.memoryExplicitLinks=[];
const reviewMemoryBase=window.pywebview.api;
window.pywebview.api=new Proxy(reviewMemoryBase,{get:(target,name)=>{
 if(!["memory_state","reconcile_memories","link_memories","remove_memory_relationship"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(name==="memory_state")return {value:{records:structuredClone(memoryRows),projects:uiState.projects,duplicates:[],review_groups:[],relationships:memoryExplicitLinks,reconciliation_history:memoryReviewedHistory,response_preferences:uiState.settings.response_preferences}};
  if(name==="reconcile_memories"){
   const [revisions,key,content,category,kind]=args;
   if(revisions.some(item=>memoryRows.find(row=>row.id===item.id).revision!==item.revision))return {error:"These memories changed. Reload."};
   memoryReviewedHistory=[{id:"review1",kind,created:100,sources:structuredClone(memoryRows),result:{content}}];
   for(const row of memoryRows){row.state=row.id===revisions[0].id?"active":"superseded";row.revision++;if(row.state==="active")Object.assign(row,{memory_key:key,content,category});}
   return {value:{kept:revisions[0].id,sources_preserved:2}};
  }
  if(name==="link_memories"){
   memoryExplicitLinks=[{id:"link1",source_key:memoryRows[0].memory_key,target_key:memoryRows[1].memory_key,relation:args[1],note:args[2],state:"current",revision:1,provenance:"Explicit owner relationship; not independently verified"}];
   return {value:"link1"};
  }
  if(name==="remove_memory_relationship"){memoryExplicitLinks=[];return {value:true};}
 };
}});
'''


class MemoryReconciliationUITests(BrowserHarness):
    EXTRA_MOCK = MEMORY_REVIEW_MOCK

    def choose_two(self):
        self.page.locator("#memory-open").click()
        self.page.wait_for_function("document.querySelectorAll('[data-review-memory]').length===2 && !localBusy")
        self.page.locator('[data-review-memory="m1"]').check()
        self.page.locator('[data-review-memory="m2"]').check()

    def test_combined_wording_is_reviewed_before_exact_revision_mutation_and_sources_remain_visible(self):
        page = self.page
        self.choose_two()
        page.locator("#memory-review-key").fill("working computer")
        page.locator("#memory-review-content").fill("I build on an Intel MacBook running macOS")
        page.locator("#memory-review-kind").select_option("corrects")
        page.locator("#memory-review-apply").click()
        page.wait_for_function("document.getElementById('modal').open")
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='reconcile_memories')"))
        self.assertIn("Intel MacBook", page.locator("#modal").inner_text())
        page.locator("#modal-confirm").click()
        page.wait_for_function("memoryRows[1].state==='superseded' && !localBusy")
        args = page.evaluate("uiCalls.find(row=>row.name==='reconcile_memories').args")
        self.assertEqual(args[0], [{"id": "m1", "revision": 1}, {"id": "m2", "revision": 3}])
        self.assertEqual(args[1:3], ["working computer", "I build on an Intel MacBook running macOS"])
        self.assertEqual(args[-1], "corrects")
        self.assertEqual(page.locator("#memory-review-history img").count(), 0)
        page.locator("#memory-review-history summary").click()
        self.assertIn("My laptop runs macOS", page.locator("#memory-review-history").inner_text())

    def test_relationship_requires_visible_evidence_review_and_account_switch_clears_selection(self):
        page = self.page
        self.choose_two()
        page.locator("#memory-relationship-kind").select_option("depends_on")
        page.locator("#memory-relationship-note").fill("Explicit owner evidence for the selected records")
        page.locator("#memory-relationship-save").click()
        page.wait_for_function("document.getElementById('modal').open")
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='link_memories')"))
        page.locator("#modal-confirm").click()
        page.wait_for_function("memoryExplicitLinks.length===1 && !localBusy")
        self.assertIn("not independently verified", page.locator("#memory-relationships").inner_text())
        page.evaluate("uiState.capabilities.account_scope='second-account';refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='second-account'")
        self.assertEqual(page.locator("#memory-review-selection").inner_text(), "")
        self.assertEqual(page.locator("#memory-relationship-note").input_value(), "")
        self.assertEqual(page.locator("#memory-relationships").inner_text(), "")


SCORED_EVALUATION_MOCK = EVALUATION_MOCK + r'''
const scoredEvaluationBase=window.pywebview.api;
window.pywebview.api=new Proxy(scoredEvaluationBase,{get:(target,name)=>{
 if(name!=="response_evaluation_report")return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  return {value:{run:{id:args[0],status:"complete",captures:[{case_id:"math_case",surface:"april",response:"69 items remain.",human_review:{},evidence:[]}]},report:{summary:{complete_captures:1,mechanical_checks:1,failed_checks:0,scored_captures:0,captures_missing_evidence:0},results:[{case_id:"math_case",surface:"april",status:"needs_human_review",response_sha256:"a".repeat(64),mechanical_checks:[],review_criteria:["Correct answer"],human_review_status:"not_recorded",rubric:[{id:"correctness",label:"Correctness"},{id:"instruction_following",label:"Follows the request"},{id:"usefulness",label:"Practical usefulness"}]}],limitations:["No aggregate parity score."]}}};
 };
}});
'''


class ScoredResponseUITests(BrowserHarness):
    EXTRA_MOCK = SCORED_EVALUATION_MOCK

    def test_scores_are_explicit_and_bound_to_the_reviewed_response_digest(self):
        page = self.page
        page.locator("#response-eval-open").click()
        page.get_by_role("button", name="Review responses", exact=True).click()
        page.wait_for_function("document.querySelector('[data-rubric-dimension]') && !localBusy")
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='run_response_evaluation'||row.name==='save_response_review')"))
        page.locator('[data-rubric-dimension="correctness"]').select_option("4")
        page.locator('[data-rubric-dimension="instruction_following"]').select_option("3")
        page.locator('[data-rubric-dimension="usefulness"]').select_option("2")
        page.get_by_label("Human review verdict").select_option("needs_changes")
        page.locator("#response-eval-report textarea").fill("Checked this exact capture")
        page.get_by_role("button", name="Save human review", exact=True).click()
        page.wait_for_function("uiCalls.some(row=>row.name==='save_response_review') && !localBusy")
        review = page.evaluate("uiCalls.find(row=>row.name==='save_response_review').args[3]")
        self.assertEqual(review, {"notes": "Checked this exact capture", "scores": {"correctness": 4, "instruction_following": 3, "usefulness": 2},
                                  "verdict": "needs_changes", "expected_response_sha256": "a" * 64})

