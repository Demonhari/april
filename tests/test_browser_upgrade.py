"""Offline approval boundary, active document selection and layout inspection."""
import json
from pathlib import Path
import shutil
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from chat import ChatError
from dev_inspection import Inspector, _hotspots, preview_layout
from side_chat import SideChat


class NativeReview(unittest.TestCase):
    def setUp(self):
        self.app = SimpleNamespace(_require=lambda:"owner", owner="owner", guard=threading.RLock(),
                                   _exclusive_busy=lambda:False, _confirm_native=Mock(return_value=True))
        self.panel = self.app._side_chat = SideChat(self.app, "model")
        self.action = dict(op="tab_action", origin="https://example.org", action="click",
                           nonce="a"*32, label="Show more", position="32, 24")

    def test_fixed_actions_only(self):
        for changes in (dict(label="Pay"), dict(origin="https://example.org/?token=secret"),
                        dict(action="navigate"), dict(selector="*"), dict(nonce="abc"),
                        dict(position="12\n34"), dict(action="scroll down")):
            with self.assertRaises(ChatError):
                self.panel.exchange(dict(self.action, **changes))
        self.app._confirm_native.assert_not_called()
        self.assertEqual(self.panel.exchange(self.action), {"approved":"a"*32})
        detail = self.app._confirm_native.call_args.args[1]
        for text in ("https://example.org", "Show more", "32, 24"):
            self.assertIn(text, detail)
        self.panel.exchange(dict(self.action, action="scroll up", label="", position=""))

    def test_deny_expire_and_change_account(self):
        self.app._confirm_native.return_value = False
        with self.assertRaises(ChatError):
            self.panel.exchange(self.action)
        self.app._confirm_native.return_value = True
        with patch("side_chat.time.monotonic", side_effect=[0,61]), self.assertRaises(ChatError):
            self.panel.exchange(self.action)
        self.app._confirm_native.side_effect = lambda *_: setattr(self.app,"owner","other") or True
        with self.assertRaises(ChatError):
            self.panel.exchange(self.action)

    def test_redacted_cpu_and_network(self):
        frame = dict(scriptId="4",lineNumber=1,columnNumber=2,functionName="secret",url="secret")
        self.assertEqual(_hotspots({"nodes":[dict(hitCount=3,callFrame=frame)]}),
                         ["3 samples · script 4 · line 2 · column 3"])
        inspector=Inspector()
        inspector.network(SimpleNamespace(method="GET",resource_type="fetch",timing={"responseStart":2}),200)
        self.assertIn("first byte 2.0 ms",inspector.events[-1]["detail"])


class BrowserReview(unittest.TestCase):
    def setUp(self):
        from playwright.sync_api import sync_playwright
        driver = sync_playwright().start()
        self.addCleanup(driver.stop)
        path = driver.chromium.executable_path
        if not Path(path).exists():
            path = shutil.which("chromium")
        if not path:
            self.skipTest("No Chromium")
        browser = driver.chromium.launch(executable_path=path,
            args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"])
        self.addCleanup(browser.close)
        self.page = browser.new_page()

    def test_preview_styles_without_content(self):
        # Navigate a local fixture instead of rewriting the initial about:blank
        # document while Chromium is starting the sandboxed child renderer.
        self.page.route("**/*",lambda route:route.fulfill(content_type="text/html",body="""
          <iframe sandbox="allow-scripts"
          srcdoc="<main style='display:flex;padding:6px'>secret<input value=secret></main>"></iframe>"""))
        self.page.goto("https://preview.example.org/")
        self.page.frame_locator("iframe").locator("main").wait_for(state="visible")
        cdp = self.page.context.new_cdp_session(self.page)
        rows = preview_layout(cdp)
        self.assertIn("flex",json.dumps(rows))
        self.assertIn("padding 6 6 6 6px",json.dumps(rows))
        self.assertNotIn("secret",json.dumps(rows))

    def test_navigation_rejects_replaced_controls_and_replay(self):
        script = (Path(__file__).resolve().parents[1]/"browser-extension/panel.js").read_text()
        self.page.route("**/*",lambda r:r.fulfill(content_type="text/html",body="""
          <button type=button>Show more</button><button type=button>Pay</button>
          <form><button type=button>Next</button></form><button hidden type=button>Back</button>
          <script>window.clicks=0; document.onclick=()=>clicks++;</script>"""))
        self.page.goto("https://example.org")
        self.page.add_script_tag(content=script[script.index("function navigation("):script.index("let choices=")])
        rows = self.page.evaluate("navigation('abc',null).items")
        self.assertEqual([r["label"] for r in rows],["","","Show more"])
        self.page.evaluate("document.querySelector('button').outerHTML='<button type=button>Show more</button>'")
        self.assertFalse(self.page.evaluate("navigation('abc',2)"))
        self.assertTrue(self.page.evaluate("navigation('new',null) && navigation('new',2)"))
        self.assertFalse(self.page.evaluate("navigation('new',2)"))
        self.assertEqual(self.page.evaluate("clicks"),1)
        self.page.evaluate("document.body.insertAdjacentHTML('beforeend','<input type=password>')")
        self.assertFalse(self.page.evaluate("navigation('x',null)"))
