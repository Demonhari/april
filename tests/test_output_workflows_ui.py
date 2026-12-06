"""Complete local scenario, proposed-repair and browser-resume interactions."""
import json

from artifact_repair import propose_repairs
from rich import render_block
from tests.test_scenario_components import scenario
from tests.test_ui_workspace import BrowserHarness


SPEC = {"format": "docx", "title": "Report", "blocks": [
    {"type": "paragraph", "text": "Preserve this exact sentence."}, {"type": "page_break"}]}
PROPOSAL = {**propose_repairs(SPEC), "preview_html": "<p>Preserve this exact sentence.</p>"}
MESSAGES = [{"id": 21, "role": "assistant", "body": "A calculation and report.", "status": "complete", "attachments": [],
             "html": render_block("april-scenario", json.dumps(scenario())) + render_block("april-artifact", json.dumps(SPEC))}]

MOCK = r'''
uiState.capabilities.account_scope="output-account-a";
uiState.messages=OUTPUT_MESSAGES;
window.outputProposal=OUTPUT_PROPOSAL;
window.outputResult={inputs:{units:20,rate:2.5},outputs:[{label:"Time",value:50,formatted:"50.0",unit:"hours"}],note:"Calculated locally from the displayed formula."};
const priorOutputApi=window.pywebview.api;
window.pywebview.api=new Proxy(priorOutputApi,{get:(target,name)=>{
 if(!["evaluate_scenario","propose_artifact_layout","start_artifact_review","next_artifact_review","save_reviewed_artifact","export_file","resume_browser_handoff"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="evaluate_scenario")return {value:structuredClone(outputResult)};
  if(name==="propose_artifact_layout")return {value:structuredClone(outputProposal)};
  if(name==="start_artifact_review"||name==="next_artifact_review")return {value:{review_id:"repair-review-1",pages:[],page_count:1,rendered_in_session:[1],remaining_pages:[],sha256:"a".repeat(64)}};
  if(name==="save_reviewed_artifact"||name==="export_file")return {value:true};
  if(name==="resume_browser_handoff"){uiState.capabilities.browser_session.handoff=null;return {value:{status:"resumed",note:"Submit a follow-up to continue."}};}
 };
}});
'''.replace("OUTPUT_MESSAGES", json.dumps(MESSAGES)).replace("OUTPUT_PROPOSAL", json.dumps(PROPOSAL))


class OutputWorkflowBrowserTests(BrowserHarness):
    EXTRA_MOCK = MOCK

    def test_scenario_calculation_is_explicit_local_and_survives_message_repaint(self):
        page = self.page
        field = page.locator('.scenario-input[data-input="units"]')
        field.fill("20")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='evaluate_scenario'||c.name==='send')"))
        page.locator(".scenario-calculate").click()
        page.wait_for_function("document.querySelector('.scenario-results').textContent.includes('50.0 hours')")
        call = page.evaluate("uiCalls.find(c=>c.name==='evaluate_scenario').args")
        self.assertEqual(call[1], {"units": 20, "rate": 2.5})
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))
        page.evaluate("snapshot='';paintMessages()")
        self.assertEqual(field.input_value(), "20")
        self.assertIn("50.0 hours", page.locator(".scenario-results").inner_text())
        page.locator(".scenario-reset").click()
        self.assertEqual(field.input_value(), "12")
        self.assertNotIn("50.0 hours", page.locator(".scenario-results").inner_text())

    def test_calculation_late_reply_cannot_replace_newer_inputs_or_cross_accounts(self):
        page = self.page; page.evaluate("uiHoldActions=['evaluate_scenario']")
        page.locator(".scenario-calculate").click()
        page.wait_for_function("!!uiPendingActions.evaluate_scenario")
        page.locator('.scenario-input[data-input="units"]').fill("30")
        page.evaluate("uiHoldActions=[];uiPendingActions.evaluate_scenario({value:outputResult})")
        page.wait_for_function("!uiPendingActions.evaluate_scenario")
        self.assertIn("Inputs changed", page.locator(".scenario-results").inner_text())
        page.evaluate("uiHoldActions=['evaluate_scenario']")
        page.locator(".scenario-calculate").click(); page.wait_for_function("!!uiPendingActions.evaluate_scenario")
        page.evaluate("uiState.capabilities.account_scope='output-account-b';refreshState()")
        page.wait_for_function("capabilities().account_scope==='output-account-b'")
        page.evaluate("uiHoldActions=[];uiPendingActions.evaluate_scenario({value:outputResult})")
        page.wait_for_function("!uiPendingActions.evaluate_scenario")
        self.assertEqual(page.locator(".scenario-results").count(), 0)

    def test_repair_is_a_proposed_copy_and_reviewed_save_reuses_exact_review(self):
        page = self.page
        page.locator(".artifact-repair").click()
        page.wait_for_function("!localBusy && !document.getElementById('layout-repair-render').disabled")
        self.assertIn("Remove 1", page.locator(".layout-repair-changes").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='export_file'||c.name==='save_reviewed_artifact')"))
        page.locator("#layout-repair-render").click()
        page.wait_for_function("!localBusy && document.getElementById('layout-repair-status').textContent.includes('1 of 1')")
        args = page.evaluate("uiCalls.find(c=>c.name==='start_artifact_review').args")
        self.assertEqual(args, ["chat1", PROPOSAL["spec"], 21])
        page.locator("#layout-repair-save").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='save_reviewed_artifact') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='save_reviewed_artifact').args"), ["chat1", "repair-review-1"])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='export_file')"))
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='propose_artifact_layout').args[0].blocks.length"), 2)

    def test_repair_late_result_is_discarded_when_owner_changes(self):
        page = self.page; page.evaluate("uiHoldActions=['propose_artifact_layout']")
        page.locator(".artifact-repair").click(); page.wait_for_function("!!uiPendingActions.propose_artifact_layout")
        page.evaluate("uiState.capabilities.account_scope='output-account-b';refreshState()")
        page.wait_for_function("!document.getElementById('layout-repair-dialog').open")
        page.evaluate("uiHoldActions=[];uiPendingActions.propose_artifact_layout({value:outputProposal})")
        page.wait_for_function("!uiPendingActions.propose_artifact_layout && !localBusy")
        self.assertFalse(page.locator("#layout-repair-dialog").evaluate("node=>node.open"))
        self.assertEqual(page.locator(".layout-repair-preview").inner_text(), "")

    def test_handoff_resumes_only_after_owner_click_and_does_not_replay_the_turn(self):
        page = self.page
        page.evaluate("uiState.capabilities.browser_session={enabled:true,handoff:{handoff_id:'handoff-1',reason:'Finish sign-in <script>bad()</script>',origin:'https://example.com',status:'awaiting_user'}};refreshState()")
        page.wait_for_function("!document.getElementById('browser-handoff-banner').hidden")
        self.assertIn("<script>bad()</script>", page.locator("#browser-handoff-banner").inner_text())
        self.assertEqual(page.locator("#browser-handoff-banner script").count(), 0)
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='resume_browser_handoff')"))
        page.locator("#browser-handoff-resume").click()
        page.wait_for_function("document.getElementById('browser-handoff-banner').hidden")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='resume_browser_handoff').args"), ["handoff-1"])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='continue_work')"))
