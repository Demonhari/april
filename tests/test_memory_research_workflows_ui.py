"""Actual offline UI flows for reviewed memory and evidence-bound attention."""
from tests.test_ui_workspace import BrowserHarness
from tests.test_memory_quality_ui import MEMORY_REVIEW_MOCK
from tests.test_personal_agent_ui import PERSONAL_MOCK


EXACT_MEMORY_MOCK = MEMORY_REVIEW_MOCK + r'''
const exactBase=window.pywebview.api;
window.pywebview.api=new Proxy(exactBase,{get:(target,name)=>!['prepare_memory_consolidation','apply_memory_consolidation'].includes(name)?target[name]:async(...args)=>{
 uiCalls.push({name,args});
 if(name==='prepare_memory_consolidation')return {value:{review_id:'exact1',proposal:{key:'working device',content:'Exact <script>window.memoryRan=true</script> wording',category:'fact'},sources:[{key:'device',revision:3,content:'My laptop runs macOS',output_span:[0,23]}],method:'Exact saved wording only',note:'Native confirmation reviews the immutable payload'}};
 return {value:{approved:true,kept:'m1'}};
}});
'''


class ExactMemoryWorkflowUITests(BrowserHarness):
    EXTRA_MOCK = EXACT_MEMORY_MOCK

    def test_preparation_does_not_mutate_until_separate_native_review_action(self):
        page = self.page
        page.locator("#memory-open").click()
        page.wait_for_function("document.querySelectorAll('[data-review-memory]').length===2 && !localBusy")
        page.locator('[data-review-memory="m1"]').check()
        page.locator('[data-review-memory="m2"]').check()
        page.locator("#memory-prepare-exact").click()
        page.wait_for_function("!document.getElementById('memory-prepared-review').hidden && !localBusy")
        self.assertIn("<script>", page.locator("#memory-prepared-review").inner_text())
        self.assertFalse(page.evaluate("!!window.memoryRan"))
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='apply_memory_consolidation')"))
        page.locator("#memory-approve-exact").click()
        page.wait_for_function("uiCalls.some(row=>row.name==='apply_memory_consolidation') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(row=>row.name==='apply_memory_consolidation').args"), ["exact1"])
        self.assertTrue(page.locator("#memory-prepared-review").is_hidden())

    def test_account_change_erases_prepared_private_wording(self):
        page = self.page
        page.locator("#memory-open").click()
        page.wait_for_function("document.querySelectorAll('[data-review-memory]').length===2 && !localBusy")
        page.locator('[data-review-memory="m1"]').check()
        page.locator('[data-review-memory="m2"]').check()
        page.locator("#memory-prepare-exact").click()
        page.wait_for_function("!document.getElementById('memory-prepared-review').hidden && !localBusy")
        page.evaluate("uiState.capabilities.account_scope='other-account';refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='other-account'")
        self.assertNotIn("Exact <script>", page.locator("#memory-prepared-review").text_content())
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='apply_memory_consolidation')"))


ATTENTION_MOCK = PERSONAL_MOCK + r'''
personalData.brief={counts:{blocked:1,changed:1},note:'Counts can overlap. Start actions explicitly.'};
personalData.items[0].attention_reason='Linked work needs attention';
personalData.items[0].changes={available:true,total:1,truncated:false,note:'Clock ticks are ignored',items:[{title:'Release check',field:'status',before:'queued',after:'failed <script>window.diffRan=true</script>'}]};
'''


class ResponsibilityAttentionUITests(BrowserHarness):
    EXTRA_MOCK = ATTENTION_MOCK

    def test_attention_brief_shows_actual_saved_change_without_starting_work(self):
        page = self.page
        page.locator("#responsibilities-open").click()
        page.wait_for_function("document.getElementById('responsibility-brief').textContent.includes('changed evidence')")
        page.locator("#responsibilities-list summary").click()
        self.assertIn("Before: queued", page.locator("#responsibilities-list").inner_text())
        self.assertIn("Now: failed <script>", page.locator("#responsibilities-list").inner_text())
        self.assertFalse(page.evaluate("!!window.diffRan"))
        self.assertFalse(page.evaluate("uiCalls.some(row=>['send','run_work_item','create_schedule'].includes(row.name))"))


AUDIT_MOCK = r'''
uiState.capabilities.account_scope='audit-owner';
window.auditValue={note:'Saved audits only; no source fetch',audits:[{id:91,run_status:'stopped',recorded_at:1,report:{coverage:{receipts_examined:2,receipts_total:2,passages:2,complete:true},claims:[
 {claim:'An <script>window.auditRan=true</script> opening date',status:'conflicting_attributions',interpretation:'Stances are model judgments',missing_evidence:['Read the original notice'],passages:[{evidence_id:1,tool:'connected_drive.read_document',path:'/text',coverage:'returned_excerpt',stance:'supports',quote:'Exact saved source wording',source_receipt_current:true,urls:['https://evidence.example/source']}]},
 {claim:'A second claim',status:'not_supported',interpretation:'No supporting passage',missing_evidence:['Original source'],passages:[]}
 ]}}]};
const auditBase=window.pywebview.api;
window.pywebview.api=new Proxy(auditBase,{get:(target,name)=>name!=='research_evidence_state'?target[name]:async(...args)=>{
 uiCalls.push({name,args});if(uiHoldActions.includes(name))return await new Promise(resolve=>uiPendingActions[name]=resolve);return {value:structuredClone(auditValue)};
}});
'''


class ResearchAuditWorkflowUITests(BrowserHarness):
    EXTRA_MOCK = AUDIT_MOCK

    def test_saved_conflicts_filter_source_review_and_incomplete_run_are_visible(self):
        page = self.page
        page.locator("#research-audit-open").click()
        page.wait_for_function("document.querySelectorAll('[data-audit-status]').length===2")
        self.assertIn("Run status: stopped", page.locator("#research-audit-list").inner_text())
        self.assertIn("<script>", page.locator("#research-audit-list").inner_text())
        self.assertFalse(page.evaluate("!!window.auditRan"))
        page.locator("#research-audit-filter").select_option("conflicting_attributions")
        self.assertEqual(page.locator("[data-audit-status]:visible").count(), 1)
        page.locator("#research-audit-list summary").click()
        self.assertIn("Exact saved source wording", page.locator("#research-audit-list").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(row=>['send','open_link','run_work_item'].includes(row.name))"))
        page.locator("#research-audit-list").get_by_role("button", name="Open source: https://evidence.example/source").click()
        page.wait_for_function("uiCalls.some(row=>row.name==='open_link')")

    def test_audit_pages_read_only_saved_history_and_return_to_newest(self):
        page = self.page
        page.evaluate("auditValue.next_before=91")
        page.locator("#research-audit-open").click()
        page.wait_for_function("!document.getElementById('research-audit-older').disabled")
        page.evaluate("auditValue.next_before=null; auditValue.audits[0].id=85; auditValue.audits[0].report.claims[0].claim='Older claim'")
        page.locator("#research-audit-older").click()
        page.wait_for_function("document.getElementById('research-audit-list').textContent.includes('Older claim')")
        self.assertEqual(page.evaluate("uiCalls.filter(row=>row.name==='research_evidence_state').at(-1).args[1]"), 91)
        self.assertTrue(page.locator("#research-audit-older").is_disabled())
        page.locator("#research-audit-newest").click()
        page.wait_for_function("uiCalls.filter(row=>row.name==='research_evidence_state').length===3")
        self.assertEqual(page.evaluate("uiCalls.filter(row=>row.name==='research_evidence_state').at(-1).args.length"), 1)
        self.assertFalse(page.evaluate("uiCalls.some(row=>['send','run_work_item','open_link'].includes(row.name))"))

    def test_late_audit_result_cannot_cross_account_switch(self):
        page = self.page
        page.evaluate("uiHoldActions.push('research_evidence_state')")
        page.locator("#research-audit-open").click()
        page.wait_for_function("!!uiPendingActions.research_evidence_state")
        page.evaluate("uiState.capabilities.account_scope='other-owner';refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='other-owner'")
        page.evaluate("uiPendingActions.research_evidence_state({value:auditValue})")
        self.assertFalse(page.locator("#research-audit-dialog").evaluate("node=>node.open"))
        self.assertEqual(page.locator("#research-audit-list").text_content(), "")

    def test_repeated_source_and_date_observations_are_visible_as_unverified_text(self):
        page = self.page
        page.evaluate("""const claim=auditValue.audits[0].report.claims[0];
            claim.source_observations={distinct_receipts:2,distinct_source_urls:1,
              passages_with_reported_publication_or_update_date:1,
              repeated_source_urls:[{url:'https://source.example/original',receipt_ids:[1,2]}]};
            claim.passages[0].source_dates=[{kind:'publication',field:'published_at',value:'2025-01-01 <script>window.dateRan=true</script>',verified:false}];
            auditValue.audits[0].report.coverage.additional_passages_resolved=1;
            auditValue.audits[0].report.coverage.additional_receipts_resolved=1;""")
        page.locator("#research-audit-open").click()
        page.wait_for_function("document.getElementById('research-audit-list').textContent.includes('Repeated source across 2 receipts')")
        page.locator("#research-audit-list summary").click()
        text = page.locator("#research-audit-list").inner_text()
        self.assertIn("1 additional passages", text)
        self.assertIn("do not establish authority or independence", text)
        self.assertIn("Date not independently verified", text)
        self.assertIn("<script>", text)
        self.assertFalse(page.evaluate("!!window.dateRan"))
