"""Owner-visible Space editing, replacement and account-race browser workflows."""
import json

from rich import render_block
from tests.test_space_workspace import WORKBOOK
from tests.test_ui_workspace import BrowserHarness


MESSAGES = [{"id": 45, "role": "assistant", "body": "A workbook to review.", "status": "complete", "attachments": [],
             "html": render_block("april-artifact", json.dumps({**WORKBOOK, "title": "Generated budget"}))}]
MOCK = r'''
uiState.capabilities.account_scope="space-owner-a";
uiState.messages=SPACE_MESSAGES;
window.uiSpace={page1:{id:"page1",chat_id:"chat1",project:"Work",kind:"page",title:"Plan",content:{body:"Original paragraph"},references:[],revision:1,created:1,updated:1},
 book1:{id:"book1",chat_id:"chat1",project:"Work",kind:"workbook",title:"Budget",content:SPACE_WORKBOOK,references:[],revision:1,created:1,updated:1}};
window.uiSpaceHistory={page1:[structuredClone(uiSpace.page1)],book1:[structuredClone(uiSpace.book1)]};
window.uiSpaceSource={kind:"draft",id:"draft1",title:"Source notes",revision:1,digest:"first"};
const beforeSpaceApi=window.pywebview.api;
window.pywebview.api=new Proxy(beforeSpaceApi,{get:(target,name)=>{
 if(!String(name).startsWith("space_"))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args:structuredClone(args)});
  if(uiHoldActions.includes(name)){const value=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return value;}
  if(name==="space_list"){const query=(args[1]||"").toLowerCase();return {value:{project:"Work",items:Object.values(uiSpace).filter(row=>!query||row.title.toLowerCase().includes(query)||JSON.stringify(row.content).toLowerCase().includes(query)).map(({id,chat_id,project,kind,title,revision,updated})=>({id,chat_id,project,kind,title,revision,updated,...(query?{matched_in:title.toLowerCase().includes(query)?"title":"content"}:{})}))}};}
  if(name==="space_reviews")return {value:[{id:"test",revision:1,version:1,resolved:false,matches_current:true,messages:[{revision:1,text:args[2].text}]}]};
  if(name==="space_compare")return {value:{same:false,diff:"<img id=unsafe-diff>",limited:false}};
  if(name==="space_get")return {value:structuredClone(uiSpace[args[0]])};
  if(name==="space_sources")return {value:[{kind:"draft",id:"draft1",title:"Source notes"}]};
  if(name==="space_save"){
   const [chat,kind,title,content,ident,expected,references]=args,old=ident?uiSpace[ident]:null;
   if(old&&old.revision!==expected)return {error:"This Space item changed. Reload before saving."};
   const id=ident||"saved"+Object.keys(uiSpace).length,revision=old?old.revision+1:1;
   const row={id,chat_id:old?old.chat_id:chat,project:"Work",kind,title,content:structuredClone(content),revision,created:1,updated:revision,
    references:references.map(ref=>({...structuredClone(uiSpaceSource),...ref}))};
   uiSpace[id]=row;if(!uiSpaceHistory[id])uiSpaceHistory[id]=[];uiSpaceHistory[id].unshift(structuredClone(row));return {value:structuredClone(row)};
  }
  if(name==="space_history")return {value:structuredClone(uiSpaceHistory[args[0]]||[])};
  if(name==="space_restore"){
   const [id,revision,expected]=args,old=uiSpace[id],selected=uiSpaceHistory[id].find(row=>row.revision===revision);
   if(old.revision!==expected)return {error:"Changed"};const row={...structuredClone(selected),revision:old.revision+1,updated:old.revision+1};uiSpace[id]=row;uiSpaceHistory[id].unshift(structuredClone(row));return {value:structuredClone(row)};
  }
  if(name==="space_check_sources")return {value:{id:args[0],revision:uiSpace[args[0]].revision,sources:uiSpace[args[0]].references.map(ref=>({...ref,status:"changed",current_revision:2})),note:"Local copies only. No remote provider was contacted."}};
  if(name==="space_refresh_sources"){const row=uiSpace[args[0]];row.revision++;row.references=row.references.map(ref=>({...ref,revision:2,digest:"second"}));uiSpaceHistory[row.id].unshift(structuredClone(row));return {value:structuredClone(row)};}
  if(name==="space_analyze")return {value:{slope:2,intercept:1,correl:1,rsq:1,points:[[0,1],[2,5]],count:2,excluded:0}};
  if(name==="space_shared_draft")return {value:{content:{body:"Changes <img id=foreign-element>"}}};
  if(name==="space_preview")return {value:{html:"<p>Validated local preview</p>"}};
  if(name==="space_export")return {value:true};
  if(name==="space_revision_prompt")return {value:{chat_id:args[3]||uiSpace[args[0]].chat_id,prompt:"Review saved revision "+args[1]+": "+args[2]+". Local sources only."}};
  if(name==="space_import_artifact"){const spec=structuredClone(args[0]),kind=spec.format==="xlsx"?"workbook":spec.format==="pptx"?"presentation":"page";return {value:{kind,title:spec.title,content:kind==="page"?{body:spec.body}:spec}};}
  return {error:"Unknown Space test operation"};
 };
}});
'''.replace("SPACE_MESSAGES", json.dumps(MESSAGES)).replace("SPACE_WORKBOOK", json.dumps(WORKBOOK))


class SpaceBrowserTests(BrowserHarness):
    EXTRA_MOCK = MOCK

    def open_space(self):
        self.page.locator("#space-open").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='space_sources') && !localBusy")

    def test_plot_draws_only_from_reviewed_columns_and_clears_on_edit(self):
        page=self.page
        self.open_space()
        page.locator('[data-space-id="book1"]').click()
        page.get_by_text("Analyze two columns locally",exact=True).click()
        page.get_by_text("Plot and calculate",exact=True).click()
        page.wait_for_function("document.querySelector('.space-analysis canvas')!==null",timeout=4000)
        self.assertIn("Slope 2",page.locator(".space-analysis").text_content())
        page.locator('[data-row="1"][data-column="1"]').first.fill("200")
        self.assertEqual(page.locator(".space-analysis canvas").count(),0)
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='space_save')"))

    def test_shared_text_is_a_local_unsaved_draft(self):
        page=self.page
        self.open_space()
        page.locator('[data-space-id="page1"]').click()
        page.locator("#space-discussion summary").click()
        page.locator("#space-shared-draft").click()
        page.wait_for_function("document.getElementById('space-status').textContent.includes('Unverified')",timeout=4000)
        self.assertEqual(page.locator("#foreign-element").count(),0)
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='space_save')"))

    def test_review_note_and_revision_diff_are_plain_text(self):
        page = self.page
        self.open_space()
        page.locator('[data-space-id="page1"]').click()
        page.locator("#space-discussion summary").click(timeout=5000)
        page.locator("#space-note").fill("<img id=unsafe-note>")
        page.locator("#space-note-add").click()
        page.wait_for_function("document.getElementById('space-discussions').textContent.includes('unsafe-note')", timeout=5000)
        self.assertFalse(page.locator("#unsafe-note").count())
        page.locator("#space-history-section summary").click()
        page.locator("#space-history-load").click()
        page.locator("#space-compare").click()
        page.wait_for_function("document.getElementById('space-diff').textContent.includes('unsafe-diff')", timeout=5000)
        self.assertFalse(page.locator("#unsafe-diff").count())

    def new_item(self, kind):
        self.open_space()
        self.page.locator("#space-new-kind").select_option(kind)
        self.page.locator("#space-new").click()

    def test_search_saved_content_is_explicit_and_opens_a_matching_item(self):
        page = self.page; self.open_space()
        page.locator("#space-search").fill("Original paragraph")
        self.assertEqual(page.locator("#space-list button").count(), 0)
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='space_list'&&c.args.length>1)"))
        page.locator("#space-search-content").click()
        page.wait_for_function("document.querySelector('#space-search-note').textContent.includes('1 saved title/content matches')")
        page.locator('[data-space-id="page1"]').click()
        page.wait_for_function("document.querySelector('#space-title').value==='Plan'")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))

    def test_page_edit_source_links_history_and_explicit_export(self):
        page = self.page; self.new_item("page")
        page.locator("#space-title").fill("Decision")
        page.get_by_label("Page text (Markdown)", exact=True).fill("## Decision\n\nUse the supplied data.")
        page.locator("#space-links-section summary").click()
        page.locator("#space-source-choice").select_option("draft:draft1")
        page.locator("#space-source-add").click()
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='space_save'||c.name==='send')"))
        page.locator("#space-save").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='space_save') && !localBusy")
        args = page.evaluate("uiCalls.find(c=>c.name==='space_save').args")
        self.assertEqual(args[:3], ["chat1", "page", "Decision"])
        self.assertEqual(args[-1], [{"kind": "draft", "id": "draft1"}])
        page.locator("#space-check").click()
        page.wait_for_function("document.querySelector('#space-references').textContent.includes('local copy changed')")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='space_refresh_sources')"))
        page.locator("#space-refresh-sources").click()
        page.wait_for_function("document.querySelector('#space-version').textContent.includes('revision 2') && !localBusy")
        self.assertIn("contents were not revised", page.locator("#space-status").inner_text())
        page.get_by_label("Page text (Markdown)", exact=True).fill("A revised decision")
        page.locator("#space-save").click()
        page.wait_for_function("document.querySelector('#space-version').textContent.includes('revision 3') && !localBusy")
        page.locator("#space-history-section summary").click(); page.locator("#space-history-load").click()
        page.wait_for_function("document.querySelector('#space-history').options.length===3 && !localBusy")
        page.locator("#space-history").select_option("1"); page.locator("#space-restore").click()
        page.wait_for_function("document.querySelector('#space-version').textContent.includes('revision 4') && !localBusy")
        self.assertIn("Use the supplied data", page.get_by_label("Page text (Markdown)", exact=True).input_value())
        page.locator("#space-export-format").select_option("md"); page.locator("#space-export").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='space_export') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='space_export').args.slice(1)"), [4, "md"])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='attach_library')"))

    def test_grid_editor_preserves_numbers_and_requires_explicit_formula_type(self):
        page = self.page; self.new_item("workbook")
        page.get_by_label("Data!A2", exact=True).fill("=literal text")
        page.get_by_label("Data!B2", exact=True).fill("42")
        page.get_by_role("button", name="Add column", exact=True).click()
        cell = page.get_by_label("Data!C2", exact=True); cell.click()
        page.get_by_label("Cell type", exact=True).select_option("formula"); cell.fill("=B2*2")
        page.locator("#space-save").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='space_save') && !localBusy")
        content = page.evaluate("uiCalls.find(c=>c.name==='space_save').args[3]")
        self.assertEqual(content["sheets"][0]["rows"][1], ["=literal text", 42, {"formula": "=B2*2"}])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))

    def test_workbook_grid_mounts_only_one_bounded_page(self):
        page = self.page
        page.evaluate("uiSpace.book1.content={format:'xlsx',title:'Budget',sheets:[{name:'Large',rows:Array.from({length:100},(_,r)=>Array.from({length:40},(_,c)=>r*40+c))}]}")
        self.open_space(); page.locator('[data-space-id="book1"]').click()
        page.wait_for_selector('#space-content input[aria-label="Large!A1"]')
        self.assertEqual(page.locator("#space-content .space-grid td input").count(), 160)
        page.get_by_role("button", name="Next rows", exact=True).click()
        self.assertEqual(page.get_by_label("Large!A17", exact=True).input_value(), "640")
        page.get_by_role("button", name="Next columns", exact=True).click()
        self.assertEqual(page.get_by_label("Large!K17", exact=True).input_value(), "650")

    def test_slide_editor_saves_actual_layout_text_and_notes(self):
        page = self.page; self.new_item("presentation")
        page.get_by_label("Slide title", exact=True).fill("Opening decision")
        page.get_by_label("Subtitle", exact=True).fill("Source-backed review")
        page.get_by_role("button", name="Add slide", exact=True).click()
        page.get_by_label("Slide title", exact=True).fill("Next steps")
        page.get_by_label("Bullets, one per line", exact=True).fill("Review evidence\nAssign an owner")
        page.get_by_label("Speaker notes", exact=True).fill("Discuss what is still unknown.")
        page.locator("#space-save").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='space_save') && !localBusy")
        slides = page.evaluate("uiCalls.find(c=>c.name==='space_save').args[3].slides")
        self.assertEqual(slides[0]["subtitle"], "Source-backed review")
        self.assertEqual(slides[1]["bullets"], ["Review evidence", "Assign an owner"])
        self.assertEqual(slides[1]["notes"], "Discuss what is still unknown.")

    def test_response_replacement_is_an_explicit_revision_of_selected_item(self):
        page = self.page; page.locator(".space-response-save").click()
        page.wait_for_function("!document.querySelector('#space-import-target-label').hidden && !localBusy")
        page.locator("#space-import-target").select_option("book1")
        page.wait_for_function("document.querySelector('#space-title').value==='Budget' && !localBusy")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='space_save')"))
        page.locator("#space-save").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='space_save') && !localBusy")
        args = page.evaluate("uiCalls.find(c=>c.name==='space_save').args")
        self.assertEqual(args[4:6], ["book1", 1])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))

    def test_revision_message_is_prepared_for_review_without_sending(self):
        page = self.page; self.open_space(); page.locator('[data-space-id="page1"]').click()
        page.wait_for_selector('#space-content textarea')
        page.get_by_text("Prepare a revision with APRIL", exact=True).click()
        page.locator("#space-instruction").fill("Clarify the next step.")
        page.locator("#space-revise").click()
        page.wait_for_function("document.querySelector('#input').value.includes('Clarify the next step')")
        self.assertFalse(page.locator("#space-dialog").evaluate("node=>node.open"))
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='space_save'||c.name==='attach_library')"))

    def test_orphaned_item_edits_use_the_open_project_chat_and_keep_provenance_null(self):
        page = self.page
        page.evaluate("uiSpace.page1.chat_id=null")
        self.open_space(); page.locator('[data-space-id="page1"]').click()
        page.wait_for_selector('#space-content textarea')
        page.get_by_label("Page text (Markdown)", exact=True).fill("Continued after deleting the original conversation.")
        page.locator("#space-save").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='space_save') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='space_save').args[0]"), "chat1")
        self.assertIsNone(page.evaluate("uiSpace.page1.chat_id"))
        page.get_by_text("Prepare a revision with APRIL", exact=True).click()
        page.locator("#space-instruction").fill("Continue the plan.")
        page.locator("#space-revise").click()
        page.wait_for_function("document.querySelector('#input').value.includes('Continue the plan')")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='space_revision_prompt').args[3]"), "chat1")
        self.assertEqual(page.evaluate("current"), "chat1")

    def test_late_item_cannot_cross_account_change(self):
        page = self.page; self.open_space(); page.evaluate("uiHoldActions.push('space_get')")
        page.locator('[data-space-id="page1"]').click()
        page.wait_for_function("!!uiPendingActions.space_get")
        page.evaluate("uiState.email='new@example.invalid';uiState.capabilities.account_scope='space-owner-b';refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='space-owner-b'")
        page.evaluate("uiPendingActions.space_get({value:{...uiSpace.page1,content:{body:'old account secret'}}})")
        page.wait_for_function("!uiPendingActions.space_get && !localBusy")
        self.assertFalse(page.locator("#space-dialog").evaluate("node=>node.open"))
        self.assertNotIn("old account secret", page.locator("#space-dialog").inner_text())
        self.assertEqual(page.locator("#space-title").input_value(), "")
