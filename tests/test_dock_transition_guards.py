"""Late confirmation and history replies cannot reopen content in another scope."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


ROOT=Path(__file__).resolve().parents[1]
NODE_COMPLETION_GUARD=r'''
let aprilChecksCompleted=false;
process.once("beforeExit",()=>{
 if(!aprilChecksCompleted){console.error("Asynchronous regression did not complete");process.exitCode=1;}
});
'''


@unittest.skipUnless(shutil.which("node"),"Node is unavailable")
class SavedDocumentTransitionTests(unittest.TestCase):
    def run_handler(self,checks):
        source=(ROOT/"april.html").read_text()
        handler=re.search(r"async function saveDraftBlock\([\s\S]*?\n\}\n\$\(\"documents\"\)",source)
        self.assertIsNotNone(handler)
        handler=handler.group(0).removesuffix('\n$("documents")')
        setup=r'''
const vm=require("vm"),assert=require("assert"),confirmations=[],calls=[];
const nodes={"documents-dialog":{open:true},"document-title":{value:"Unsaved title"},"document-body":{value:"Unsaved body"}};
const saved={id:"doc2",chat_id:"chat1",title:"Saved draft",body:"Saved body",revision:1};
const context={current:"chat1",accountGeneration:1,editor:{id:"doc1",chat:"chat1"},pendingDocumentRevision:null,
 draftDocuments:new Map(),$(id){assert.ok(nodes[id],id);return nodes[id];},editorDirty:()=>true,
 action:async fn=>(await fn()).value,api:()=>({save_document:async()=>({value:saved})}),
 mayLeaveEditor:()=>new Promise(resolve=>confirmations.push(resolve)),
 useDocument:async doc=>{calls.push(["use",doc.id]);},openDocuments:async()=>{calls.push(["open"]);}};
vm.createContext(context);
'''
        result=subprocess.run([shutil.which("node"),"-e",setup+
            "vm.runInContext("+json.dumps(handler)+",context);\n"+
            NODE_COMPLETION_GUARD+"(async()=>{\n"+checks+"\naprilChecksCompleted=true;\n})().catch(error=>{console.error(error);process.exitCode=1;});"],
            capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_saved_open_rechecks_chat_and_account_after_confirmation(self):
        self.run_handler(r'''
 const button={};await context.saveDraftBlock("draft",10,"Saved draft","Saved body",button);
 assert.equal(button.textContent,"Saved · open document");assert.equal(calls.length,0);
 context.current="chat2";await button.onclick();
 assert.equal(confirmations.length,0);assert.equal(calls.length,0);
 context.current="chat1";let opening=button.onclick();context.current="chat2";
 confirmations.shift()(true);await opening;assert.equal(calls.length,0);
 context.current="chat1";opening=button.onclick();context.accountGeneration++;
 confirmations.shift()(true);await opening;assert.equal(calls.length,0);
 opening=button.onclick();confirmations.shift()(false);await opening;assert.equal(calls.length,0);
 opening=button.onclick();confirmations.shift()(true);await opening;
 assert.equal(calls.length,2);assert.equal(calls[0][0],"use");assert.equal(calls[1][0],"open");
''')

    def test_saved_open_does_not_reopen_after_history_load_changes_scope(self):
        self.run_handler(r'''
 const button={};await context.saveDraftBlock("draft",10,"Saved draft","Saved body",button);
 for(const boundary of ["chat","account"]){
  calls.length=0;context.current="chat1";
  let finishHistory,startedHistory;
  const historyStarted=new Promise(resolve=>{startedHistory=resolve;});
  context.useDocument=async doc=>{calls.push(["use",doc.id]);await new Promise(resolve=>{finishHistory=resolve;startedHistory();});};
  const opening=button.onclick();confirmations.shift()(true);await historyStarted;
  assert.equal(calls.length,1);assert.equal(typeof finishHistory,"function");
  if(boundary==="chat")context.current="chat2";else context.accountGeneration++;
  finishHistory();await opening;assert.equal(calls.length,1);
 }
''')

    def test_save_completion_preserves_a_replaced_editor_or_changed_chat(self):
        self.run_handler(r'''
 nodes["documents-dialog"].open=false;context.editorDirty=()=>false;
 for(const boundary of ["editor","chat"]){
  context.current="chat1";calls.length=0;
  let finishSave;
  context.action=()=>new Promise(resolve=>{finishSave=resolve;});
  const button={},saving=context.saveDraftBlock("draft",10,"Saved draft","Saved body",button);
  if(boundary==="editor")context.editor={id:"doc3",chat:"chat1"};else context.current="chat2";
  finishSave(saved);await saving;
  assert.equal(calls.length,0);assert.equal(button.textContent,"Saved · open document");
 }
''')

    def test_same_document_discard_rechecks_scope_before_saving(self):
        self.run_handler(r'''
 context.api=()=>({save_document:async()=>{calls.push(["save"]);return {value:saved};}});
 context.draftDocuments.set("draft",{id:"doc2",revision:1,chat:"chat1"});
 for(const boundary of ["cancel","chat","account","editor"]){
  calls.length=0;context.current="chat1";
  context.editor={id:"doc2",chat:"chat1",title:"Saved title",body:"Saved body"};
  const saving=context.saveDraftBlock("draft",10,"Saved draft","Saved body",{});
  assert.equal(confirmations.length,1);assert.equal(calls.length,0);
  if(boundary==="chat")context.current="chat2";
  if(boundary==="account")context.accountGeneration++;
  if(boundary==="editor")context.editor={id:"doc3",chat:"chat1"};
  confirmations.shift()(boundary!=="cancel");await saving;
  assert.equal(calls.length,0);
  assert.equal(nodes["document-title"].value,"Unsaved title");
  assert.equal(nodes["document-body"].value,"Unsaved body");
 }
''')


@unittest.skipUnless(shutil.which("node"),"Node is unavailable")
class DockTransitionTests(unittest.TestCase):
    def run_handler(self,checks):
        source=(ROOT/"chat_shell_ui.js").read_text()
        handler=re.search(r"window\.aprilOpenDock=[\s\S]*?(?= const actionIcons=)",source)
        self.assertIsNotNone(handler)
        setup=r'''
const vm=require("vm"),assert=require("assert"),confirmations=[],events=[];
const documents={id:"documents-dialog",open:true,classList:{contains:()=>true},close(){this.open=false;events.push("documents closed");}};
const studio={id:"studio",hidden:true};
const next={id:"preview",open:false,classList:{add(){},remove(){}},addEventListener(){},show(){this.open=true;events.push("preview opened");}};
const nodes={"documents-dialog":documents,studio,"studio-close":{click(){studio.hidden=true;events.push("studio closed");}}};
const context={window:{},current:"chat1",accountGeneration:1,state:{},expanded:false,$(id){return nodes[id];},
 document:{querySelectorAll(selector){assert.equal(selector,".shell-dock[open]");return documents.open?[documents]:[];}},
 editorDirty:()=>true,mayLeaveEditor:()=>new Promise(resolve=>confirmations.push(resolve))};
vm.createContext(context);
'''
        result=subprocess.run([shutil.which("node"),"-e",setup+
            "vm.runInContext("+json.dumps(handler.group(0))+",context);\n"+
            NODE_COMPLETION_GUARD+"(async()=>{\n"+checks+"\naprilChecksCompleted=true;\n})().catch(error=>{console.error(error);process.exitCode=1;});"],
            capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_deferred_dock_is_handled_and_cancellation_keeps_the_document_open(self):
        self.run_handler(r'''
 let cancelled=0,opened=0,finish;
 let completed=new Promise(resolve=>{finish=resolve;});
 assert.equal(context.window.aprilDockDialog(next,()=>{cancelled++;finish();},()=>{opened++;finish();}),true);
 assert.equal(documents.open,true);assert.equal(next.open,false);assert.equal(confirmations.length,1);
 confirmations.shift()(false);await completed;
 assert.equal(cancelled,1);assert.equal(opened,0);assert.equal(events.length,0);assert.equal(documents.open,true);
 completed=new Promise(resolve=>{finish=resolve;});
 assert.equal(context.window.aprilDockDialog(next,()=>{cancelled++;finish();},()=>{opened++;finish();}),true);
 confirmations.shift()(true);await completed;
 assert.equal(cancelled,1);assert.equal(opened,1);assert.equal(documents.open,false);assert.equal(next.open,true);
 assert.equal(events.join(","),"documents closed,preview opened");
 studio.hidden=false;events.length=0;
 context.window.aprilOpenDock(documents,()=>{events.push("documents opened");});
 assert.equal(events.join(","),"studio closed,documents opened");
''')

    def test_changed_chat_or_account_cancels_a_deferred_dock(self):
        self.run_handler(r'''
 for(const boundary of ["chat","account"]){
  context.current="chat1";events.length=0;
  let cancelled=0,finish;
  const completed=new Promise(resolve=>{finish=resolve;});
  assert.equal(context.window.aprilDockDialog(next,()=>{cancelled++;finish();},()=>{events.push("unexpected open");finish();}),true);
  if(boundary==="chat")context.current="chat2";else context.accountGeneration++;
  confirmations.shift()(true);await completed;
  assert.equal(cancelled,1);assert.equal(next.open,false);assert.equal(documents.open,true);assert.equal(events.length,0);
 }
''')

    def test_studio_confirmation_cancels_on_decline_or_changed_scope(self):
        self.run_handler(r'''
 const prompts=[];
 context.dialog=(title,note,value)=>{prompts.push([title,note,value]);return new Promise(resolve=>confirmations.push(resolve));};
 context.window.aprilStudioBusy=()=>true;
 documents.open=false;studio.hidden=false;
 for(const boundary of ["cancel","chat","account"]){
  context.current="chat1";events.length=0;
  let cancelled=0,finish;
  const completed=new Promise(resolve=>{finish=resolve;});
  assert.equal(context.window.aprilDockDialog(next,()=>{cancelled++;finish();},()=>{events.push("unexpected open");finish();}),true);
  assert.equal(confirmations.length,1);assert.equal(studio.hidden,false);
  assert.deepStrictEqual(prompts.at(-1),["Close GitHub studio?","The running preview or recording will stop.",null]);
  if(boundary==="chat")context.current="chat2";else if(boundary==="account")context.accountGeneration++;
  confirmations.shift()(boundary!=="cancel");await completed;
  assert.equal(cancelled,1);assert.equal(next.open,false);assert.equal(studio.hidden,false);assert.equal(events.length,0);
 }
 context.current="chat1";
 let finish;
 const completed=new Promise(resolve=>{finish=resolve;});
 context.window.aprilDockDialog(next,()=>{throw Error("Accepted Studio transition was cancelled");},finish);
 confirmations.shift()(true);await completed;
 assert.equal(studio.hidden,true);assert.equal(next.open,true);
 assert.equal(events.join(","),"studio closed,preview opened");
''')


if __name__=="__main__":unittest.main()
