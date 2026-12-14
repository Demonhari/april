"""Offline checks for delivery, recording, team scopes and the browser regressions."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest
from unittest.mock import Mock,patch

import httpx

from chat import ChatError
from deploy.sharing.team import team
from interactive_preview import configure_context,load_preview_page
from locked_packages import stage
from package_cache import PackageCache
from pull_desk import gitlab_origin,publish_note
from site_bundle import bundle
from site_gateway import release
from site_host import configuration,gateway
from tests import test_capability_integration as integration
from tests.test_ui_workspace import BrowserHarness
from work_observation import window_context


def payload(content,previous="none",name="index.html"):
    files=[dict(path=name,bytes=len(content),sha256=hashlib.sha256(content).hexdigest())]
    target=hashlib.sha256(json.dumps(files,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return dict(action="publish",manifest=files,target=target,expected=previous,
                data=[base64.b64encode(content).decode()])


class PublicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_publisher_checks_dedicated_credential_and_rejects_browser_origins(self):
        import threading
        from http.server import HTTPServer
        from http.client import HTTPConnection
        from site_gateway import Handler
        server=HTTPServer(("127.0.0.1",0),Handler)
        self.addCleanup(server.server_close)
        token="T"*43
        with patch.dict(os.environ,RELEASE_KEY_HASH=hashlib.sha256(token.encode()).hexdigest(),
                        RELEASE_HOST="project.example.org",RELEASE_ACCESS="restricted"), \
                patch("site_gateway.release",return_value={"current":"none","versions":[]}) as publish:
            for key,origin,status in [(token,"https://project.example.org",403),("x"*43,"",403),(token,"",200)]:
                thread=threading.Thread(target=server.handle_request,daemon=True)
                thread.start()
                client=HTTPConnection(*server.server_address,timeout=3)
                headers={"Authorization":"Bearer "+key}
                if origin:
                    headers["Origin"]=origin
                client.request("POST","/v1/releases",json.dumps({"action":"status"}),headers)
                response=client.getresponse()
                response.read()
                client.close()
                thread.join(timeout=2)
                self.assertEqual(response.status,status)
            self.assertEqual(publish.call_count,1)

    async def test_verified_activation_rollback_and_stale_deploy(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            plan=payload(b"one")
            domain="site.example.org"
            token="A"*43
            def endpoint(req):
                self.assertEqual(req.headers["Authorization"],"Bearer "+token)
                self.assertEqual(req.url.host,"publish."+domain)
                result=release(root,json.loads(req.content))
                return httpx.Response(200,json=result|{"host":domain,"access":"restricted"})
            transport=httpx.MockTransport(endpoint)
            live=await gateway(domain,token,plan,transport)
            self.assertEqual(live["current"],plan["target"])
            with self.assertRaises(ValueError):
                release(root,payload(b"stale"))
            for bad in ("../x","/root","foo/../../x","./config","a//b"):
                with self.assertRaises(ValueError):
                    release(root,payload(b"new",live["current"],bad))
            second=payload(b"two",live["current"])
            with self.assertRaises(ValueError):
                release(root,second|{"data":["YWE="]})
            release(root,second)
            self.assertEqual((root/"live/index.html").read_bytes(),b"two")
            release(root,dict(action="activate",expected=second["target"],target=plan["target"]))
            self.assertEqual((root/"live/index.html").read_bytes(),b"one")
            (root/second["target"]/"index.html").write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                release(root,dict(action="activate",expected=plan["target"],target=second["target"]))
            exported=configuration(domain,"restricted",True)
            self.assertIn("publish.site.example.org",exported["Caddyfile.publish"])
            self.assertIn("basic_auth",exported["Caddyfile.publish"])
            self.assertNotIn("RELEASE_KEY_HASH",exported["compose.yaml"])

    async def test_private_gitlab_moved_revision_never_writes(self):
        requests=[]
        def handle(req):
            self.assertEqual(req.url.host,"gitlab.example.org")
            if req.method=="POST":
                requests.append(json.loads(req.content))
                return httpx.Response(201,json=dict(id=7,noteable_iid=12,body=requests[-1]["body"]))
            if req.url.path.endswith("/diffs"):
                return httpx.Response(200,json=[])
            return httpx.Response(200,json=dict(iid=12,sha="b"*40,state="opened",title="Work",target_branch="main"))
        async def send(head,note):
            return await publish_note("org/repo",12,head,"X"*32,note,httpx.MockTransport(handle))
        with patch.dict(os.environ,APRIL_GITLAB_ORIGIN="https://gitlab.example.org"):
            with self.assertRaises(ChatError):
                await send("a"*40,"Review")
            with self.assertRaises(ChatError):
                await send("b"*40,"/merge")
            self.assertFalse(requests)
            self.assertEqual((await send("b"*40,"Needs tests"))["note"],7)
            self.assertIn("b"*40,requests[0]["body"])
        for origin in ["http://localhost","https://user@example.org","https://example.org/a","https://127.0.0.1"]:
            with patch.dict(os.environ,APRIL_GITLAB_ORIGIN=origin),self.assertRaises(ChatError):
                gitlab_origin()

    async def test_verified_package_reuse_rejects_corruption_and_cross_account(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            archive=io.BytesIO()
            with tarfile.open(mode="w:gz",fileobj=archive) as tar:
                item=tarfile.TarInfo("package/package.json")
                data=b'{"name":"sample"}'
                item.size=len(data)
                tar.addfile(item,io.BytesIO(data))
            body=archive.getvalue()
            integrity="sha512-"+base64.b64encode(hashlib.sha512(body).digest()).decode()
            source={"lockfileVersion":3,"packages":{"node_modules/sample":{
                "resolved":"https://registry.npmjs.org/sample/-/sample-1.tgz","integrity":integrity}}}
            cache=PackageCache(root/"cache","owner")
            requests=[]
            def handler(req):
                requests.append(req)
                return httpx.Response(200,content=body)
            for name in ("first","next"):
                folder=root/name
                folder.mkdir()
                count=await stage(folder,{"package-lock.json":(json.dumps(source).encode(),"100644")},
                                  httpx.MockTransport(handler),cache=cache)
                self.assertEqual(count,1)
                self.assertEqual((folder/"node_modules/sample/package.json").read_bytes(),data)
            self.assertEqual(len(requests),1)
            self.assertIsNone(PackageCache(root/"cache","different").get(integrity))
            db=sqlite3.connect(cache.path)
            with db:
                db.execute("UPDATE packages SET raw=?",(b"changed",))
            db.close()
            self.assertIsNone(cache.get(integrity))


class WorkflowTests(unittest.TestCase):
    setUp=integration.CapabilityIntegrationTests.setUp
    tearDown=integration.CapabilityIntegrationTests.tearDown

    def test_gitlab_desktop_review_and_explicit_post(self):
        b=self.bridge
        head="a"*40
        data=dict(gitlab=True,head=head,repository="team/repo",state="open",number=7,files=[])
        def review(op,note=""):
            return b.gitlab_review(self.chat,"team/repo",7,head,"model",op,note)
        with (patch("native_secrets.secret_prompt",return_value="read-key-for-tests") as prompt,
              patch("pull_desk.merge_requests",return_value=data),
              patch("pull_desk.publish_note",return_value={"note":321}) as post,
              patch.object(b,"_start",return_value={}) as start):
            with patch.object(b,"_confirm_native",return_value=False):
                self.assertFalse(review("note","Test")["value"])
            prompt.assert_not_called()
            self.assertTrue(review("once")["value"])
            self.assertIn("GitLab merge request",start.call_args.args[1])
            post.assert_not_called()
            self.assertEqual(review("note","Test")["value"]["note"],321)
            post.assert_awaited_once_with("team/repo",7,head,"read-key-for-tests","Test")

    def test_local_speech_requires_review_and_no_paid_key(self):
        b=self.bridge
        record={"name":"call.wav","kind":"audio","metadata":{"has_audio":True},"data":b"test","sha256":"a"*64}
        clip=dict(sha256=record["sha256"],seconds=14,text="Meeting transcript")
        with patch.object(b.recording_analysis,"_selected",return_value=record), \
                patch("audio_review.review_recording_clip",return_value=clip),patch.object(b,"_start",return_value={}) as send:
            result=b.recording_chat(self.chat,"id","prepare")["value"]
            self.assertIn("Meeting transcript",result["evidence"][0]["text"])
            def ask(key):
                return b.recording_chat(self.chat,"id","send",True,"","Summarize","model",key)
            self.assertIn("error",ask("wrong"))
            send.assert_not_called()
            self.assertTrue(ask(result["key"])["value"])
            self.assertIn("error",ask(result["key"]))
            self.assertEqual(send.call_count,1)
            files,_=send.call_args.kwargs["_turn_materials"]
            self.assertEqual(files[0]["part"]["type"],"input_text")

    def test_work_replay_scoped_to_approved_desktop(self):
        b=self.bridge
        replay=lambda: b.run_demonstration(self.chat,"Switch to Xcode","model","Inspect build")
        self.assertIn("error",replay())
        desktop=Mock(owner=b.owner)
        desktop.status.return_value={"application":"Xcode","enabled":True}
        with patch.object(b,"desktop",desktop),patch.object(b,"_start",return_value={}) as start:
            with patch.object(b,"_confirm_native",return_value=False):
                self.assertFalse(replay()["value"])
            start.assert_not_called()
            self.assertTrue(replay()["value"])
            opts=start.call_args.args[3]
            self.assertTrue(opts["desktop"])
            self.assertFalse(opts.get("execute"))

    def test_window_opt_in_excludes_protected_titles_and_never_reads_values(self):
        adapter=Mock()
        app=adapter.appkit.NSWorkspace.sharedWorkspace().frontmostApplication()
        app.localizedName.return_value="Xcode"
        app.bundleIdentifier.return_value="com.apple.dt.Xcode"
        app.processIdentifier.return_value=10
        seen=[]
        attrs={"AXRole":"AXWindow","AXSubrole":"AXStandardWindow","AXTitle":"main.swift"}
        def read(ref,key):
            seen.append(key)
            return attrs.get(key)
        adapter._attribute=read
        attrs["AXFocusedWindow"]=object()
        self.assertEqual(window_context("Xcode",adapter),"main.swift")
        label=object()
        attrs["AXVisibleChildren"]=[label]
        adapter._attribute=lambda ref,key: ({"AXRole":"AXHeading","AXTitle":"Design summary"}.get(key)
                                             if ref is label else read(ref,key))
        self.assertIn("Design summary",window_context("Xcode",adapter,labels=True))
        self.assertNotIn("Design summary",window_context("Xcode",adapter))
        for title in ("API Key","password","https://private.local","Private"):
            attrs["AXTitle"]=title
            self.assertFalse(window_context("Xcode",adapter))
        self.assertNotIn("AXValue",seen)

    def test_service_configuration_keeps_credentials_out_of_the_unit(self):
        from scripts.setup_worker import unit
        service=unit("/home/test/worker","/opt/venv/bin/python","/usr/local/bin:/usr/bin","/home/test/april")
        self.assertIn("--host 127.0.0.1 --port 8769",service)
        self.assertIn("UMask=0077",service)
        self.assertIn("APRIL_DEPENDENCY_CACHE",service)
        self.assertNotIn("chatgpt_access_token",service)
        with self.assertRaises(ValueError):
            unit("/data","/bad\\nExecStart=oops","/usr/bin")

    def test_preview_persistence_is_revision_and_chat_scoped(self):
        from preview_api import SavedPreviewState
        b=self.bridge
        load=lambda chat,revision:SavedPreviewState(b.store,b.owner,chat,revision)
        state=load(self.chat,"commit1")
        state["data"]={"saved":"value"}
        self.assertEqual(load(self.chat,"commit1").get("data",{}),{"saved":"value"})
        self.assertFalse(load(self.chat,"commit2").get("data",{}))
        self.assertFalse(load(b.new_chat()["value"],"commit1").get("data",{}))
        with self.assertRaises(ValueError):
            state["data"]={"x":"z"*33000}
        with patch.object(b,"_confirm_native",return_value=False):
            self.assertFalse(b.forget_preview_data(self.chat)["value"])
        self.assertTrue(state.get("data",{}))
        self.assertTrue(b.forget_preview_data(self.chat)["value"])
        self.assertFalse(state.get("data",{}))

    def test_document_selection_stays_local_until_team_approval(self):
        path=Path(self.temp.name)/"source.txt"
        path.write_text("Reviewed excerpt")
        with patch.object(self.bridge,"_pick",return_value=path),patch("team_capabilities.exchange") as exchange:
            preview=self.bridge.team_file_excerpt(self.chat)["value"]
            self.assertIn("Reviewed excerpt",preview["excerpt"])
            self.assertFalse(preview["partial"])
            exchange.assert_not_called()

    def test_team_sources_require_membership_and_revision(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        accounts={user:{"projects":{"team":role},"sha256":hashlib.sha256((user*43).encode()).hexdigest()}
                  for user,role in zip("oev",["owner","editor","viewer"])}
        def call(user,op,**data):
            with patch.dict(os.environ,APRIL_TEAM_ACCOUNTS=json.dumps(accounts)):
                return team(db,user*43,dict(project="team",action=op,**data),1000)
        fields=dict(body="Shared text",kind="Conversation",title="Design",version=1)
        self.assertEqual(call("v","source",**fields)[0],403)
        self.assertEqual(call("e","source",**fields)[0],200)
        self.assertEqual(call("e","source",**fields)[0],409)
        self.assertEqual(call("v","board")[1]["sources"][0]["body"],"Shared text")
        self.assertEqual(call("e","unsource",version=2,id=1)[0],403)
        self.assertEqual(call("o","unsource",version=2,id=1)[1]["sources"],[])


class BrowserTests(BrowserHarness):
    def test_variable_import_preserves_code_samples_and_finds_unresolved_references(self):
        files={"index.html":b'<p id="out" style="background:url(bg.png)"></p><script type="module" src="src/a.js"></script>',
            "bg.png":b"png","src/b.js":b'export const result="ok"',
            "src/a.js":b"""// import "unknown"
            const code='import "./b.js"';
            const path="./b.js";
            import(path).then(m=>document.querySelector("#out").textContent=code+" "+m.result);
            """}
        for width,device in [(390,"phone"),(768,"tablet"),(1100,"desktop")]:
            html,missing=bundle(files,viewport=device)
            self.assertEqual(missing,0)
            self.assertIn("data:image/png;base64",html)
            context=configure_context(self.browser)
            try:
                page=context.new_page()
                load_preview_page(page,html)
                frame=page.frame_locator("iframe").locator("#out")
                self.assertEqual(frame.evaluate("el=>el.ownerDocument.defaultView.innerWidth"),width)
                page.frames[1].wait_for_function("document.querySelector('#out')?.innerText.endsWith(' ok')",timeout=5000)
                self.assertEqual(frame.inner_text(),'import "./b.js" ok')
            finally:
                context.close()
        self.assertEqual(bundle(files|{"src/a.js":b"import(window.name)"})[1],1)
