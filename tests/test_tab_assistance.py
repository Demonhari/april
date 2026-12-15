"""Real offline DOM checks and native review boundaries for existing browser tabs."""
import json
from pathlib import Path
import shutil
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from chat import ChatError
from side_chat import SideChat

ROOT = Path(__file__).resolve().parents[1] / "browser-extension"


class InputReview(unittest.TestCase):
    def setUp(self):
        self.app = SimpleNamespace(_require=lambda: "owner", owner="owner", guard=threading.RLock(),
                                   _exclusive_busy=lambda: False, _confirm_native=Mock(return_value=True))
        self.panel = self.app._side_chat = SideChat(self.app, "model")
        self.request = dict(op="tab_input", origin="https://example.org", nonce="1"*32,
                            action="fill", label="Search issues", position="10, 12", text="Bug report")

    def test_value_and_origin_review_and_one_use(self):
        self.assertEqual(self.panel.exchange(self.request), {"approved":"1"*32})
        for detail in ("Search issues", "10, 12", "https://example.org", '"Bug report"'):
            self.assertIn(detail, self.app._confirm_native.call_args.args[1])
        with self.assertRaises(ChatError):
            self.panel.exchange(dict(self.request, text="Changed"))
        self.app._confirm_native.assert_called_once()
        for i, action, label, value in ((2,"select","Sort by","Newest"),(3,"switch tab","Reviews","")):
            result = self.panel.exchange(dict(self.request, nonce=str(i)*32, action=action, label=label, text=value))
            self.assertEqual(result["approved"], str(i)*32)

    def test_reject_unsupported_before_asking(self):
        for changes in (dict(origin="https://example.org/"),dict(selector="input"),
                        dict(label="Password"),dict(text="1234 5678 9012 3456"),
                        dict(text="PIN"),dict(text="a"*181),dict(text="one\ntwo"),
                        dict(text="a\u202eb"),dict(action="submit"),dict(label="Search",text=""),
                        dict(action="switch tab",label="Details",text="Send"),
                        dict(action="select",label="Sort by",text="Transfer"),
                        dict(action="fill",label="Order"),dict(position="0, 1\n")):
            with self.subTest(changes=changes),self.assertRaises(ChatError):
                self.panel.exchange(dict(self.request, **changes))
        self.app._confirm_native.assert_not_called()

    def test_expired_changed_owner_or_denied(self):
        with patch("side_chat.time.monotonic", side_effect=[0,61]), self.assertRaises(ChatError):
            self.panel.exchange(self.request)
        self.app._confirm_native.return_value = False
        with self.assertRaises(ChatError):
            self.panel.exchange(dict(self.request, nonce="2"*32))
        self.app._confirm_native.side_effect = lambda *_: setattr(self.app, "owner", "other") or True
        with self.assertRaises(ChatError):
            self.panel.exchange(dict(self.request, nonce="3"*32))


class ActiveDocument(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        path = driver.chromium.executable_path
        if not Path(path).exists():
            path = shutil.which("chromium")
        if not path:
            raise unittest.SkipTest("No Chromium")
        cls.browser = driver.chromium.launch(executable_path=path,
            args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"])
        cls.addClassCleanup(cls.browser.close)
        script = (ROOT / "panel.js").read_text()
        cls.source = script[script.index("function navigation("):script.index("let choices=")]

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(4000)

    def open_controls(self, content):
        self.page.route("**/*", lambda route:route.fulfill(content_type="text/html",body=content))
        self.page.goto("https://example.org/")
        self.page.add_script_tag(content=self.source)
        return self.page.evaluate("navigation('a',null).items")

    def test_fill_select_and_switch_without_submit_or_existing_data(self):
        rows = self.open_controls("""
          <form><label for=q>Search issues</label><input id=q type=search>
          <select aria-label="Sort by"><option value=never-include>Newest</option><option>Oldest</option></select>
          <button type=submit>Go</button></form>
          <div role=tablist><button type=button role=tab aria-selected=false>Details</button></div>
          <script>window.events=[];for(const kind of ['input','change','click','submit'])
            document.addEventListener(kind,e=>{events.push(kind);e.preventDefault()})</script>""")
        self.assertEqual([row["action"] for row in rows[2:]], ["fill","select","switch tab"])
        self.assertNotIn("never-include",json.dumps(rows))
        run = self.page.evaluate
        self.assertTrue(run("navigation('a',2,'New issue')"))
        self.assertFalse(run("navigation('a',2,'Retry')"))
        self.assertEqual(self.page.locator("#q").input_value(), "New issue")
        # The filled field is no longer eligible. Its value stays on the page.
        matches = run("navigation('b',null).items")
        self.assertNotIn("New issue",json.dumps(matches))
        self.assertTrue(run("navigation('b',2,'Oldest')"))
        self.assertTrue(run("navigation('c',null) && navigation('c',3)"))
        self.assertEqual(run("events"),["input","change","click"])

    def test_sensitive_ambiguous_and_password_pages(self):
        rows = self.open_controls("""
          <input aria-label=Search name=access_token>
          <input aria-label=Title type=email>
          <input aria-label=Subject value=private>
          <input aria-label=Subject placeholder=Password><input aria-label=Search disabled>
          <input aria-label=Search readonly><input aria-label=Title autocomplete=username>
          <form action="https://other.example.org"><input aria-label=Search></form>
          <select aria-label=Sort><option>Newest</option><option>Private</option></select>
          <select aria-label=Sort><option>Newest</option><option>Newest</option></select>
          <button type=button role=tab aria-selected=false>Details</button>""")
        self.assertEqual(len(rows),2)
        for attr in ('autocomplete="section-a cc-number"', 'autocomplete="one-time-code"', 'type=password'):
            self.page.evaluate("attr=>document.body.innerHTML='<input '+attr+'>'",attr)
            self.assertIsNone(self.page.evaluate("navigation('new',null)"))

    def test_stale_scan_is_consumed_before_action(self):
        original = """<input placeholder=Search><select aria-label=Sort>
                      <option>Newest</option><option value=other>Oldest</option></select>"""
        self.open_controls(original)
        run = self.page.evaluate
        for mutation, call in [
            ("document.querySelector('input').value='manual'", "2,'override'"),
            ("document.querySelector('input').name='api_key'", "2,'draft'"),
            ("document.querySelector('input').outerHTML='<input placeholder=Search>'", "2,'draft'"),
            ("document.querySelector('input').maxLength=2", "2,'draft'"),
            ("document.querySelectorAll('option')[1].value='redirect'", "3,'Oldest'"),
            ("document.querySelectorAll('option')[1].outerHTML='<option value=other>Oldest</option>'", "3,'Oldest'"),
            ("document.querySelector('select').selectedIndex=1", "3,'Newest'"),
            ("history.pushState({},'',location.href+'#changed')", "2,'draft'"),
            ("globalThis.__aprilNavigation.started-=60001", "2,'draft'"),
        ]:
            with self.subTest(mutation=mutation):
                run("html=>document.body.innerHTML=html",original)
                run("navigation('test',null)")
                run(mutation)
                self.assertFalse(run(f"navigation('test',{call})"))
                self.assertFalse(run("navigation('test',0)"))

    def test_panel_review_context_draft_and_tab_change(self):
        self.page.add_init_script("""
          window.calls=[];window.injected=[];window.active=1;window.chrome??={};
          Object.assign(window.chrome,{
            tabs:{query:async()=>[{id:window.active}]},
            scripting:{executeScript:async req=>{
              injected.push(req.args);
              return [{documentId:'fixed',result:req.args[1]===null?
                {origin:'https://example.org',items:[{action:'fill',label:'Title',box:[5,10,80,20]}]}:true}];
            }},
            runtime:{sendNativeMessage:async(name,q)=>{
              calls.push(q);
              if(q.op==='ask')return {ticket:'t',thread:'s'};
              if(q.op==='reply')return {text:'Project update'};
              if(window.switchTab)window.active=2;
              return {approved:q.nonce};
            }}
          });
        """)
        self.page.goto((ROOT/"panel.html").as_uri())
        click = self.page.click
        click("summary")
        click("#scan")
        self.page.fill("#draft","unshared draft")
        click("#describe")
        self.assertEqual(self.page.evaluate("calls.length"),0)
        click("#ask")
        self.assertIn("fill · Title",self.page.evaluate("calls[0].excerpt"))
        self.assertNotIn("unshared draft",self.page.evaluate("JSON.stringify(calls)"))
        click("#fetch")
        click("#scan")
        self.assertEqual(self.page.input_value("#draft"),"")
        click("#from-reply")
        self.assertEqual(self.page.input_value("#draft"),"Project update")
        self.assertEqual(self.page.evaluate("calls.length"),2)
        click("#activate")
        self.page.wait_for_function("injected.length===3")
        self.assertEqual(self.page.evaluate("calls[2].text"),"Project update")
        self.assertTrue(self.page.evaluate("injected[2][0]===calls[2].nonce"))
        self.assertEqual(self.page.evaluate("injected[2].slice(1)"),[0,"Project update"])
        click("#scan")
        self.page.fill("#draft","Other title")
        self.page.evaluate("window.switchTab=true")
        click("#activate")
        self.page.wait_for_function("document.querySelector('#notice').textContent.includes('Could not confirm')")
        self.assertEqual(self.page.evaluate("injected.length"),4)
