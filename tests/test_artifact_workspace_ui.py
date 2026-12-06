"""Composed native UI: reviewed comments and selected CSV exports never auto-send."""
import unittest

from tests.test_ui_workspace import BrowserHarness
from tests.test_evidence_review_ui import MOCK as REVIEW_MOCK


MOCK=REVIEW_MOCK+r'''
const artifactWorkspaceAPI=window.pywebview.api;
window.pywebview.api=new Proxy({}, {get:(_,name)=>async(...args)=>{
 if(!["prepare_artifact_feedback","prepare_csv_workbook","save_csv_workbook"].includes(name))return artifactWorkspaceAPI[name](...args);
 uiCalls.push({name,args});
 if(name==="prepare_artifact_feedback"){
  uiState.pending_files=[{name:"Reviewed page 1",size:100},{name:"Artifact revision context",size:100}];
  return {value:{prompt:args[3],sha256:"a".repeat(64),pages:[1],comments:args[2].length}};
 }
 if(name==="prepare_csv_workbook")return {value:{workbook_id:"csv-one",source_name:"<img src=x onerror=alert(1)>.csv",rows:25002,columns:3,numeric_cells:25001,sha256:"b".repeat(64),source_sha256:"c".repeat(64),note:"Literal source values.",preview:[["ID","Amount","Note"],["00123",4.25,"=1+1"]]}};
 return {value:true};
}});
'''


class ArtifactWorkspaceBrowserTests(BrowserHarness):
    EXTRA_MOCK=MOCK

    def open_review(self):
        self.page.evaluate('''() => {
          const body=document.createElement('div'),save=document.createElement('button');
          save.className='artifact-save';save.dataset.spec=JSON.stringify({format:'pdf',title:'Report',body:'Content'});body.append(save);
          window.aprilDecorateResponse(body,{id:2,status:'complete'});document.getElementById('messages').append(body);
        }''')
        self.page.get_by_role("button",name="Review full file",exact=True).click()
        self.page.wait_for_function("document.querySelector('#artifact-review-pages img') && !localBusy")

    def test_page_comments_prepare_exact_review_context_without_sending(self):
        page=self.page;self.open_review()
        page.locator("#artifact-feedback-page").select_option("1")
        page.locator("#artifact-feedback-comment").fill("Shorten this paragraph <img src=x>")
        page.locator("#artifact-feedback-add").click()
        self.assertEqual(page.locator("#artifact-feedback-comments img").count(),0)
        page.locator("#artifact-feedback-request").fill("Improve the selected page")
        page.locator("#artifact-feedback-prepare").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='prepare_artifact_feedback') && !localBusy")
        args=page.evaluate("uiCalls.find(c=>c.name==='prepare_artifact_feedback').args")
        self.assertEqual(args[:2],["chat1","review1"])
        self.assertEqual(args[2],[{"page":1,"comment":"Shorten this paragraph <img src=x>"}])
        self.assertEqual(page.locator("#input").input_value(),"Improve the selected page")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))
        self.assertFalse(page.locator("#artifact-review-dialog").evaluate("node=>node.open"))

    def test_review_account_switch_discards_comments(self):
        page=self.page;self.open_review()
        page.locator("#artifact-feedback-comment").fill("Old owner note")
        page.locator("#artifact-feedback-add").click()
        page.evaluate("uiState.capabilities.account_scope='other-owner';refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='other-owner'")
        self.assertEqual(page.locator("#artifact-feedback-comments").inner_text(),"")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='prepare_artifact_feedback')"))

    def test_export_checks_become_comments_only_on_rendered_pages_and_remain_inert(self):
        page=self.page
        page.evaluate('''() => {
          const prior=window.pywebview.api;
          window.pywebview.api=new Proxy(prior,{get:(target,name)=>name==='start_artifact_review'?async(...args)=>{
            const result=await target[name](...args);
            result.value.export_inspection={sha256:'a'.repeat(64),checks:['Native text and objects preserved.'],inventory:[{page:1,text_boxes:3}],note:'Structure is checked; layout still needs inspection.'};
            result.value.layout_checks=[{page:1,page_exact:true,location:'<img src=x>',check:'Inspect text contrast.'},{page:3,page_exact:true,check:'Inspect this unrendered page.'}];
            return result;
          }:target[name]});
        }''')
        self.open_review()
        page.locator("#artifact-export-inspection > summary").click()
        self.assertEqual(page.locator("#artifact-export-inspection img").count(),0)
        buttons=page.get_by_role("button",name="Add check as comment",exact=True)
        buttons.nth(0).click()
        self.assertIn("Inspect text contrast",page.locator("#artifact-feedback-comments").inner_text())
        buttons.nth(1).click()
        self.assertIn("Render this check's page",page.locator("#artifact-feedback-status").inner_text())
        self.assertNotIn("unrendered",page.locator("#artifact-feedback-comments").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='prepare_artifact_feedback'||c.name==='send')"))

    def test_csv_review_and_save_are_scoped_and_source_text_is_inert(self):
        page=self.page;page.locator("#capabilities").click()
        page.locator("#csv-workbook-delimiter").select_option("tab")
        page.locator("#csv-workbook-open").click()
        page.wait_for_function("document.querySelector('#csv-workbook-dialog').open && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='prepare_csv_workbook').args"),["chat1","\t",True])
        self.assertEqual(page.locator("#csv-workbook-dialog img").count(),0)
        self.assertIn("=1+1",page.locator("#csv-workbook-preview").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='save_csv_workbook')"))
        page.locator("#csv-workbook-save").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='save_csv_workbook') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='save_csv_workbook').args"),["chat1","csv-one"])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))


if __name__=="__main__":unittest.main()
