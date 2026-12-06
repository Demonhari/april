import json

from tests.test_ui_workspace import BrowserHarness


INTELLIGENCE_MOCK = r'''
window.testAssistantId = "a".repeat(32); window.testDeckId = "b".repeat(32);
window.uiAssistants = {[testAssistantId]: {id:testAssistantId,revision:1,updated:1,title:"Evidence <img src=x>",description:"Compare sources",instructions:"Use primary evidence.",knowledge:"Reviewed owner notes",recommended_tools:["web","github"]}};
window.uiDecks = {[testDeckId]: {id:testDeckId,revision:1,updated:1,title:"Biology <img src=x>",description:"Reviewed notes",count:2,due:2,reviewed:0,cards:[
  {id:"c".repeat(32),front:"What stores hereditary information?",back:"DNA <img src=x>",source:"My notes",due_now:true,progress:{revision:0,reviews:0,lapses:0,streak:0,due:0}},
  {id:"d".repeat(32),front:"What surrounds a cell?",back:"A cell membrane.",source:"",due_now:true,progress:{revision:0,reviews:0,lapses:0,streak:0,due:0}}
]}};
window.syncIntelligenceMock = () => {
 uiState.capabilities.assistants=Object.values(uiAssistants).map(({instructions,knowledge,...row})=>row);
 uiState.capabilities.study_decks=Object.values(uiDecks).map(({cards,...row})=>row);
};
window.syncIntelligenceMock();
const intelligenceBase=window.pywebview.api;
window.pywebview.api=new Proxy(intelligenceBase,{get:(target,name)=>{
 if(!["list_assistants","get_assistant","save_assistant","delete_assistant","composer_guidance","list_study_decks","get_study_deck","save_study_deck","delete_study_deck","review_study_card"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="list_assistants")return {value:{assistants:uiState.capabilities.assistants,templates:[{title:"Study coach",description:"Learn by recall",instructions:"Teach one concept at a time.",knowledge:"",recommended_tools:[]}],recommended_tools:["web","github","execution"]}};
  if(name==="get_assistant")return {value:structuredClone(uiAssistants[args[0]])};
  if(name==="save_assistant"){
   const [data,id,expected]=args,old=id?uiAssistants[id]:null;
   if(old&&old.revision!==expected)return {error:"This assistant changed. Reload."};
   const row={...data,id:id||"e".repeat(32),revision:old?old.revision+1:1,updated:2};uiAssistants[row.id]=row;window.syncIntelligenceMock();return {value:structuredClone(row)};
  }
  if(name==="delete_assistant"){delete uiAssistants[args[0]];window.syncIntelligenceMock();return {value:true};}
  if(name==="composer_guidance")return {value:{kind:"research",local_only:true,note:"Suggestions stay local. Review before sending.",suggestions:[{capability:"web",label:"Web search",ready:true,reason:"May help",action:"Review turn options"}],followups:["Compare the strongest evidence.","Check current primary sources."]}};
  if(name==="list_study_decks")return {value:uiState.capabilities.study_decks};
  if(name==="get_study_deck")return {value:structuredClone(uiDecks[args[0]])};
  if(name==="save_study_deck"){
   const [data,id,expected]=args,old=id?uiDecks[id]:null;
   const row={...data,id:id||"f".repeat(32),revision:old?old.revision+1:1,updated:2,count:data.cards.length,due:data.cards.length,reviewed:0,cards:data.cards.map((card,index)=>({...card,id:String(index).padStart(32,"0"),due_now:true,progress:{revision:0,reviews:0,lapses:0,streak:0,due:0}}))};
   uiDecks[row.id]=row;window.syncIntelligenceMock();return {value:structuredClone(row)};
  }
  if(name==="delete_study_deck"){delete uiDecks[args[0]];window.syncIntelligenceMock();return {value:true};}
  if(name==="review_study_card"){
   const [id,revision,cardId,progressRevision,grade]=args,deck=uiDecks[id],card=deck.cards.find(card=>card.id===cardId);
   if(deck.revision!==revision||card.progress.revision!==progressRevision)return {error:"Already graded."};
   card.progress={...card.progress,revision:progressRevision+1,reviews:card.progress.reviews+1,due:Date.now()/1000+86400,last_grade:grade};card.due_now=false;deck.due--;deck.reviewed++;window.syncIntelligenceMock();return {value:{card_id:cardId,progress:structuredClone(card.progress),self_graded:true}};
  }
 };
}});
'''


class IntelligenceBrowserTests(BrowserHarness):
    EXTRA_MOCK = INTELLIGENCE_MOCK

    def open_assistant(self):
        self.page.locator("#assistants-open").click()
        self.page.wait_for_function("document.getElementById('assistant-template').options.length>1")
        self.page.locator("#assistant-list button").first.click()
        self.page.wait_for_function("document.getElementById('assistant-name').value.startsWith('Evidence')")

    def open_deck(self):
        self.page.locator("#study-open").click()
        self.page.locator("#study-list button").first.click()
        self.page.wait_for_function("document.getElementById('study-front').textContent.includes('hereditary')")

    def test_assistant_edit_save_and_explicit_per_turn_selection(self):
        self.open_assistant()
        self.assertEqual(self.page.locator("#assistant-list img").count(), 0)
        self.assertIsNone(self.page.evaluate("aprilIntelligenceOptions().assistant"))
        self.page.locator("#assistant-knowledge").fill("Updated reviewed notes")
        self.assertTrue(self.page.locator("#assistant-use").is_disabled())
        self.page.locator("#assistant-save").click()
        self.page.wait_for_function("document.getElementById('assistant-status').textContent.includes('Saved revision 2') && !localBusy")
        self.assertIsNone(self.page.evaluate("aprilIntelligenceOptions().assistant"))
        self.page.locator("#assistant-use").click()
        self.assertEqual(self.page.evaluate("genOptions().assistant"), {"id":"a"*32,"revision":2})
        self.assertFalse(self.page.locator("#web").is_checked())
        self.assertFalse(self.page.locator("#tool-execute").is_checked())
        self.assertEqual(self.page.locator("#connector").input_value(), "")
        self.page.evaluate("resetTurnTools()")
        self.assertEqual(self.page.evaluate("aprilIntelligenceOptions()"), {"assistant":None,"study":False})

    def test_template_creates_saved_assistant_without_selecting_tools(self):
        self.page.locator("#assistants-open").click()
        self.page.wait_for_function("document.getElementById('assistant-template').options.length>1")
        self.page.locator("#assistant-template").select_option("0")
        self.assertEqual(self.page.locator("#assistant-name").input_value(), "Study coach")
        self.page.locator("#assistant-save").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='save_assistant') && !localBusy")
        self.assertIsNone(self.page.evaluate("aprilIntelligenceOptions().assistant"))
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='save_assistant').args.slice(1)"), [None,None])
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>['send','enable_execution','enable_browser'].includes(c.name))"))

    def test_suggestions_are_on_demand_and_followup_only_prepares_draft(self):
        self.page.locator("#input").fill("Compare sources")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='composer_guidance')"))
        self.page.locator("#intelligence-suggest").click()
        self.page.wait_for_function("document.querySelectorAll('[data-followup]').length===2")
        self.page.locator("[data-followup]").first.click()
        self.assertEqual(self.page.locator("#input").input_value(), "Compare sources\n\nCompare the strongest evidence.")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='send')"))
        self.assertFalse(self.page.locator("#web").is_checked())
        self.page.locator("#intelligence-suggest").click()
        self.page.get_by_role("button", name="Web search · Review turn options", exact=True).click()
        self.assertTrue(self.page.locator("#turn-options-dialog").evaluate("node=>node.open"))
        self.assertFalse(self.page.locator("#web").is_checked())

    def test_study_reveal_then_manual_grade_persists_progress(self):
        self.open_deck()
        self.assertTrue(self.page.locator("#study-back").is_hidden())
        self.assertTrue(self.page.locator("#study-grades").is_hidden())
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='review_study_card')"))
        self.page.locator("#study-reveal").click()
        self.assertIn("DNA <img", self.page.locator("#study-back").inner_text())
        self.assertEqual(self.page.locator("#study-back img").count(), 0)
        self.page.locator("#study-grade-good").click()
        self.page.wait_for_function("document.getElementById('study-front').textContent.includes('surrounds') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='review_study_card').args"), ["b"*32,1,"c"*32,0,"good"])
        self.assertIn("1 due", self.page.locator("#study-info").inner_text())
        self.assertTrue(self.page.locator("#study-back").is_hidden())

    def test_json_import_requires_review_and_manual_save(self):
        self.page.locator("#study-open").click()
        self.page.locator("#study-new").click()
        self.page.locator("#study-name").fill("My reviewed cards")
        self.page.get_by_text("Import reviewed card JSON", exact=True).click()
        self.page.locator("#study-json").fill(json.dumps([{"front":"Question <script>","back":"Answer","source":"Source note"}]))
        self.page.locator("#study-import-json").click()
        self.assertEqual(self.page.locator("[data-card-field=front]").input_value(), "Question <script>")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='save_study_deck')"))
        self.assertEqual(self.page.locator("#study-editor-cards script").count(), 0)
        self.page.locator("#study-save").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='save_study_deck') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='save_study_deck').args[0].cards"), [{"front":"Question <script>","back":"Answer","source":"Source note"}])

    def test_account_switch_clears_private_editors_selections_and_late_load(self):
        self.open_assistant()
        self.page.locator("#assistant-use").click()
        self.page.evaluate("document.getElementById('study-mode').checked=true;uiHoldActions.push('get_study_deck')")
        self.page.locator("#study-open").click()
        self.page.locator("#study-list button").first.click()
        self.page.wait_for_function("!!uiPendingActions.get_study_deck")
        self.page.evaluate("uiState.capabilities.account_scope='other';uiState.email='other@example.invalid';uiAssistants={};uiDecks={};window.syncIntelligenceMock();refreshState();")
        self.page.wait_for_function("state.capabilities.account_scope==='other'")
        self.page.evaluate("uiPendingActions.get_study_deck({value:{id:testDeckId,title:'Previous secret',revision:1,cards:[],count:0,due:0,reviewed:0}})")
        self.page.wait_for_function("!uiPendingActions.get_study_deck")
        self.assertEqual(self.page.evaluate("aprilIntelligenceOptions()"), {"assistant":None,"study":False})
        self.assertEqual(self.page.locator("#assistant-knowledge").input_value(), "")
        self.assertEqual(self.page.locator("#study-front").inner_text(), "")
        self.assertFalse(self.page.locator("#study-dialog").evaluate("node=>node.open"))

    def test_late_profile_save_preserves_newer_editor_changes(self):
        self.open_assistant()
        self.page.evaluate("uiHoldActions.push('save_assistant')")
        self.page.locator("#assistant-instructions").fill("First edit")
        self.page.locator("#assistant-save").click()
        self.page.wait_for_function("!!uiPendingActions.save_assistant")
        self.page.locator("#assistant-instructions").fill("Newer edit while saving")
        self.page.evaluate("uiPendingActions.save_assistant({value:{...uiAssistants[testAssistantId],instructions:'First edit',revision:2}})")
        self.page.wait_for_function("!localBusy")
        self.assertEqual(self.page.locator("#assistant-instructions").input_value(), "Newer edit while saving")
        self.assertTrue(self.page.locator("#assistant-use").is_disabled())
        self.assertIn("Unsaved", self.page.locator("#assistant-status").inner_text())

    def test_failed_save_cannot_select_unsaved_profile_edits(self):
        self.open_assistant()
        self.page.evaluate("uiHoldActions.push('save_assistant')")
        self.page.locator("#assistant-instructions").fill("Unsaved instructions")
        self.page.locator("#assistant-save").click()
        self.page.wait_for_function("!!uiPendingActions.save_assistant")
        self.page.evaluate("uiPendingActions.save_assistant({error:'This assistant changed. Reload.'})")
        self.page.wait_for_function("!localBusy")
        self.page.evaluate("document.dispatchEvent(new Event('april:state'))")
        self.assertTrue(self.page.locator("#assistant-use").is_disabled())
        self.assertIsNone(self.page.evaluate("aprilIntelligenceOptions().assistant"))

    def test_late_deck_load_cannot_overwrite_new_deck_editor(self):
        self.page.evaluate("uiHoldActions.push('get_study_deck')")
        self.page.locator("#study-open").click()
        self.page.locator("#study-list button").first.click()
        self.page.wait_for_function("!!uiPendingActions.get_study_deck")
        self.page.locator("#study-new").click()
        self.page.locator("#study-name").fill("New independent deck")
        self.page.evaluate("uiPendingActions.get_study_deck({value:structuredClone(uiDecks[testDeckId])})")
        self.page.wait_for_function("!uiPendingActions.get_study_deck")
        self.assertFalse(self.page.locator("#study-editor").is_hidden())
        self.assertEqual(self.page.locator("#study-name").input_value(), "New independent deck")

    def test_changed_profile_never_silently_selects_newer_revision(self):
        self.open_assistant()
        self.page.locator("#assistant-use").click()
        self.page.evaluate("uiAssistants[testAssistantId].revision=2;window.syncIntelligenceMock();refreshState();")
        self.page.wait_for_function("document.getElementById('assistant-turn-note').textContent.includes('changed')")
        self.assertEqual(self.page.evaluate("genOptions().assistant.revision"), 1)
        self.assertFalse(self.page.locator("#tool-execute").is_checked())

