"""Preview isolation, scope and real-browser escape checks without credentials."""
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from chat import ChatError
from interactive_preview import (CSP, NETWORK_PROFILE, configure_context, preview_document,
                                 preview_support, sandbox_launcher, probe_network_denial, load_preview_page)
from preview_capabilities import PreviewCapabilitiesMixin, html_blocks
from workspace import WorkspaceStore
from tests import test_ui_workspace as ui


class Tags(HTMLParser):
    def __init__(self):
        super().__init__();self.tags=[]
    def handle_starttag(self,name,attributes):
        self.tags.append((name,dict(attributes)))


class PreviewPolicyTests(unittest.TestCase):
    def test_generated_html_cannot_escape_attribute_or_gain_application_origin(self):
        source='</iframe><script>window.parent.pywebview.api.delete_chat("x")</script><img src="https://invalid.test">'
        document=preview_document(source);parser=Tags();parser.feed(document)
        self.assertNotIn("script",[name for name,_ in parser.tags])
        self.assertNotIn("img",[name for name,_ in parser.tags])
        frame=next(attrs for name,attrs in parser.tags if name=="iframe")
        self.assertEqual(frame["sandbox"],"allow-scripts")
        self.assertEqual(frame["referrerpolicy"],"no-referrer")
        self.assertIn(source,frame["srcdoc"])
        inner=Tags();inner.feed(frame["srcdoc"])
        policy=next(attrs["content"] for name,attrs in inner.tags if name=="meta" and attrs.get("http-equiv")=="Content-Security-Policy")
        self.assertIn("connect-src 'none'",policy)
        self.assertIn("worker-src 'none'",policy)
        self.assertNotIn("allow-same-origin",document)
        self.assertLess(frame["srcdoc"].index("Object.defineProperty(window"),frame["srcdoc"].index(source))

    def test_browser_restrictions_are_installed_before_page_and_old_driver_fails_closed(self):
        context=Mock();browser=Mock(new_context=Mock(return_value=context))
        self.assertIs(configure_context(browser),context)
        flags=browser.new_context.call_args.kwargs
        self.assertTrue(flags["offline"]);self.assertFalse(flags["accept_downloads"])
        self.assertEqual(flags["service_workers"],"block");self.assertEqual(flags["permissions"],[])
        route=Mock();context.route.call_args.args[1](route);route.abort.assert_called_once()
        socket=Mock();context.route_web_socket.call_args.args[1](socket);socket.close.assert_called_once()
        self.assertIn("RTCPeerConnection",context.add_init_script.call_args.args[0])
        self.assertIn("configurable:false",context.add_init_script.call_args.args[0])
        handler=context.on.call_args.args[1];first=Mock();second=Mock()
        handler(first);handler(second);second.close.assert_called_once()
        events={call.args[0] for call in first.on.call_args_list}
        self.assertEqual(events,{"dialog","filechooser","download","framenavigated"})
        old=SimpleNamespace(clear_permissions=Mock(),route=Mock(),close=Mock())
        with self.assertRaisesRegex(ChatError,"WebSocket"):
            configure_context(SimpleNamespace(new_context=lambda **_:old))
        old.close.assert_called_once()

    def test_only_one_exact_main_document_get_is_fulfilled_locally(self):
        context=Mock();configure_context(Mock(new_context=Mock(return_value=context)))
        handler=context.route.call_args.args[1]
        page=Mock(context=context);page.is_closed.return_value=False
        page.main_frame=SimpleNamespace(url="about:blank")
        context.on.call_args.args[1](page)
        requests=[]
        def route_for(url,**overrides):
            request=SimpleNamespace(url=url,method="GET",resource_type="document",
                redirected_from=None,frame=page.main_frame,is_navigation_request=lambda:True)
            for name,value in overrides.items():setattr(request,name,value)
            route=Mock(request=request);handler(route);requests.append(route)
            return route
        def navigate(url,**kwargs):
            self.assertRegex(url,r"^https://april-preview\.invalid/[a-f0-9]{32}$")
            blocked=[route_for("https://example.invalid/external"),route_for(url,method="POST"),
                route_for(url,frame=SimpleNamespace()),route_for(url,redirected_from=object()),
                route_for(url,resource_type="script")]
            for route in blocked:
                route.abort.assert_called_once_with("blockedbyclient");route.fulfill.assert_not_called()
            accepted=route_for(url);accepted.abort.assert_not_called();accepted.fulfill.assert_called_once()
            fulfilled=accepted.fulfill.call_args.kwargs
            self.assertEqual(fulfilled["status"],200)
            self.assertEqual(fulfilled["headers"]["Cache-Control"],"no-store")
            self.assertIn("Generated HTML preview",fulfilled["body"])
            repeated=route_for(url);repeated.abort.assert_called_once_with("blockedbyclient")
            repeated.fulfill.assert_not_called()
            page.main_frame.url=url
            events={call.args[0]:call.args[1] for call in page.on.call_args_list}
            events["framenavigated"](page.main_frame);page.close.assert_not_called()
        page.goto.side_effect=navigate
        self.assertIs(load_preview_page(page,"<button>Local only</button>"),page)
        self.assertIsNone(context._april_preview_bootstrap["document"])
        with self.assertRaisesRegex(ChatError,"fresh restricted"):
            load_preview_page(page,"<button>Second load</button>")
        for route in requests:route.continue_.assert_not_called()
        events={call.args[0]:call.args[1] for call in page.on.call_args_list}
        page.main_frame.url="https://example.invalid/escape"
        events["framenavigated"](page.main_frame);page.close.assert_called_once()

    def test_network_sandbox_is_required_and_tested_before_launcher_creation(self):
        with tempfile.TemporaryDirectory() as folder,patch("interactive_preview.IPC_PARENT",folder),patch("interactive_preview.sys.platform","darwin"),patch("interactive_preview.Path.is_file",return_value=True):
            with patch("interactive_preview.subprocess.run",return_value=SimpleNamespace(returncode=1)):
                with self.assertRaisesRegex(ChatError,"network sandbox"):
                    with sandbox_launcher("/installed/Chromium",folder):
                        self.fail("An unverified launcher was returned")
            self.assertEqual(list(Path(folder).iterdir()),[])
            with patch("interactive_preview.subprocess.run",return_value=SimpleNamespace(returncode=0)) as probe:
                with sandbox_launcher("/installed/Browser With Spaces",folder) as path:
                    script=Path(path).read_text()
                    self.assertIn("(deny network*)",script)
                    self.assertIn("'/installed/Browser With Spaces'",script)
                    self.assertNotIn("--no-sandbox",script)
                    args=probe.call_args.args[0]
                    self.assertEqual(args[0],"/usr/bin/sandbox-exec")
                    self.assertEqual(args[1],"-D")
                    self.assertEqual(args[3:5],["-p",NETWORK_PROFILE])
                    ipc=Path(args[2].removeprefix("PREVIEW_IPC="))
                    self.assertEqual(ipc.parent,Path(folder).resolve())
                    self.assertEqual(ipc.stat().st_mode & 0o777,0o700)
                    self.assertEqual(probe.call_args.kwargs["env"]["TMPDIR"],str(ipc))
                    self.assertEqual(probe.call_args.kwargs["env"]["MAC_CHROMIUM_TMPDIR"],str(ipc))
                    self.assertEqual(probe.call_args.kwargs["env"]["APRIL_PREVIEW_IPC_DIR"],str(ipc))
                    launched=shlex.split(script.split("\nexec ",1)[1])
                    self.assertEqual(launched[:5],args[:5])
                    self.assertEqual(launched[5],"/installed/Browser With Spaces")
                    self.assertIn("probe_network_denial",args[-1])
                    self.assertNotIn("shell",probe.call_args.kwargs)
            self.assertFalse(ipc.exists())
            self.assertEqual(list(Path(folder).iterdir()),[])
        with patch("interactive_preview.sys.platform","linux"):
            self.assertFalse(preview_support()["available"])

    def test_packaged_launcher_uses_private_probe_flag_and_checks_all_protocols(self):
        with tempfile.TemporaryDirectory() as folder,patch("interactive_preview.IPC_PARENT",folder),patch("interactive_preview.sys.platform","darwin"),patch("interactive_preview.sys.frozen",True,create=True),patch("interactive_preview.Path.is_file",return_value=True),patch("interactive_preview.subprocess.run",return_value=SimpleNamespace(returncode=0)) as probe:
            with sandbox_launcher("/installed/Chromium",folder):
                self.assertEqual(probe.call_args.args[0][-1],"--april-preview-network-probe")
                self.assertNotIn("-c",probe.call_args.args[0])
        import errno
        import socket
        with patch.dict(os.environ,{},clear=True),patch("socket.socket",side_effect=OSError(errno.EPERM,"denied")) as opened:
            self.assertEqual(probe_network_denial(),0)
            self.assertEqual(opened.call_count,8)
            self.assertEqual(opened.call_args_list[2].args,(socket.AF_INET,socket.SOCK_DGRAM))
            self.assertEqual(opened.call_args_list[4].args,(socket.AF_INET6,socket.SOCK_STREAM))
            self.assertEqual(opened.call_args_list[6].args,(socket.AF_INET6,socket.SOCK_DGRAM))
        with patch("socket.socket",return_value=SimpleNamespace(settimeout=lambda _:None,connect_ex=lambda _:errno.ECONNREFUSED,sendto=lambda *_:0,bind=lambda _:None,close=lambda:None)):
            self.assertEqual(probe_network_denial(),1)

    def test_ipc_exceptions_are_path_scoped_and_launcher_environment_is_quoted(self):
        self.assertNotIn("(allow network*)",NETWORK_PROFILE)
        self.assertNotIn("(local unix-socket)",NETWORK_PROFILE)
        self.assertNotIn("(remote unix-socket)",NETWORK_PROFILE)
        self.assertEqual(NETWORK_PROFILE.count('(subpath (param "PREVIEW_IPC"))'),3)
        with tempfile.TemporaryDirectory(prefix="quoted 'preview-") as folder,patch("interactive_preview.IPC_PARENT",folder),patch("interactive_preview.sys.platform","darwin"),patch("interactive_preview.Path.is_file",return_value=True),patch("interactive_preview.subprocess.run",return_value=SimpleNamespace(returncode=0)) as probe:
            with sandbox_launcher("/installed/Chromium",folder) as launcher:
                script=Path(launcher).read_text()
                assigned=dict(shlex.split(line)[1].split("=",1) for line in script.splitlines() if line.startswith("export "))
                self.assertEqual(set(assigned),{"TMPDIR","MAC_CHROMIUM_TMPDIR","APRIL_PREVIEW_IPC_DIR"})
                self.assertEqual(assigned["TMPDIR"],assigned["APRIL_PREVIEW_IPC_DIR"])
                self.assertEqual(assigned["TMPDIR"],assigned["MAC_CHROMIUM_TMPDIR"])
                self.assertEqual(assigned["TMPDIR"],probe.call_args.kwargs["env"]["TMPDIR"])
                self.assertIn("'",assigned["TMPDIR"])

    def test_long_caller_directory_does_not_lengthen_chromium_ipc_paths(self):
        with tempfile.TemporaryDirectory() as root,patch("interactive_preview.IPC_PARENT",root),patch("interactive_preview.sys.platform","darwin"),patch("interactive_preview.Path.is_file",return_value=True),patch("interactive_preview.subprocess.run",return_value=SimpleNamespace(returncode=0)) as probe:
            folder=Path(root)/("long-"*30);folder.mkdir()
            with sandbox_launcher("/installed/Chromium",folder) as launcher:
                ipc=Path(probe.call_args.kwargs["env"]["TMPDIR"])
                self.assertEqual(ipc.parent,Path(root).resolve())
                self.assertLess(len(str(ipc)),len(str(folder)))
                self.assertEqual(Path(launcher).parent,folder)
            self.assertFalse(ipc.exists())

    def test_ipc_probe_failure_prevents_start_even_when_ip_networking_is_denied(self):
        import errno
        with patch.dict(os.environ,{"APRIL_PREVIEW_IPC_DIR":"/trusted/private/preview"}),patch("socket.socket",side_effect=OSError(errno.EPERM,"denied")),patch("interactive_preview._probe_private_ipc",return_value=False) as ipc:
            self.assertEqual(probe_network_denial(),1)
            ipc.assert_called_once_with("/trusted/private/preview")

    @unittest.skipUnless(shutil.which("node"),"Node unavailable")
    def test_preview_ui_has_no_dynamic_html_or_execution_and_parses(self):
        code=Path(__file__).resolve().parents[1].joinpath("preview_ui.js").read_text()
        for forbidden in ("innerHTML","eval(","new Function","srcdoc"):
            self.assertNotIn(forbidden,code)
        result=subprocess.run([shutil.which("node"),"--check"],input=code,text=True,capture_output=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)


class FakePreview:
    def __init__(self,owner,source):
        self.owner=owner;self.source=source;self.closed=False
    def close(self):self.closed=True
    def status(self):return {"active":not self.closed,"characters":len(self.source)}


class PreviewBridge(PreviewCapabilitiesMixin):
    def __init__(self,store):
        self.store=store;self.owner="a";self._window=SimpleNamespace(create_confirmation_dialog=Mock(return_value=True))
    def _require(self):return self.owner
    def _chat_store(self,owner,chat):
        self.store._require(owner,chat);return self.store
    def _action(self,fn):
        try:return {"value":fn()}
        except ChatError as exc:return {"error":str(exc)}


class PreviewScopeTests(unittest.TestCase):
    def setUp(self):
        self.store=WorkspaceStore(":memory:");self.addCleanup(self.store.db.close)
        self.chat=self.store.create("a");self.bridge=PreviewBridge(self.store)
        self.message,_,_=self.store.begin_turn("a",self.chat,"Create a prototype")
        self.body='```html\n<button>First</button>\n```\n```html\n<button>Second</button>\n```'
        self.store.save("a",self.chat,self.message,self.body,"complete")

    def test_exact_completed_source_and_native_review_before_launch(self):
        with patch("preview_capabilities.preview_support",return_value={"available":True}),patch("preview_capabilities.InteractivePreview",FakePreview):
            result=self.bridge.open_interactive_preview(self.chat,self.message,1)
            self.assertTrue(result["value"]["active"])
            self.assertIn("Second",self.bridge._interactive_preview.source)
            first=self.bridge._interactive_preview
            self.bridge._window.create_confirmation_dialog.return_value=False
            self.assertFalse(self.bridge.open_interactive_preview(self.chat,self.message,0)["value"])
            self.assertFalse(first.closed)
            self.bridge.close_interactive_preview();self.assertTrue(first.closed)

    def test_cross_account_incomplete_and_unknown_blocks_never_launch(self):
        with patch("preview_capabilities.InteractivePreview") as launch:
            self.bridge.owner="b"
            self.assertIn("error",self.bridge.open_interactive_preview(self.chat,self.message,0))
            self.bridge.owner="a"
            self.assertIn("error",self.bridge.open_interactive_preview(self.chat,self.message,2))
            self.store.save("a",self.chat,self.message,self.body,"paused")
            self.assertIn("error",self.bridge.open_interactive_preview(self.chat,self.message,0))
            launch.assert_not_called()


class PreviewBrowserIsolationTests(ui.BrowserHarness):
    """CI exercises browser isolation; macOS Seatbelt still needs native testing."""
    @classmethod
    def setUpClass(cls):
        # This class loads only fixed offline fixtures, so browser stderr is
        # safe to expose and explains process loss before navigation events.
        with patch.dict(os.environ,{"DEBUG":"pw:browser"}):
            super().setUpClass()

    def setUp(self):
        self.context=configure_context(self.browser);self.page=self.context.new_page();self.errors=[]
        self.preview_events=[]
        self.page.on("framenavigated",lambda frame:self.preview_events.append({"frame_url":frame.url,"main":frame==self.page.main_frame}))
        self.page.on("console",lambda message:self.preview_events.append({"console":message.text[:1200]}))
        self.page.on("close",lambda:self.preview_events.append({"closed":True}))
        self.page.on("crash",lambda:self.preview_events.append({"crashed":True}))
        self.context.on("page",lambda page:self.preview_events.append({"new_page":page.url}))
        closed=self.page.close
        def observed_close(*args,**kwargs):
            self.preview_events.append({"guard_close_frames":[{"url":frame.url,"main":frame==self.page.main_frame} for frame in self.page.frames]})
            return closed(*args,**kwargs)
        close_patch=patch.object(self.page,"close",observed_close);close_patch.start();self.addCleanup(close_patch.stop)
        disconnected=lambda:self.preview_events.append({"browser_disconnected":True})
        self.browser.on("disconnected",disconnected)
        self.addCleanup(self.browser.remove_listener,"disconnected",disconnected)

    def test_buttons_work_but_bridge_storage_network_and_top_navigation_do_not(self):
        source='''<button id="counter">0</button><script>
          document.getElementById('counter').onclick=function(){this.textContent=Number(this.textContent)+1;};
          window.result={};
          try{localStorage.setItem('x','secret');result.storage=true;}catch(e){result.storage=false;}
          try{result.bridge=!!parent.pywebview;}catch(e){result.bridge=false;}
          result.rtc=typeof RTCPeerConnection;result.ws=typeof WebSocket;result.worker=typeof Worker;
          result.descriptors=['RTCPeerConnection','WebSocket','Worker'].map(name=>{
            try{Object.defineProperty(window,name,{value:function(){}});}catch(_){}
            const descriptor=Object.getOwnPropertyDescriptor(window,name);
            return {type:typeof window[name],writable:descriptor.writable,configurable:descriptor.configurable};
          });
          fetch('https://example.invalid/collect').then(()=>result.network=true).catch(()=>result.network=false);
          try{top.location='https://example.invalid/escape';result.navigation=true;}catch(e){result.navigation=false;}
        </script>'''
        try:
            load_preview_page(self.page,source)
        except Exception as exc:
            self.fail("Preview initialization failed: "+str(exc)+"; browser events="+json.dumps(self.preview_events[-20:]))
        frame=self.page.frame_locator("iframe")
        frame.locator("#counter").click();self.assertEqual(frame.locator("#counter").inner_text(),"1")
        inner=self.page.frames[1]
        inner.wait_for_function("window.result && result.network===false")
        result=inner.evaluate("window.result")
        self.assertFalse(result["storage"]);self.assertFalse(result["bridge"])
        self.assertFalse(result["navigation"]);self.assertFalse(result["network"])
        self.assertEqual((result["rtc"],result["ws"],result["worker"]),("undefined",)*3)
        self.assertEqual(result["descriptors"],[{"type":"undefined","writable":False,"configurable":False}]*3)
        self.assertRegex(self.page.url,r"^https://april-preview\.invalid/[a-f0-9]{32}$")
        self.assertEqual(inner.evaluate("self.origin"),"null")
        self.assertEqual(self.context.cookies(),[])


if __name__=="__main__":
    unittest.main()
