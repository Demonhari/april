"""Exercise saved-chat assistance, local counters and one-shot catalog reads offline."""
import asyncio
import json
import unittest
from unittest.mock import patch, AsyncMock

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from catalog_signature import sign
from chat import ChatError, _stream_round
from generation import generation_options
from plugin_catalog import discover
from plugin_catalog_sources import directory_origin, load_directory
from smart_work_capabilities import overview, proposed_tools, record_usage
from tests import test_capability_integration as integration
from tests.test_ui_workspace import BrowserHarness


class SmartWork(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown
    send = integration.CapabilityIntegrationTests.send

    def test_auto_approval_and_scoped_usage(self):
        options = {"auto_route": True, "guided_auto": True, "effort": "medium"}
        seen = []
        async def reply(account, model, prompt, delta, **kwargs):
            data = kwargs["options"]
            seen.append(data)
            if data.get("_on_usage"):
                data["_on_usage"]({"input_tokens":9, "output_tokens":3})
            delta("done")
        self.assertIn("does not advertise", self.send("Hello", options, reply)["error"])
        self.bridge.models[0]["reasoning_levels"]=["low","medium","high"]
        confirm = self.bridge._window.create_confirmation_dialog
        confirm.return_value = False
        self.assertIn("error", self.send("Search the web for release notes", options, reply))
        self.assertFalse(seen)
        self.assertFalse(self.bridge.store.messages("owner", self.chat))
        confirm.return_value = True
        self.assertIn("value", self.send("Search the web for release notes", options, reply))
        self.assertTrue(seen[0]["web"])
        self.assertTrue(seen[0]["adaptive_effort"])
        self.assertEqual(seen[0]["_effective_effort"], "medium")
        self.assertNotIn("web", options)
        self.chat = self.bridge.new_chat(True)["value"]
        self.assertIn("error", self.send("Search the web for release notes", options, reply))
        self.assertIn("value", self.send("Hello", {}, reply))
        self.assertNotIn("_on_usage", seen[-1])
        result = self.bridge.usage_overview()["value"]
        self.assertEqual(result["periods"][0], dict(days=1, rounds=1, measured=1, input=9, output=3))
        self.assertEqual(result["models"], [dict(model="model", rounds=1, tokens=12)])

    def test_tool_hints_respect_denials_and_existing_selections(self):
        connected = {"gmail":True,"github":True}
        for request in ("Don't check Gmail", "Use GitHub and Gmail", "Read only the attached file",
                        "Never run the tests", "Do not create an image"):
            self.assertEqual(proposed_tools(request, {}, connected), {})
        self.assertEqual(proposed_tools("Check Gmail", {}, connected), {"connector":"gmail"})
        self.assertEqual(proposed_tools("Check Gmail", {"connector":"github"}, connected), {})
        self.assertEqual(proposed_tools("Open this website and run the tests", {}, {}), {"browser":True,"execute":True})
        self.assertEqual(proposed_tools("Create an image", {}, {}), {"images":True})
        self.assertEqual(proposed_tools("Run tests", {"code_projects":["a"*32]}, {}), {})
        with self.assertRaises(ChatError):
            generation_options({"guided_auto":1})

    def test_daily_window_owner_and_expiry(self):
        store = self.bridge.store
        now = 100*86400 + 1000
        record_usage(store, "owner", "m", {"input_tokens":6,"output_tokens":4}, now)
        record_usage(store, "owner", "m", {"input_tokens":False,"output_tokens":42}, now)
        record_usage(store, "owner", "m", {"input_tokens":5,"output_tokens":99}, now-86400)
        data = overview(store, "owner", dict(budget=40, remaining=0, reset=now+60), now)
        self.assertEqual([r["rounds"] for r in data["periods"]], [2,3,3])
        self.assertEqual(data["periods"][0]["measured"],1)
        self.assertEqual(data["left"],30)
        self.assertEqual(data["snapshot"]["remaining"],0)
        self.assertIsNone(overview(store,"owner",now=now+60)["snapshot"])
        self.assertEqual(overview(store,"owner",now=now+86400)["left"],40)
        other = overview(store,"other",now=now)
        self.assertEqual((other["models"],other["snapshot"],other["budget"]),([],None,0))
        self.assertEqual(overview(store,"owner",now=now+30*86400)["periods"][2]["rounds"],0)
        with self.assertRaises(ChatError):
            overview(store,"owner",dict(budget=2,remaining=102,reset=now+10),now)

    def test_completion_callback_never_goes_over_the_wire(self):
        seen=[]
        def respond(request):
            self.assertNotIn("_on_usage",json.loads(request.content))
            return httpx.Response(200,headers={"content-type":"text/event-stream"},
                text='data: {"type":"response.output_text.delta","delta":"Done"}\n\n'
                     'data: {"type":"response.completed","response":{"usage":{"input_tokens":5,"output_tokens":1}}}\n\n')
        asyncio.run(_stream_round("offline", "model", [], lambda _:None, httpx.MockTransport(respond),
                                  options={"_on_usage":seen.append}))
        self.assertEqual(seen,[dict(input_tokens=5,output_tokens=1)])
        with self.assertRaises(ChatError):
            generation_options({"_on_usage":True})

    def test_pinned_directory_rechecks_account_and_signature(self):
        operation = self.bridge.plugin_directory
        entry = discover()["items"][0]
        data = dict(schema_version=1,title="Offline",packages=[dict(category="office",manifest=entry["manifest"])])
        envelope,pin = sign(Ed25519PrivateKey.generate(),data)
        url = "https://catalog.example.org"
        for invalid in ("https://user@catalog.example.org", "http://localhost", "https://127.0.0.1",
                        url+"/untrusted",url+"?token=private"):
            self.assertIn("error",operation("save",invalid,pin))
        self.assertIsNone(operation()["value"])
        self.assertIn("value",operation("save",url,pin))
        self.bridge.owner="another"
        self.assertIsNone(operation()["value"])
        self.bridge.owner="owner"
        cfg=operation()["value"]
        self.assertEqual(cfg,directory_origin(url,pin))
        def respond(request):
            self.assertEqual(str(request.url),url+"/catalog.json")
            self.assertFalse({"authorization","cookie"}.intersection(request.headers))
            return httpx.Response(200,json=envelope)
        with patch("remote_client.public_host",new_callable=AsyncMock):
            def read():
                return asyncio.run(load_directory(cfg,lambda:None,httpx.MockTransport(respond)))
            self.assertEqual(read()["title"],"Offline")
            envelope["catalog"]["title"]="altered"
            with self.assertRaisesRegex(ChatError,"signature"):
                read()
        self.bridge._window.create_confirmation_dialog.return_value=False
        with patch("plugin_catalog_sources.load_directory",new_callable=AsyncMock) as fetch:
            self.assertIsNone(operation("refresh")["value"])
            fetch.assert_not_awaited()
        self.bridge._window.create_confirmation_dialog.return_value=True
        operation("forget")
        self.assertIsNone(operation()["value"])


class SmartWorkUI(BrowserHarness):
    def test_guided_send_and_usage(self):
        page=self.page
        page.set_default_timeout(5000)
        page.locator("#experience").select_option("auto")
        page.evaluate('''() => {
            $("turn-options-dialog").showModal();
            const api=window.pywebview.api;
            window.pywebview.api=new Proxy(api,{get(target,key){
              return key==="usage_overview"?async(settings)=>{
                uiCalls.push({name:key,args:[settings]});
                return {value:{periods:[{days:1,rounds:1,input:2,output:4,measured:1}],models:[],budget:0}};
              }:target[key];
            }});
        }''')
        page.locator("#guided-auto").check()
        page.locator('[data-close="turn-options-dialog"]').click()
        page.locator("#input").fill("Check Gmail")
        page.locator("#send").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='send'&&c.args[3].guided_auto) && !localBusy")
        page.locator("#usage").click()
        page.wait_for_selector("#usage-detail[open]")
        self.assertIn("2 input and 4 output",page.locator("#usage-counts").inner_text())
        page.locator("#usage-target").fill("600")
        page.locator("#usage-save").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='usage_overview'&&c.args[0]?.budget===600)")

    def test_directory_requires_separate_save_refresh_and_review(self):
        page=self.page
        page.set_default_timeout(5000)
        page.evaluate('''() => {
            let saved=null;
            const lookup={name:"Status",version:"1.1.0",id:"org.status",description:"Report",
              extensions:[],providers:[],instructions:"Summarize the issue"};
            const candidate={manifest:lookup,category:"work",comparison:"Update available",
              installed:true,installed_version:"1.0.0",origin:"external",readiness:{providers:[]}};
            let refreshed=false;
            window.pywebview.api=new Proxy(window.pywebview.api,{get(target,name){
              if(["plugin_packages_list","plugin_drafts_list"].includes(name))return async()=>({value:[]});
              if(name==="plugin_packages_discover")return async()=>({value:{items:refreshed?[candidate]:[],categories:[],notice:"Local"}});
              if(name==="plugin_directory")return async(op,origin,pin)=>{
                uiCalls.push({name,op});
                if(op==="inspect")return {value:saved};
                if(op==="save")saved={origin,pin};
                if(op==="refresh")refreshed=true;
                if(op==="forget"){saved=null;refreshed=false;}
                return {value:{notice:"Done"}};
              };
              return target[name];
            }});
        }''')
        for selector in ("#capabilities","#plugin-packages-open","#plugin-package-discover"):
            page.locator(selector).click()
        page.get_by_text("Community marketplace",exact=True).click()
        page.wait_for_function("uiCalls.some(c=>c.op==='inspect')")
        page.locator("#plugin-market-url").fill("https://catalog.example.org")
        page.locator("#directory-pin").fill("b"*64)
        page.locator("#directory-save").click()
        page.wait_for_selector("#directory-refresh:visible")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.op==='refresh')"))
        page.locator("#directory-refresh").click()
        page.wait_for_selector("#plugin-discovery-list h4")
        self.assertIn("Update available",page.locator("#plugin-discovery-list").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='install_plugin_package')"))
        page.locator("#directory-forget").click()
        page.wait_for_function("!document.getElementById('directory-pin').value")
