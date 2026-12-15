"""Offline UI contract and browser interaction checks, without native/provider access."""
import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from ui_bundle import load_ui, MODULES

ROOT=Path(__file__).resolve().parents[1]
HTML=load_ui(ROOT)
SCRIPTS=re.findall(r"<script>([\s\S]*?)</script>",HTML)
SCRIPT="\n".join(SCRIPTS)


class IdParser(HTMLParser):
    def __init__(self):
        super().__init__();self.ids=[]
    def handle_starttag(self,tag,attrs):
        self.ids.extend(value for key,value in attrs if key=="id")


class UIContractTests(unittest.TestCase):
    def test_dom_and_bridge_contracts(self):
        parser=IdParser();parser.feed(HTML)
        self.assertEqual(len(parser.ids),len(set(parser.ids)),"Duplicate DOM IDs")
        # Trusted modules create their UI after the base document has loaded.
        # Check literal IDs supplied to element assignments and fixed helpers;
        # runtime browser tests independently check actual DOM uniqueness.
        created=set(re.findall(r'\bid\s*=\s*["\x27]([^"\x27\n]+)["\x27]',SCRIPT))
        created.update(re.findall(r'\b(?:makeDialog|input)\("([^"\n]+)"',SCRIPT))
        self.assertFalse(set(re.findall(r'\$\("([^"\n]+)"\)',SCRIPT))-set(parser.ids)-created)
        methods=set()
        for source in (ROOT/"app.py",ROOT/"capabilities.py",ROOT/"task_followups.py",ROOT/"artifact_workspace.py",*ROOT.glob("*_capabilities.py")):
            methods.update(node.name for node in ast.walk(ast.parse(source.read_text()))
                           if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)))
        self.assertFalse(set(re.findall(r"api\(\)\.([A-Za-z_]\w*)",SCRIPT))-methods)
        self.assertIn("img-src data:",HTML)
        self.assertNotIn("img-src *",HTML)

    def test_each_packaged_module_is_bundled_exactly_once(self):
        self.assertEqual(len(SCRIPTS),len(MODULES)+1)
        self.assertNotIn("<!-- APRIL_MODULES -->",HTML)
        for name in MODULES:
            source=ROOT.joinpath(name).read_text().replace("</script","<\\/script")
            self.assertEqual(HTML.count(source),1,name)

    @unittest.skipUnless(shutil.which("node"),"Node is not installed")
    def test_script_parses(self):
        result=subprocess.run([shutil.which("node"),"--check"],input=SCRIPT,text=True,capture_output=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)


MOCK=r'''
window.uiCalls=[];
window.uiHoldActions=[];window.uiPendingActions={};
window.uiDocs={doc1:{id:"doc1",chat_id:"chat1",title:"Plan",body:"Original paragraph",revision:1,created:1,updated:1}};
window.uiHistory={doc1:[{revision:1,title:"Plan",body:"Original paragraph",characters:18,created:1}]};
window.uiState={connected:true,email:"owner@example.invalid",models:[{slug:"model1",label:"Example model"}],
 chats:[{id:"chat1",title:"Example chat",project:"Work",archived:0}],messages:[],busy:false,error:"",activity:"",current_valid:true,temporary:false,pending_files:[],pending_workspace:null,
 projects:[{name:"Work",instructions:"",retrieval_enabled:0}],settings:{instructions:"",memory:"",recall:false,semantic_recall:false,theme:"light"},connections:{github:true},write_connections:{github:true},reminders:[],
 library:[{id:"file1",name:"report.pdf",size:2000,added:1,index_status:"Indexed text excerpt"}],work_items:[{id:"work1",title:"Review results",mode:"work",status:"awaiting_review",chat_id:"chat1"}],
 capabilities:{execution:{available:true,enabled:false,workspace:null,running:false},browser:false,browser_available:true,images:false,image_model:"image-model",extensions:[],background:false,voice:{available:true,active:false,state:"idle",text:"",locale:"en-US"},documents:[],generated_images:[],recall:{mode:"off",available:false,reason:"Recall is off."},schedules:[],sync:null}};
window.uiLinks=[];
window.pywebview={api:new Proxy({}, {get:(_,name)=>async(...args)=>{
 uiCalls.push({name,args});
 if(uiHoldActions.includes(name)){
  const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];
  if(result&&(result.error||result.value===false))return result;
 }
 if(name==="state")return structuredClone({...uiState,current_valid:!!args[0],messages:args[0]?uiState.messages:[],capabilities:{...uiState.capabilities,documents:args[0]?Object.values(uiDocs).map(d=>({...d,characters:d.body.length})):[]}});
 if(name==="enable_execution"){uiState.capabilities.execution.enabled=true;uiState.capabilities.execution.workspace="/selected/project";return {value:true};}
 if(name==="disable_execution"){uiState.capabilities.execution.enabled=false;return {value:true};}
 if(name==="enable_browser"||name==="disable_browser"){uiState.capabilities.browser=name==="enable_browser";uiState.capabilities.browser_session={enabled:name==="enable_browser",remember_signins:!!args[1],tabs:0,downloads:0,live_websites:!!args[2]};return {value:true};}
 if(name==="connect_images"||name==="disconnect_images"){uiState.capabilities.images=name==="connect_images";return {value:true};}
 if(name==="connect_extension"){uiState.capabilities.extensions.push({id:"ext1",name:args[0],url:args[1],tools:2});return {value:true};}
 if(name==="disconnect_extension"){uiState.capabilities.extensions=[];return {value:true};}
 if(name==="send"){uiState.messages.push({id:1,role:"user",body:args[1],status:"complete",attachments:[]});return {value:true};}
 if(name==="new_chat")return {value:"chat1"};
 if(name==="get_document")return {value:structuredClone(uiDocs[args[1]])};
 if(name==="document_history")return {value:structuredClone(uiHistory[args[1]]||[])};
 if(name==="save_document"){
  const [chat,title,body,id,expected]=args,old=id?uiDocs[id]:null;
  if(old&&old.revision!==expected)return {error:"Document changed. Reload."};
  const ident=id||"doc2",revision=old?(old.body===body&&old.title===title?old.revision:old.revision+1):1;
  const row={id:ident,chat_id:chat,title,body,revision,created:1,updated:revision};uiDocs[ident]=row;
  if(!uiHistory[ident])uiHistory[ident]=[];if(!uiHistory[ident].some(r=>r.revision===revision))uiHistory[ident].unshift({...row,characters:body.length});
  return {value:structuredClone(row)};
 }
 if(name==="restore_document"){
  const old=uiHistory[args[1]].find(r=>r.revision===args[2]),current=uiDocs[args[1]];
  if(current.revision!==args[3])return {error:"Document changed."};
  const row={...current,title:old.title,body:old.body,revision:current.revision+1};uiDocs[args[1]]=row;uiHistory[args[1]].unshift({...row,characters:row.body.length});return {value:structuredClone(row)};
 }
 if(name==="revise_document"){
  uiState.messages.push({id:10,role:"assistant",body:"Reviewed draft",status:"complete",attachments:[],html:'<section class="rich-card draft-block"><strong>Plan</strong><textarea class="draft-text">Revised paragraph</textarea><div class="rich-actions"><button class="draft-copy">Copy draft</button><button class="draft-save">Save DOCX</button></div></section>'});return {value:true};
 }
 if(name==="project_files")return {value:uiLinks.map(id=>({id}))};
 if(name==="link_project_file"){uiLinks=args[2]?[args[1]]:[];return {value:true};}
 if(name==="set_project_retrieval"){uiState.projects[0].retrieval_enabled=Number(args[1]);return {value:true};}
 if(name==="start_voice"){uiState.capabilities.voice={available:true,active:true,state:"listening",text:"Hello APRIL",locale:args[3]};return {value:true};}
 if(name==="end_voice"){uiState.capabilities.voice.active=false;return {value:true};}
 if(name==="work_details")return {value:{runs:[{status:"running",started:1,checkpoint:{summary:"Inspecting the project"},steps:[{status:"complete",label:"Read repository",evidence:{commit:"verified"}}]}],receipts:[{provider:"GitHub",action:"Publish branch",status:"succeeded",created:1,payload:{branch:"review"},result:{commit:"verified"}}]}};
 if(name==="accept_work"){uiState.work_items[0].status="complete";return {value:true};}
 if(name==="create_schedule"){uiState.capabilities.schedules.push({id:"schedule1",title:args[0],prompt:args[1],state:"queued",enabled:true,next_due:Date.now()/1000+3600,interval_seconds:args[7],last_error:""});return {value:"schedule1"};}
 if(name==="change_schedule"){if(args[2])uiState.capabilities.schedules=[];else {uiState.capabilities.schedules[0].enabled=args[1];uiState.capabilities.schedules[0].state=args[1]?"queued":"paused";}return {value:true};}
 if(name==="enable_background"||name==="disable_background"){uiState.capabilities.background=name==="enable_background";return {value:true};}
 if(name==="connect_sync"){uiState.capabilities.sync={snapshots:1,changed_snapshots:1,available_projects:["Work","Remote"]};return {value:true};}
 if(name==="disconnect_sync"){uiState.capabilities.sync=null;return {value:true};}
 if(name==="list_sync_projects")return {value:["Work","Remote"]};
 return {value:true};
}})};
'''


@unittest.skipUnless(importlib.util.find_spec("playwright") or os.environ.get("APRIL_REQUIRE_UI_BROWSER")=="1","Local offline browser driver is unavailable")
class BrowserHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.playwright=sync_playwright().start()
        managed=cls.playwright.chromium.executable_path
        executable=managed if Path(managed).exists() else shutil.which("chromium")
        if not executable:
            cls.playwright.stop()
            if os.environ.get("APRIL_REQUIRE_UI_BROWSER")=="1":
                raise RuntimeError("APRIL_REQUIRE_UI_BROWSER requires an installed Chromium browser")
            raise unittest.SkipTest("An offline Chromium browser is not installed")
        try:
            cls.browser=cls.playwright.chromium.launch(executable_path=executable,headless=True,
                args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"])
        except Exception as exc:
            cls.playwright.stop()
            if os.environ.get("APRIL_REQUIRE_UI_BROWSER")=="1":
                raise RuntimeError("APRIL_REQUIRE_UI_BROWSER requires a runnable Chromium browser") from exc
            raise unittest.SkipTest("The installed Chromium browser cannot run in this environment")
        cls.ui_temporary=tempfile.TemporaryDirectory()
        cls.ui_file=Path(cls.ui_temporary.name)/"april-composed.html"
        cls.ui_file.write_text(HTML,encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close();cls.playwright.stop();cls.ui_temporary.cleanup()

    def setUp(self):
        self.context=self.browser.new_context(viewport={"width":1100,"height":760})
        self.page=self.context.new_page();self.errors=[]
        # Playwright re-evaluates string predicates inside later animation
        # frames. Use a function predicate so polling respects the real CSP
        # without requiring unsafe-eval or bypass_csp in browser tests.
        original_wait_for_function=self.page.wait_for_function
        def wait_for_function(expression, **kwargs):
            predicate=("aprilWaitArg => { const aprilWaitValue = (\n"+expression+
                "\n); return typeof aprilWaitValue === 'function' ? "
                "aprilWaitValue(aprilWaitArg) : aprilWaitValue; }")
            return original_wait_for_function(predicate, **kwargs)
        self.page.wait_for_function=wait_for_function
        self.page.on("pageerror",lambda error:self.errors.append(str(error)))
        self.page.route("http://**/*",lambda route:route.abort())
        self.page.route("https://**/*",lambda route:route.abort())
        self.page.add_init_script(MOCK+getattr(self,"EXTRA_MOCK",""))
        self.page.goto(self.ui_file.as_uri())
        self.page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        self.page.wait_for_function("state.connected && !localBusy")
        # Exercise legacy feature workflows with the supported expanded shortcut layout.
        # ChatShellBrowserTests separately exercises the default, compact experience.
        if getattr(self,"EXPANDED_SHELL",True):
            self.page.locator("#shell-expanded").click()
        self.page.get_by_role("button",name="Example chat",exact=True).click()
        self.page.wait_for_function("current==='chat1' && state.current_valid")
        ids=self.page.locator("[id]").evaluate_all("nodes=>nodes.map(node=>node.id)")
        self.assertEqual(len(ids),len(set(ids)),"Composed UI contains duplicate DOM IDs")

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors,[])


class WorkspaceBrowserTests(BrowserHarness):

    def test_auto_workflow_submits_only_the_existing_tool_selections(self):
        page=self.page
        page.locator("#experience").select_option("auto")
        page.locator("#web").uncheck()
        page.locator("#input").fill("Compare the current documentation")
        page.locator("#send").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='send') && !localBusy")
        options=page.evaluate("uiCalls.find(c=>c.name==='send').args[3]")
        self.assertTrue(options["auto_route"])
        self.assertEqual(options["mode"],"chat")
        self.assertFalse(options["web"])
        self.assertFalse(options["execute"])
        self.assertEqual(options["connector"],"")
        page.locator("#experience").select_option("code")
        self.assertFalse(page.evaluate("genOptions().auto_route"))
        self.assertEqual(page.evaluate("genOptions().mode"),"code")

    def test_search_suggestion_does_not_select_until_owner_clicks(self):
        page=self.page
        page.evaluate("""() => {
          const original=window.pywebview.api;
          window.pywebview.api=new Proxy(original,{get(target,key) {
            return key==="suggest_turn_tools" ? async()=>({value:{web:true,apps:[]}}) : target[key];
          }});
        }""")
        page.locator("#experience").select_option("auto")
        page.locator("#web").uncheck()
        page.locator("#input").fill("Today's weather")
        button=page.get_by_role("button",name="Search the web for this message")
        button.wait_for(state="visible",timeout=3000)
        self.assertFalse(page.evaluate("genOptions().web"))
        button.click()
        page.locator("#send").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='send') && !localBusy")
        self.assertTrue(page.evaluate("uiCalls.find(c=>c.name==='send').args[3].web"))
        self.assertFalse(page.evaluate("genOptions().web"))

    def test_turn_permissions_reset_after_send(self):
        page=self.page
        page.locator("#capabilities").click();page.locator("#execution-toggle").click()
        page.wait_for_function("state.capabilities.execution.enabled && !localBusy")
        page.locator('[data-close="capabilities-dialog"]').click()
        page.locator("#turn-options").click();page.locator("#tool-execute").check();page.locator("#connector").select_option("github")
        page.locator('[data-close="turn-options-dialog"]').click()
        page.locator("#input").fill("Inspect the project");page.locator("#send").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='send') && !localBusy")
        options=page.evaluate("uiCalls.find(c=>c.name==='send').args[3]")
        self.assertTrue(options["execute"]);self.assertEqual(options["connector"],"github")
        self.assertFalse(page.locator("#tool-execute").is_checked())
        self.assertEqual(page.locator("#connector").input_value(),"")

    def test_document_save_restore_and_ai_revision(self):
        page=self.page;page.locator("#documents").click();page.get_by_role("button",name=re.compile("Plan.*Revision 1")).click()
        page.wait_for_function("editor.id==='doc1' && !localBusy")
        page.locator("#document-body").fill("Changed paragraph");page.locator("#document-save").click()
        page.wait_for_function("editor.revision===2 && !localBusy")
        page.locator("#document-history").select_option("1");page.locator("#document-restore").click()
        page.wait_for_function("editor.revision===3 && !localBusy")
        self.assertEqual(page.locator("#document-body").input_value(),"Original paragraph")
        page.get_by_text("Revise with APRIL",exact=True).click();page.locator("#document-instruction").fill("Make it clearer")
        page.locator("#document-revise").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='revise_document') && !localBusy")
        page.get_by_role("button",name="Save to workspace",exact=True).click()
        page.wait_for_function("uiDocs.doc1.revision===4 && !localBusy")
        self.assertEqual(page.evaluate("uiDocs.doc1.body"),"Revised paragraph")

    def test_voice_and_evidence_remain_available_while_busy(self):
        page=self.page;page.locator("#voice-open").click();page.locator("#voice-start").click()
        page.wait_for_function("state.capabilities.voice.active && !localBusy")
        self.assertIn("Hello APRIL",page.locator("#voice-transcript").inner_text())
        page.evaluate("uiState.busy=true;uiState.capabilities.execution.running=true;refreshState()")
        page.wait_for_function("state.busy")
        self.assertFalse(page.locator("#voice-end").is_disabled())
        page.locator("#voice-end").click();page.wait_for_function("!state.capabilities.voice.active")
        page.locator('[data-close="voice-dialog"]').click();page.locator("#activity-open").click()
        page.wait_for_function("document.getElementById('activity-ledger').textContent.includes('Read repository')")
        self.assertIn("Publish branch",page.locator("#activity-ledger").inner_text())
        page.locator("#steer-text").fill("Check the failing test first");page.locator("#steer-send").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='steer_work')")

    def test_project_files_and_schedule_controls(self):
        page=self.page;page.locator("#project-knowledge").click()
        page.wait_for_function("knowledgeLoaded==='Work' && !localBusy")
        page.get_by_label("Link report.pdf to this project").check()
        page.wait_for_function("uiLinks.length===1 && !localBusy")
        page.locator("#project-retrieval").check();page.wait_for_function("state.projects[0].retrieval_enabled===1 && !localBusy")
        page.locator("#project-retrieval").uncheck();page.wait_for_function("state.projects[0].retrieval_enabled===0 && !localBusy")
        page.get_by_label("Link report.pdf to this project").uncheck()
        page.wait_for_function("uiLinks.length===0 && !localBusy && pendingProjectFile===null")
        self.assertEqual(page.evaluate("uiCalls.filter(c=>c.name==='set_project_retrieval').map(c=>c.args)"),[["Work",True],["Work",False]])
        self.assertEqual(page.evaluate("uiCalls.filter(c=>c.name==='link_project_file').map(c=>c.args)"),[["Work","file1",True],["Work","file1",False]])
        page.locator('[data-close="project-files-dialog"]').click();page.locator("#schedules").click()
        page.get_by_text("Schedule a new task",exact=True).click()
        page.locator("#schedule-title").fill("Daily research");page.locator("#schedule-prompt").fill("Summarize the project")
        page.locator("#schedule-when").fill("2027-01-01T09:00");page.locator("#schedule-add").click()
        page.wait_for_function("state.capabilities.schedules.length===1 && !localBusy")
        page.get_by_role("button",name="Pause",exact=True).click();page.wait_for_function("state.capabilities.schedules[0].state==='paused' && !localBusy")

    def test_project_choices_stay_visible_during_review_and_revert_on_failure(self):
        page=self.page;page.locator("#project-knowledge").click()
        page.wait_for_function("knowledgeLoaded==='Work' && !localBusy")
        page.evaluate("uiHoldActions=['set_project_retrieval','link_project_file']")
        retrieval=page.locator("#project-retrieval")
        retrieval.check();page.wait_for_function("!!uiPendingActions.set_project_retrieval")
        page.evaluate("refreshState()")
        self.assertTrue(retrieval.is_checked());self.assertTrue(retrieval.is_disabled())
        self.assertTrue(page.locator("#knowledge-project").is_disabled())
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='set_project_retrieval').args"),["Work",True])
        page.evaluate("uiPendingActions.set_project_retrieval({value:false})")
        page.wait_for_function("pendingProjectRetrieval===null && !localBusy")
        self.assertFalse(retrieval.is_checked());self.assertFalse(retrieval.is_disabled())
        self.assertEqual(page.evaluate("uiState.projects[0].retrieval_enabled"),0)
        link=page.get_by_label("Link report.pdf to this project")
        link.check();page.wait_for_function("!!uiPendingActions.link_project_file")
        page.evaluate("refreshState()")
        self.assertTrue(link.is_checked());self.assertTrue(link.is_disabled())
        page.evaluate("uiPendingActions.link_project_file({error:'Unable to link file.'})")
        page.wait_for_function("pendingProjectFile===null && !localBusy")
        self.assertFalse(link.is_checked());self.assertFalse(link.is_disabled())
        self.assertEqual(page.evaluate("uiLinks"),[])

    def test_responsive_dialogs_and_sync_error(self):
        page=self.page
        for width,height in ((1100,760),(720,480)):
            page.set_viewport_size({"width":width,"height":height})
            page.locator("#capabilities").click()
            box=page.locator("#capabilities-dialog").bounding_box()
            self.assertGreaterEqual(box["x"],0);self.assertLessEqual(box["x"]+box["width"],width+1)
            page.locator('[data-close="capabilities-dialog"]').click()
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),width+1)
        page.locator("#project-sharing").click()
        page.evaluate("uiState.capabilities.sync={error:'Selected sync folder is unavailable.',available_projects:[]};refreshState()")
        page.wait_for_function("document.getElementById('sync-status').textContent.includes('unavailable')")
        self.assertNotIn("undefined",page.locator("#sync-status").inner_text())


if __name__=="__main__":
    unittest.main()


class ChatShellBrowserTests(BrowserHarness):
    EXPANDED_SHELL=False


    def test_csp_blocks_dynamic_compilation_and_keeps_the_shell_usable(self):
        page = self.page
        # Schedule from normal page execution: debugger evaluation itself can
        # bypass CSP and would give a false result for an inline eval probe.
        page.evaluate("""() => {
            window.cspCompileResult = null;
            setTimeout(() => {
                try { new Function('return 42')(); window.cspCompileResult = 'allowed'; }
                catch (error) { window.cspCompileResult = error.name; }
            }, 0);
        }""")
        page.wait_for_function("window.cspCompileResult !== null")
        self.assertEqual(page.evaluate("window.cspCompileResult"), "EvalError")
        self.assertTrue(page.locator("#input").is_enabled())
        page.locator("#input").fill("A normal message under the strict script policy")
        page.locator("#send").click()
        page.wait_for_function("uiCalls.some(call => call.name === 'send') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(call => call.name === 'send').args[1]"),
            "A normal message under the strict script policy")


    def test_chat_menus_close_on_compact_transition_and_outside_pointer(self):
        page = self.page
        page.locator("#shell-expanded").click()
        self.assertGreater(page.locator("#history details.chat-menu[open]").count(), 0)
        page.locator("#shell-expanded").click()
        self.assertEqual(page.locator("#history details.chat-menu[open]").count(), 0)
        page.locator("#history details.chat-menu summary").first.click()
        self.assertEqual(page.locator("#history details.chat-menu[open]").count(), 1)
        page.locator("#main").click(position={"x": 300, "y": 70})
        self.assertEqual(page.locator("#history details.chat-menu[open]").count(), 0)

    def test_chat_menu_escape_restores_summary_focus(self):
        page = self.page
        page.evaluate("""() => {
            uiState.chats.push({id:'chat2',title:'Other chat',project:'Work',archived:0});
            return refreshState();
        }""")
        summaries = page.locator("#history details.chat-menu summary")
        summaries.nth(1).click()
        self.assertEqual(page.locator("#history details.chat-menu[open]").count(), 1)
        self.assertTrue(summaries.nth(1).evaluate("node => node.parentElement.open"))
        page.keyboard.press("Escape")
        self.assertEqual(page.locator("#history details.chat-menu[open]").count(), 0)
        self.assertTrue(summaries.nth(1).evaluate("node => node === document.activeElement"))

    def show_workspace_draft(self,message_id=110):
        self.page.evaluate("""messageId => {
            uiState.messages=[{id:messageId,role:"assistant",body:"A generated draft",status:"complete",attachments:[],
                html:'<section class="rich-card draft-block"><strong>Generated draft</strong><textarea class="draft-text">Saved draft text</textarea><div class="rich-actions"><button class="draft-copy">Copy draft</button><button class="draft-save">Save DOCX</button></div></section>'}];
            return refreshState();
        }""",message_id)
        self.page.get_by_role("button",name="Save to workspace",exact=True).wait_for(state="visible")

    def open_saved_document(self):
        self.page.locator("#documents").click()
        self.page.locator("#document-list .document-item").first.click()
        self.page.wait_for_function("editor.id==='doc1' && !localBusy")

    def test_saving_draft_preserves_dirty_document_until_confirmed_open(self):
        page=self.page;self.show_workspace_draft();self.open_saved_document()
        page.locator("#document-title").fill("Unsaved title")
        page.locator("#document-body").fill("Unsaved paragraph")
        page.get_by_role("button",name="Save to workspace",exact=True).click()
        opened=page.get_by_role("button",name="Saved · open document",exact=True)
        opened.wait_for(state="visible")
        self.assertEqual(page.evaluate("editor.id"),"doc1")
        self.assertEqual(page.locator("#document-title").input_value(),"Unsaved title")
        self.assertEqual(page.locator("#document-body").input_value(),"Unsaved paragraph")
        self.assertEqual(page.evaluate("uiDocs.doc1.body"),"Original paragraph")
        self.assertEqual(page.evaluate("uiDocs.doc2.body"),"Saved draft text")
        opened.click()
        page.locator('#modal button[value="cancel"]').click()
        self.assertEqual(page.evaluate("editor.id"),"doc1")
        self.assertEqual(page.locator("#document-title").input_value(),"Unsaved title")
        self.assertEqual(page.locator("#document-body").input_value(),"Unsaved paragraph")
        opened.click();page.locator("#modal-confirm").click()
        page.wait_for_function("editor.id==='doc2' && !localBusy")
        self.assertEqual(page.locator("#document-title").input_value(),"Generated draft")
        self.assertEqual(page.locator("#document-body").input_value(),"Saved draft text")
        self.assertFalse(page.evaluate("editorDirty()"))

    def assert_pending_save_keeps_editor(self,field,value):
        page=self.page;self.show_workspace_draft(111);self.open_saved_document()
        page.evaluate("draftDocuments.set('chat1:111:0',{chat:'chat1',id:'doc1',revision:1});uiHoldActions=['save_document']")
        page.get_by_role("button",name="Save to workspace",exact=True).click()
        page.wait_for_function("!!uiPendingActions.save_document")
        page.locator(field).fill(value)
        page.evaluate("uiHoldActions=[];uiPendingActions.save_document({value:true})")
        page.get_by_role("button",name="Saved · open document",exact=True).wait_for(state="visible")
        self.assertEqual(page.locator(field).input_value(),value)
        self.assertEqual(page.evaluate("[editor.id,editor.revision]"),["doc1",1])
        self.assertTrue(page.evaluate("editorDirty()"))
        self.assertEqual(page.evaluate("[uiDocs.doc1.title,uiDocs.doc1.body,uiDocs.doc1.revision]"),
                         ["Generated draft","Saved draft text",2])

    def reload_saved_draft_with_dirty_editor(self):
        page=self.page;self.show_workspace_draft(112)
        page.get_by_role("button",name="Save to workspace",exact=True).click()
        page.get_by_role("button",name="Saved · open document",exact=True).click()
        page.wait_for_function("editor.id==='doc2' && !localBusy")
        page.evaluate("select(null)")
        page.wait_for_function("current===null && !state.current_valid && !localBusy")
        page.evaluate("select('chat1')")
        page.wait_for_function("current==='chat1' && state.current_valid && !localBusy")
        page.locator("#documents").click()
        page.locator("#document-list .document-item").filter(has_text="Generated draft").click()
        page.wait_for_function("editor.id==='doc2' && !localBusy")
        page.locator(".draft-text").fill("Revised draft text")
        page.locator("#document-title").fill("Unsaved document title")
        page.locator("#document-body").fill("Unsaved document text")

    def test_same_document_draft_save_requires_discard_approval(self):
        page=self.page;self.reload_saved_draft_with_dirty_editor()
        saves=page.evaluate("uiCalls.filter(call=>call.name==='save_document').length")
        button=page.get_by_role("button",name="Save to workspace",exact=True)
        button.click();page.locator('#modal button[value="cancel"]').click()
        self.assertEqual(page.evaluate("uiCalls.filter(call=>call.name==='save_document').length"),saves)
        self.assertEqual(page.evaluate("editor.id"),"doc2")
        self.assertEqual(page.locator("#document-title").input_value(),"Unsaved document title")
        self.assertEqual(page.locator("#document-body").input_value(),"Unsaved document text")
        self.assertEqual(page.evaluate("uiDocs.doc2.body"),"Saved draft text")
        button.click();page.locator("#modal-confirm").click()
        page.wait_for_function("editor.id==='doc2' && editor.revision===2 && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.filter(call=>call.name==='save_document').length"),saves+1)
        self.assertEqual(page.locator("#document-title").input_value(),"Generated draft")
        self.assertEqual(page.locator("#document-body").input_value(),"Revised draft text")
        self.assertEqual(page.evaluate("uiDocs.doc2.body"),"Revised draft text")
        self.assertFalse(page.evaluate("editorDirty()"))

    def test_confirmed_same_document_save_preserves_new_pending_edits(self):
        page=self.page;self.reload_saved_draft_with_dirty_editor()
        page.evaluate("uiHoldActions=['save_document']")
        page.get_by_role("button",name="Save to workspace",exact=True).click()
        page.locator("#modal-confirm").click()
        page.wait_for_function("!!uiPendingActions.save_document")
        self.assertEqual(page.locator("#document-body").input_value(),"Saved draft text")
        page.locator("#document-title").fill("New title while saving")
        page.locator("#document-body").fill("New text while saving")
        page.evaluate("uiHoldActions=[];uiPendingActions.save_document({value:true})")
        page.get_by_role("button",name="Saved · open document",exact=True).wait_for(state="visible")
        self.assertEqual(page.locator("#document-title").input_value(),"New title while saving")
        self.assertEqual(page.locator("#document-body").input_value(),"New text while saving")
        self.assertEqual(page.evaluate("[editor.id,editor.revision]"),["doc2",1])
        self.assertTrue(page.evaluate("editorDirty()"))
        self.assertEqual(page.evaluate("[uiDocs.doc2.body,uiDocs.doc2.revision]"),["Revised draft text",2])

    def test_save_draft_preserves_body_changed_while_save_is_pending(self):
        self.assert_pending_save_keeps_editor("#document-body","Edited while saving")

    def test_save_draft_preserves_title_changed_while_save_is_pending(self):
        self.assert_pending_save_keeps_editor("#document-title","Renamed while saving")

    def assert_panel_fits(self,selector):
        sizes=self.page.evaluate("""() => ({
            main:document.getElementById('main').getBoundingClientRect().width,
            input:document.getElementById('input').getBoundingClientRect().width,
            width:innerWidth,
            panels:Array.from(document.querySelectorAll('.shell-dock[open],#studio:not([hidden])'),
                node=>({id:node.id,left:node.getBoundingClientRect().left,right:node.getBoundingClientRect().right}))
        })""")
        self.assertGreaterEqual(sizes["main"],320)
        self.assertGreaterEqual(sizes["input"],200)
        self.assertEqual([panel["id"] for panel in sizes["panels"]],[selector.removeprefix("#")])
        for panel in sizes["panels"]:
            self.assertGreaterEqual(panel["left"],0)
            self.assertLessEqual(panel["right"],sizes["width"])

    def test_document_and_studio_transitions_preserve_edits_and_fit_viewport(self):
        page=self.page;self.open_saved_document()
        for width in (1480,1280,1100,1000,900):
            with self.subTest(width=width):
                page.set_viewport_size({"width":width,"height":900})
                page.evaluate("useDocument(uiDocs.doc1)")
                page.locator("#documents").click()
                title=f"Unsaved title at {width}";body=f"Unsaved paragraph at {width}"
                page.locator("#document-title").fill(title);page.locator("#document-body").fill(body)
                self.assert_panel_fits("#documents-dialog")
                page.locator("#studio-open").click()
                self.assertTrue(page.locator("#modal").evaluate("node=>node.open"))
                self.assertTrue(page.locator("#studio").is_hidden())
                page.locator('#modal button[value="cancel"]').click()
                self.assertTrue(page.locator("#documents-dialog").evaluate("node=>node.open"))
                self.assertEqual(page.locator("#document-title").input_value(),title)
                self.assertEqual(page.locator("#document-body").input_value(),body)
                self.assert_panel_fits("#documents-dialog")
                page.locator("#studio-open").click();page.locator("#modal-confirm").click()
                page.wait_for_function("!document.getElementById('documents-dialog').open && !document.getElementById('studio').hidden")
                self.assert_panel_fits("#studio")
                self.assertEqual(page.evaluate("editor.id"),"doc1")
                self.assertEqual(page.locator("#document-title").input_value(),title)
                self.assertEqual(page.locator("#document-body").input_value(),body)
                page.locator("#documents").click()
                page.wait_for_function("document.getElementById('documents-dialog').open && document.getElementById('studio').hidden")
                self.assert_panel_fits("#documents-dialog")
                self.assertEqual(page.locator("#document-title").input_value(),title)
                self.assertEqual(page.locator("#document-body").input_value(),body)
                self.assertTrue(page.evaluate("editorDirty()"))
                self.assertEqual(page.evaluate("uiDocs.doc1.body"),"Original paragraph")

    def test_studio_and_code_dock_close_each_other_in_both_opening_orders(self):
        page=self.page
        page.evaluate("""() => {
            uiState.messages=[{id:124,role:"assistant",body:"Code example",status:"complete",attachments:[],
                html:'<pre><code class="language-js">const example = 1;</code></pre>'}];
            return refreshState();
        }""")
        for width in (1480,1280):
            with self.subTest(width=width):
                page.set_viewport_size({"width":width,"height":900})
                page.locator("#studio-open").click();self.assert_panel_fits("#studio")
                page.get_by_role("button",name="Open code",exact=True).click()
                self.assertTrue(page.locator("#studio").is_hidden())
                self.assert_panel_fits("#shell-code-dialog")
                page.locator("#studio-open").click()
                self.assertFalse(page.locator("#shell-code-dialog").evaluate("node=>node.open"))
                self.assert_panel_fits("#studio")
                page.locator("#studio-close").click()

    def test_studio_work_in_progress_requires_confirmation_before_documents(self):
        page=self.page
        page.locator("#studio-open").click()
        page.locator("#studio-text").evaluate("node=>node.value='Preserve this revision text'")
        self.assertTrue(page.evaluate("window.aprilStudioBusy()"))
        page.locator("#documents").click()
        self.assertEqual(page.locator("#modal-title").inner_text(),"Close GitHub studio?")
        self.assertEqual(page.locator("#modal-note").inner_text(),"The running preview or recording will stop.")
        page.locator('#modal button[value="cancel"]').click()
        self.assertFalse(page.locator("#studio").is_hidden())
        self.assertEqual(page.locator("#studio-text").input_value(),"Preserve this revision text")
        self.assertFalse(page.locator("#documents-dialog").evaluate("node=>node.open"))
        page.locator("#documents").click();page.locator("#modal-confirm").click()
        page.wait_for_function("document.getElementById('studio').hidden && document.getElementById('documents-dialog').open")
        self.assertEqual(page.locator("#studio-text").input_value(),"")
        self.assertFalse(page.evaluate("window.aprilStudioBusy()"))

    def test_empty_studio_closes_for_documents_without_confirmation(self):
        page=self.page
        page.locator("#studio-open").click()
        self.assertFalse(page.evaluate("window.aprilStudioBusy()"))
        page.locator("#documents").click()
        page.wait_for_function("document.getElementById('studio').hidden && document.getElementById('documents-dialog').open")
        self.assertFalse(page.locator("#modal").evaluate("node=>node.open"))

    def test_compact_navigation_and_composer_keep_original_controls(self):
        page=self.page
        self.assertFalse(page.locator("#workspace-folder").is_visible())
        self.assertFalse(page.locator("#capabilities").is_visible())
        page.locator("#shell-tools-toggle").click()
        self.assertTrue(page.locator("#workspace-folder").is_visible())
        self.assertTrue(page.locator("#turn-options").is_visible())
        page.locator("#turn-options").click()
        self.assertTrue(page.locator("#turn-options-dialog").evaluate("node=>node.open"))
        page.locator('[data-close="turn-options-dialog"]').click()
        page.locator("#shell-account-toggle").click()
        self.assertTrue(page.locator("#capabilities").is_visible())
        page.locator("#shell-account-toggle").click()
        page.locator("#shell-sidebar-toggle").click()
        self.assertFalse(page.locator("#side").is_visible())
        page.locator("#shell-sidebar-toggle").click()
        self.assertTrue(page.locator("#side").is_visible())

    def test_incremental_stream_preserves_completed_turn_and_draft(self):
        page=self.page
        page.evaluate("""() => {
            uiState.messages=[
                {id:100,role:"assistant",body:"First reply",html:"<p>First reply</p>",status:"complete",attachments:[]},
                {id:101,role:"assistant",body:"Streaming",html:"<p>Streaming</p>",status:"streaming",attachments:[]}];
            uiState.busy=true;
        }""")
        page.wait_for_function("document.querySelectorAll('#messages .turn').length===2 && state.busy")
        page.evaluate("window.firstTurn=document.querySelector('#messages .turn')")
        page.locator("#input").fill("A draft for later")
        self.assertTrue(page.locator("#send").is_disabled())
        page.evaluate("uiState.messages[1].body='Streaming more';uiState.messages[1].html='<p>Streaming more</p>'")
        page.wait_for_function("document.querySelector('#messages').textContent.includes('Streaming more')")
        self.assertTrue(page.evaluate("window.firstTurn===document.querySelector('#messages .turn')"))
        self.assertEqual(page.locator("#input").input_value(),"A draft for later")
        page.locator("#input").press("Enter")
        self.assertFalse(page.evaluate("uiCalls.some(call=>call.name==='send_followup')"))
        page.evaluate("uiState.busy=false;uiState.messages[1].status='complete'")
        page.wait_for_function("!state.busy && !document.getElementById('send').disabled")

    def test_empty_layout_and_narrow_sidebar(self):
        page=self.page
        page.wait_for_function("document.getElementById('main').classList.contains('shell-empty')")
        for width,height in [(1100,760),(760,600),(390,700)]:
            page.set_viewport_size({"width":width,"height":height})
            box=page.locator(".composer").bounding_box()
            self.assertGreater(box["width"],220)
            self.assertGreaterEqual(box["x"],0)
            self.assertLessEqual(box["x"]+box["width"],width+1)
            self.assertLess(box["y"],height*.75)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth"))
        self.assertFalse(page.locator("#side").is_visible())
        page.locator("#shell-sidebar-toggle").click()
        self.assertTrue(page.locator("#side").is_visible())
        page.locator("#shell-side-close").click()

    def test_code_viewer_is_text_only_and_docks(self):
        page=self.page
        page.evaluate("""() => {
            uiState.messages=[{id:102,role:"assistant",body:"example",status:"complete",attachments:[],
            html:'<pre><code class="language-js">const x = "&lt;script&gt;";</code></pre>'}];
        }""")
        page.get_by_role("button",name="Open code",exact=True).click()
        self.assertTrue(page.locator("#shell-code-dialog").evaluate("node=>node.open && node.classList.contains('shell-dock')"))
        self.assertIn("<script>",page.locator("#shell-code-content").inner_text())
        self.assertEqual(page.locator("#shell-code-dialog script").count(),0)
        self.assertTrue(page.locator("#input").is_enabled())
        page.locator("#shell-code-close").click()
        self.assertFalse(page.locator("#shell-code-dialog").evaluate("node=>node.open"))

