from tests.test_ui_workspace import BrowserHarness


EXPERIENCE_MOCK = r'''
const datasetId="a".repeat(32);
const experienceBase=window.pywebview.api;
window.pywebview.api=new Proxy(experienceBase,{get:(target,name)=>{
 if(!["choose_dataset","close_dataset","query_dataset","export_dataset_result","choose_video","attach_video_frames","discard_video_review","configure_quick_access","quick_chat"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="choose_dataset") { const row={id:datasetId,name:"sales<img src=x>.csv",sha256:"b".repeat(64),row_count:5000,bytes:80000,columns:["region","amount"],sheet:"",note:"Complete snapshot."}; uiState.capabilities.datasets=[row];return {value:row}; }
  if(name==="close_dataset"){uiState.capabilities.datasets=[];return {value:true};}
  if(name==="query_dataset")return {value:{dataset:uiState.capabilities.datasets[0],operation:"profile",matched_rows:5000,total_rows:5000,coverage:"All matching rows are included.",columns:[{name:"amount",numeric_count:5000,sum:12502500,mean:2500.5}]}};
  if(name==="export_dataset_result")return {value:{saved:true,name:"april-analysis.json"}};
  if(name==="choose_video")return {value:{id:"review",name:"clip.mp4",duration:10,sha256:"c".repeat(64),note:"Audio and unsampled events are excluded.",frames:[{time:2.1,requested_time:2.5,image_url:"data:image/png;base64,iVBORw0KGgo="},{time:7.1,requested_time:7.5,image_url:"data:image/png;base64,iVBORw0KGgo="}]}};
  if(name==="attach_video_frames"){uiState.pending_files=[{name:"clip manifest",size:100},{name:"frame",size:200}];return {value:{attached:1}};}
  if(name==="configure_quick_access"){uiState.capabilities.quick_access={available:true,enabled:args[0]};return {value:uiState.capabilities.quick_access};}
  if(name==="quick_chat")return {value:"quick-chat"};
  return {value:true};
 };
}});
'''


class ExperienceBrowserTests(BrowserHarness):
    EXTRA_MOCK = EXPERIENCE_MOCK

    def open_dataset(self):
        self.page.locator("#dataset-open").click()
        self.page.locator("#dataset-choose").click()
        self.page.wait_for_function("document.getElementById('dataset-coverage').textContent.includes('5,000') && !localBusy")

    def test_command_palette_finds_and_opens_a_real_workflow(self):
        self.page.locator("#command-open").click()
        self.page.locator("#command-query").fill("data analysis")
        self.page.locator("#command-query").press("Enter")
        self.assertTrue(self.page.locator("#dataset-dialog").evaluate("node=>node.open"))

    def test_dataset_full_results_safe_text_and_per_turn_selection(self):
        self.open_dataset()
        self.assertIn("12502500", self.page.locator("#dataset-output").inner_text())
        self.assertEqual(self.page.locator("#dataset-list img").count(), 0)
        self.assertEqual(self.page.evaluate("aprilSelectedDatasets()"), ["a"*32])
        self.page.locator("#dataset-export").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='export_dataset_result') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='export_dataset_result').args[0]"), "a"*32)
        self.page.evaluate("document.getElementById('dataset-dialog').close();resetTurnTools();")
        self.assertEqual(self.page.evaluate("aprilSelectedDatasets()"), [])

    def test_account_switch_removes_datasets_results_and_selections(self):
        self.open_dataset()
        self.page.evaluate("uiState.capabilities.account_scope='other';uiState.email='other@example.invalid';uiState.capabilities.datasets=[];refreshState();")
        self.page.wait_for_function("state.capabilities.account_scope==='other'")
        self.assertEqual(self.page.locator("#dataset-output").inner_text(), "")
        self.assertEqual(self.page.evaluate("aprilSelectedDatasets()"), [])

    def test_video_preview_is_explicit_and_attaches_only_checked_frames(self):
        self.page.locator("#video-review-open").click()
        self.page.locator("#video-choose").click()
        self.page.wait_for_function("document.getElementById('video-review-info').textContent.includes('unsampled') && !localBusy")
        self.assertEqual(self.page.locator("#video-review-frames img").count(), 2)
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='send')"))
        self.page.locator("#video-review-frames input").first.uncheck()
        self.page.locator("#video-attach").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='attach_video_frames') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='attach_video_frames').args"), ["review",[1]])
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='send')"))

    def test_quick_chat_uses_isolated_native_turn_and_preserves_main_composer(self):
        self.page.evaluate("""() => {
            document.getElementById('tool-execute').checked=true;
            document.getElementById('input').value='My main draft';
            uiState.pending_files=[{name:'main-notes.txt',size:20}];
            uiState.pending_workspace={name:'Main folder',count:1,limited:false};
            window.dispatchEvent(new CustomEvent('april:quick-chat'));
        }""")
        self.page.locator("#quick-text").fill("Explain the result")
        self.page.locator("#quick-send").click()
        self.page.wait_for_function("current==='quick-chat' && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='quick_chat').args"), ["Explain the result", "model1"])
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>['send','new_chat','remove_file','clear_workspace'].includes(c.name))"))
        self.assertEqual(self.page.locator("#input").input_value(), "My main draft")
        self.assertEqual(self.page.evaluate("state.pending_files[0].name"), "main-notes.txt")
        self.assertEqual(self.page.evaluate("state.pending_workspace.name"), "Main folder")

    def test_quick_chat_failure_and_late_completion_keep_current_quick_draft(self):
        self.page.evaluate("uiHoldActions.push('quick_chat');window.dispatchEvent(new CustomEvent('april:quick-chat'));")
        self.page.locator("#quick-text").fill("First question")
        self.page.locator("#quick-send").click()
        self.page.wait_for_function("!!uiPendingActions.quick_chat")
        self.page.evaluate("uiPendingActions.quick_chat({error:'The model is unavailable.'})")
        self.page.wait_for_function("!localBusy")
        self.assertEqual(self.page.locator("#quick-text").input_value(), "First question")
        self.assertIn("unavailable", self.page.locator("#quick-status").inner_text())
        self.page.locator("#quick-send").click()
        self.page.wait_for_function("!!uiPendingActions.quick_chat")
        self.page.locator("#quick-dialog .dialog-head button").click()
        self.page.evaluate("window.dispatchEvent(new CustomEvent('april:quick-chat'))")
        self.page.locator("#quick-text").fill("Newer question")
        self.page.evaluate("uiPendingActions.quick_chat({value:'old-quick-chat'})")
        self.page.wait_for_function("!localBusy")
        self.assertTrue(self.page.locator("#quick-dialog").evaluate("node=>node.open"))
        self.assertEqual(self.page.locator("#quick-text").input_value(), "Newer question")
        self.assertEqual(self.page.evaluate("current"), "chat1")

    def test_quick_chat_late_success_cannot_select_a_previous_accounts_chat(self):
        self.page.evaluate("uiHoldActions.push('quick_chat');window.dispatchEvent(new CustomEvent('april:quick-chat'));")
        self.page.locator("#quick-text").fill("Previous account question")
        self.page.locator("#quick-send").click()
        self.page.wait_for_function("!!uiPendingActions.quick_chat")
        self.page.evaluate("uiState.capabilities.account_scope='other';uiState.email='other@example.invalid';refreshState();")
        self.page.wait_for_function("state.capabilities.account_scope==='other'")
        self.page.evaluate("uiPendingActions.quick_chat({value:'old-account-chat'})")
        self.page.wait_for_function("!localBusy")
        self.assertNotEqual(self.page.evaluate("current"), "old-account-chat")
        self.assertEqual(self.page.locator("#quick-text").input_value(), "")
        self.assertFalse(self.page.locator("#quick-dialog").evaluate("node=>node.open"))

    def test_late_video_selection_after_close_is_discarded_by_exact_review_id(self):
        self.page.evaluate("uiHoldActions.push('choose_video')")
        self.page.locator("#video-review-open").click()
        self.page.locator("#video-choose").click()
        self.page.wait_for_function("uiPendingActions.choose_video !== undefined")
        self.page.locator("#video-review-dialog .dialog-head button").click()
        self.page.wait_for_function("!document.getElementById('video-review-dialog').open")
        self.page.evaluate("""uiPendingActions.choose_video({value:{id:'late-review',name:'late.mp4',duration:10,sha256:'d'.repeat(64),note:'Frames only.',frames:[]}})""")
        self.page.wait_for_function("uiCalls.some(c=>c.name==='discard_video_review' && c.args[0]==='late-review') && !localBusy")
        self.assertEqual(self.page.locator("#video-review-frames img").count(), 0)
        self.assertTrue(self.page.locator("#video-attach").is_disabled())
        self.assertFalse(self.page.evaluate("document.getElementById('video-review-dialog').open"))

    def test_delayed_old_review_discard_does_not_clear_new_review(self):
        self.page.locator("#video-review-open").click()
        self.page.locator("#video-choose").click()
        self.page.wait_for_function("document.getElementById('video-review-frames').children.length===2 && !localBusy")
        self.page.evaluate("uiHoldActions.push('discard_video_review')")
        self.page.locator("#video-review-dialog .dialog-head button").click()
        self.page.wait_for_function("uiPendingActions.discard_video_review !== undefined")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='discard_video_review').args"), ["review"])
        self.page.evaluate("""() => {
          const base=window.pywebview.api;
          window.pywebview.api=new Proxy(base,{get:(target,name)=>name==='choose_video'?async(...args)=>{
            const value=await target[name](...args);value.value.id='new-review';return value;
          }:target[name]});
        }""")
        self.page.locator("#video-review-open").click()
        self.page.locator("#video-choose").click()
        self.page.wait_for_function("document.getElementById('video-review-frames').children.length===2 && !localBusy")
        self.page.evaluate("uiPendingActions.discard_video_review({value:false})")
        self.assertEqual(self.page.locator("#video-review-frames img").count(), 2)
        self.page.locator("#video-attach").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='attach_video_frames') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='attach_video_frames').args"), ["new-review", [0,1]])
