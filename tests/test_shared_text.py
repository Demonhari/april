"""Offline sharing service and explicit desktop copy boundaries."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy.sharing.service import application
from tests import test_capability_integration as integration
from tests.test_ui_workspace import BrowserHarness


class SharingServiceTests(unittest.TestCase):
    key = "X" * 48
    payload = {"body":"<script>unsafe()</script>", "title":"Example", "hours":1, "edit":True}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, APRIL_PUBLISH_KEY=self.key, APRIL_SHARE_DB=str(Path(tmp.name)/"share.db"))
        env.start()
        self.addCleanup(env.stop)

    def call(self, op, payload=None, key=None, expected=200, now=1000):
        body = json.dumps(payload or {}).encode()
        env = {"wsgi.input":io.BytesIO(body),"PATH_INFO":"/"+op,"REQUEST_METHOD":"POST",
               "CONTENT_LENGTH":str(len(body)),"CONTENT_TYPE":"application/json",
               "HTTP_AUTHORIZATION":"Bearer "+(key or self.key)}
        headers = {}
        def start(status, values):
            self.assertEqual(int(status.split()[0]),expected)
            headers.update(values)
        with patch("deploy.sharing.service.time.time",return_value=now):
            data = b"".join(application(env,start))
        self.assertEqual(headers["Cache-Control"],"no-store")
        self.assertIn("frame-ancestors 'none'",headers["Content-Security-Policy"])
        return json.loads(data)

    def test_conflicting_writers_permissions_and_revocation(self):
        self.call("create", self.payload, "other", 403)
        result = self.call("create", self.payload, expected=201)
        read, edit = result["view"], result["edit"]
        self.assertNotEqual(read,edit)
        self.assertEqual(self.call("read",key=read)["body"],self.payload["body"])
        self.assertFalse(self.call("read",key=read)["editable"])
        self.assertNotIn("body",self.call("read",{"version":1},read))
        delta = {"version":1,"body":"Another draft"}
        self.call("update",delta,read,403)
        self.assertEqual(self.call("update",delta,edit)["version"],2)
        self.call("update",{"version":1,"body":"conflict"},edit,409)
        self.assertEqual(self.call("read",key=read)["body"],delta["body"])
        self.call("list",key=edit,expected=403)
        self.assertEqual(set(self.call("list")["pages"][0]),{"version","id","title","expires"})
        self.call("revoke",{"id":result["id"]},read,403)
        self.assertTrue(self.call("revoke",{"id":result["id"]})["revoked"])
        for cap in [edit,read]:
            self.call("read",key=cap,expected=404)

    def test_health_requires_usable_configuration(self):
        statuses=[]
        def health():
            return application({"REQUEST_METHOD":"GET","PATH_INFO":"/healthz"},
                               lambda status,headers:statuses.append(int(status[:3])))
        health()
        with patch.dict(os.environ,APRIL_SHARE_DB="relative"):
            health()
        self.assertEqual(statuses,[200,503])

    def test_expiry_limits_and_missing_key(self):
        for change in [{"hours":True},{"hours":721},{"body":""},{"edit":"on"},{"title":"\0"}]:
            self.call("create",{**self.payload,**change},expected=400)
        result = self.call("create",{**self.payload,"edit":False},expected=201)
        self.assertIsNone(result["edit"])
        self.call("read",key=result["view"],expected=404,now=4600)
        self.assertFalse(self.call("list")["pages"])
        with patch.dict(os.environ,APRIL_PUBLISH_KEY="insecure"):
            self.call("create",self.payload,expected=503)


class SharingCopyTests(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown

    def test_plain_copy_and_import_are_deliberate_and_revision_checked(self):
        space = self.bridge.space_workspace
        row = space.save("owner", self.chat, "page","Title",{"body":"Original"})
        args = self.chat, row["id"], row["revision"]
        dest = Path(self.temp.name) / "copy.txt"
        with patch.object(self.bridge,"_pick",return_value=dest):
            self.assertIn("error",self.bridge.share_text_copy(self.chat,row["id"],42))
            self.assertEqual(self.bridge.share_text_copy(*args),{"value":True})
            self.assertEqual(dest.read_text(),"Original")
            dest.write_text("Revised <img src=x>")
            self.assertEqual(self.bridge.space_shared_draft(*args)["value"]["content"]["body"],dest.read_text())
            self.assertEqual(space.get("owner",row["id"])["content"]["body"],"Original")
            dest.write_bytes(b"\0")
            self.assertIn("error",self.bridge.space_shared_draft(*args))
            dest.unlink()
            dest.symlink_to(Path(__file__).resolve())
            self.assertIn("error",self.bridge.space_shared_draft(*args))

    def test_conversation_only_completed_content_and_cancellation(self):
        store = self.bridge.store
        ident,_ = store.start("owner",self.chat,"Hello")
        store.save("owner",self.chat,ident,"incomplete reply","failed")
        dest = Path(self.temp.name)/"chat.txt"
        with patch.object(self.bridge,"_pick",return_value=dest):
            with patch.object(self.bridge,"_confirm_native",return_value=False):
                self.assertEqual(self.bridge.share_text_copy(self.chat),{"value":False})
                self.assertFalse(dest.exists())
            self.assertEqual(self.bridge.share_text_copy(self.chat),{"value":True})
            self.assertEqual(dest.read_text(),"## You\n\nHello")


class WorkflowUITests(BrowserHarness):
    def test_review_parallel_work_and_combine_into_unsent_composer(self):
        page = self.page
        page.set_default_timeout(5000)
        page.evaluate("""() => {
          const original=window.pywebview.api;
          window.pywebview.api=new Proxy(original,{get(target,name) {
            if (!["parallel_chats","start_parallel_chats"].includes(name)) return target[name];
            return async (...args)=>{
              uiCalls.push({name,args});
              if(name==="start_parallel_chats")return {value:{results:[{},{}]}};
              return {value:args.length?"Two complete replies":[{batch:"group1",chat_id:"chat1",title:"First answer"}]};
            };
          }});
        }""")
        page.locator("#running-tasks-open").click()
        page.get_by_text("Run parallel chats",exact=True).click()
        fields=page.locator("#parallel-prompts textarea")
        fields.nth(0).fill("First request")
        fields.nth(1).fill("Second request")
        page.locator("#parallel-web").check()
        page.locator("#parallel-start").click()
        page.get_by_text("Combine completed replies",exact=True).click()
        page.wait_for_function("document.getElementById('input').value==='Two complete replies'")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='start_parallel_chats').args"),
                         [["First request","Second request"],"model1",True,[]])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))

    def test_launch_and_copy_controls(self):
        for selector in ["#share-chat-copy","#space-shared-draft","#parallel-start","#research-draft"]:
            self.assertEqual(self.page.locator(selector).count(),1)
        self.assertEqual(self.page.locator("#parallel-prompts textarea").count(),3)
        self.page.evaluate("document.querySelector('#share-chat-copy').click()")
        self.page.wait_for_function("uiCalls.some(row=>row.name==='share_text_copy' && row.args[0]==='chat1')",timeout=3000)


class ExternalInterfaceTests(BrowserHarness):
    """Run the actual host page in Chromium against an in-process WSGI transport."""

    def test_view_editor_and_publisher(self):
        from playwright.sync_api import expect
        key = "publisher_key" * 4
        def respond(route):
            request = route.request
            raw = request.post_data_buffer or b""
            env = {"REQUEST_METHOD":request.method, "PATH_INFO":request.url.split(".invalid")[-1],
                   "wsgi.input":io.BytesIO(raw), "CONTENT_LENGTH":str(len(raw)),
                   "CONTENT_TYPE":request.headers.get("content-type",""),
                   "HTTP_AUTHORIZATION":request.headers.get("authorization","")}
            response = {}
            def start(status, headers):
                response.update(status=int(status[:3]),headers=dict(headers))
            route.fulfill(body=b"".join(application(env,start)),**response)

        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,APRIL_PUBLISH_KEY=key,
                                                                APRIL_SHARE_DB=str(Path(temp)/"db")):
            def open_page(url):
                page = self.context.new_page()
                page.on("pageerror",lambda error:self.errors.append(str(error)))
                page.set_default_timeout(4500)
                page.route("https://sharing.invalid/**",respond)
                page.goto(url)
                return page
            publisher = open_page("https://sharing.invalid/")
            publisher.locator("#key").fill(key)
            publisher.locator("#title").fill("First copy")
            publisher.locator("#source").fill("Original <img id=untrusted>")
            publisher.locator("#edit").check()
            publisher.on("dialog",lambda dialog:dialog.accept())
            publisher.locator("#create").click()
            links = publisher.locator("#links a")
            links.first.wait_for()
            view = open_page(links.first.get_attribute("href"))
            self.assertEqual(view.url,"https://sharing.invalid/")
            expect(view.locator("#status")).to_have_text("Up to date")
            self.assertTrue(view.locator("#save").is_hidden())
            self.assertEqual(view.locator("#untrusted").count(),0)
            self.assertIn("<img",view.locator("#view").inner_text())
            edit = open_page(links.last.get_attribute("href"))
            edit.locator("#editor").fill("New safe draft")
            edit.locator("#save").click()
            expect(edit.locator("#status")).to_have_text("Saved")
            view.bring_to_front()
            # Observe periodic polling with the production CSP intact.
            expect(view.locator("#view")).to_have_text("New safe draft",timeout=15000)
            second = open_page(links.last.get_attribute("href"))
            second.locator("#live").check()
            edit.bring_to_front()
            edit.locator("#live").check()
            edit.locator("#editor").fill("🐋 First editor")
            expect(edit.locator("#status")).to_have_text("Saved",timeout=10000)
            second.bring_to_front()
            expect(second.locator("#editor")).to_have_value("🐋 First editor",timeout=10000)
            second.locator("#editor").fill("🐋 Second editor")
            expect(second.locator("#status")).to_have_text("Saved",timeout=10000)
            edit.bring_to_front()
            expect(edit.locator("#editor")).to_have_value("🐋 Second editor",timeout=10000)
            expect(edit.locator("#activity")).to_contain_text("2 active",timeout=10000)
            publisher.locator("#list").click()
            publisher.locator("#pages button").click()
            expect(publisher.locator("#status")).to_have_text("0 active copies")
            view.bring_to_front()
            expect(view.locator("#status")).to_contain_text("revoked",timeout=15000)

    def test_browser_panel_selection_and_reply_are_data(self):
        panel = self.context.new_page()
        panel.set_default_timeout(4000)
        panel.on("pageerror",lambda error:self.errors.append(str(error)))
        panel.add_init_script("""
          window.calls=[];
          window.chrome??={};
          Object.assign(window.chrome,{
            tabs:{query:async()=>[{id:1}]},
            scripting:{executeScript:async()=>[{result:{text:'selected',origin:'https://example.org'}}]},
            runtime:{sendNativeMessage:async(name,value)=>{
              calls.push({name,value});
              return value.op==='reply'?{text:'<img id=bad-reply>'}:{ticket:'once',thread:'conversation'};
            }}
          });
        """)
        panel.goto(Path(__file__).resolve().parents[1].joinpath("browser-extension/panel.html").as_uri())
        panel.locator("#read").click()
        panel.locator("#excerpt").fill("reviewed text")
        panel.locator("#question").fill("What did I select?")
        self.assertEqual(panel.evaluate("calls.length"),0)
        panel.locator("#ask").click()
        panel.locator("#fetch").click()
        self.assertEqual(panel.evaluate("calls[0].value.excerpt"),"reviewed text")
        self.assertEqual(panel.evaluate("calls[1].value"),{"op":"reply","ticket":"once"})
        self.assertEqual(panel.locator("#bad-reply").count(),0)
        self.assertIn("<img",panel.locator("main").inner_text())
        panel.locator("#clear").click()
        self.assertEqual(panel.locator("main").inner_text(),"")
