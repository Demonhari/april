"""Composed UI tests for explicit real-time audio setup and lifecycle controls."""
from tests.test_ui_workspace import BrowserHarness

MOCK = r'''
uiState.capabilities.realtime_voice={available:true,connected:false,active:false,state:"idle",model:"gpt-realtime-2.1"};
const originalRealtimeApi=window.pywebview.api;
window.pywebview.api=new Proxy(originalRealtimeApi,{get:(target,name)=>{
 if(!["connect_realtime_voice","disconnect_realtime_voice","start_realtime_voice","mute_realtime_voice","end_realtime_voice","submit_realtime_turn","review_realtime_transcript","review_realtime_task","prepare_realtime_task","run_realtime_task","realtime_task_result","save_realtime_transcript","submit_realtime_visual"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});const value=uiState.capabilities.realtime_voice;
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="connect_realtime_voice")value.connected=true;
  if(name==="start_realtime_voice")Object.assign(value,{active:true,state:"listening",voice:args[0],limit_minutes:args[1],turn_style:args[4]||"balanced",seconds:2,caption:"<img src=x onerror=alert(1)> spoken reply"});
  if(name==="submit_realtime_turn")Object.assign(value,{state:"responding",can_submit_turn:false,manual_input_ms:0});
  if(name==="start_realtime_voice"&&args[2])Object.assign(value,{chat_id:args[2],transcript_enabled:args[3].transcript,transcript:[]});
  if(name==="review_realtime_task")Object.assign(value,{active:false,state:"ended",caption:""});
  if(["review_realtime_transcript","review_realtime_task"].includes(name))return {value:{id:"review1",chat_id:value.chat_id,rows:structuredClone(value.transcript),note:"Review these recognition captions."}};
  if(name==="prepare_realtime_task")return {value:{chat_id:args[2],draft:args[3]||value.transcript[args[1]].text,sent:false,grants_changed:false}};
  if(name==="run_realtime_task"){
   value.task={id:"voice-task1",chat_id:args[2],status:"running",message_id:23,run_id:null,activity:"Reviewing selected tools",result_available:false};
   uiState.busy=true;uiState.running_tasks=[{id:"native-task1",chat_id:args[2],activity:"Reviewing selected tools",resources:[]}];
   uiState.messages.push({id:22,role:"user",body:args[3],status:"complete",attachments:[]},{id:23,role:"assistant",body:"",status:"streaming",attachments:[]});
   return {value:{...value.task,started:true,audio_active:false,grants_changed:false}};
  }
  if(name==="realtime_task_result")return {value:{...value.task,text:window.uiVoiceTaskText||"Saved task result",complete:value.task.status==="complete"||value.task.status==="awaiting_review",truncated:false}};
  if(name==="save_realtime_transcript"){value.transcript_saved=true;return {value:{chat_id:value.chat_id,messages:value.transcript.length}};}
  if(name==="submit_realtime_visual")return {value:{images:args[2].length,submitted:true}};
  if(name==="mute_realtime_voice")value.muted=args[0];
  if(name==="disconnect_realtime_voice")value.connected=false;
  if(["end_realtime_voice","disconnect_realtime_voice"].includes(name))Object.assign(value,{active:false,state:"ended",caption:""});
  return {value:true};
 };
}});
'''


class RealtimeVoiceUITests(BrowserHarness):
    EXTRA_MOCK = MOCK

    def test_live_switch_clears_context_and_does_not_start_automatically(self):
        page = self.page
        page.locator("#voice-open").click()
        page.locator("#realtime-connect").click()
        page.wait_for_function("!localBusy")
        page.locator("#realtime-linked").check()
        page.locator("#realtime-engine").select_option("live")
        self.assertFalse(page.locator("#realtime-linked").is_checked())
        self.assertTrue(page.locator("#realtime-linked").is_disabled())
        self.assertTrue(page.locator("#realtime-turn-style").is_disabled())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='start_realtime_voice')"))
        page.locator("#realtime-voice").select_option("gleam", timeout=4000)
        page.locator("#realtime-start").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='start_realtime_voice') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='start_realtime_voice').args"),
                         ["gleam", 15, None, None, "balanced", "live"])

    def test_linked_live_needs_new_context_choices_and_never_carries_an_app_grant(self):
        page=self.page
        page.locator("#voice-open").click()
        page.locator("#realtime-connect").click()
        page.wait_for_function("!localBusy")
        page.locator("#realtime-linked").check()
        page.locator("#realtime-history").check()
        page.locator("#realtime-connector").select_option("github")
        page.locator("#realtime-engine").select_option("live_linked")
        self.assertFalse(page.locator("#realtime-history").is_checked())
        self.assertTrue(page.locator("#realtime-connector").is_disabled())
        page.locator("#realtime-memory").check()
        page.locator("#realtime-transcript-enabled").check()
        page.locator("#realtime-start").click()
        page.wait_for_function("!localBusy && uiState.capabilities.realtime_voice.active")
        args=page.evaluate("uiCalls.find(c=>c.name==='start_realtime_voice').args")
        self.assertTrue(args[2])
        self.assertEqual(args[3],dict(history=False,memory=True,transcript=True,connector="",read_policy="each_read"))
        self.assertEqual(args[4:],["balanced","live_linked"])
        self.assertTrue(page.locator("#realtime-visual-panel").is_hidden())

    def test_session_read_grant_requires_linked_selected_apps_and_resets_on_account_change(self):
        page=self.page
        page.locator("#voice-open").click();page.locator("#realtime-connect").click()
        page.wait_for_function("!localBusy")
        page.locator("#realtime-linked").check()
        self.assertTrue(page.locator("#realtime-session-reads").is_disabled())
        page.locator("#realtime-connector").select_option("github")
        self.assertFalse(page.locator("#realtime-session-reads").is_checked())
        page.locator("#realtime-session-reads").check()
        page.locator("#realtime-start").click()
        page.wait_for_function("!localBusy && uiState.capabilities.realtime_voice.active")
        scope=page.evaluate("uiCalls.find(c=>c.name==='start_realtime_voice').args[3]")
        self.assertEqual(scope["read_policy"],"session")
        self.assertEqual(scope["connector"],"github")
        self.assertFalse(scope["history"])
        self.assertFalse(scope["memory"])
        self.assertTrue(page.locator("#realtime-session-reads").is_disabled())
        page.evaluate("() => {uiState.email='new@example.invalid';uiState.capabilities.realtime_voice={available:true,connected:false,active:false,state:'idle'};return refreshState();}")
        self.assertFalse(page.locator("#realtime-session-reads").is_checked())

    def test_manual_turn_choice_submission_and_observation_are_explicit(self):
        page = self.page
        page.locator("#voice-open").click(); page.locator("#realtime-connect").click()
        page.wait_for_function("!localBusy && !document.getElementById('realtime-start').disabled")
        page.locator("#realtime-turn-style").select_option("manual")
        self.assertIn("Audio is transmitted while listening", page.locator("#realtime-turn-note").inner_text())
        page.locator("#realtime-start").click()
        page.wait_for_function("!localBusy && !document.getElementById('realtime-banner').hidden")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='start_realtime_voice').args"), ["marin", 15, None, None, "manual"])
        self.assertTrue(page.locator("#realtime-turn-style").is_disabled())
        self.assertFalse(page.locator("#realtime-send-turn").is_hidden())
        self.assertTrue(page.locator("#realtime-send-turn").is_disabled())
        page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice,{manual_input_ms:3200,can_submit_turn:true,timing:{samples:2,latest_first_audio_ms:720,median_first_audio_ms:810,measurement:'send_to_first_audio'}});return refreshState();}")
        self.assertIn("3.2s", page.locator("#realtime-turn-note").inner_text())
        self.assertIn("720 ms", page.locator("#realtime-timing").inner_text())
        self.assertIn("excludes speaker playback delay", page.locator("#realtime-timing").inner_text())
        page.locator("#realtime-send-turn").click()
        page.wait_for_function("document.getElementById('realtime-send-turn').disabled")
        self.assertEqual(page.evaluate("uiCalls.filter(c=>c.name==='submit_realtime_turn').length"), 1)
        page.evaluate("() => {uiState.email='new@example.invalid';uiState.capabilities.realtime_voice={available:true,connected:false,active:false,state:'idle'};return refreshState();}")
        self.assertEqual(page.locator("#realtime-turn-style").input_value(), "balanced")
        self.assertTrue(page.locator("#realtime-send-turn").is_hidden())
        self.assertEqual(page.locator("#realtime-timing").inner_text(), "")

    def test_setup_does_not_open_microphone_and_explicit_controls_use_native_calls(self):
        page = self.page
        page.locator("#voice-open").click()
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name.includes('realtime_voice'))"))
        self.assertTrue(page.locator("#realtime-start").is_disabled())
        page.locator("#realtime-connect").click()
        page.wait_for_function("!localBusy && !document.getElementById('realtime-start').disabled")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='start_realtime_voice')"))
        page.locator("#realtime-voice").select_option("cedar")
        page.locator("#realtime-minutes").select_option("5")
        page.locator("#realtime-start").click()
        page.wait_for_function("!localBusy && !document.getElementById('realtime-banner').hidden")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='start_realtime_voice').args"), ["cedar", 5])
        self.assertTrue(page.locator("#voice-start").is_disabled())
        self.assertEqual(page.locator("#realtime-caption img").count(), 0)
        page.locator("#realtime-mute").click()
        page.wait_for_function("document.getElementById('realtime-mute').textContent==='Unmute microphone'")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='mute_realtime_voice').args"), [True])
        page.locator("#realtime-end").click()
        page.wait_for_function("!localBusy && document.getElementById('realtime-banner').hidden")
        self.assertEqual(page.locator("#realtime-caption").text_content(), "")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='start_voice')"))

    def test_account_change_clears_controls_and_ephemeral_caption(self):
        page = self.page
        page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice,{active:true,connected:true,state:'listening',caption:'Private old-account caption'});return refreshState();}")
        self.assertFalse(page.locator("#realtime-banner").is_hidden())
        page.evaluate("() => {uiState.email='new@example.invalid';uiState.capabilities.realtime_voice={available:true,connected:false,active:false,state:'idle'};return refreshState();}")
        self.assertTrue(page.locator("#realtime-banner").is_hidden())
        self.assertEqual(page.locator("#realtime-caption").text_content(), "")
        self.assertEqual(page.locator("#realtime-voice").input_value(), "marin")

    def test_mute_and_banner_end_remain_available_while_another_chat_works(self):
        page = self.page
        page.evaluate("() => {uiState.busy=true;Object.assign(uiState.capabilities.realtime_voice,{active:true,connected:true,state:'listening',muted:false});return refreshState();}")
        page.locator("#voice-open").click()
        page.locator("#realtime-mute").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='mute_realtime_voice')")
        page.locator('[data-close="voice-dialog"]').click()
        page.locator("#realtime-banner button").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='end_realtime_voice')")
        self.assertFalse(page.evaluate("uiState.capabilities.realtime_voice.active"))

    def test_linked_scope_requires_explicit_independent_selections(self):
        page = self.page
        page.locator("#voice-open").click()
        page.locator("#realtime-connect").click()
        page.wait_for_function("!localBusy")
        self.assertFalse(page.locator("#realtime-linked").is_checked())
        page.locator("#realtime-linked").check()
        self.assertFalse(page.locator("#realtime-history").is_checked())
        self.assertFalse(page.locator("#realtime-memory").is_checked())
        page.locator("#realtime-history").check()
        page.locator("#realtime-transcript-enabled").check()
        page.locator("#realtime-connector").select_option("github")
        page.locator("#realtime-start").click()
        page.wait_for_function("!localBusy && uiState.capabilities.realtime_voice.active")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='start_realtime_voice').args"),
            ["marin", 15, "chat1", {"history": True, "memory": False, "transcript": True, "connector": "github", "read_policy": "each_read"}])
        self.assertTrue(page.locator("#realtime-history").is_disabled())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='start_voice')"))

    def test_caption_review_is_plain_text_and_saves_only_a_sealed_review(self):
        page = self.page
        page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice,{connected:true,active:false,state:'ended',chat_id:'chat1',transcript_enabled:true,transcript:[{role:'user',text:'<img src=x onerror=alert(1)> speech',status:'complete'},{role:'assistant',text:'Partial answer',status:'stopped'}]});return refreshState();}")
        page.locator("#voice-open").click()
        self.assertEqual(page.locator("#realtime-transcript img").count(), 0)
        page.locator("#realtime-review").click()
        page.wait_for_function("!document.getElementById('realtime-save').disabled")
        self.assertEqual(page.locator("#realtime-reviewed-transcript img").count(), 0)
        self.assertIn("stopped", page.locator("#realtime-reviewed-transcript").inner_text())
        page.locator("#realtime-save").click()
        page.wait_for_function("uiState.capabilities.realtime_voice.transcript_saved")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='save_realtime_transcript').args"), ["review1"])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))

    def test_visual_input_sends_only_explicitly_checked_native_candidates(self):
        page = self.page
        page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice,{connected:true,active:true,state:'listening',chat_id:'chat1',visual_candidates:[{index:0,name:'screen.png',kind:'image'},{index:2,name:'clip.mp4 · 4s',kind:'video frame'}]});return refreshState();}")
        page.locator("#voice-open").click()
        page.locator("#realtime-visual-panel summary").click()
        self.assertEqual(page.locator("#realtime-visual-files input:checked").count(), 0)
        page.locator('#realtime-visual-files input[value="2"]').check()
        page.locator("#realtime-visual-question").fill("What changed at this timestamp?")
        page.locator("#realtime-visual-send").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='submit_realtime_visual')")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='submit_realtime_visual').args"),
            ["chat1", "What changed at this timestamp?", [2]])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='capture_screen'||c.name==='choose_video')"))

    def test_live_spoken_request_hands_off_edited_text_with_current_turn_tools_and_returns_saved_result(self):
        page = self.page
        page.locator("#input").fill("Keep this separate composer draft")
        page.evaluate("() => {uiState.capabilities.browser=true;Object.assign(uiState.capabilities.realtime_voice,{connected:true,active:true,state:'listening',chat_id:'chat1',transcript_enabled:true,transcript:[{role:'user',text:'Older spoken request',status:'complete'},{role:'user',text:'Check the selected website',status:'complete'}]});return refreshState();}")
        page.locator("#voice-open").click()
        page.locator("#realtime-handoff").click()
        page.wait_for_function("document.getElementById('realtime-review-panel').hidden===false && !localBusy")
        self.assertFalse(page.evaluate("uiState.capabilities.realtime_voice.active"))
        self.assertEqual(page.locator("#realtime-task-text").input_value(), "Check the selected website")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='run_realtime_task')"))
        page.locator("#realtime-task-text").fill("Check only the homepage heading")
        page.locator("#realtime-task-tools").click()
        page.locator("#tool-browser").check()
        page.locator('[data-close="turn-options-dialog"]').click()
        page.locator("#realtime-task-run").click()
        page.wait_for_function("uiState.capabilities.realtime_voice.task?.status==='running' && !localBusy")
        args = page.evaluate("uiCalls.find(c=>c.name==='run_realtime_task').args")
        self.assertEqual(args[:5], ["review1", 1, "chat1", "Check only the homepage heading", "model1"])
        self.assertTrue(args[5]["browser"])
        self.assertEqual(args[5]["connector"], "")
        self.assertFalse(args[5]["execute"])
        self.assertEqual(page.locator("#input").input_value(), "Keep this separate composer draft")
        self.assertFalse(page.locator("#tool-browser").is_checked())
        self.assertIn("Working", page.locator("#realtime-task-status").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='speak_text')"))
        page.evaluate("() => {uiState.busy=false;uiState.running_tasks=[];Object.assign(uiState.capabilities.realtime_voice.task,{status:'awaiting_review',activity:'',result_available:true});uiState.messages[1].status='complete';window.uiVoiceTaskText='<img src=x onerror=alert(1)> Exact saved result';return refreshState();}")
        page.locator("#realtime-task-result").click()
        page.wait_for_function("!document.getElementById('realtime-task-result-panel').hidden && !localBusy")
        self.assertIn("Needs review", page.locator("#realtime-task-status").inner_text())
        self.assertEqual(page.locator("#realtime-task-result-text img").count(), 0)
        self.assertEqual(page.locator("#realtime-task-result-text").inner_text(), "<img src=x onerror=alert(1)> Exact saved result")
        page.locator("#realtime-task-speak").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='speak_text')")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='speak_text').args"), ["<img src=x onerror=alert(1)> Exact saved result"])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='start_realtime_voice'||c.name==='send')"))

    def test_preparing_a_spoken_draft_keeps_reviewed_edits_and_requires_separate_send(self):
        page = self.page
        page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice,{connected:true,state:'ended',chat_id:'chat1',transcript_enabled:true,transcript:[{role:'user',text:'Speech recognition wording',status:'complete'}]});return refreshState();}")
        page.locator("#voice-open").click(); page.locator("#realtime-review").click()
        page.wait_for_function("!document.getElementById('realtime-task-prepare').disabled")
        page.locator("#realtime-task-text").fill("Corrected reviewed wording")
        page.locator("#realtime-task-prepare").click()
        page.wait_for_function("document.getElementById('input').value==='Corrected reviewed wording' && !localBusy")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='run_realtime_task')"))
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='prepare_realtime_task').args"), ["review1", 0, "chat1", "Corrected reviewed wording"])

    def test_closing_and_reopening_voice_discards_a_late_caption_review(self):
        page = self.page
        page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice,{connected:true,state:'ended',chat_id:'chat1',transcript_enabled:true,transcript:[{role:'user',text:'Private caption',status:'complete'}]});return refreshState();}")
        page.locator("#voice-open").click()
        page.evaluate("uiHoldActions=['review_realtime_transcript']")
        page.locator("#realtime-review").click(); page.wait_for_function("!!uiPendingActions.review_realtime_transcript")
        page.locator('[data-close="voice-dialog"]').click()
        page.evaluate("document.getElementById('voice-dialog').showModal()")
        page.evaluate("uiPendingActions.review_realtime_transcript({value:{id:'old',chat_id:'chat1',rows:[{role:'user',text:'Private late caption',status:'complete'}]}})")
        page.wait_for_function("!localBusy")
        self.assertTrue(page.locator("#realtime-review-panel").is_hidden())
        self.assertEqual(page.locator("#realtime-task-text").input_value(), "")

    def test_queued_old_close_event_does_not_clear_a_reopened_caption_review(self):
        page = self.page
        page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice,{connected:true,state:'ended',chat_id:'chat1',transcript_enabled:true,transcript:[{role:'user',text:'Current reviewed caption',status:'complete'}]});return refreshState();}")
        page.locator("#voice-open").click(); page.locator("#realtime-review").click()
        page.wait_for_function("!document.getElementById('realtime-task-run').disabled")
        page.locator('[data-close="voice-dialog"]').click()
        page.locator("#voice-open").click(); page.locator("#realtime-review").click()
        page.wait_for_function("!document.getElementById('realtime-task-run').disabled")
        page.locator("#realtime-task-text").fill("Keep this newly reviewed wording")
        # HTML dialog close notifications can be delivered after showModal().
        # Reproduce that ordering explicitly without delaying the native result.
        page.evaluate("document.getElementById('voice-dialog').dispatchEvent(new Event('close'))")
        self.assertFalse(page.locator("#realtime-review-panel").is_hidden())
        self.assertEqual(page.locator("#realtime-task-text").input_value(), "Keep this newly reviewed wording")
        self.assertFalse(page.locator("#realtime-task-run").is_disabled())

    def test_stopped_result_remains_partial_and_cannot_be_read_as_completed_work(self):
        page = self.page
        page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice,{task:{id:'stopped-task',chat_id:'chat1',status:'stopped',message_id:23,result_available:true}});window.uiVoiceTaskText='Interrupted output';return refreshState();}")
        page.locator("#voice-open").click(); page.locator("#realtime-task-result").click()
        page.wait_for_function("!document.getElementById('realtime-task-result-panel').hidden && !localBusy")
        self.assertIn("Stopped", page.locator("#realtime-task-status").inner_text())
        self.assertIn("Partial or unfinished", page.locator("#realtime-task-result-note").inner_text())
        self.assertTrue(page.locator("#realtime-task-speak").is_disabled())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='speak_text')"))

    def test_task_review_closes_on_conversation_change(self):
        page = self.page
        page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice,{connected:true,state:'ended',chat_id:'chat1',transcript_enabled:true,transcript:[{role:'user',text:'Original chat request',status:'complete'}]});return refreshState();}")
        page.locator("#voice-open").click(); page.locator("#realtime-review").click()
        page.wait_for_function("!document.getElementById('realtime-task-run').disabled")
        page.locator("#realtime-task-text").fill("Private edited spoken task")
        page.evaluate("() => {uiState.chats.push({id:'chat2',title:'Another chat',project:'',archived:0});current='chat2';return refreshState();}")
        self.assertTrue(page.locator("#realtime-review-panel").is_hidden())
        self.assertEqual(page.locator("#realtime-task-text").input_value(), "")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='run_realtime_task')"))

    def test_late_saved_result_is_discarded_after_account_change(self):
        page = self.page
        page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice,{task:{id:'task1',chat_id:'chat1',status:'complete',message_id:23,result_available:true}});return refreshState();}")
        page.locator("#voice-open").click()
        page.evaluate("uiHoldActions=['realtime_task_result']")
        page.locator("#realtime-task-result").click(); page.wait_for_function("!!uiPendingActions.realtime_task_result")
        page.evaluate("() => {uiState.capabilities.account_scope='account-b';uiState.capabilities.realtime_voice={available:true,active:false,task:null};uiState.chats=[];return refreshState();}")
        page.evaluate("uiPendingActions.realtime_task_result({value:{id:'task1',chat_id:'chat1',status:'complete',message_id:23,text:'Private previous result',complete:true}})")
        page.wait_for_function("!localBusy")
        self.assertTrue(page.locator("#realtime-task-result-panel").is_hidden())
        self.assertEqual(page.locator("#realtime-task-result-text").inner_text(), "")
        self.assertEqual(page.locator("#realtime-task-status").inner_text(), "")
