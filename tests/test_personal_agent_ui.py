"""Responsibility UI completes a reviewable saved-work flow without running it."""
from test_ui_workspace import BrowserHarness


PERSONAL_MOCK = r'''
uiState.capabilities.account_scope="owner-a";
uiState.capabilities.responsibilities={total:1,due:1};
window.personalData={attention:1,note:"Saved linked evidence only",work_choices:[{id:"work1",title:"Release check",status:"awaiting_review"}],schedule_choices:[{id:"schedule1",title:"Release monitor",state:"queued"}],items:[
 {id:"responsibility1",title:"Maintain release",objective:"<script>window.goalRan=true</script> Keep the release healthy",cadence_seconds:86400,next_review:1,state:"active",revision:1,work_ids:["work1"],schedule_ids:["schedule1"],review_digest:"review-one",evidence_digest:"evidence-one",suggestions:[{kind:"review_due",label:"Review this responsibility",reason:"Review interval is due"}],latest_action:null}
]};
const personalMethods=new Set(["personal_agent_state","save_responsibility","review_responsibility","change_responsibility","remove_responsibility","responsibility_activity","prepare_responsibility_action","queue_responsibility_action"]);
const personalBase=window.pywebview.api;
window.pywebview.api=new Proxy(personalBase,{get:(target,name)=>!personalMethods.has(name)?target[name]:async(...args)=>{
 uiCalls.push({name,args});
 if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>uiPendingActions[name]=resolve);delete uiPendingActions[name];if(result)return result;}
 if(name==="personal_agent_state")return {value:structuredClone(personalData)};
 if(name==="save_responsibility"){const row={...args[0],id:args[1]||"responsibility2",revision:(args[2]||0)+1,state:"active",next_review:2,review_digest:"review-two",evidence_digest:"evidence-two",suggestions:[]};personalData.items.push(row);return {value:row};}
 if(name==="prepare_responsibility_action")return {value:{responsibility_id:args[0],revision:args[1],review_digest:args[2],evidence_digest:"evidence-one",title:"Next action: Maintain release",prompt:"Review the exact linked checkpoint. <script>window.goalRan=true</script>",note:"Queue only; nothing runs"}};
 if(name==="queue_responsibility_action"){personalData.items[0].latest_action={id:"action1",work_id:"queued1",status:"queued"};return {value:{created:true,available:true,work_id:"queued1",note:"Next action saved with its evidence checkpoint."}};}
 if(name==="review_responsibility"){personalData.items[0].revision++;personalData.items[0].suggestions=[];personalData.attention=0;uiState.capabilities.responsibilities.due=0;return {value:personalData.items[0]};}
 if(name==="responsibility_activity")return {value:{title:"Maintain release",note:"Saved activity only",events:[{kind:"step",label:"Read pinned source",detail:"complete",created:1,chat_id:"chat1"}]}};
 return {value:true};
}});
'''


class PersonalAgentUITests(BrowserHarness):
    EXTRA_MOCK = PERSONAL_MOCK

    def test_review_prepare_queue_is_inert_until_explicit_run(self):
        page = self.page
        self.assertEqual(page.locator("#responsibilities-open").inner_text(), "Responsibilities (1 due)")
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='personal_agent_state')"))
        page.locator("#responsibilities-open").click()
        page.wait_for_function("document.querySelectorAll('#responsibilities-list .section-card').length===1")
        self.assertIn("<script>", page.locator("#responsibilities-list").inner_text())
        self.assertFalse(page.evaluate("!!window.goalRan"))
        page.locator("#responsibilities-list").get_by_role("button", name="Prepare next action").click()
        page.wait_for_function("document.getElementById('responsibility-action-dialog').open")
        self.assertIn("exact linked checkpoint", page.locator("#responsibility-action-prompt").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='queue_responsibility_action')"))
        self.assertFalse(page.evaluate("!!window.goalRan"))
        page.locator("#responsibility-action-queue").click()
        page.wait_for_function("!document.getElementById('responsibility-action-dialog').open && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(row=>row.name==='queue_responsibility_action').args"), ["responsibility1", 1, "review-one"])
        self.assertIn("evidence checkpoint", page.locator("#responsibility-status").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(row=>['send','run_work_item','create_schedule'].includes(row.name))"))
        page.locator("#responsibility-work").click()
        self.assertTrue(page.locator("#work-dialog").evaluate("node=>node.open"))

    def test_save_keeps_selected_links_and_review_does_not_complete_tasks(self):
        page = self.page
        page.locator("#responsibilities-open").click()
        page.wait_for_function("document.querySelectorAll('#responsibilities-list .section-card').length===1")
        page.locator("#responsibility-new").click()
        page.locator("#responsibility-title").fill("Keep project moving")
        page.locator("#responsibility-objective").fill("Check blocked work and prepare the next step")
        page.locator("#responsibility-work-links").select_option(["work1"])
        page.locator("#responsibility-schedule-links").select_option(["schedule1"])
        page.locator("#responsibility-cadence").fill("168")
        page.locator("#responsibility-save").click()
        page.wait_for_function("uiCalls.some(row=>row.name==='save_responsibility') && !localBusy")
        spec = page.evaluate("uiCalls.find(row=>row.name==='save_responsibility').args[0]")
        self.assertEqual(spec["cadence_seconds"], 604800)
        self.assertEqual(spec["work_ids"], ["work1"])
        self.assertEqual(spec["schedule_ids"], ["schedule1"])
        page.locator("#responsibilities-list textarea").first.fill("Reviewed source evidence")
        page.locator("#responsibilities-list").get_by_role("button", name="Record review").first.click()
        page.wait_for_function("uiCalls.some(row=>row.name==='review_responsibility') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(row=>row.name==='review_responsibility').args[3]"), "Reviewed source evidence")
        self.assertFalse(page.evaluate("uiCalls.some(row=>['complete_work','run_work_item','create_schedule'].includes(row.name))"))

    def test_late_preparation_cannot_cross_an_account_change(self):
        page = self.page
        page.locator("#responsibilities-open").click()
        page.wait_for_function("document.querySelectorAll('#responsibilities-list .section-card').length===1")
        page.evaluate("uiHoldActions.push('prepare_responsibility_action')")
        page.locator("#responsibilities-list").get_by_role("button", name="Prepare next action").click()
        page.wait_for_function("!!uiPendingActions.prepare_responsibility_action")
        page.evaluate("uiState.email='other@example.invalid';uiState.capabilities.account_scope='owner-b';uiState.capabilities.responsibilities={total:0,due:0};refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='owner-b'")
        page.evaluate("uiPendingActions.prepare_responsibility_action({value:{prompt:'old private checkpoint',title:'old objective',responsibility_id:'old',revision:1,review_digest:'old'}})")
        page.wait_for_function("!uiPendingActions.prepare_responsibility_action")
        self.assertFalse(page.locator("#responsibility-action-dialog").evaluate("node=>node.open"))
        self.assertEqual(page.locator("#responsibility-action-prompt").inner_text(), "")
