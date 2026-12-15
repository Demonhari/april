"""Offline cross-component checks. No real credentials or external services."""
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

import adaptive_checks
from browser_tools import BrowserError, BrowserProfile, BrowserSession, HostedProfile
from chat import ChatError
import context_sources
from dev_inspection import Inspector
from plugin_capabilities import PluginCapabilitiesMixin
from plugin_catalog_sources import read_marketplace
from plugin_drafts import draft_manifest
from plugin_packages import validate_manifest
from remote_worker import RemoteError, validate_job, validate_accounts
from scripts import provision_worker
import site_runtime
from site_host import configuration
from tests import test_coding_worktree as trees
from tests import test_remote_worker as remote
from work_engine import WorkLedger
import worktree_changes
from workspace import WorkspaceStore


@unittest.skipUnless(shutil.which("git"),"Git is unavailable")
class WorktreeBatch(unittest.TestCase):
    setUp=trees.CodingWorktreeTests.setUp
    tearDown=trees.CodingWorktreeTests.tearDown
    git=trees.CodingWorktreeTests.git

    def copies(self):
        other=self.parent/"copy"
        self.git("worktree","add","--detach",str(other),self.head)
        source=trees.CodingWorkspace(self.store,self.data)
        source.enable("owner",other,lambda _:True)
        (other/"src").mkdir()
        (other/"app.py").rename(other/"src/main.py")
        (other/"test.py").write_text("assert 1\n")
        (self.folder/"app.py").write_text("local modifications\n")
        plan=worktree_changes.compare(source,self.workspace,"owner")
        paths={x["path"]:x for x in plan["changes"]}
        self.assertTrue(paths["app.py"]["conflict"])
        self.assertEqual(set(paths),{"app.py","src/main.py","test.py"})
        return source,{"source":plan["source"],"destination":plan["destination"],"paths":list(paths)}

    def test_watched_api_is_separate_from_publishable_output(self):
        from website_release import capture_static
        from site_bundle import bundle
        build=self.folder/"dist"
        build.mkdir()
        (build/"index.html").write_text("<p>Test</p>")
        (build/"april_api.py").write_text("def handle(method,path,body): return {}")
        with self.assertRaises(ChatError):
            capture_static(self.workspace,"owner",build)
        snapshot=capture_static(self.workspace,"owner",build,preview_api=True)
        handler=snapshot["files"].pop("april_api.py").decode()
        source,_=bundle(snapshot["files"],handler)
        self.assertIn("Test",source)

    def test_rename_conflict_checkpoint_and_new_folder(self):
        source,request=self.copies()
        def review(diff):
            self.assertIn("CONFLICT",diff)
            self.assertIn("-local modifications",diff)
            self.assertIn("+assert 1",diff)
            return True
        result=worktree_changes.transfer(source,self.workspace,"owner",request,review,lambda:None)
        self.assertEqual(result["count"],3)
        self.assertFalse((self.folder/"app.py").exists())
        self.assertIn("committed source",(self.folder/"src/main.py").read_text())
        self.assertEqual((self.folder/result["backups"][0]).read_text(),"local modifications\n")

    def test_decline_and_stale_change_never_write(self):
        source,request=self.copies()
        self.assertFalse(worktree_changes.transfer(source,self.workspace,"owner",request,lambda _:False,lambda:None))
        def changed(text):
            (self.folder/"app.py").write_text("newer\n")
            return True
        with self.assertRaises(ChatError):
            worktree_changes.transfer(source,self.workspace,"owner",request,changed,lambda:None)
        self.assertFalse((self.folder/"test.py").exists())
        self.assertEqual((self.folder/"app.py").read_text(),"newer\n")


class HostedWorkflow(unittest.IsolatedAsyncioTestCase):
    setUp=remote.RemoteClientTests.setUp
    tearDown=remote.RemoteClientTests.tearDown
    connect=remote.RemoteClientTests.connect
    handler=remote.RemoteClientTests.handler

    async def test_handoff_reply_revocation_and_import(self):
        account=remote.namespace(remote.OWNER)
        key="d"*43
        self.worker.accounts[account]["device_key_sha256"]=hashlib.sha256(key.encode()).hexdigest()
        await self.connect()
        headers={"Authorization":"Device "+key}
        def phone(path,body=None):
            return self.worker.route("GET" if body is None else "POST","/phone/api/jobs/"+path,headers,body)
        private=await self.client.submit(remote.OWNER,remote.SPEC,transport=self.transport)
        await asyncio.to_thread(self.worker.run_once)
        self.assertNotIn("dialogue",phone(private["id"]))
        spec=remote.SPEC|{"dialogue":[{"question":"Earlier question","answer":"Earlier answer"}]}
        for bad in ({"web":True},{"providers":["github"]},{"dialogue":[]},{"dialogue":spec["dialogue"]*7}):
            with self.assertRaises(RemoteError):
                validate_job(spec|bad)
        first=await self.client.submit(remote.OWNER,spec,transport=self.transport)
        self.assertNotIn("dialogue",phone(first["id"]))
        await asyncio.to_thread(self.worker.run_once)
        history=phone(first["id"])
        self.assertEqual(history["dialogue"][0],spec["dialogue"][0])
        follow={"revision":history["revision"],"prompt":"Continue","model":spec["model"],"request_key":"a-unique-request"}
        with self.assertRaises(RemoteError):
            phone(first["id"]+"/reply",follow|{"revision":"stale"})
        child=phone(first["id"]+"/reply",follow)
        self.assertEqual(child["id"],phone(first["id"]+"/reply",follow)["id"])
        await asyncio.to_thread(self.worker.run_once)
        value=await self.client.import_result(remote.OWNER,child["id"],self.transport)
        messages=self.store.messages(remote.OWNER,value["chat_id"])
        self.assertEqual([row["role"] for row in messages],["user","assistant"]*3)
        self.assertEqual(messages[-2]["body"],"Continue")
        self.assertFalse((await self.client.import_result(remote.OWNER,child["id"],self.transport))["imported"])
        del self.worker.accounts[account]["device_key_sha256"]
        with self.assertRaises(RemoteError):
            phone(child["id"])

    async def test_signed_review_bound_to_open_head_once(self):
        secret="s"*43
        owner=remote.namespace(remote.OWNER)
        trigger={"id":"reviews","token":secret,"owner_namespace":owner,
                 "source":{"provider":"github","repository":"acme/demo","event":"pull_request","review":True},
                 "job":remote.SPEC|{"providers":["github"]}}
        _,self.worker.triggers=validate_accounts(remote.configuration()|{"triggers":[trigger]})
        def send(draft=False):
            raw=json.dumps({"repository":{"full_name":"acme/demo"},"action":"opened",
                 "pull_request":{"draft":draft,"state":"open","number":9,"head":{"sha":"a"*40}}}).encode()
            headers={"X-GitHub-Event":"pull_request","X-Hub-Signature-256":"sha256="+hmac.new(
                secret.encode(),raw,"sha256").hexdigest()}
            return self.worker.provider_event("reviews",headers,raw)
        self.assertTrue(send(True)["ignored"])
        send()
        send()
        rows=self.worker.list_jobs(owner)
        self.assertEqual(len(rows),1)
        self.assertTrue(rows[0]["pull_review"])
        with patch("pull_desk.fetch",new_callable=AsyncMock,return_value={
                "head":"a"*40,"state":"open","files":[{"path":"main.py","patch":"+change"}]}) as fetch:
            await asyncio.to_thread(self.worker.run_once)
            fetch.assert_awaited_once_with("acme/demo",9,"open",remote.PROVIDER_TOKEN)
        result=self.worker.detail(owner,rows[0]["id"])
        self.assertEqual(result["state"],"completed",result["error"])
        self.assertEqual(result["review_target"]["head_sha"],"a"*40)
        self.assertNotIn(remote.PROVIDER_TOKEN,json.dumps(result))

    async def test_hosted_file_transfer_requires_two_approvals_and_never_returns_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            saved=Path(folder)/"test.txt"
            approvals=[]
            session=BrowserSession("o",lambda title,body:approvals.append(title) or True,
                host_key="a"*64,interactive=True,pick_download=lambda name:str(saved))
            try:
                async def transfer(path):
                    Path(path).write_bytes(b"test download")
                download=SimpleNamespace(suggested_filename="../test.txt",save_as=transfer)
                await session._receive_download(download,SimpleNamespace(url="https://example.org"))
                self.assertFalse(saved.exists())
                with patch.object(session,"_ensure",new_callable=AsyncMock):
                    rows=await session._perform("downloads",{})
                    self.assertNotIn("buffer",rows["downloads"][0])
                await session._save_download(1)
                self.assertEqual(saved.read_bytes(),b"test download")
                self.assertEqual(len(approvals),2)
            finally:
                session.close()
                await asyncio.to_thread(session.thread.join,8)

    async def test_marketplace_origin_and_no_redirect(self):
        url="https://market.example.org/catalog.json"
        def respond(request):
            self.assertNotIn("authorization",request.headers)
            return httpx.Response(302,headers={"Location":"https://other.example.org"})
        with patch.dict(os.environ,APRIL_MARKETPLACE_ORIGIN="https://market.example.org"), \
                patch("remote_client.public_host",new_callable=AsyncMock) as resolve:
            for target in (url,"https://other.example.org/catalog.json"):
                with self.assertRaises(ChatError):
                    await read_marketplace(target,lambda:None,transport=httpx.MockTransport(respond))
            resolve.assert_awaited_once_with("market.example.org")


class LocalControls(unittest.TestCase):
    def setUp(self):
        self.store=WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)

    def test_context_revocation_without_work(self):
        context_sources.configure(self.store,"o",True)
        context_sources.configure(self.store,"o",False)
        self.assertFalse(context_sources.enabled(self.store,"o"))

    def test_context_requires_same_project_connection_and_completed_read(self):
        store=self.store
        ledger=WorkLedger(store)
        store.save_settings("o",store.settings("o")|{"recall":True})
        context_sources.configure(store,"o",True)
        first=store.create("o")
        next_chat=store.create("o")
        connections=SimpleNamespace(get=lambda owner,name:{"connection_id":"unique"})
        scope=lambda chat:context_sources.scope(store,"o",chat,connections,["github"])
        job=ledger.begin("o",first)
        step=ledger.step("o",job,"read",{"summary":"cobalt rendering improvements"})
        context_sources.remember(store,scope(first),step,{"namespace":"connected_github"})
        def read():
            token=context_sources.active.set(scope(next_chat))
            try:
                return context_sources.brief(store,"o",next_chat,store._require("o",next_chat)["project"],"cobalt")
            finally:
                context_sources.active.reset(token)
        self.assertFalse(read())
        ledger.finish("o",job,"complete")
        self.assertIn("cobalt",read())
        connections.get=lambda owner,name:{"connection_id":"reconnected"}
        self.assertFalse(read())
        context_sources.configure(store,"o",False)
        self.assertEqual(store.db.execute("SELECT count(*) FROM context_reads").fetchone()[0],0)

    def test_plugin_integrations_do_not_grant_tools(self):
        app=PluginCapabilitiesMixin()
        app.store=self.store
        app.extensions=SimpleNamespace(list=lambda _:[])
        manifest=validate_manifest(dict(schema_version=1,id="demo.review",name="Review",version="1.0.0",
            providers=["github"],instructions="Review",integrations=["count_links","require_connections","browser_panel"]))
        self.assertEqual(draft_manifest(manifest),manifest)
        with self.assertRaises(ChatError):
            validate_manifest(manifest|{"integrations":["script"]})
        packages=app._packages()
        item=packages.apply("o",packages.prepare("o",manifest))
        options={"skills":[item["skill_id"]]}
        with self.assertRaises(ChatError):
            app._turn_integrations("o",options)
        self.assertNotIn("providers",options)
        self.assertIn("count_links",app._turn_integrations("o",options|{"providers":["github"]}))
        del manifest["integrations"]
        self.assertIn("integrations",packages.prepare("o",manifest)["changed_fields"])

    def test_adaptive_group_and_stop(self):
        key=("o","id",1)
        timer={"remaining":2,"model":"model"}
        answers=iter(["one","two","Summary\nCHECK 60","three","four","STOP"])
        messages={}
        def start(chat,task,*args,**kwargs):
            messages[chat]=[{},dict(status="complete",role="assistant",body=next(answers))]
            return {"value":True}
        bridge=SimpleNamespace(owner="o",_checkins={key:timer},store=SimpleNamespace(create=lambda _:str(len(messages)),
            messages=lambda owner,chat:messages[chat]),tasks=SimpleNamespace(maximum=2,active=lambda:[]),
            _chat_busy=lambda chat:False,_start=start)
        with patch("adaptive_checks.time.time",return_value=1000):
            for _ in range(3):
                adaptive_checks.advance(bridge,key,timer,{"review_digest":"r"},"check")
            self.assertEqual(timer["due"],4600)
            self.assertEqual(timer["remaining"],1)
            for _ in range(3):
                adaptive_checks.advance(bridge,key,timer,{"review_digest":"r"},"check")
        self.assertEqual(timer["phase"],"stopped")
        self.assertEqual(len(messages),6)

    def test_profile_isolation_and_content_free_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            keys=remote.Keys()
            profile=HostedProfile(directory,"o",keys,"host.example.org")
            profile.save({"cookies":[{"value":"private-signin"}],"origins":[]})
            self.assertNotIn(b"private-signin",profile.path.read_bytes())
            self.assertIsNone(HostedProfile(directory,"o",keys,"other.example.org").load())
            local=BrowserProfile(directory,"o",keys)
            self.assertIsNone(local.load())
            with self.assertRaises(BrowserError):
                BrowserSession("o",lambda _:True,profile=local,host_key="a"*64,interactive=True)
        data=Inspector()
        data.console(SimpleNamespace(type="warning",location={"url":"secret","lineNumber":1},text="secret"))
        data.network(SimpleNamespace(method="GET",resource_type="fetch",url="secret"),200)
        report=data.report({"metrics":[{"name":"TaskDuration","value":0.25},{"name":"secret","value":5}]})
        self.assertEqual(report["metrics"]["TaskDuration (ms)"],250)
        self.assertNotIn("secret",json.dumps(report))

    def test_member_tools_are_separate_and_never_redirect(self):
        data={"a":{"github":"a"*40},"b":{"calendar":"b"*40}}
        config=configuration("site.example.org","restricted",True)
        self.assertIn("start_host.py",config)
        self.assertIn("SITE_CONNECTIONS_JSON",config["compose.yaml"])
        with patch.dict(os.environ,SITE_CONNECTIONS_JSON=json.dumps(data)),patch("http.client.HTTPSConnection") as https:
            request={"op":"read","app":"github"}
            with self.assertRaises(PermissionError):
                site_runtime.process(None,"b",request,None)
            https.assert_not_called()
            response=https.return_value.getresponse.return_value
            response.status=302
            with self.assertRaises(ValueError):
                site_runtime.process(None,"a",request,None)
            response.status=200
            response.read.return_value=b'[{"title":"Issue"}]'
            self.assertEqual(site_runtime.process(None,"a",request,None),{"titles":["Issue"]})
            https.assert_called_with("api.github.com",timeout=8)

    def test_cloud_plan_private_worker_and_no_credentials(self):
        params=("vpc-12345678","subnet-12345678","owner-key")
        with self.assertRaises(ValueError):
            provision_worker.template(*params,"0.0.0.0")
        resources=provision_worker.template(*params,"1.1.1.1")["Resources"]
        self.assertEqual(resources["Access"]["Properties"]["SecurityGroupIngress"],
            [dict(IpProtocol="tcp",FromPort=22,ToPort=22,CidrIp="1.1.1.1/32")])
        props=resources["Worker"]["Properties"]
        self.assertTrue(props["BlockDeviceMappings"][0]["Ebs"]["Encrypted"])
        self.assertNotIn("token",provision_worker.BOOT)

    @unittest.skipUnless(shutil.which("node"),"Node unavailable")
    def test_excel_typed_multi_sheet_plan(self):
        script=Path(__file__).resolve().parents[1]/"deploy/remote-worker/excel.js"
        check=r"""
        const assert=require("node:assert/strict");
        global.window={};require(process.argv[1]);
        const items=[{rows:4,cols:2,top:0,left:0},{rows:3,cols:4,top:2,left:25}];
        const plan=ops=>window.aprilWorkbook.plan(JSON.stringify(ops),items);
        const sum={range:1,cell:[2,0],aggregate:"SUM",from:[0,0],to:[1,1]};
        assert.equal(plan([{range:0,cell:[0,0],value:10},sum,{range:1,chart:"Line"}])[1].formula,"=SUM(Z3:AA4)");
        for(const op of [{...sum,to:[2,1]},{range:1,cell:[0,1],value:" =HYPERLINK(A1)"},
          {range:7,chart:"Line"},{range:0,cell:[4,1],value:1},{range:1,cell:[1,0],style:{fill:"red"}}])
            assert.throws(()=>plan([op]));
        """
        subprocess.run(["node","-e",check,str(script)],check=True,capture_output=True)

    def test_moderated_mcp_package_needs_operator_approval_at_each_step(self):
        from deploy.marketplace import service
        from tests.test_plugin_packages import example
        db=self.store.db
        service.init(db,1000)
        entry={"category":"work","manifest":example()|{"integrations":["require_connections"]}}
        with patch.dict(os.environ,APRIL_CATALOG_MCP_ENDPOINTS=""):
            with self.assertRaises(ValueError):
                service.submit(db,entry,False,1000)
            with patch.dict(os.environ,APRIL_CATALOG_MCP_ENDPOINTS="https://example.test/mcp"):
                _,ticket=service.submit(db,entry,False,1000)
            with self.assertRaises(ValueError):
                service.execute(db,"/approve",ticket,1001)
            with patch.dict(os.environ,APRIL_CATALOG_MCP_ENDPOINTS="https://example.test/mcp"):
                self.assertEqual(service.execute(db,"/approve",ticket,1002)[0],200)
                self.assertIn(entry,service.catalog(db)["packages"])
            self.assertNotIn(entry,service.catalog(db)["packages"])

    @unittest.skipUnless(shutil.which("node"),"Node unavailable")
    def test_excel_rechecks_entire_workbook_before_any_edits(self):
        script=Path(__file__).resolve().parents[1]/"deploy/remote-worker/excel.js"
        check=r"""
        const assert=require("node:assert/strict");
        global.window={};global.confirm=()=>true;require(process.argv[1]);
        const book=window.aprilWorkbook, sheets=[];
        const ctx={sync:async()=>{},workbook:{getSelectedRange:()=>sheets.at(-1).range,
          worksheets:{getItem:id=>sheets.find(s=>s.id===id)}}};
        global.Excel={run:f=>f(ctx)};
        function add(id){
          const cells=Array.from({length:4},()=>({format:{font:{load(){},bold:false},fill:{load(){},color:""}}}));
          const sheet={id,name:id,load(){},getRangeByIndexes:()=>sheet.range,charts:{add:t=>sheet.chart=t}};
          sheet.range={worksheet:sheet,load(){},address:id+"!A1:B2",rowCount:2,columnCount:2,
            rowIndex:0,columnIndex:0,values:[[1,2],[3,4]],formulas:[],numberFormat:[],
            getCell:(r,c)=>cells[r*2+c]};
          sheets.push(sheet);return sheet;
        }
        (async()=>{
          const a=add("first");await book.capture();
          const b=add("second");await book.capture();
          const edits=JSON.stringify([{range:0,cell:[0,0],value:9},{range:1,cell:[0,1],style:{bold:true}},
            {range:1,chart:"Line"}]);
          b.range.values=[[10,2],[3,4]];
          await assert.rejects(()=>book.apply(edits),/changed/);
          assert.equal(a.range.getCell(0,0).values,undefined);
          b.range.values=[[1,2],[3,4]];
          await book.apply(edits);
          assert.equal(a.range.getCell(0,0).values[0][0],9);
          assert.equal(b.range.getCell(0,1).format.font.bold,true);
          assert.equal(b.chart,"Line");
        })().catch(error=>{console.error(error);process.exitCode=1;});
        """
        subprocess.run(["node","-e",check,str(script)],check=True,capture_output=True)


class Diagnostics(unittest.IsolatedAsyncioTestCase):
    async def test_load_events_are_observed_and_unapproved_inspection_is_blocked(self):
        from playwright.async_api import async_playwright
        from dev_inspection import inspect_local
        session=BrowserSession("o",lambda *_:True,allow_local=True)
        async def start():
            session._driver=await async_playwright().start()
            chromium=session._driver.chromium
            executable=chromium.executable_path if Path(chromium.executable_path).exists() else shutil.which("chromium")
            if not executable:
                self.skipTest("No Chromium")
            session._browser=await chromium.launch(executable_path=executable,headless=True,
                args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"])
            session._context=await session._browser.new_context()
            async def reply(route):
                await route.fulfill(content_type="text/html",body="<script>console.warn('secret');</script>demo")
            await session._context.route("**/*",reply)
        try:
            await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(start(),session.loop))
            with self.assertRaises(ChatError):
                await inspect_local(session,"o","https://example.org")
            url="http://127.0.0.1:4040"
            rejected=await session.run("o",{"name":"new_tab","arguments":json.dumps({"url":url,"_inspect":True})})
            self.assertIn("error",rejected)
            report=await inspect_local(session,"o",url)
            self.assertIn("Nodes",report["metrics"])
            self.assertIn("console",[row["kind"] for row in report["events"]])
            self.assertNotIn("secret",json.dumps(report))
        finally:
            session.close()
            await asyncio.to_thread(session.thread.join,8)
