"""Composed UI tests for explicit real-time audio setup and lifecycle controls."""
from tests.test_ui_workspace import BrowserHarness

MOCK = r'''
uiState.capabilities.realtime_voice={available:true,connected:false,active:false,state:"idle",model:"gpt-realtime-2.1"};
const originalRealtimeApi=window.pywebview.api;
window.pywebview.api=new Proxy(originalRealtimeApi,{get:(target,name)=>{
 if(!["connect_realtime_voice","disconnect_realtime_voice","start_realtime_voice","mute_realtime_voice","end_realtime_voice"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});const value=uiState.capabilities.realtime_voice;
  if(name==="connect_realtime_voice")value.connected=true;
  if(name==="start_realtime_voice")Object.assign(value,{active:true,state:"listening",voice:args[0],limit_minutes:args[1],seconds:2,caption:"<img src=x onerror=alert(1)> spoken reply"});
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
