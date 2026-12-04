"""Exercise new evidence/range and immutable-file review controls in the app UI."""
import importlib.util
import os
import unittest

from tests import test_ui_workspace as ui

MOCK=r'''
uiState.capabilities.account_scope="owner-a";
const progressiveAPI=window.pywebview.api;
window.pywebview.api=new Proxy({}, {get:(_,name)=>async(...args)=>{
 const names=["project_knowledge_sources","search_project_knowledge","read_project_range","start_artifact_review","next_artifact_review","save_reviewed_artifact"];
 if(!names.includes(name))return progressiveAPI[name](...args);
 uiCalls.push({name,args});
 if(name==="project_knowledge_sources")return {value:{project:"Project",files:[{id:"f1",name:"Sources.pdf",index_truncated:true}],note:"Read original ranges."}};
 if(name==="search_project_knowledge")return {value:{matches:[{citation:args[2]?"Page 125":"Page 1",text:args[2]?"Late deadline":"First passage <img src=x onerror=alert(1)>"}],total_matches:2,method:"keyword",next_cursor:args[2]?"":"next-page"}};
 if(name==="read_project_range")return {value:{name:"Sources.pdf",file_id:"f1",unit:"pages",start:args[3],end:args[4],total_units:130,text:"Original range <img src=x>",source_sha256:"b".repeat(64),next_start:args[4]+1,coverage:"Only selected pages were read."}};
 const first=name==="start_artifact_review";
 if(first||name==="next_artifact_review")return {value:{review_id:"review1",sha256:"a".repeat(64),page_count:4,rendered_in_session:first?[1,4,2]:[1,4,2,3],remaining_pages:first?[3]:[],layout_checks:[],pages:[{number:first?1:3,data_url:"data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jYNkAAAAASUVORK5CYII="}]}};
 if(name==="save_reviewed_artifact")return {value:true};
 return {value:true};
}});
'''


@unittest.skipUnless(importlib.util.find_spec("playwright") or os.environ.get("APRIL_REQUIRE_UI_BROWSER")=="1","Offline browser driver unavailable")
class EvidenceReviewBrowserTests(ui.BrowserHarness):
    EXTRA_MOCK=MOCK

    def test_search_more_original_ranges_and_composer_are_explicit(self):
        page=self.page
        page.locator("#project-evidence-open").click()
        page.wait_for_function("document.querySelector('#evidence-file').options.length===2 && !localBusy")
        page.locator("#evidence-query").fill("deadline")
        page.get_by_role("button",name="Search passages",exact=True).click()
        page.wait_for_function("document.querySelector('#evidence-results').textContent.includes('First passage') && !localBusy")
        self.assertEqual(page.locator("#evidence-results img").count(),0)
        page.locator("#evidence-more").click()
        page.wait_for_function("document.querySelector('#evidence-results').textContent.includes('Late deadline') && !localBusy")
        self.assertTrue(page.locator("#evidence-more").is_disabled())
        page.locator("#evidence-file").select_option("f1")
        page.locator("#evidence-range-start").fill("124")
        page.locator("#evidence-range-end").fill("126")
        page.locator("#evidence-read-range").click()
        page.wait_for_function("document.querySelector('#evidence-range-text').textContent.includes('Original range') && !localBusy")
        self.assertEqual(page.locator("#evidence-range-text img").count(),0)
        page.get_by_role("button",name="Ask about this range",exact=True).click()
        self.assertIn("124–126",page.locator("#input").input_value())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))

    def test_review_batches_and_save_pass_same_scoped_identity(self):
        page=self.page
        page.evaluate('''() => {
          const body=document.createElement('div'), save=document.createElement('button');
          save.className='artifact-save';save.dataset.spec=JSON.stringify({format:'pdf',title:'Report',body:'Content'});body.append(save);
          window.aprilDecorateResponse(body,{id:2,status:'complete'});document.getElementById('messages').append(body);
        }''')
        page.get_by_role("button",name="Review full file",exact=True).click()
        page.wait_for_function("document.querySelector('#artifact-review-pages img') && !localBusy")
        self.assertTrue(page.locator("#artifact-review-next").is_enabled())
        page.locator("#artifact-review-next").click()
        page.wait_for_function("document.querySelector('#artifact-review-dialog').textContent.includes('Every page') && !localBusy")
        self.assertTrue(page.locator("#artifact-review-next").is_disabled())
        page.locator("#artifact-review-save").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='save_reviewed_artifact') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='save_reviewed_artifact').args"),["chat1","review1"])
        page.evaluate("uiState.capabilities.account_scope='owner-b';refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='owner-b'")
        self.assertFalse(page.locator("#artifact-review-dialog").evaluate("node=>node.open"))
        self.assertEqual(page.locator("#artifact-review-pages img").count(),0)


if __name__=="__main__":unittest.main()
