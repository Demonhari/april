"""Composed UI checks for explicit source retrieval, repair and worktree setup."""
from tests.test_ui_workspace import BrowserHarness


CODING_AGENT_MOCK = r'''
Object.assign(uiState.capabilities,{account_scope:"owner-a",coding:{enabled:true,folder:"/selected/project",name:"project"},execution:{enabled:true,workspace:"/selected/project",available:true}});
const codingAgentMethods=new Set(["search_code_sources","code_failure_analysis","prepare_code_repair","run_code_repair","export_coding_worktree"]);
const codingAgentBase=window.pywebview.api;
window.pywebview.api=new Proxy(codingAgentBase,{get:(target,name)=>!codingAgentMethods.has(name)?target[name]:async(...args)=>{
 uiCalls.push({name,args});
 if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>uiPendingActions[name]=resolve);delete uiPendingActions[name];if(result)return result;}
 if(name==="search_code_sources")return {value:{method:"keyword",files_examined:2,limited:false,similarity_note:"Local keyword search",note:"Bounded selected source",matches:[{path:"app.py",line:2,start_line:1,end_line:3,sha256:"source-file-hash",excerpt:"<script>window.sourceRan=true</script>\ndef resume_work(): pass"}]}};
 if(name==="code_failure_analysis")return {value:window.uiRepairEvidence||{source_digest:"exact-source",head:"commit",note:"Actual command evidence",scope_note:"Bounded source",failures:[{id:"failure-one",command:"python -m unittest",exit_code:1,category:"assertion",observed_output:"AssertionError: expected ready",suggested_investigation:"Inspect the failing assertion"}]}};
 if(name==="prepare_code_repair")return {value:{failure_id:args[0],source_digest:args[1],prompt:"Inspect the actual failure and record verified results",note:"Source checked again after native review"}};
 if(name==="run_code_repair")return {value:true};
 if(name==="export_coding_worktree")return {value:{saved:true,created:false,name:"setup.py",head:"pinned-commit",destination:"/selected/isolated/"+args[0],next_step:"Review and run in Terminal, then choose this folder."}};
 return {value:true};
}});
'''


class CodingAgentUITests(BrowserHarness):
    EXTRA_MOCK = CODING_AGENT_MOCK

    def open_coding(self):
        self.page.locator("#coding-open").click()
        self.page.wait_for_function("document.getElementById('coding-dialog').open && !localBusy")

    def test_source_matches_are_explicit_inert_and_hash_bound(self):
        page = self.page
        self.open_coding()
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='search_code_sources')"))
        page.locator("#coding-source-query").fill("resume_work")
        page.locator("#coding-source-search").click()
        page.wait_for_function("document.querySelectorAll('#coding-source-matches details').length===1")
        page.locator("#coding-source-matches summary").click()
        self.assertIn("source-file-hash", page.locator("#coding-source-matches").inner_text())
        self.assertIn("<script>", page.locator("#coding-source-matches").inner_text())
        self.assertFalse(page.evaluate("!!window.sourceRan"))
        self.assertEqual(page.evaluate("uiCalls.find(row=>row.name==='search_code_sources').args"), ["resume_work", False])
        self.assertFalse(page.evaluate("uiCalls.some(row=>['send','run_code_task','run_code_repair'].includes(row.name))"))

    def test_failure_evidence_prepares_before_explicit_runtime_review(self):
        page = self.page
        self.open_coding()
        page.locator("#coding-failures-refresh").click()
        page.wait_for_function("document.querySelectorAll('#coding-failures-list button').length===1")
        page.locator("#coding-failures-list").get_by_role("button", name="Prepare repair task").click()
        page.wait_for_function("document.getElementById('coding-repair-dialog').open")
        self.assertIn("actual failure", page.locator("#coding-repair-prompt").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='run_code_repair')"))
        page.locator("#coding-repair-run").click()
        page.wait_for_function("uiCalls.some(row=>row.name==='run_code_repair') && !localBusy")
        args = page.evaluate("uiCalls.find(row=>row.name==='run_code_repair').args")
        self.assertEqual(args[1:3], ["failure-one", "exact-source"])
        self.assertEqual(args[3], "model1")
        self.assertFalse(page.evaluate("uiCalls.some(row=>['approve_code_publish','enable_execution'].includes(row.name))"))

    def test_repair_repeat_evidence_and_budget_cannot_be_reenabled_by_ui_refresh(self):
        page = self.page
        page.evaluate("window.uiRepairEvidence={source_digest:'exact-source',note:'Actual command evidence',repair_history:{used:3,limit:3,remaining:0,note:'A start is not a successful check.',attempts:[{signature:'a'.repeat(64),status:'start_unconfirmed',chat_id:'chat1'}]},failures:[{id:'latest',command:'python check.py',exit_code:1,category:'command_failure',observed_output:'An observed failure',suggested_investigation:'Inspect evidence',matching_failure_receipts:4,repair:{eligible:false,signature_attempts:3,reason:'Source repair budget reached'}}]}")
        self.open_coding(); page.locator("#coding-failures-refresh").click()
        page.wait_for_function("document.querySelectorAll('#coding-failures-list button').length===1")
        self.assertIn("3 of 3", page.locator("#coding-repair-history").inner_text())
        self.assertIn("Start unconfirmed", page.locator("#coding-repair-history").inner_text())
        self.assertIn("4 matching failed command receipts", page.locator("#coding-failures-list").inner_text())
        page.evaluate("refreshState()")
        self.assertTrue(page.locator("#coding-failures-list button").is_disabled())
        self.assertFalse(page.evaluate("uiCalls.some(row=>['prepare_code_repair','run_code_repair'].includes(row.name))"))
        page.evaluate("uiState.capabilities.account_scope='owner-b';refreshState()")
        page.wait_for_function("!document.getElementById('coding-repair-history').childElementCount")
        self.assertEqual(page.locator("#coding-failures-list").inner_text(), "")

    def test_temporary_conversation_cannot_start_durable_repair_history(self):
        page = self.page
        self.open_coding(); page.locator("#coding-failures-refresh").click()
        page.wait_for_function("document.querySelectorAll('#coding-failures-list button').length===1")
        page.locator("#coding-failures-list button").click()
        page.wait_for_function("document.getElementById('coding-repair-dialog').open")
        page.evaluate("uiState.temporary=true;refreshState()")
        page.wait_for_function("document.getElementById('coding-repair-run').disabled")
        self.assertIn("saved conversation", page.locator("#coding-repair-note").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='run_code_repair')"))

    def test_worktree_export_reports_setup_without_claiming_creation(self):
        page = self.page
        self.open_coding()
        page.locator("#coding-worktree-name").fill("april-fix")
        page.locator("#coding-worktree-export").click()
        page.wait_for_function("document.getElementById('coding-worktree-result').textContent.includes('setup.py')")
        text = page.locator("#coding-worktree-result").inner_text()
        self.assertIn("pinned-commit", text)
        self.assertIn("Review and run in Terminal", text)
        self.assertFalse(page.evaluate("uiCalls.some(row=>['run_code_task','enable_execution','send'].includes(row.name))"))

    def test_late_source_search_cannot_cross_workspace_change(self):
        page = self.page
        self.open_coding()
        page.evaluate("uiHoldActions.push('search_code_sources')")
        page.locator("#coding-source-query").fill("resume")
        page.locator("#coding-source-search").click()
        page.wait_for_function("!!uiPendingActions.search_code_sources")
        page.evaluate("uiState.capabilities.coding.folder='/selected/other';refreshState()")
        page.wait_for_function("state.capabilities.coding.folder==='/selected/other'")
        page.evaluate("uiPendingActions.search_code_sources({value:{matches:[{path:'old.py',excerpt:'old workspace secret'}],files_examined:1,method:'keyword'}})")
        page.wait_for_function("!uiPendingActions.search_code_sources")
        self.assertEqual(page.locator("#coding-source-matches").inner_text(), "")
