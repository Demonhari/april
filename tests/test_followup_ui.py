"""Running-task input in the real composed UI, with no model/provider calls."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

from tests.test_ui_workspace import BrowserHarness


FOLLOWUP_MOCK=r'''
uiState.capabilities.account_scope="followup-account";
uiState.queued_followups=[];
const previousFollowupApi=window.pywebview.api;
window.pywebview.api=new Proxy(previousFollowupApi,{get:(target,name)=>{
 if(!["send_followup","task_progress","discard_followup"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){
   const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});
   delete uiPendingActions[name];return result;
  }
  if(name==="send_followup"){
   const row={id:"followup-1",body:args[1],created:1,run_id:"task-1",forwarded:0};
   uiState.queued_followups.push(row);return {value:{id:row.id,queued:true}};
  }
  if(name==="discard_followup"){
   uiState.queued_followups=uiState.queued_followups.filter(row=>row.id!==args[1]);return {value:true};
  }
  return {value:{task:{busy:true,activity:"Reading selected evidence"},queued:uiState.queued_followups,
   evidence:{runs:[{steps:[{status:"complete"},{status:"running"}]}]}}};
 };
}});
'''


class FollowupBrowserTests(BrowserHarness):
    EXTRA_MOCK=FOLLOWUP_MOCK

    def activate_task(self):
        self.page.evaluate('''
uiState.busy=true;uiState.global_busy=true;
uiState.messages=[{id:1,role:"assistant",body:"Working on the task",status:"streaming",attachments:[]}];
uiState.running_tasks=[{id:"task-1",chat_id:"chat1",activity:"Reading selected evidence",
 elapsed_seconds:4,resources:[],stopping:false,accepting_input:true}];refreshState();
''')
        self.page.wait_for_function("state.busy && state.running_tasks.length===1")

    def test_active_composer_keeps_send_and_stop_available(self):
        self.activate_task();page=self.page
        self.assertFalse(page.locator("#input").is_disabled())
        page.locator("#input").fill("Preserve the public API.")
        self.assertFalse(page.locator("#send").is_disabled())
        self.assertTrue(page.locator("#send").is_visible())
        self.assertTrue(page.locator("#stop").is_visible())
        self.assertTrue(page.locator("#attach").is_disabled())
        page.locator("#send").click()
        page.wait_for_function("uiState.queued_followups.length===1 && !followupSubmitting")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='send_followup').args"),
            ["chat1","Preserve the public API."])
        self.assertEqual(page.locator("#input").input_value(),"")
        self.assertTrue(page.locator("#stop").is_visible())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='stop')"))

    def test_two_enter_presses_submit_one_pending_followup(self):
        self.activate_task();page=self.page
        page.evaluate("uiHoldActions.push('send_followup')")
        page.locator("#input").fill("Use the current branch.")
        page.locator("#input").press("Enter")
        page.wait_for_function("!!uiPendingActions.send_followup")
        page.locator("#input").press("Enter")
        self.assertEqual(page.evaluate("uiCalls.filter(c=>c.name==='send_followup').length"),1)
        self.assertTrue(page.locator("#send").is_disabled())
        self.assertTrue(page.locator("#stop").is_visible())
        page.evaluate("uiPendingActions.send_followup({value:{queued:true,id:'followup-1'}})")
        page.wait_for_function("!followupSubmitting")
        self.assertEqual(page.locator("#input").input_value(),"")

    def test_late_followup_response_preserves_another_chats_equal_draft(self):
        self.activate_task();page=self.page
        page.evaluate("uiHoldActions.push('send_followup')")
        page.locator("#input").fill("Keep this draft")
        page.locator("#input").press("Enter")
        page.wait_for_function("!!uiPendingActions.send_followup")
        page.evaluate('''
uiState.chats.push({id:"chat2",title:"Other chat",project:"Work",archived:0});
uiState.busy=false;uiState.messages=[];select("chat2");
''')
        page.wait_for_function("current==='chat2' && !state.busy")
        page.locator("#input").fill("Keep this draft")
        page.evaluate("uiPendingActions.send_followup({value:{queued:true,id:'followup-1'}})")
        page.wait_for_function("!followupSubmitting")
        self.assertEqual(page.locator("#input").input_value(),"Keep this draft")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='send_followup').args[0]"),"chat1")

    def test_progress_reads_evidence_without_new_message_or_stop(self):
        self.activate_task();page=self.page
        page.locator("#task-progress").click()
        page.wait_for_function("document.getElementById('task-followups').textContent.includes('1 recorded steps')")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='task_progress').args"),["chat1"])
        self.assertFalse(page.evaluate("uiCalls.some(c=>['send','send_followup','stop'].includes(c.name))"))
        self.assertTrue(page.locator("#stop").is_visible())


@unittest.skipUnless(shutil.which("node"),"Node is unavailable")
class FollowupSubmitGuardTests(unittest.TestCase):
    def send_source(self):
        source=Path(__file__).resolve().parents[1].joinpath("april.html").read_text()
        handler=re.search(r"async function send\(\)\{[\s\S]*?\n\}\ndocument.addEventListener",source)
        eligibility=re.search(r"function canAcceptFollowup\(\)\{[\s\S]*?\nfunction paintControls",source)
        self.assertIsNotNone(handler)
        self.assertIsNotNone(eligibility)
        return (eligibility.group(0).removesuffix("\nfunction paintControls")+"\n"+
                handler.group(0).removesuffix("\ndocument.addEventListener"))

    def test_real_send_handler_deduplicates_and_preserves_other_scope(self):
        # Execute the actual eligibility helper and handler even without Chromium.
        source=self.send_source()
        setup=r'''
const vm=require("vm"),assert=require("assert"),calls=[],pending=[];
const input={value:"Keep this draft",style:{}};
const context={state:{busy:true,pending_files:[],running_tasks:[
 {chat_id:"chat1",stopping:false,accepting_input:true},{chat_id:"chat2",stopping:false,accepting_input:true}]},
 current:"chat1",accountGeneration:1,
 localBusy:false,followupSubmitting:false,paintControls(){},$(id){assert.equal(id,"input");return input;},
 api(){return {send_followup(...args){calls.push(args);return new Promise(resolve=>pending.push(resolve));}};},
 directAction:async fn=>(await fn()).value,action(){throw Error("A followup must not start another model task");}};
vm.createContext(context);
'''
        checks=r'''
(async()=>{
 const first=context.send(),second=context.send();
 assert.equal(calls.length,1);assert.equal(context.followupSubmitting,true);
 context.current="chat2";context.accountGeneration=2;input.value="Keep this draft";
 pending.shift()({value:{queued:true}});await Promise.all([first,second]);
 assert.equal(input.value,"Keep this draft");assert.equal(context.followupSubmitting,false);
 assert.deepStrictEqual(calls[0],["chat1","Keep this draft"]);
 input.value="New correction";const third=context.send();pending.shift()({value:{queued:true}});await third;
 assert.equal(input.value,"");assert.equal(calls.length,2);
})().catch(error=>{console.error(error);process.exitCode=1;});
'''
        result=subprocess.run([shutil.which("node"),"-e",setup+
            "vm.runInContext("+json.dumps(source)+",context);"+checks],
            text=True,capture_output=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)


    def test_real_send_handler_rejects_ineligible_tasks_without_clearing_draft(self):
        setup=r'''
const vm=require("vm"),assert=require("assert"),calls=[];
const input={value:"Keep this unsent correction",style:{}};
const context={state:{busy:true,pending_files:[]},current:"chat1",accountGeneration:1,
 localBusy:false,followupSubmitting:false,paintControls(){},$(id){assert.equal(id,"input");return input;},
 api(){return {send_followup(...args){calls.push(args);return Promise.resolve({value:{queued:true}});}};},
 directAction:async fn=>(await fn()).value,action(){throw Error("Busy work must not start another model task");}};
vm.createContext(context);
'''
        checks=r'''
(async()=>{
 const blocked=[
  {label:"missing tasks",tasks:undefined},
  {label:"null tasks",tasks:null},
  {label:"no active task",tasks:[]},
  {label:"missing chat identity",tasks:[{}]},
  {label:"another chat",tasks:[{chat_id:"chat2",stopping:false,accepting_input:true}]},
  {label:"stopping",tasks:[{chat_id:"chat1",stopping:true,accepting_input:true}]},
  {label:"not accepting input",tasks:[{chat_id:"chat1",stopping:false,accepting_input:false}]},
  {label:"no selected chat",current:null,tasks:[{chat_id:"chat1",stopping:false,accepting_input:true}]}
 ];
 for(const entry of blocked){
  context.current=Object.hasOwn(entry,"current")?entry.current:"chat1";
  context.state.running_tasks=entry.tasks;
  input.value="Keep this unsent correction";
  assert.equal(context.canAcceptFollowup(),false,entry.label);
  await context.send();
  assert.equal(calls.length,0,entry.label);
  assert.equal(input.value,"Keep this unsent correction",entry.label);
  assert.equal(context.followupSubmitting,false,entry.label);
 }
 context.current="chat1";
 context.state.running_tasks=[{chat_id:"chat2",stopping:false,accepting_input:true},
                              {chat_id:"chat1",stopping:false}];
 assert.equal(context.canAcceptFollowup(),true);
 await context.send();
 assert.deepStrictEqual(calls,[["chat1","Keep this unsent correction"]]);
 assert.equal(input.value,"");
})().catch(error=>{console.error(error);process.exitCode=1;});
'''
        result=subprocess.run([shutil.which("node"),"-e",setup+
            "vm.runInContext("+json.dumps(self.send_source())+",context);"+checks],
            text=True,capture_output=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
