"""Real offline UI interactions for scoped memory, preferences and review."""
import importlib.util
import os
import unittest

from tests import test_ui_workspace as ui
from tests.test_memory_work_ui import MOCK as MEMORY_MOCK

MOCK=MEMORY_MOCK+r'''
uiState.settings.response_preferences={detail:"adaptive",language:"auto",tone:"natural"};
memoryRows[0]={...memoryRows[0],scope_project:"",expires_at:null,pinned:false,expired:false};
window.memoryDuplicateGroups=[];window.holdMemoryPreview=false;
const oldMemoryAPI=window.pywebview.api;
window.pywebview.api=new Proxy({}, {get:(_,name)=>async(...args)=>{
 const own=["memory_state","configure_memory","save_response_preferences","preview_memory_context","consolidate_memories"];
 if(!own.includes(name))return oldMemoryAPI[name](...args);
 uiCalls.push({name,args});
 if(name==="memory_state")return {value:{records:structuredClone(memoryRows),auto:uiState.settings.auto_memory,projects:uiState.projects,response_preferences:uiState.settings.response_preferences,duplicates:memoryDuplicateGroups}};
 if(name==="configure_memory"){const row=memoryRows.find(item=>item.id===args[0]);if(row.revision!==args[1])return {error:"Memory changed."};Object.assign(row,args[2]);row.revision++;return {value:true};}
 if(name==="save_response_preferences"){uiState.settings.response_preferences=args[0];return {value:true};}
 if(name==="preview_memory_context"){
  if(holdMemoryPreview)return await new Promise(resolve=>{window.memoryPreviewRelease=resolve;});
  return {value:{selected:1,project:"Work",method:"Reviewed scope and relevance",records:[{...memoryRows[0],reasons:["Pinned by you"],provenance:{label:"Approved user statement"}}],omitted:{not_relevant:2},confidence_note:"Relevance is not factual confidence."}};
 }
 if(name==="consolidate_memories"){
  for(const row of memoryRows){row.state=row.id===args[0]?"active":"superseded";row.revision++;}
  memoryDuplicateGroups=[];return {value:{kept:args[0],sources_preserved:2}};
 }
}});
'''


@unittest.skipUnless(importlib.util.find_spec("playwright") or os.environ.get("APRIL_REQUIRE_UI_BROWSER")=="1","Offline browser driver unavailable")
class MemorySelectionBrowserTests(ui.BrowserHarness):
    EXTRA_MOCK=MOCK

    def open(self):
        self.page.locator("#memory-open").click()
        self.page.wait_for_function("document.querySelectorAll('[data-memory-id]').length===memoryRows.length && !localBusy")

    def test_preferences_scope_and_local_preview_are_connected_and_text_safe(self):
        page=self.page;self.open()
        page.locator("#response-detail").select_option("detailed")
        page.locator("#response-language").select_option("auto")
        page.locator("#response-tone").select_option("professional")
        page.locator("#response-preferences-save").click()
        page.wait_for_function("uiState.settings.response_preferences.detail==='detailed' && !localBusy")
        page.locator("#memory-records").get_by_role("button",name="Edit",exact=True).click()
        page.locator("#memory-project").select_option("Work")
        page.locator("#memory-pinned").check()
        page.locator("#memory-policy-save").click()
        page.wait_for_function("memoryRows[0].scope_project==='Work' && !localBusy")
        self.assertEqual(page.evaluate("memoryRows[0].state"),"suggested")
        self.assertTrue(page.evaluate("memoryRows[0].pinned"))
        page.locator("#memory-preview-query").fill("Explain the project")
        page.locator("#memory-preview").click()
        page.wait_for_function("document.getElementById('memory-preview-result').textContent.includes('Pinned by you') && !localBusy")
        self.assertEqual(page.locator("#memory-preview-result img").count(),0)
        self.assertIn("<img",page.locator("#memory-preview-result").inner_text())
        self.assertEqual(page.evaluate("uiCalls.find(row=>row.name==='preview_memory_context').args"),["chat1","Explain the project"])

    def test_consolidation_requires_visible_review_and_sends_exact_revisions(self):
        page=self.page
        page.evaluate('''memoryRows[0].state='active';memoryRows.push({...memoryRows[0],id:'m2',revision:7});
            memoryDuplicateGroups=[{keep_id:'m1',scope_project:'',content:memoryRows[0].content,
                records:[{id:'m1',revision:1,key:'response style'},{id:'m2',revision:7,key:'response style'}]}];''')
        self.open()
        page.get_by_role("button",name="Review and combine duplicates").click()
        page.wait_for_function("document.getElementById('modal').open")
        self.assertFalse(page.evaluate("uiCalls.some(row=>row.name==='consolidate_memories')"))
        page.locator("#modal-confirm").click()
        page.wait_for_function("memoryRows[1].state==='superseded' && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(row=>row.name==='consolidate_memories').args"),["m1",[{"id":"m1","revision":1},{"id":"m2","revision":7}]])

    def test_account_switch_clears_new_controls_and_discards_old_preview_result(self):
        page=self.page;self.open()
        page.locator("#memory-preview-query").fill("Private first-account request")
        page.evaluate("holdMemoryPreview=true")
        page.locator("#memory-preview").click()
        page.wait_for_function("typeof memoryPreviewRelease==='function'")
        page.evaluate("uiState.capabilities.account_scope='second-account';refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='second-account'")
        page.evaluate("memoryPreviewRelease({value:{selected:1,records:[{memory_key:'PRIVATE',content:'PRIVATE OLD RESULT'}],omitted:{}}})")
        page.wait_for_function("!localBusy")
        self.assertFalse(page.locator("#memory-dialog").evaluate("node=>node.open"))
        self.assertEqual(page.locator("#memory-preview-query").input_value(),"")
        self.assertEqual(page.locator("#memory-preview-result").inner_text(),"")
        self.assertEqual(page.locator("#response-language").input_value(),"auto")


if __name__=="__main__":unittest.main()
