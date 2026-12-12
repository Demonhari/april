"""Composed browser workflow for reviewed recording selection and scoped output."""
from tests.test_ui_workspace import BrowserHarness

MOCK=r'''
Object.assign(uiState.capabilities,{account_scope:"recording-owner",recording_analysis:{connected:true,model:"gpt-6.3-astra",decoder:{available:true}}});
window.recordingJob=null;window.recordingRows=[];
const originalRecordingApi=window.pywebview.api;
window.pywebview.api=new Proxy(originalRecordingApi,{get:(target,name)=>{
 if(!String(name).startsWith("recording_"))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="recording_choose")return {value:{id:"recording-one",name:"discussion.wav",kind:"audio",bytes:2048,sha256:"a".repeat(64),metadata:{duration_seconds:4}}};
  if(name==="recording_start"){
   recordingJob={id:"job-one",status:"complete"};
   recordingRows=[{id:"result-one",source:{name:"discussion.wav"},question:args[2],answer:"<img id='unsafe-recording' src=x> An audible bell at 00:02.",video_reads:[],note:"Model analysis; check the recording."}];
   return {value:recordingJob};
  }
  if(name==="recording_status")return {value:{job:recordingJob,results:recordingRows}};
  if(name==="recording_attach_result"){uiState.pending_files=[{name:"recording-analysis.txt",size:100}];return {value:uiState.pending_files};}
  if(name==="recording_cancel"){recordingJob={id:"job-one",status:"cancelled"};return {value:true};}
  return {value:true};
 };
}});
'''


class RecordingBrowserTests(BrowserHarness):
    EXTRA_MOCK=MOCK

    def test_composer_prefills_question_without_billing_or_sending(self):
        page = self.page
        page.locator("#input").fill("Which speakers mentioned the launch?")
        page.locator("#composer-recording").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='recording_choose') && !localBusy", timeout=4000)
        self.assertEqual(page.locator("#recording-question").input_value(), "Which speakers mentioned the launch?")
        self.assertFalse(page.evaluate("uiCalls.some(c=>['send','recording_start'].includes(c.name))"))

    def open(self):
        self.page.locator("#capabilities").click()
        self.page.locator("#recording-open").click()
        self.page.wait_for_function("document.getElementById('recording-dialog').open")

    def test_selection_does_not_submit_and_result_is_safe_and_explicitly_attached(self):
        page=self.page;self.open()
        page.locator("#recording-choose").click()
        page.wait_for_function("document.getElementById('recording-source').textContent.includes('discussion')&&!localBusy")
        self.assertFalse(page.evaluate("uiCalls.some(x=>x.name==='recording_start')"))
        page.locator("#recording-question").fill("What interrupted the speaker?")
        page.locator("#recording-start").click()
        page.wait_for_function("document.getElementById('recording-results').textContent.includes('audible bell')&&!localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(x=>x.name==='recording_start').args"),["chat1","recording-one","What interrupted the speaker?"])
        self.assertEqual(page.locator("#unsafe-recording").count(),0)
        self.assertIn("<img",page.locator("#recording-results").inner_text())
        page.get_by_role("button",name="Add analysis to a message",exact=True).click()
        page.wait_for_function("uiState.pending_files.length===1&&!localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(x=>x.name==='recording_attach_result').args"),["chat1","result-one"])
        self.assertFalse(page.evaluate("uiCalls.some(x=>x.name==='send')"))

    def test_late_recording_selection_does_not_cross_account(self):
        page=self.page;self.open()
        page.evaluate("uiHoldActions=['recording_choose']")
        page.locator("#recording-choose").click()
        page.wait_for_function("!!uiPendingActions.recording_choose")
        page.evaluate("uiState.capabilities.account_scope='different-owner';refreshState()")
        page.wait_for_function("!document.getElementById('recording-dialog').open")
        page.evaluate("uiPendingActions.recording_choose({value:{id:'late',name:'private-name.wav',kind:'audio',bytes:100,metadata:{duration_seconds:1}}})")
        page.wait_for_function("!localBusy")
        self.assertEqual(page.locator("#recording-source").inner_text(),"")
        self.assertEqual(page.locator("#recording-results").inner_text(),"")
