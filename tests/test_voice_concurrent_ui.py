"""Composed browser UI for staying in linked voice while explicit tasks run."""
from tests.test_ui_workspace import BrowserHarness
from tests.test_realtime_voice_ui import MOCK


CONCURRENT_MOCK = r'''
const priorConcurrentApi=window.pywebview.api;
window.pywebview.api=new Proxy(priorConcurrentApi,{get:(target,name)=>{
 if(!["review_live_realtime_task","share_realtime_task","run_realtime_task","realtime_task_result"].includes(name))return target[name];
 if(name==="run_realtime_task")return async(...args)=>{
   if(args[6]!==true)return target[name](...args);
   uiCalls.push({name,args});const value=uiState.capabilities.realtime_voice;
   value.task={id:"voice-task2",chat_id:"voice-child",source_chat_id:args[2],status:"running",message_id:24,run_id:null,activity:"Independent task",result_available:false};
   value.tasks=[value.task,...(value.tasks||[])];
   uiState.chats.push({id:"voice-child",title:"Separate voice task",project:""});
   uiState.running_tasks.push({id:"native-task2",chat_id:"voice-child",activity:"Independent task",resources:[]});
   return {value:{...value.task,started:true,audio_active:true,grants_changed:false}};
 };
 if(name==="realtime_task_result")return async(...args)=>{
   const task=(uiState.capabilities.realtime_voice.tasks||[]).find(row=>row.id===args[0]);
   if(!task)return target[name](...args);
   uiCalls.push({name,args});return {value:{...task,text:"Saved separate result",complete:true,truncated:false}};
 };
 return async(...args)=>{
  uiCalls.push({name,args});const value=uiState.capabilities.realtime_voice;
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="review_live_realtime_task")return {value:{id:"live-review",chat_id:value.chat_id,rows:structuredClone(value.transcript),audio_active:true,note:"Audio stays open."}};
  return {value:{submitted:true,task_id:args[0],kind:args[2],grants_changed:false}};
 };
}});
'''


class ConcurrentVoiceUITests(BrowserHarness):
    EXTRA_MOCK = MOCK + CONCURRENT_MOCK

    def start_live(self):
        self.page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice,{connected:true,active:true,state:'listening',chat_id:'chat1',transcript_enabled:true,transcript:[{id:'spoken',role:'user',text:'Review this project',status:'complete'}]});return refreshState();}")
        self.page.locator("#voice-open").click()
        self.page.locator("#realtime-live-task").click()
        self.page.wait_for_function("!document.getElementById('realtime-task-run').disabled && !localBusy")

    def test_live_task_and_explicit_status_result_discussion_keep_audio_open(self):
        page = self.page
        self.start_live()
        self.assertTrue(page.locator("#realtime-save").is_disabled())
        self.assertTrue(page.evaluate("uiState.capabilities.realtime_voice.active"))
        page.locator("#realtime-task-text").fill("Review only the selected code")
        page.locator("#realtime-task-run").click()
        page.wait_for_function("uiState.busy && !localBusy")
        self.assertTrue(page.evaluate("uiState.capabilities.realtime_voice.active"))
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='end_realtime_voice'||c.name==='review_realtime_task'||c.name==='share_realtime_task')"))
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='run_realtime_task').args.slice(0,5)"), ["live-review", 0, "chat1", "Review only the selected code", "model1"])
        page.locator("#realtime-task-share-status").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='share_realtime_task') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='share_realtime_task').args"), ["voice-task1", "chat1", "status"])
        page.evaluate("() => {uiState.busy=false;uiState.running_tasks=[];Object.assign(uiState.capabilities.realtime_voice.task,{status:'paused',activity:'',result_available:true});window.uiVoiceTaskText='<img src=x> Partial result';return refreshState();}")
        page.locator("#realtime-task-result").click()
        page.wait_for_function("!document.getElementById('realtime-task-share-result').disabled && !localBusy")
        self.assertTrue(page.locator("#realtime-task-speak").is_disabled())
        self.assertIn("Partial", page.locator("#realtime-task-result-note").inner_text())
        self.assertEqual(page.locator("#realtime-task-result-text img").count(), 0)
        page.locator("#realtime-task-share-result").click()
        page.wait_for_function("uiCalls.filter(c=>c.name==='share_realtime_task').length===2 && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.filter(c=>c.name==='share_realtime_task')[1].args"), ["voice-task1", "chat1", "result"])

    def test_second_spoken_task_uses_separate_chat_and_independent_picker(self):
        page = self.page
        self.start_live()
        page.locator("#realtime-task-run").click()
        page.wait_for_function("uiState.busy && !localBusy")
        page.evaluate("() => {const value=uiState.capabilities.realtime_voice;value.tasks=[value.task];value.transcript.push({id:'second',role:'user',text:'Independent task',status:'complete'});return refreshState();}")
        page.locator("#realtime-live-task").click()
        page.wait_for_function("document.getElementById('realtime-task-separate').checked && !document.getElementById('realtime-task-run').disabled")
        page.locator("#realtime-task-run").click()
        page.wait_for_function("uiState.running_tasks.length===2 && !localBusy")
        self.assertTrue(page.evaluate("uiCalls.filter(c=>c.name==='run_realtime_task').at(-1).args[6]"))
        self.assertEqual(page.locator("#realtime-task-picker option").count(), 2)
        page.locator("#realtime-task-picker").select_option("voice-task1")
        self.assertIn("Reviewing selected tools", page.locator("#realtime-task-status").inner_text())
        page.locator("#realtime-task-picker").select_option("voice-task2")
        page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice.task,{status:'complete',result_available:true});return refreshState();}")
        page.locator("#realtime-task-result").click()
        page.wait_for_function("document.getElementById('realtime-task-result-text').textContent==='Saved separate result'")
        self.assertEqual(page.evaluate("uiCalls.filter(c=>c.name==='realtime_task_result').at(-1).args"), ["voice-task2", "voice-child"])
        page.locator("#realtime-task-share-result").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='share_realtime_task')")
        self.assertEqual(page.evaluate("uiCalls.filter(c=>c.name==='share_realtime_task').at(-1).args"), ["voice-task2", "chat1", "result"])

    def test_account_change_discards_late_live_review_and_privileged_buttons(self):
        page = self.page
        page.evaluate("() => {Object.assign(uiState.capabilities.realtime_voice,{connected:true,active:true,state:'listening',chat_id:'chat1',transcript_enabled:true,transcript:[{role:'user',text:'Private old caption',status:'complete'}]});uiHoldActions=['review_live_realtime_task'];return refreshState();}")
        page.locator("#voice-open").click()
        page.locator("#realtime-live-task").click()
        page.wait_for_function("!!uiPendingActions.review_live_realtime_task")
        page.evaluate("() => {uiState.capabilities.account_scope='other';uiState.capabilities.realtime_voice={available:true,active:false};return refreshState();}")
        page.evaluate("uiPendingActions.review_live_realtime_task({value:{id:'old',chat_id:'chat1',rows:[{role:'user',text:'Private old caption',status:'complete'}],audio_active:true}})")
        page.wait_for_function("!localBusy")
        self.assertTrue(page.locator("#realtime-review-panel").is_hidden())
        self.assertEqual(page.locator("#realtime-task-text").input_value(), "")
        self.assertTrue(page.locator("#realtime-task-run").is_disabled())
        self.assertTrue(page.locator("#realtime-task-share-status").is_disabled())

    def test_live_review_is_discarded_on_end_and_local_spoken_reply_blocks_conflicting_audio(self):
        page = self.page
        self.start_live()
        page.evaluate("document.getElementById('speak-auto').checked=true;document.dispatchEvent(new Event('april:state'))")
        self.assertTrue(page.locator("#realtime-task-run").is_disabled())
        page.locator("#realtime-end").click()
        page.wait_for_function("!uiState.capabilities.realtime_voice.active && !localBusy")
        self.assertTrue(page.locator("#realtime-review-panel").is_hidden())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='run_realtime_task')"))
