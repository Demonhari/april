"""Offline behavior, account boundaries and failure cases for the desktop workflows."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import AsyncMock,Mock,patch
import httpx

from capture_capabilities import Capture
from chat import ChatError
from deploy.sharing.team import team
from desktop_workflows import route_skills,set_rule
from generation import generation_options
from interactive_preview import configure_context,load_preview_page,preview_document,service_preview_api
from isolated_checks import CHECKS
from persistent_capabilities import persistent_request
from pull_desk import fetch,merge_requests
from remote_client import RemoteError,endpoint_url,worker_endpoint
from site_bundle import bundle
from site_host import configuration,live_digest
from site_releases import activate,current,stage
from tests import test_capability_integration as integration
from tests.test_ui_workspace import BrowserHarness
from work_observation import describe_button
from worker_ssh import WorkerSSH,arguments,read_reply

TOKEN="sk-"+"x"*32
SHA="a"*40
FILES={"index.html":b'<title>Loading</title><body><output></output><script type="module" src="/src/main.js"></script>',
       "src/main.js":b'import { label } from "./components/label.js";document.title=label;document.querySelector("output").textContent=label;',
       "src/components/label.js":b'export {label} from "../../constants.js";',
       "constants.js":b'export const label="nested-module-test"',
       "other.js":b'private'}

class OfflineTests(unittest.TestCase):
    def test_nested_graph_and_missing_resources(self):
        source,missing=bundle(FILES)
        self.assertEqual(missing,0)
        self.assertEqual(set(source.modules),{"src/main.js","src/components/label.js","constants.js"})
        self.assertNotIn("private",source)
        self.assertEqual(bundle({k:v for k,v in FILES.items() if k!="constants.js"})[1],1)
        self.assertEqual(bundle(FILES|{"constants.js":b'import "https://example.org/demo.js"'})[1],1)
        self.assertNotIn("april-preview.invalid",preview_document(str(source)))
        self.assertEqual(bundle(FILES|{"constants.js":b'import "./src/main.js"'})[1],0)

    def test_extended_limits_need_opt_in(self):
        settings={"max_segments":96,"max_minutes":1440,"mode":"work","auto_continue":True}
        with self.assertRaises(ChatError):
            generation_options(settings)
        self.assertEqual(generation_options(settings|{"long_session":True})["max_minutes"],1440)
        for extra in ({"mode":"chat"},{"auto_continue":False},{"max_minutes":1441},{"max_segments":97}):
            with self.assertRaises(ChatError):
                generation_options(settings|{"long_session":True}|extra)

    def test_public_api_is_explicit_bounded_and_only_complete_text(self):
        calls=[]
        def handler(req):
            calls.append(req)
            self.assertEqual(req.url.host,"api.openai.com")
            self.assertEqual(req.headers["Authorization"],"Bearer "+TOKEN)
            row={"type":"message","role":"assistant","content":[{"type":"output_text","text":"answer "+TOKEN}]}
            return httpx.Response(200,json={"id":"resp_job","status":["queued","completed","cancelled"][len(calls)-1],"output":[row]})
        transport=httpx.MockTransport(handler)
        self.assertEqual(persistent_request(TOKEN,"start",prompt="Goal",transport=transport),("resp_job","queued",""))
        payload=json.loads(calls[0].content)
        self.assertEqual(payload["reasoning"],{"experimental":{"persistent":{"deadline":"24h"}}})
        self.assertEqual(payload["tools"],[{"type":"clock"}])
        self.assertTrue(payload["background"])
        self.assertEqual(persistent_request(TOKEN,"check","resp_job",transport=transport)[2],"answer [redacted]")
        self.assertFalse(persistent_request(TOKEN,"cancel","resp_job",transport=transport)[2])
        self.assertEqual([c.method for c in calls],["POST","GET","POST"])
        self.assertEqual(calls[-1].url.path,"/v1/responses/resp_job/cancel")
        with self.assertRaises(ChatError):
            persistent_request(TOKEN,"cancel","resp_job/other",transport=transport)
        self.assertEqual(len(calls),3)

    def test_unknown_submission_no_retries(self):
        f=Mock(return_value=httpx.Response(307,headers={"Location":"https://example.org"}))
        with self.assertRaises(ChatError):
            persistent_request(TOKEN,"start",prompt="Goal",transport=httpx.MockTransport(f))
        self.assertEqual(f.call_count,1)

    def test_quiet_meetings_stop_only_after_speech(self):
        now=[1]
        cap=Capture("account","chat","meeting","",clock=lambda:now[0])
        cap.quiet_stop=True
        now[0]=cap.last=310
        self.assertFalse(cap.expired())
        cap.phrase("mic",0,"Hello")
        now[0]=cap.last=490
        cap.phrase("mic",0,"Hello")
        self.assertTrue(cap.expired())
        cap.quiet_stop=False
        self.assertFalse(cap.expired())

    def test_demo_never_records_values_or_arbitrary_titles(self):
        adapter=Mock()
        fields={"AXRole":"AXButton","AXTitle":"Payroll 2026","AXValue":"confidential"}
        adapter._attribute=lambda ref,key,default=None:fields.get(key,default)
        self.assertEqual(describe_button(adapter,1),"Button")
        fields["AXTitle"]="Save"
        self.assertIn("save",describe_button(adapter,1))
        fields["AXProtectedContent"]=True
        self.assertFalse(describe_button(adapter,1))
        fields.update(AXRole="AXTextField",AXProtectedContent=False)
        self.assertFalse(describe_button(adapter,1))

    def test_board_roles_conflicts_claim_and_recurrence(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        accounts={user:{"projects":{"site":role},"sha256":hashlib.sha256((user*43).encode()).hexdigest()}
                  for user,role in zip("oecv",["owner","editor","commenter","viewer"])}
        def call(actor,op,**fields):
            with patch.dict(os.environ,{"APRIL_TEAM_ACCOUNTS":json.dumps(accounts)}):
                return team(db,actor*43,dict(action=op,project="site",**fields),1000)
        self.assertEqual(call("v","board")[1]["version"],1)
        self.assertEqual(call("c","context",version=1,body="secret")[0],403)
        self.assertEqual(call("o","context",version=1,body="Roadmap")[0],200)
        self.assertEqual(call("c","post",version=1,body="old")[0],409)
        self.assertEqual(call("c","post",version=2,body="@APRIL Please review")[0],200)
        r=call("e","schedule",version=3,body="Daily report")[1]
        self.assertEqual(r["tasks"][0]["id"],3)
        self.assertEqual(call("e","claim",version=4,id=3)[0],200)
        self.assertEqual(call("o","complete",version=5,id=3)[0],409)
        self.assertEqual(call("e","complete",version=5,id=3)[1]["tasks"][0]["due"],87400)
        self.assertEqual(call("e","claim",version=6,id=3)[0],409)
        self.assertEqual(call("o","retire",version=6,id=3)[1]["tasks"],[])

    def test_managed_release_integrity_and_rollback(self):
        with tempfile.TemporaryDirectory() as d:
            export=Path(d)
            root=export/"published"
            root.mkdir()
            (export/"site").mkdir()
            def create(data):
                rows=[dict(path="index.html",bytes=len(data),sha256=hashlib.sha256(data).hexdigest())]
                digest=hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(",",":")).encode()).hexdigest()
                (export/"manifest.json").write_text(json.dumps({"files":rows,"build_digest":digest}))
                (export/"site/index.html").write_bytes(data)
                return stage(root,export)
            a=create(b"first")
            b=create(b"second")
            self.assertEqual(current(root),"none")
            activate(root,a,"none")
            with self.assertRaises(ValueError):
                activate(root,b,"none")
            activate(root,b,a)
            activate(root,a,b)
            self.assertEqual((root/"live/index.html").read_bytes(),b"first")
            with self.assertRaises(ValueError):
                activate(root,"../unsafe",a)
            (root/b/"index.html").write_text("unexpected")
            with self.assertRaises(ValueError):
                activate(root,b,a)
            self.assertEqual(current(root),a)
            self.assertIn("releases.py",configuration("web.example.org","restricted"))
            self.assertIn("/srv/live",configuration("web.example.org","public",True)["Caddyfile.releases"])

class ConnectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_fixed_ssh_worker_and_bounded_http(self):
        endpoint="ssh://operator@example.org"
        self.assertEqual(worker_endpoint(endpoint),endpoint)
        self.assertEqual(arguments(endpoint)[-3:],["-W","127.0.0.1:8769","operator@example.org"])
        self.assertIn("StrictHostKeyChecking=yes",arguments(endpoint))
        for bad in (endpoint+":123",endpoint+"/path","ssh://-bad@host",endpoint+";command"):
            with self.assertRaises(RemoteError):
                WorkerSSH(bad)
        with self.assertRaises(RemoteError):
            endpoint_url(endpoint)
        for header in (b"Content-Length: 2",b"Content-Length: 1000001",b"Content-Length: 2\r\nContent-Length: 2"):
            reader=asyncio.StreamReader()
            reader.feed_data(b"HTTP/1.0 200 OK\r\n"+header+b"\r\n\r\n{}")
            reader.feed_eof()
            if header==b"Content-Length: 2":
                self.assertEqual((await read_reply(reader)).json(),{})
            else:
                with self.assertRaises(ValueError):
                    await read_reply(reader)

    async def test_review_providers_are_separate(self):
        def lookup(request):
            self.assertEqual(request.method,"GET")
            if request.url.host=="api.github.com":
                self.assertEqual(request.url.params["q"],"is:pr is:open team-review-requested:org/team")
                return httpx.Response(200,json={"items":[]})
            self.assertEqual(request.url.host,"gitlab.com")
            self.assertNotIn("Authorization",request.headers)
            self.assertEqual(request.headers["PRIVATE-TOKEN"],TOKEN)
            if request.url.path.endswith("/diffs"):
                return httpx.Response(200,json=[{"new_path":"app.py","diff":"@@ -1 +1 @@\n-a\n+b"}])
            return httpx.Response(200,json={"iid":4,"title":"Review","sha":SHA,"target_branch":"main"})
        transport=httpx.MockTransport(lookup)
        self.assertFalse((await fetch("org/team",0,"team","gh",transport))["items"])
        result=await merge_requests("org/sub/project",4,TOKEN,transport)
        self.assertEqual(result["files"][0]["path"],"app.py")
        self.assertNotIn(TOKEN,str(result))

    async def test_marker_no_redirects(self):
        digest="f"*64
        self.assertEqual(await live_digest("web.example.org",httpx.MockTransport(
            lambda req:httpx.Response(200,content=digest+"\n"))),digest)
        with self.assertRaises(ChatError):
            await live_digest("web.example.org",httpx.MockTransport(lambda req:httpx.Response(302)))


class WorkflowTests(unittest.TestCase):
    setUp=integration.CapabilityIntegrationTests.setUp
    tearDown=integration.CapabilityIntegrationTests.tearDown

    def test_approvals_and_unconfirmed_submission_survive_reload(self):
        b=self.bridge
        with patch("persistent_capabilities.secret_prompt",return_value=TOKEN):
            self.assertTrue(b.persistent_task(self.chat,"connect")["value"]["connected"])
        with patch("persistent_capabilities.persistent_request",side_effect=ChatError("Unconfirmed")) as request:
            with patch.object(b,"_confirm_native",return_value=False):
                self.assertFalse(b.persistent_task(self.chat,"start","","Hello")["value"])
            request.assert_not_called()
            self.assertIn("error",b.persistent_task(self.chat,"start","","Hello"))
            row=b.persistent_task(self.chat,"list")["value"]["tasks"][0]
            self.assertEqual(row["status"],"submission uncertain")
            self.assertIn("error",b.persistent_task(self.chat,"check",row["id"]))
            self.assertEqual(request.call_count,1)
            other=b.new_chat()["value"]
            self.assertFalse(b.persistent_task(other,"view",row["id"])["value"])
            self.assertNotIn(TOKEN,str(row))

    def test_durable_approved_scope_and_check_results(self):
        b=self.bridge
        with patch("persistent_capabilities.secret_prompt",return_value=TOKEN):
            b.persistent_task(self.chat,"connect")
        with patch("persistent_capabilities.persistent_request",side_effect=[
                ("resp_job","queued",""),("resp_job","completed","answer")]) as request:
            row=b.persistent_task(self.chat,"start","","Hello")["value"]["tasks"][0]
            self.assertEqual(row["status"],"queued")
            b.persistent_task(self.chat,"check",row["id"])
            self.assertEqual(b.persistent_task(self.chat,"view",row["id"])["value"]["answer"],"answer")
            self.assertIn("error",b.persistent_task(self.chat,"cancel",row["id"]))
            self.assertEqual(request.call_count,2)

    def test_review_state_is_pinned_to_head(self):
        b=self.bridge
        self.assertEqual(b.review_marks("org/repo",7,SHA,"",True)["value"]["items"][0]["number"],7)
        b.review_marks("org/repo",7,SHA,"file.js",True)
        self.assertEqual(b.review_marks("org/repo",7,SHA)["value"]["viewed"],["file.js"])
        self.assertEqual(b.review_marks("org/repo",7,"b"*40)["value"]["viewed"],[])
        self.assertEqual(b.review_marks("org/repo",7,SHA,"",False)["value"]["items"],[])

    def test_semantic_only_by_approval_and_active_revision(self):
        b=self.bridge
        skill=b.workflow_skill(self.chat,"Review","Check the code")["value"]
        save=lambda value:set_rule(b.skills,"owner",skill["id"],1,value,lambda *_:True)
        with patch("semantic_recall.score_candidates",return_value={"scores":{0:.92}}) as score:
            save("review changes")
            self.assertFalse(route_skills(b.skills,"owner","look for regressions",[]))
            score.assert_not_called()
            save("~review changes")
            self.assertEqual(route_skills(b.skills,"owner","look for regressions",[])[0]["id"],skill["id"])
            self.assertFalse(route_skills(b.skills,"owner","look for regressions",[skill["id"]]))
            score.assert_called_once()

    def test_memory_excludes_notes_and_meeting_requires_mic(self):
        b=self.bridge
        log=lambda op,value="":b.activity_log(self.chat,op,value,False,True)["value"]
        log("start","Xcode, Zoom")
        log("note","confidential")
        with patch("activity_capabilities.foreground",side_effect=["Xcode","Zoom","Zoom","Xcode"]),\
             patch("activity_capabilities.microphone_in_use",side_effect=[False,True]):
            self.assertEqual([log("tick")["call"] for _ in range(4)],[False,False,True,False])
        self.assertTrue(log("stop"))
        rows=b.store.memory_list("owner")
        self.assertIn("Xcode",str(rows))
        self.assertNotIn("confidential",str(rows))

    def test_timed_checkins_are_finite_and_scoped(self):
        b=self.bridge
        agent=b._personal_agent_store()
        task=b.store.work_add("owner","Initial","Review release","work")
        goal=agent.save("owner",{"title":"Releases","objective":"Review changes","cadence_seconds":3600,
                                 "work_ids":[task],"schedule_ids":[]})
        fn=lambda count:b.responsibility_timer(goal["id"],goal["revision"],goal["review_digest"],"model",15,count)
        self.assertTrue(fn(1)["value"])
        timer=next(iter(b._checkins.values()))
        with patch.object(b,"_start",return_value={"value":True}) as start:
            self.assertFalse(b._tick_checkins())
            timer["due"]=0
            self.assertTrue(b._tick_checkins())
            self.assertFalse(b._tick_checkins())
            self.assertEqual(start.call_count,1)
            self.assertEqual(start.call_args.kwargs["_turn_materials"],([],None))
        fn(0)
        self.assertFalse(b._checkins)

    def test_reusable_worker_scope_and_previous_job(self):
        b=self.bridge
        code={"repository":"org/project","branch":"main","base_sha":SHA,"paths":[],"check":CHECKS[0],
              "project":{"root":"app","previous":"","packages":False,"track_branch":False}}
        value={"title":"Test","prompt":"Check","model":"model","web":False,"providers":["github"],"code":code}
        job={"id":"c"*32,"state":"completed","spec":value}
        with patch.object(b.remote_work,"connection_identity",return_value="one"),\
             patch.object(b.remote_work,"config",return_value={"endpoint":"https://host.example.org"}),\
             patch.object(b.remote_work,"submit",AsyncMock(return_value=job)),\
             patch.object(b.remote_work,"request",AsyncMock(return_value=job)):
            self.assertEqual(b.worker_environment("save","backend",code)["value"],["backend"])
            self.assertEqual(b.submit_remote_job(value)["value"]["id"],job["id"])
            loaded=b.worker_environment("load","backend")["value"]
            self.assertEqual(loaded["code"]["project"]["previous"],job["id"])
            self.assertFalse(loaded["pending"])
        with patch.object(b.remote_work,"connection_identity",return_value="two"):
            self.assertFalse(b.worker_environment("list")["value"])

    def test_outlook_uses_own_token_and_skips_cancelled(self):
        b=self.bridge
        result={"events":[{"subject":"skip","isCancelled":True},{"subject":"Go","start":{"dateTime":"12:00"}}]}
        with patch.object(b.connections,"token",return_value="ms-token") as token,\
             patch("extra_connectors.read_extra",AsyncMock(return_value=result)) as read:
            self.assertEqual(b.meeting_events(self.chat,"microsoft")["value"],[{"title":"Go","when":"12:00"}])
            token.assert_called_once_with("owner","microsoft")
            self.assertEqual(read.await_args.args[0],"microsoft")

    def test_watch_reloads_changed_folder_and_disallows_use_after_close(self):
        b=self.bridge
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder).resolve()
            b.code_workspace.enable("owner",path,lambda _:True)
            (path/"index.html").write_text("<p>First</p>")
            with patch.object(b,"_pick",return_value=path),\
                 patch("studio_capabilities.InteractivePreview",side_effect=lambda owner,source:Mock(owner=owner)) as runtime:
                item=b.local_site_preview(self.chat)["value"]
                ident=item["session_id"]
                b._interactive_preview.local_watch["next"]=0
                self.assertEqual(b.local_site_preview(self.chat,ident)["value"],{"unchanged":True})
                (path/"index.html").write_text("<p>Second</p>")
                b._interactive_preview.local_watch["next"]=0
                changed=b.local_site_preview(self.chat,ident)["value"]
                self.assertNotEqual(changed["commit"],item["commit"])
                self.assertIn("error",b.local_site_preview(self.chat,ident))
                b.close_interactive_preview(changed["session_id"])
                self.assertIn("error",b.local_site_preview(self.chat,changed["session_id"]))
                self.assertEqual(runtime.call_count,2)

    def test_changed_workspace_cannot_inherit_preview_grant(self):
        b=self.bridge
        with tempfile.TemporaryDirectory() as one,tempfile.TemporaryDirectory() as two:
            path=Path(one).resolve()
            b.code_workspace.enable("owner",path,lambda _:True)
            (path/"index.html").write_text("Example")
            with patch.object(b,"_pick",return_value=path),\
                 patch("studio_capabilities.InteractivePreview",return_value=Mock(owner="owner")):
                item=b.local_site_preview(self.chat)["value"]
                b.code_workspace.enable("owner",Path(two).resolve(),lambda _:True)
                self.assertIn("error",b.local_site_preview(self.chat,item["session_id"]))

    def test_paired_task_cancellation_excludes_other_tasks(self):
        from types import SimpleNamespace
        b=self.bridge
        import time
        b._pair=session=SimpleNamespace(owner="owner",ids=(self.chat,),model="model",remaining=1,
            until=time.monotonic()+60,pending=None,status="Ready",started={},end=Mock())
        target=SimpleNamespace(id="task-one")
        def call(op,**kw):
            return b._pair_request(session,dict(op=op,chat=self.chat,**kw))
        with patch.object(b.tasks,"active",return_value=[target]),patch.object(b,"stop") as stop:
            with self.assertRaises(PermissionError):
                call("stop",id="task-one")
            session.started[self.chat]="task-one"
            with patch.object(b.tasks,"list",return_value=[]):
                call("stop",id="task-one")
            stop.assert_called_once_with(self.chat)
            with self.assertRaises(PermissionError):
                call("stop",id="task-one")

    def test_board_post_needs_matching_review_and_is_never_automatically_executed(self):
        b=self.bridge
        key="m"*43
        base=dict(project="alpha",account="joe",context="",thread=[],tasks=[],role="owner")
        exchange=AsyncMock(side_effect=[base|{"version":1},base|{"version":2}])
        with patch("team_capabilities.secret_prompt",return_value="https://team.example.org/#"+key),\
             patch("team_capabilities.exchange",exchange),patch.object(b,"_start") as launch:
            def call(op,body=""):
                return b.team_board(self.chat,"alpha",op,body,"model")
            self.assertIn("error",call("post","Before reading"))
            self.assertEqual(call("board")["value"]["version"],1)
            with patch.object(b,"_confirm_native",return_value=False):
                self.assertFalse(call("post","@APRIL Run checks")["value"])
            self.assertEqual(call("post","@APRIL Run checks")["value"]["version"],2)
            launch.assert_not_called()
            self.assertEqual(exchange.await_args.args[3]["version"],1)
            self.assertEqual(exchange.await_count,2)

    def test_private_task_decomposition_never_launches_on_its_own(self):
        b=self.bridge
        async def generate(account,model,messages,receive,options):
            self.assertFalse(options["web"])
            receive('["Task A","Task B"]')
        with patch("parallel_task_capabilities.stream",generate),patch.object(b,"_start") as start:
            self.assertEqual(b.draft_research_plan("One goal","model",True)["value"],["Task A","Task B"])
            start.assert_not_called()


class BrowserTests(BrowserHarness):
    def test_nested_module_runs_in_opaque_frame_and_api_only_uses_local_handler(self):
        source,missing=bundle(FILES,handler="trusted fixture")
        self.assertEqual(missing,0)
        context=configure_context(self.browser)
        self.addCleanup(context.close)
        backend=Mock()
        backend.request.return_value=b'{"ok":true}'
        page=context.new_page()
        requested=[]
        page.on("request",lambda req:requested.append(req.url))
        load_preview_page(page,source)
        # Top-level load can precede a sandboxed child navigation and its module graph.
        # Wait for a visible value written only by the imported entry point.
        output=page.frame_locator('iframe[sandbox="allow-scripts"]').locator("output")
        output.wait_for(state="visible",timeout=5000)
        self.assertEqual(output.text_content(),"nested-module-test")
        frame=page.frames[1]
        self.assertEqual(frame.title(),"nested-module-test")
        self.assertFalse(any(url.endswith(".js") for url in requested))
        self.assertEqual(frame.evaluate("document.baseURI"),"https://april-preview.invalid/")
        self.assertEqual(frame.evaluate("self.origin"),"null")
        frame.evaluate("""()=>{window.counterResult=fetch('/api/counter',{
             method:'POST',headers:{'Content-Type':'application/json'}, body:'{"n":1}'}).then(r=>r.json())}""")
        deadline=time.monotonic()+5
        while not service_preview_api(page,backend):
            self.assertLess(time.monotonic(),deadline)
            page.wait_for_timeout(20)
        self.assertTrue(frame.evaluate("async()=> (await window.counterResult).ok"))
        self.assertFalse(any("/api/" in url for url in requested))
        self.assertFalse(frame.evaluate("async()=>fetch('/secrets').then(()=>true,()=>false)"))
        self.assertFalse(frame.evaluate("async()=>fetch('https://example.org/api/').then(()=>true,()=>false)"))
        backend.request.assert_called_once_with("POST","/api/counter",b'{"n":1}')

    def test_reviewable_parallel_and_persistent_task_controls(self):
        p=self.page
        p.evaluate("""()=>{
          const old=window.pywebview.api;
          window.pywebview.api=new Proxy(old,{get(t,k){
            if(k==='draft_research_plan')return async()=>({value:['One','Two']});
            if(k==='persistent_task')return async()=>({value:{connected:true,tasks:[{id:'1',title:'Sample task',status:'queued'}]}});
            return t[k];
          }});
        }""")
        p.click("#running-tasks-open",timeout=3000)
        p.click("#persistent-load",timeout=3000)
        p.wait_for_selector("#persistent-rows button",timeout=3000)
        self.assertIn("Sample task",p.inner_text("#persistent-rows"))
        p.get_by_text("Run parallel chats",exact=True).click(timeout=3000)
        p.fill("#parallel-goal","Compare plans")
        p.click("#parallel-split")
        p.wait_for_function("document.querySelector('#parallel-prompts textarea').value==='One'",timeout=3000)
        self.assertEqual(p.locator("#parallel-prompts textarea").nth(1).input_value(),"Two")
