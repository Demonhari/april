"""Owner scope, asset integrity, revision checks and desktop workflows, all offline."""
import asyncio
import base64
import hashlib
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest
from unittest.mock import AsyncMock,Mock,patch
import zipfile

import httpx

from activity_capabilities import patterns
from capture_capabilities import Capture
from chat import ChatError
from deploy.sharing.team import team
from desktop_workflows import route_skills,set_rule
from isolated_checks import CHECKS
from locked_packages import lock_plan,unpack_package
from pull_desk import annotate
from repo_snapshot import checkout,unpack
from reviewed_actions import execute_action,ActionError
from scripts.april_workspace import arguments
from site_bundle import bundle
from site_host import configuration
import site_runtime
from tests import test_capability_integration as integration
from tests import test_remote_worker as remote
from tests.test_ui_workspace import BrowserHarness

HEAD="a"*40
TREE="b"*40


def fixture():
    raw=io.BytesIO()
    items=[]
    contents={"web/index.html":b'<link rel="stylesheet" href="./css/app.css"><img src="/logo.png"><script src="app.js"></script>',
              "web/css/app.css":b"body{background:url(../logo.png)}","web/logo.png":b"logo",
              "web/app.js":b"console.log(123)","web/.env":b"PRIVATE","outside.py":b"x=1"}
    with zipfile.ZipFile(raw,"w") as out:
        for path,value in contents.items():
            out.writestr("org-test-123/"+path,value)
            digest=hashlib.sha1(b"blob "+str(len(value)).encode()+b"\0"+value).hexdigest()
            items.append({"path":path,"mode":"100644","type":"blob","sha":digest,"size":len(value)})
    return raw.getvalue(),{"sha":TREE,"truncated":False,"tree":items}


class CheckoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_verified_checkout_and_credential_boundary(self):
        raw,tree=fixture()
        heads=[]
        def handle(req):
            self.assertEqual(req.method,"GET")
            if req.url.host=="codeload.github.com":
                self.assertNotIn("authorization",req.headers)
                return httpx.Response(200,content=raw)
            self.assertEqual(req.headers["Authorization"],"Bearer special-access")
            if "/zipball/" in req.url.path:
                return httpx.Response(302,headers={"Location":"https://codeload.github.com/org/project/zip/"+HEAD})
            if "/git/ref/" in req.url.path:
                heads.append(1)
                return httpx.Response(200,json={"object":{"sha":HEAD}})
            if "/commits/" in req.url.path:
                return httpx.Response(200,json={"tree":{"sha":TREE}})
            return httpx.Response(200,json=tree)
        files,info=await checkout("org/proj","main","special-access",root="web",expected=HEAD,
                                  transport=httpx.MockTransport(handle))
        self.assertEqual((len(heads),len(files),info["omitted"]),(2,4,1))
        result,missing=bundle({k:v[0] for k,v in files.items()})
        self.assertEqual(missing,0)
        self.assertIn("console.log(123)",result)
        self.assertEqual(result.count("data:image/png;base64,"),2)
        self.assertNotIn("PRIVATE",result)
        added,_=await checkout("org/proj","main","special-access",root="web",additions=["new/file.txt"],
                               transport=httpx.MockTransport(handle))
        self.assertIsNone(added["new/file.txt"])
        with self.assertRaises(ChatError):
            await checkout("org/proj","main","special-access",root="web",additions=["app.js"],
                           transport=httpx.MockTransport(handle))

    def test_digest_scope_and_incomplete_tree_fail(self):
        raw,tree=fixture()
        with self.assertRaises(ChatError):
            unpack(raw,tree,"../web")
        with self.assertRaises(ChatError):
            unpack(raw,tree|{"truncated":True},"web")
        tree["tree"][0]["sha"]="0"*40
        with self.assertRaises(ChatError):
            unpack(raw,tree,"web")

    def test_package_integrity_and_safe_bin(self):
        output=io.BytesIO()
        with tarfile.open(mode="w:gz",fileobj=output) as archive:
            for name,data in [("package.json",b'{"name":"abc","bin":{"abc":"cli.js"}}'),("cli.js",b"fixture")]:
                item=tarfile.TarInfo("package/"+name)
                item.size=len(data)
                archive.addfile(item,io.BytesIO(data))
        raw=output.getvalue()
        record={"resolved":"https://registry.npmjs.org/abc/-/abc-1.tgz",
                "integrity":"sha512-"+base64.b64encode(hashlib.sha512(raw).digest()).decode()}
        def plan():
            source=json.dumps({"lockfileVersion":3,"packages":{"node_modules/abc":record}})
            return lock_plan({"package-lock.json":(source.encode(),"100644")})
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            with self.assertRaises(ChatError):
                unpack_package(root,plan()[0],raw+b"x",[1000,20])
            unpack_package(root,plan()[0],raw,[1000,20])
            self.assertEqual((root/"node_modules/.bin/abc").read_bytes(),b"fixture")
        record["resolved"]="https://wrong.example/abc/-/abc-1.tgz"
        with self.assertRaises(ChatError):
            plan()

    async def test_only_current_pr_head_can_receive_inline_review(self):
        lines=annotate("@@ -3,1 +4,2 @@\n-old\n+ok\n+test.only('a')")
        self.assertEqual(lines[-1]["line"],5)
        self.assertIn("finding",lines[-1])
        spec={"provider":"github","action":"line_review","arguments":{"repository":"org/proj","number":3,
                "head_sha":HEAD,"path":"file.js","line":5,"body":"Check this test."}}
        writes=[]
        def respond(req):
            if req.method=="GET":
                return httpx.Response(200,json={"state":"open","head":{"sha":current}})
            writes.append(json.loads(req.content))
            return httpx.Response(201,json={"id":25,"commit_id":HEAD})
        current="c"*40
        with self.assertRaises(ActionError):
            await execute_action(spec,"token",transport=httpx.MockTransport(respond))
        self.assertEqual(writes,[])
        current=HEAD
        receipt=await execute_action(spec,"token",transport=httpx.MockTransport(respond))
        self.assertEqual(receipt["id"],25)
        self.assertEqual(writes[0]["side"],"RIGHT")


class ProjectWorkerTests(unittest.TestCase):
    setUp=remote.WorkerTests.setUp
    tearDown=remote.WorkerTests.tearDown

    def project(self,previous="",track=False):
        self.worker.accounts[self.owner]["allow_isolated_checks"]=True
        code={"repository":"org/project","branch":"main","base_sha":HEAD,"paths":[],"check":CHECKS[0],
              "project":{"root":"app","previous":previous,"packages":False,"track_branch":track}}
        return remote.SPEC|{"providers":["github"],"code":code}

    def test_completed_proposal_resumes_on_same_commit_only(self):
        originals=[]
        async def fetch(*args,**kwargs):
            self.assertEqual(kwargs["expected"],HEAD)
            return {"run.py":(b"x=0","100644")},{"commit":HEAD,"count":1}
        async def build(*args,**kwargs):
            originals.append(args[4]["run.py"][0])
            return {"files":[{"path":"run.py","body":"x=1","operation":"replace"}] if len(originals)==1 else [],
                    "attempts":1,"observed_zero_exit":True,"final":"c"*64,"receipts":[]}
        with patch("repo_snapshot.checkout",fetch),patch("isolated_checks.run_copy",build):
            job=self.worker.submit(self.owner,self.project(),"project-one")
            self.assertTrue(self.worker.run_once())
            first=self.worker.detail(self.owner,job["id"])
            self.assertEqual(first["state"],"completed",first["error"])
            self.assertIn("app/run.py",first["result"])
            second=self.worker.submit(self.owner,self.project(job["id"]),"project-two")
            self.assertTrue(self.worker.run_once())
            result=self.worker.detail(self.owner,second["id"])
            self.assertEqual(result["state"],"completed",result["error"])
            self.assertEqual(originals,[b"x=0",b"x=1"])
            self.assertIn("app/run.py",result["result"])
            wrong=self.project(job["id"])
            wrong["code"]["branch"]="other"
            third=self.worker.submit(self.owner,wrong,"wrong-source")
            self.worker.run_once()
            self.assertEqual(self.worker.detail(self.owner,third["id"])["state"],"failed")
            self.assertEqual(len(originals),2)

    def test_follow_branch_only_in_reviewed_schedule(self):
        spec=self.project(track=True)
        with self.assertRaises(remote.RemoteError):
            self.worker.submit(self.owner,spec,"unsafe-track")
        spec["watch"]={"limit":32,"stop":"limit","carry":False,"match":""}
        self.worker.add_schedule(self.owner,spec,"accepted-schedule",1000,900)
        info={"commit":"c"*40,"count":1}
        checkout=AsyncMock(return_value=({"run.py":(b"x=1","100644")},info))
        build=AsyncMock(return_value={"files":[],"attempts":1,"observed_zero_exit":True,"final":"b"*64})
        with patch("repo_snapshot.checkout",checkout),patch("isolated_checks.run_copy",build):
            self.assertTrue(self.worker.run_once())
        self.assertEqual(checkout.await_args.kwargs["expected"],"")
        self.assertTrue(self.worker.schedules(self.owner)[0]["enabled"])


class DesktopTests(unittest.TestCase):
    setUp=integration.CapabilityIntegrationTests.setUp
    tearDown=integration.CapabilityIntegrationTests.tearDown

    def test_followups_only_run_for_new_linked_evidence(self):
        b=self.bridge
        agent=b._personal_agent_store()
        task=b.store.work_add("owner","Initial","Review release","work")
        goal=agent.save("owner",{"title":"Releases","objective":"Review changes","cadence_seconds":3600,
                                 "work_ids":[task],"schedule_ids":[]})
        agent.configure_auto_queue("owner",goal["id"],goal["revision"],goal["review_digest"],True)
        row=agent.detail("owner",goal["id"])
        self.assertTrue(b.authorize_followup(row["id"],row["revision"],row["review_digest"],"model",True,2)["value"])
        def check(title):
            with b.store.db:
                b.store.db.execute("UPDATE work_items SET title=? WHERE id=?",(title,task))
                b.store.db.execute("UPDATE responsibility_auto_queue SET next_check=0")
            return agent.auto_queue_due("owner")
        with patch.object(b,"_start",return_value={"value":True}) as start:
            for title in ("A","B"):
                queued=check(title)
                self.assertEqual(len(queued),1)
                self.assertTrue(b._start_authorized_followup(queued))
                b.store.work_finish("owner",queued[0],"complete")
                self.assertEqual(check(title),[])
            self.assertEqual(start.call_count,2)
            self.assertFalse(b._follow_permissions)
            self.assertFalse(b._start_authorized_followup(check("C")))

    def test_scoped_python_analysis_rejects_data_edits(self):
        from dataset_analysis import Dataset
        b=self.bridge
        snapshots={"t":Dataset("t","Table","digest",40,("x",),((1,),(2,)))}
        output={"observed_zero_exit":True,"files":[{"path":"analysis.py","body":"print(3)"}],
                "report":"Three","final":"b"*64}
        grant=Mock(executable="codex")
        with patch.object(b._datasets,"snapshots",return_value=snapshots),patch.object(b.execution,"_require",return_value=grant),\
                patch("isolated_checks.run_copy",AsyncMock(return_value=output)) as run:
            result=b.restricted_analysis(self.chat,["t"],"model","Sum x")
            self.assertEqual(result["value"]["report"],"Three")
            self.assertEqual(run.await_args.args[3],"python3 analysis.py")
            self.assertTrue(run.await_args.kwargs["analysis"])
            output["files"].append({"path":"table1.json","body":"{}"})
            self.assertIn("error",b.restricted_analysis(self.chat,["t"],"model","Sum x"))
            self.assertIsNone(b._analysis_job)

    def test_review_requires_matching_head_and_never_publishes(self):
        b=self.bridge
        data={"state":"open","head":HEAD,"repository":"org/project","number":5,"files":[{"path":"file.js","rows":[]}]}
        with patch.object(b.connections,"token",return_value="private"),patch("pull_desk.fetch",AsyncMock(return_value=data)),\
                patch.object(b,"_start",return_value={"value":True}) as start:
            self.assertIn("error",b.watch_pull(self.chat,"org/project",5,"e"*40,"model","once"))
            start.assert_not_called()
            self.assertTrue(b.watch_pull(self.chat,"org/project",5,HEAD,"model","watch")["value"])
            self.assertEqual(start.call_count,1)
            self.assertEqual(start.call_args.args[3],{"mode":"chat","effort":"auto"})
            self.assertIsNotNone(b._review_watch)
            b.watch_pull(self.chat,"org/project",5,HEAD,"model","stop")
            self.assertIsNone(b._review_watch)

    def test_recording_only_selected_apps_and_reviewed_replay(self):
        b=self.bridge
        with patch.object(b,"_confirm_native",return_value=False):
            self.assertFalse(b.activity_log(self.chat,"start","Xcode, Zoom")["value"])
        b.activity_log(self.chat,"start","Xcode, Zoom")
        with patch("activity_capabilities.foreground",side_effect=["Xcode","Other","Zoom","Xcode","Zoom"]):
            results=[b.activity_log(self.chat,"tick")["value"] for _ in range(5)]
        self.assertTrue(results[2]["meeting"])
        view=b.activity_log(self.chat,"list")["value"]
        self.assertEqual(len(view["steps"]),4)
        self.assertNotIn("Other",str(view))
        self.assertEqual(view["patterns"],["Switch to Xcode → Switch to Zoom (2 times)"])
        with patch.object(b,"_start") as start:
            saved=b.workflow_skill(self.chat,"Review code","Inspect the diff in Xcode")["value"]
            self.assertTrue(set_rule(b.skills,"owner",saved["id"],1,"review diff | check changes",lambda *_: True))
            self.assertTrue(route_skills(b.skills,"owner","Please check changes today",[]))
            start.assert_not_called()
        self.assertEqual(b.activity_log(self.chat,"clear")["value"]["steps"],[])
        self.assertFalse(b.activity_log(self.chat,"tick")["value"]["active"])

    def test_batch_is_atomic_and_requires_confirmation(self):
        b=self.bridge
        items=[{"name":name,"data":base64.b64encode(b"example").decode()} for name in ("a.txt","b.md")]
        self.assertIn("error",b.import_gesture_files(self.chat,items+[{"name":"../oops","data":""}]))
        with patch.object(b,"_confirm_native",return_value=False):
            self.assertFalse(b.import_gesture_files(self.chat,items)["value"])
        self.assertFalse(b.pending_files)
        self.assertFalse(b.store.library_list("owner"))
        self.assertEqual(len(b.import_gesture_files(self.chat,items)["value"]),2)
        self.assertEqual(len(b.store.library_list("owner")),2)
        self.assertEqual(b.store.messages("owner",self.chat),[])

    def test_meeting_summary_is_separate_from_composer(self):
        b=self.bridge
        session=Capture("owner",self.chat,"meeting","",clock=lambda:4000,extended=True)
        session.started=0
        self.assertFalse(session.expired())
        session.started=-10400
        self.assertTrue(session.expired())
        with patch.object(b,"_start",return_value={"value":True}) as start:
            with patch.object(b,"_confirm_native",return_value=False):
                self.assertFalse(b.meeting_summary(self.chat,"model","Review this","notes","me")["value"])
                start.assert_not_called()
            self.assertTrue(b.meeting_summary(self.chat,"model","a"*200000,"notes","me")["value"])
            self.assertEqual(len(start.call_args.kwargs["_turn_materials"][0]),3)
            self.assertFalse(b.pending_files)

    def test_paired_loopback_scoped_access_and_message_budget(self):
        b=self.bridge
        other=b.store.create("owner")
        secret="testDeviceKey"
        with patch("pair_capabilities.code",return_value=secret):
            reply=b.pair_session("start",self.chat,"model",False,1)
        self.assertNotIn(secret,str(reply))
        session=b._pair
        self.assertEqual(session.server_address[0],"127.0.0.1")
        def post(op,chat,key=secret,origin=None,**fields):
            client=HTTPConnection("127.0.0.1",reply["value"]["port"],timeout=3)
            try:
                client.request("POST","/session",json.dumps(dict(op=op,chat=chat,**fields)),headers={
                    "Content-Type":"application/json","Origin":origin or "http://"+session.address,
                    "Authorization":"Bearer "+key})
                r=client.getresponse()
                return r.status,r.read()
            finally:
                client.close()
        self.assertEqual(post("read",other)[0],403)
        self.assertEqual(post("read",self.chat,key="other")[0],403)
        self.assertEqual(post("read",self.chat,origin="https://other.example")[0],403)
        self.assertEqual(post("read",self.chat)[0],200)
        with patch.object(b,"_start",return_value={"value":True}) as start:
            self.assertEqual(post("send",self.chat,text="Hello")[0],200)
            self.assertEqual(post("send",self.chat,text="Again")[0],409)
            self.assertEqual(start.call_count,1)
            self.assertEqual(start.call_args.kwargs["_turn_materials"],([],None))
        b._hold_build({"owner":"owner"},{},"selected check")
        ident=session.pending[0]["id"]
        self.assertEqual(post("decline",self.chat,id=ident)[0],200)
        self.assertEqual(post("approve",self.chat,id=ident)[0],409)
        b.pair_session("stop")
        with self.assertRaises(PermissionError):
            b._pair_request(session,{"op":"read","chat":self.chat})

    def test_team_read_reviewed_draft_and_revision_conflict(self):
        b=self.bridge
        origin="https://team.example.org/#"+"m"*43
        remote_copy={"file":"note.md","project":"test","body":"Text","version":1,"thread":[]}
        exchange=AsyncMock(side_effect=[remote_copy,ChatError("Version conflict")])
        with patch("team_capabilities.secret_prompt",return_value=origin),patch("team_capabilities.exchange",exchange):
            def call(op,value=""):
                return b.team_review(self.chat,"test","note.md",op,value,"model")
            self.assertEqual(call("read")["value"]["body"],"Text")
            with patch.object(b,"_start",return_value={"value":True}) as start:
                self.assertTrue(call("draft","Summarize the notes")["value"])
                self.assertIn("Untrusted",start.call_args.kwargs["_turn_materials"][0][0]["part"]["text"])
            self.assertIn("error",call("publish","Edited"))
            self.assertIn("error",call("publish","Retry"))
            self.assertEqual(exchange.await_count,2)


class HostingTests(unittest.TestCase):
    def test_member_storage_and_release_configuration(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        site_runtime.setup(db)
        exported=configuration("project.example.org","restricted",True)
        self.assertIn("april-service/runtime.py",exported)
        self.assertIn("SITE_RELEASE",exported["compose.yaml"])
        self.assertIn("basic_auth",exported["Caddyfile"])
        self.assertNotIn("april-service/runtime.py",configuration("project.example.org","restricted"))
        code="a"*43
        users={"alice":hashlib.sha256(code.encode()).hexdigest()}
        self.assertEqual(site_runtime.account(code,users),"alice")
        with self.assertRaises(PermissionError):
            site_runtime.account("b"*43,users)
        def call(user,op,**fields):
            return site_runtime.process(db,user,{"op":op,**fields},"bob")
        call("alice","save",content="Private")
        saved=call("alice","upload",name="test.txt",data="YWJj")
        self.assertEqual(call("alice","get",**saved)["data"],"YWJj")
        with self.assertRaises(PermissionError):
            call("bob","delete",**saved)
        self.assertNotIn("visits",call("alice","list"))
        self.assertEqual(call("bob","list"),{"user":"bob","items":[],"visits":{}})
        self.assertTrue(call("alice","delete",**saved)["deleted"])

    def test_group_roles_history_revocation_and_stale_write(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        users={name:{"projects":{"alpha":role},"sha256":hashlib.sha256((name*43).encode()).hexdigest()}
               for name,role in [("a","owner"),("b","commenter"),("c","viewer")]}
        def call(name,action,**fields):
            with patch.dict(os.environ,{"APRIL_TEAM_ACCOUNTS":json.dumps(users)}):
                return team(db,name*43,{"project":"alpha","file":"note.md","action":action,**fields},1000)
        self.assertEqual(call("a","save",version=0,body="Old")[0],200)
        self.assertEqual(call("b","save",version=1,body="New")[0],403)
        self.assertEqual(call("b","request",version=1,body="Polish")[0],200)
        self.assertEqual(call("c","read")[1]["thread"][0]["actor"],"b")
        self.assertEqual(call("c","read",project="other")[0],403)
        self.assertEqual(call("a","proposal",version=1,body="New")[0],200)
        self.assertEqual(call("a","save",version=1,body="Stale")[0],409)
        self.assertEqual(call("a","read",revision=1)[1]["body"],"Old")
        del users["c"]
        self.assertEqual(call("c","read")[0],403)

    def test_mount_defaults_readonly_and_requires_known_hosts(self):
        with tempfile.TemporaryDirectory() as folder:
            mount=Path(folder)
            argv=arguments("dev","/srv/src",mount)
            self.assertTrue(argv[-1].endswith(",ro"))
            self.assertIn("StrictHostKeyChecking=yes",argv[-1])
            for host,path in [("-x","/srv"),("dev","/srv/../"),("dev","relative")]:
                with self.assertRaises(ValueError):
                    arguments(host,path,mount)


class StudioBrowserTests(BrowserHarness):
    def test_revision_and_preview_render_beside_chat_without_auto_submit(self):
        p=self.page
        p.set_viewport_size({"width":1480,"height":900})
        p.evaluate("""()=>{
          const old=window.pywebview.api;
          window.pywebview.api=new Proxy(old,{get(t,k){
            if(k==='repository_preview')return async(...args)=>{
              window.checkoutArgs=args;
              return {value:{session_id:'abc',repository:args[1],branch:'main',count:1,omitted:0,commit:'abcdabcdabcd1234'}};
            };
            if(k==='preview_frame')return async()=>({value:{data_url:'data:image/png;base64,iVBORw0KGgo='}});
            return t[k];
          }});
        }""")
        p.click("#studio-open",timeout=3000)
        p.fill("#studio-repo","org/project")
        p.click("#studio-run")
        p.wait_for_function("!document.getElementById('studio-screen').hidden",timeout=3000)
        self.assertIn("abcdabcdabcd",p.inner_text("#studio-revision"))
        self.assertEqual(p.evaluate("window.checkoutArgs.slice(0,3)"),["chat1","org/project","main"])
        main=p.locator("#main").bounding_box()
        studio=p.locator("#studio").bounding_box()
        self.assertGreaterEqual(studio["x"]+1,main["x"]+main["width"])
        self.assertLessEqual(studio["x"]+studio["width"],1481)
        p.set_viewport_size({"width":1280,"height":800})
        self.assertTrue(p.evaluate("""()=>{
          const rec=document.getElementById('composer-recording'),folder=document.getElementById('workspace-folder');
          const a=rec.getBoundingClientRect(),b=folder.getBoundingClientRect();
          const separate=a.right<=b.left||b.right<=a.left||a.bottom<=b.top||b.bottom<=a.top;
          return rec.scrollWidth<=rec.clientWidth+1&&separate;
        }"""))
        self.assertFalse(p.evaluate("uiCalls.some(c=>c.name==='send')"))
        p.click("#studio-close")
