"""Composed UI tests for explicit real-time audio setup and lifecycle controls."""
from tests.test_ui_workspace import BrowserHarness

MOCK = r'''
uiState.capabilities.realtime_voice={available:true,connected:false,active:false,state:"idle",model:"gpt-realtime-2.1"};
const originalRealtimeApi=window.pywebview.api;
window.pywebview.api=new Proxy(originalRealtimeApi,{get:(target,name)=>{
 if(!["connect_realtime_voice","disconnect_realtime_voice","start_realtime_voice","mute_realtime_voice","end_realtime_voice","review_realtime_transcript","save_realtime_transcript","submit_realtime_visual"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});const value=uiState.capabilities.realtime_voice;
  if(name==="connect_realtime_voice")value.connected=true;
  if(name==="start_realtime_voice")Object.assign(value,{active:true,state:"listening",voice:args[0],limit_minutes:args[1],seconds:2,caption:"<img src=x onerror=alert(1)> spoken reply"});
  if(name==="start_realtime_voice"&&args[2])Object.assign(value,{chat_id:args[2],transcript_enabled:args[3].transcript,transcript:[]});
  if(name==="review_realtime_transcript")return {value:{id:"review1",chat_id:value.chat_id,rows:structuredClone(value.transcript),note:"Review these recognition captions."}};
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
            ["marin", 15, "chat1", {"history": True, "memory": False, "transcript": True, "connector": "github"}])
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
