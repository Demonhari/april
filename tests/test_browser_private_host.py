"""Verified SSH launch, opaque session key, manual manager and isolated frame regressions."""
import json
import os
from pathlib import Path
import shutil
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from browser_host import BrowserHost, arguments
from browser_tools import BrowserError, BrowserSession, _origin
from browser_handoff import begin_handoff, handoff_status, open_manager
from desktop_capabilities import DesktopCapabilitiesMixin
from dev_inspection import preview_layout
from interactive_preview import configure_context, load_preview_page, ProjectHTML, service_preview_api
from tests.test_ui_workspace import BrowserHarness


ENDPOINT = "ssh://april@infinity"


class BrowserHostTests(unittest.TestCase):
    def test_only_fixed_ssh_program_and_local_forward(self):
        for value in (None,"ssh://root@host","ssh://-o@host","ssh://user@x:42","ssh://u@x;bad","ssh://u@h/path","user@host"):
            with self.assertRaises(BrowserError):
                arguments(value,True,9876)
        argv = arguments(ENDPOINT,True,9876)
        self.assertEqual(argv[0],"/usr/bin/ssh")
        self.assertIn("StrictHostKeyChecking=yes",argv)
        self.assertIn("ExitOnForwardFailure=yes",argv)
        self.assertIn("127.0.0.1:9876:127.0.0.1:18768",argv)
        self.assertEqual(argv[-5:],["april@infinity","node","april-browser/host_browser.cjs","--paired","--interactive"])

    @staticmethod
    def process(message):
        read,write = os.pipe()
        os.write(write,message)
        os.close(write)
        proc = Mock()
        proc.stdout = os.fdopen(read,"rb",buffering=0)
        proc.poll.return_value = None
        return proc

    def test_wrong_mode_drops_host_and_never_reports_secret(self):
        secret=b"a"*64
        proc=self.process(b"APRIL/1 interactive "+secret+b"\n")
        with patch("browser_host.subprocess.Popen",return_value=proc),self.assertRaises(BrowserError) as error:
            BrowserHost(ENDPOINT,False)
        self.assertNotIn(secret.decode(),str(error.exception))
        proc.stdin.close.assert_called_once()
        self.assertTrue(proc.stdout.closed)

    def test_ephemeral_key_and_manager_never_transmit_credentials(self):
        secret=b"f"*64
        proc=self.process(b"APRIL/1 interactive "+secret+b"\nopened\n")
        with patch("browser_host.subprocess.Popen",return_value=proc):
            host=BrowserHost(ENDPOINT,True)
        self.addCleanup(host.close)
        session=BrowserSession("owner",Mock(),host_key=host.key,managed_host=host,interactive=True)
        try:
            self.assertTrue(session.status()["host_connected"])
            self.assertNotIn(secret.decode(),json.dumps(session.status()))
            with self.assertRaises(BrowserError):
                host.open_manager("keepassxc --anything")
            host.open_manager("keepassxc")
            proc.stdin.write.assert_called_once_with(b"keepassxc\n")
        finally:
            session.close()
            session.thread.join(5)
        self.assertIsNone(host.key)
        self.assertTrue(proc.stdout.closed)

    def test_review_precedes_connection(self):
        app=SimpleNamespace(_require=lambda:"owner",owner="owner",_confirm_native=Mock(return_value=False),
                            browser=None,_action=lambda fn:fn())
        with patch("browser_host.BrowserHost") as host:
            self.assertFalse(DesktopCapabilitiesMixin.connect_browser_host(app,ENDPOINT,True))
            host.assert_not_called()
        self.assertIn("april@infinity",app._confirm_native.call_args.args[1])


class ManualManagerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        page=SimpleNamespace(url="https://example.org/secret?private=1",bring_to_front=AsyncMock(),is_closed=lambda:False)
        self.session=SimpleNamespace(owner="me",_page=page,_tabs={1:page},_closed=False,allow_local=False,
            _domains={_origin(page.url)},_confirm=AsyncMock())
        self.ident=(await begin_handoff(self.session,"Sign in"))["handoff_id"]

    async def test_exact_manager_requires_owner_and_is_one_use(self):
        session=self.session
        with patch("browser_handoff._open_local_manager") as launch:
            for args in (("other",self.ident,"passwords"),("me","stale","passwords"),("me",self.ident,"arbitrary")):
                with self.assertRaises(BrowserError):
                    await open_manager(session,*args)
            session._confirm.assert_not_awaited()
            await open_manager(session,"me",self.ident,"passwords")
            self.assertTrue(handoff_status(session)["manager_used"])
            self.assertNotIn("secret",str(session._confirm.call_args))
            with self.assertRaises(BrowserError):
                await open_manager(session,"me",self.ident,"passwords")
            launch.assert_called_once_with("passwords")

    async def test_changed_origin_blocks_launch_and_keeps_paused(self):
        self.session._confirm.side_effect=lambda *_:setattr(self.session._page,"url","https://other.example/")
        with patch("browser_handoff._open_local_manager") as launch,self.assertRaises(BrowserError):
            await open_manager(self.session,"me",self.ident,"1password")
        launch.assert_not_called()
        self.assertTrue(handoff_status(self.session))

    async def test_remote_manager_must_match_active_host_and_never_reads_vault(self):
        self.session._host_key="f"*64
        self.session.interactive=True
        host=self.session._managed_host=Mock()
        await open_manager(self.session,"me",self.ident,"1password")
        host.open_manager.assert_called_once_with("1password")
        self.assertTrue(handoff_status(self.session))


class PrivateBrowserUI(BrowserHarness):
    def test_manual_action_passes_only_the_manager_id_and_ticket(self):
        page=self.page
        page.evaluate("""uiState.capabilities.browser_session={enabled:true,
            handoff:{handoff_id:"token",origin:"https://example.org",reason:"Manual login"}};refreshState()""")
        page.locator("#browser-managers [data-manager=passwords]").click()
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='open_browser_password_manager').args"),["token","passwords"])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='resume_browser_handoff')"))
        self.assertFalse(page.locator("#browser-managers [data-manager=keepassxc]").is_visible())


class IsolatedFrameTests(unittest.TestCase):
    def test_first_phone_script_uses_real_width_and_emits_one_request(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as driver:
            path=driver.chromium.executable_path
            if not Path(path).exists():
                path=shutil.which("chromium")
            if not path:
                self.skipTest("No Chromium")
            browser=driver.chromium.launch(executable_path=path,
                args=["--site-per-process","--enable-features=IsolateSandboxedIframes",
                      "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"])
            try:
                context=configure_context(browser)
                page=context.new_page()
                source=ProjectHTML("""<main style="display:flex;padding:6px">private text</main>
                    <script>window.startWidth=innerWidth;</script>
                    <script type="module">
                    if(startWidth===390 && innerWidth===390 && self.origin==='null'){
                      const result=await fetch("/api/count",{method:"PATCH",body:"4"});
                      if(await result.json()===4) document.body.style.background="lime";
                    }</script>""",handler="test",viewport="phone")
                load_preview_page(page,source)
                page.frame_locator("iframe").locator("main").wait_for(state="visible")
                backend=Mock()
                backend.request.return_value=b"4"
                for _ in range(100):
                    if service_preview_api(page,backend):
                        break
                    page.wait_for_timeout(20)
                backend.request.assert_called_once_with("PATCH","/api/count",b"4")
                frame=page.frames[1]
                frame.wait_for_function("document.body.style.background==='lime'")
                frame.evaluate("window.dispatchEvent(new Event('resize'))")
                self.assertFalse(service_preview_api(page,backend))
                self.assertEqual(frame.evaluate("self.origin"),"null")
                self.assertEqual(frame.evaluate("typeof Worker"),"undefined")
                cdp=context.new_cdp_session(page)
                report=preview_layout(cdp)
                self.assertIn("flex",str(report))
                self.assertNotIn("private",str(report))
            finally:
                browser.close()
