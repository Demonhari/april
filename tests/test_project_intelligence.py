"""No live keys, model calls, network or macOS session required."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from chat import ChatError, Store, _stream_round
from intelligence_budget import configure, overview, reserve, settle, FULL, MINI, NANO
from project_access import read_key, save_key, ProjectSession
from tests import test_capability_integration as base
from tests.test_ui_workspace import BrowserHarness

PRIVATE, SHARED = ["sk-proj-" + name * 8 for name in ("fakeprivate", "fakeshared")]


def expires():
    return str(dt.datetime.now(dt.timezone.utc).date() + dt.timedelta(days=10))


def answer(words="Hello", usage=None):
    items = [{"type": "response.output_text.delta", "delta": words},
             {"type": "response.completed", "response": {
                 "output": [{"type": "message"}],
                 "usage": usage or {"input_tokens": 30, "output_tokens": 10,
                                    "output_tokens_details": {"reasoning_tokens": 4}}}}]
    return httpx.Response(200, headers={"content-type": "text/event-stream"},
                          text="".join("data: " + json.dumps(i) + "\n\n" for i in items))


class ProjectRouting(unittest.TestCase):
    tearDown = base.CapabilityIntegrationTests.tearDown

    def setUp(self):
        base.CapabilityIntegrationTests.setUp(self)
        self.requests = []
        for route, secret in (("free", SHARED), ("private", PRIVATE)):
            with patch("project_intelligence_capabilities.secret_prompt", return_value=secret):
                self.assertEqual(self.bridge.intelligence_key(route), {"value": True})
        self.assertTrue(self.bridge.intelligence_budget(4100, expires(), True)["value"])
        self.bridge._window.create_confirmation_dialog.reset_mock()

    def send(self, text, route="free", handler=None, **extra):
        def receive(request):
            self.requests.append(request)
            return handler(request) if handler else answer()
        client = httpx.AsyncClient
        def offline(**kwargs):
            kwargs["transport"] = httpx.MockTransport(receive)
            return client(**kwargs)
        opts = dict(auto_route=True, intelligence=route, **extra)
        if "displayed_destination" not in opts:
            result = self.bridge.intelligence_preview(self.chat, "", text, opts)
            if "value" in result:
                preview = result["value"]
                opts["displayed_destination"] = [preview["route"], preview.get("model")]
        with patch("app.threading.Thread", base.ImmediateThread), patch("chat.httpx.AsyncClient", offline):
            return self.bridge.send(self.chat, text, "model", opts)

    def test_one_lookup_per_project_across_messages_and_none_for_refresh_or_cancel(self):
        self.bridge._identity()  # Both keys already exist in the Mac's Keychain.
        self.bridge.models = [{"slug": "model"}]
        confirm = self.bridge._window.create_confirmation_dialog
        reads = []
        original = self.backend.get_password

        def count(service, account):
            if service.startswith("local.april.responses."):
                reads.append(service)
            return original(service, account)

        with patch.object(self.backend, "get_password", count):
            self.assertEqual(self.bridge.intelligence_usage()["value"]["connected"],
                             {"free": None, "private": None})
            # Abandoning a draft after the inline preview never opens Keychain.
            self.assertEqual(self.bridge.intelligence_preview(None, "", "What is a pulsar?",
                             {"intelligence": "auto", "auto_route": True})["value"]["route"], "free")
            self.send("2 + 2", "local")
            self.assertEqual(reads, [])
            confirm.side_effect = AssertionError("Unexpected per-message confirmation")
            for question in ("What is a pulsar?", "Explain gravity.", "Compare stars and planets."):
                self.assertTrue(self.send(question)["value"])
                self.assertTrue(self.bridge.intelligence_usage()["value"]["connected"]["free"])
                self.bridge._request_private_lock("application inactive")
            self.assertEqual(reads, ["local.april.responses.free"])
            for _ in range(2):
                self.assertTrue(self.send("Review this.", "private")["value"])
            self.assertEqual(reads, ["local.april.responses.free", "local.april.responses.private"])
            confirm.assert_not_called()
            self.assertEqual(len(self.requests), 5)
            self.bridge._request_private_lock("session inactive")
            self.assertIsNone(self.bridge.intelligence_usage()["value"]["connected"]["free"])
            self.assertTrue(self.send("What is gravity?")["value"])
            self.assertEqual(reads.count("local.april.responses.free"), 2)

    def test_keychain_denial_and_lock_during_read_do_not_start_a_turn(self):
        keys = self.bridge._project_keys
        keys.clear()
        with patch.object(self.backend, "get_password", side_effect=RuntimeError(SHARED)) as read:
            response = self.send("What is a pulsar?")
            self.assertIn("Keychain", response["error"])
            self.assertNotIn(SHARED, str(response))
            self.bridge.intelligence_usage()
            read.assert_called_once()

        def interrupted(*args):
            self.bridge._request_private_lock("session inactive")
            return SHARED
        with patch("project_access.read_key", side_effect=interrupted):
            self.assertIn("locked", self.send("What is a pulsar?")["error"])
        self.assertFalse(self.requests)
        self.assertFalse(self.bridge.store.messages("owner", self.chat))
        self.assertIsNone(keys.status("owner")["free"])
        self.assertTrue(self.send("What is a pulsar?")["value"])
        self.assertEqual(len(self.requests), 1)

    def test_replacement_removal_and_identity_reset_revoke_old_tickets(self):
        keys = self.bridge._project_keys
        original = keys.unlock("owner", "free")
        with self.assertRaises(ChatError):
            keys.current("other", "free", original)
        with self.assertRaises(ChatError):
            keys.current("owner", "private", original)
        replacement = "sk-proj-" + "replacement" * 4
        with patch("project_intelligence_capabilities.secret_prompt", return_value=replacement):
            self.assertTrue(self.bridge.intelligence_key("free")["value"])
        with self.assertRaises(ChatError):
            keys.current("owner", "free", original)
        keys.reject("owner", "free", original)  # Late response on an old request.
        with patch("project_access.read_key", side_effect=AssertionError):
            self.send("Explain physics.")
        self.assertEqual(self.requests[0].headers["Authorization"], "Bearer " + replacement)
        current = keys.unlock("owner", "free")
        self.assertTrue(self.bridge.intelligence_key("free", True)["value"])
        self.assertFalse(keys.status("owner")["free"])
        with self.assertRaises(ChatError):
            keys.current("owner", "free", current)
        private = keys.unlock("owner", "private")
        self.bridge._identity()
        with self.assertRaises(ChatError):
            keys.current("owner", "private", private)

    def test_unauthorised_response_forgets_only_that_project_without_retry(self):
        self.send("Explain physics.", handler=lambda _: httpx.Response(401, text=SHARED))
        self.assertEqual(len(self.requests), 1)
        self.assertIn("401", self.bridge.error)
        self.assertNotIn(SHARED, self.bridge.error)
        self.assertEqual(self.bridge.intelligence_usage()["value"]["connected"],
                         {"private": True, "free": None})
        with patch("project_access.read_key", wraps=read_key) as read:
            self.send("Explain physics.")
            read.assert_called_once_with(self.backend, "owner", "free")
        self.assertEqual(len(self.requests), 2)

    def test_fresh_public_question_routes_to_nano_and_makes_one_exact_request(self):
        text = "What is a pulsar?"
        self.assertTrue(self.send(text, "auto")["value"])
        self.assertFalse(self.bridge.error, self.bridge.error)
        self.assertEqual(len(self.requests), 1)
        req = self.requests[0]
        self.assertEqual(str(req.url), "https://api.openai.com/v1/responses")
        self.assertEqual(req.headers["Authorization"], "Bearer " + SHARED)
        self.assertEqual(json.loads(req.content), {"stream": True, "store": False, "model": NANO,
            "input": [{"role": "user", "content": text}], "max_output_tokens": 1024, "service_tier": "default"})
        state = self.bridge.state(self.chat)
        self.assertEqual(state["messages"][-1]["intelligence"]["route"], "free")
        self.assertEqual(state["messages"][-1]["body"], "Hello")
        info = self.bridge.intelligence_usage()["value"]
        self.assertEqual(info["pools"]["light"]["used"], 40)
        self.assertEqual(info["models"][0]["reasoning"], 4)
        self.assertEqual(info["spent"], 0)
        for secret in (PRIVATE, SHARED):
            self.assertNotIn(secret, json.dumps([state, info]))
        self.assertNotIn(text, json.dumps(info))
        self.bridge._window.create_confirmation_dialog.assert_not_called()

    def test_free_discards_every_prior_turn_and_skips_retrieval(self):
        store = self.bridge.store
        mid, _ = store.start("owner", self.chat, "Previously private")
        store.save("owner", self.chat, mid, "Secret history", "complete")
        with patch.object(store, "personalization", side_effect=AssertionError), \
             patch.object(store, "begin_turn", side_effect=AssertionError):
            self.send("Compare Python and JavaScript.")
        self.assertFalse(self.bridge.error, self.bridge.error)
        data = json.loads(self.requests[0].content)
        self.assertEqual(data["model"], MINI)
        self.assertEqual(data["input"], [{"role":"user", "content":"Compare Python and JavaScript."}])
        self.assertNotIn("tools", data)
        self.assertNotIn("history", str(data))

    def test_sensitive_messages_grants_and_vault_are_denied_before_sharing(self):
        for text in ["my medical history", "contact someone@example.org", "read API key", PRIVATE]:
            self.assertIn("error", self.send(text))
        for opts in [dict(web=True), dict(connector="github"), dict(mode="work"), dict(speak=True),
                     dict(execute=True), dict(browser=True), dict(extensions=["external"]),
                     dict(_project="bad"), dict(api_model="unpriced")]:
            self.assertIn("error", self.send("Hello", **opts))
        self.bridge.pending_workspace = {"name":"folder"}
        self.assertIn("error", self.send("Hello"))
        self.bridge.pending_workspace = None
        self.bridge.pending_files = [{"name":"test"}]
        self.assertIn("error", self.send("Hello"))
        self.assertEqual(self.bridge.pending_files,[{"name":"test"}])
        self.bridge.pending_files = []
        self.chat = self.bridge.new_chat(True)["value"]
        self.assertIn("error", self.send("Hello"))
        self.assertIn("error", self.send("Hello", "private"))
        self.assertFalse(self.requests)

    def test_private_selects_own_key_and_uses_context(self):
        store = self.bridge.store
        mid, _ = store.start("owner", self.chat, "My confidential design")
        store.save("owner", self.chat, mid, "Prior reply", "complete")
        self.send("How can I improve that?", "auto")
        self.assertFalse(self.bridge.error, self.bridge.error)
        req = self.requests[0]
        self.assertEqual(req.headers["Authorization"], "Bearer " + PRIVATE)
        self.assertIn("My confidential design", req.content.decode())
        self.assertEqual(json.loads(req.content)["model"], MINI)
        info = self.bridge.intelligence_usage()["value"]
        self.assertEqual(info["pools"]["light"]["used"], 0)
        self.assertAlmostEqual(info["spent"], 0.0000675, places=6)
        self.assertEqual(info["models"][0]["held"],0)

    def test_private_tool_followup_keeps_the_same_account_and_two_reservations(self):
        def two_rounds(request):
            if len(self.requests) == 1:
                event = {"type":"response.completed","response":{
                    "usage":{"input_tokens":50,"output_tokens":25},
                    "output":[{"type":"function_call","namespace":"april","name":"calculate",
                               "arguments":json.dumps({"expression":"2+3"}),"call_id":"calc1"}]}}
                return httpx.Response(200, text="data: "+json.dumps(event)+"\n\n")
            return answer("Five")
        self.bridge._project_keys.clear()
        with patch.object(self.bridge.account, "access_token", AsyncMock(side_effect=AssertionError)), \
                patch("project_access.read_key", wraps=read_key) as read:
            self.send("Use the calculator", "private", handler=two_rounds)
            read.assert_called_once_with(self.backend, "owner", "private")
        self.assertFalse(self.bridge.error, self.bridge.error)
        self.assertEqual(len(self.requests), 2)
        self.assertTrue(all(req.headers["Authorization"]=="Bearer "+PRIVATE for req in self.requests))
        self.assertIn("function_call_output", self.requests[1].content.decode())
        receipt=self.bridge.state(self.chat)["messages"][-1]["intelligence"]
        self.assertEqual(receipt["calls"], 2)
        self.assertEqual(receipt["tokens"], 115)
        self.assertEqual(len(self.bridge.intelligence_usage()["value"]["recent"]), 1)

    def test_direct_retry_and_edit_cannot_switch_api_turns_to_oauth(self):
        self.send("What is a pulsar?")
        user=self.bridge.store.messages("owner",self.chat)[0]
        with patch.object(self.bridge, "_start", side_effect=AssertionError):
            self.assertIn("error", self.bridge.retry(self.chat,"model"))
            self.assertIn("error", self.bridge.edit_message(self.chat,user["id"],"Replace","model"))
        self.assertEqual(len(self.requests),1)

    def test_unknown_project_actions_do_not_reach_the_server(self):
        for field in ("code_projects","execute","web","parallel","images","desktop","browser"):
            settings={field:["a"*32] if field=="code_projects" else True}
            self.assertIn("error",self.send("Check", "private", **settings))
        self.assertFalse(self.requests)
        self.assertFalse(self.bridge.store.messages("owner",self.chat))

    def test_quota_exhaustion_is_local_and_never_swaps_routes(self):
        reserve(self.bridge.store,"owner","used","free",MINI,2_249_999,1)
        self.send("What is a pulsar?")
        self.assertFalse(self.requests)
        self.assertIn("safety limit",self.bridge.error)
        preview = self.bridge.intelligence_preview(self.chat, "", "What is a pulsar?", {"intelligence": "free"})
        self.assertIn("near its daily limit", preview["value"]["warnings"][0])
        self.bridge._window.create_confirmation_dialog.assert_not_called()

    def test_changing_owner_after_consent_invalidates_the_turn(self):
        def change_owner(*args):
            self.bridge.owner="other"
            return SHARED
        self.bridge._project_keys.clear()
        with patch("project_access.read_key", side_effect=change_owner):
            self.assertIn("error",self.send("What is a pulsar?"))
        self.assertFalse(self.requests)
        self.assertFalse(self.bridge.store.messages("owner",self.chat))

    def test_interrupted_private_stream_keeps_conservative_estimate(self):
        def interrupted(request):
            raise httpx.ReadTimeout("fake exception "+PRIVATE)
        self.send("Please review", "private", handler=interrupted)
        self.assertNotIn(PRIVATE,self.bridge.error)
        self.assertIn("interrupted",self.bridge.error)
        self.assertEqual(len(self.requests),1)
        self.assertGreater(self.bridge.intelligence_usage()["value"]["spent"],0)
        self.assertEqual(self.bridge.store.messages("owner",self.chat)[-1]["status"],"failed")

    def test_private_attachment_uses_long_context_hold_and_settles(self):
        self.bridge.pending_files=[{"name":"test.pdf","size":6,"part":{
            "type":"input_file","filename":"test.pdf","file_data":"data:application/pdf;base64,JVBERi0="}}]
        holds=[]
        def inspect_usage(request):
            holds.append(overview(self.bridge.store,"owner")["spent"])
            return answer("Done",{"input_tokens":300_000,"output_tokens":1000})
        self.send("Review this", "private", handler=inspect_usage)
        self.assertFalse(self.bridge.error, self.bridge.error)
        self.assertGreater(holds[0],5.25)
        self.assertEqual(self.bridge.intelligence_usage()["value"]["spent"],1.5225)

    def test_abandoned_or_changed_preview_does_not_consume_draft_or_trigger_plan_request(self):
        with patch.object(self.bridge, "_start", side_effect=AssertionError) as start:
            for route in ("private", "free", "auto"):
                draft = self.bridge.intelligence_preview(self.chat, "", "Explain binary.",
                                                         {"auto_route": True, "intelligence": route})
                self.assertIn("value", draft)
                self.assertIn("error", self.send("Explain binary.", route, displayed_destination=None))
                self.assertIn("error", self.send("Explain binary.", route, displayed_destination=["chatgpt", None]))
            start.assert_not_called()
        self.bridge._window.create_confirmation_dialog.assert_not_called()
        self.assertFalse(self.requests)
        self.assertFalse(self.bridge.store.messages("owner", self.chat))

    def test_auto_sequence_sends_once_without_popups_and_rejects_stale_free_preview(self):
        options = {"intelligence": "auto", "auto_route": True}
        first = "What is quantum computing?"
        second = "Explain neural networks."
        self.assertTrue(self.bridge.state(self.chat)["api_auto"])
        self.assertEqual(self.bridge.intelligence_preview(None, "Work", first, options)["value"]["route"], "private")
        self.assertTrue(self.send(first, "auto")["value"])
        self.assertIn("destination changed", self.send("Explain those networks.", "auto", displayed_destination=["free", MINI])["error"])
        self.assertEqual(len(self.requests), 1)
        for message in (second, "Compare Python and JavaScript."):
            self.assertEqual(self.bridge.intelligence_preview(self.chat, "", message, options)["value"]["route"], "free")
            self.assertTrue(self.send(message, "auto")["value"])
            self.assertEqual(json.loads(self.requests[-1].content)["input"], [{"role": "user", "content": message}])
        self.bridge._window.create_confirmation_dialog.assert_not_called()
        self.assertEqual([r.headers["Authorization"] for r in self.requests],
                         ["Bearer " + SHARED] * 3)
        self.assertEqual([json.loads(r.content)["model"] for r in self.requests], [NANO, MINI, MINI])

    def test_state_remains_available_during_keychain_and_duplicate_sends_are_blocked(self):
        waiting, release = threading.Event(), threading.Event()
        self.bridge._project_keys.clear()
        def slow_read(*args):
            waiting.set()
            release.wait(5)
            raise ChatError("Keychain access denied.")
        options = {"intelligence": "free", "displayed_destination": ["free", NANO]}
        with patch("project_access.read_key", side_effect=slow_read) as read, ThreadPoolExecutor(max_workers=2) as pool:
            sending = pool.submit(self.bridge.send, self.chat, "What is gravity?", "model", options)
            try:
                self.assertTrue(waiting.wait(2))
                state = pool.submit(self.bridge.state, self.chat).result(timeout=2)
                self.assertTrue(state["busy"])
                self.assertEqual(state["project_wait"], "free")
                self.assertFalse(state["messages"])
                self.assertIn("error", self.bridge.send(self.chat, "What is gravity?", "model", options))
                self.assertIn("error", self.bridge.intelligence_key("free", True))
                read.assert_called_once()
            finally:
                release.set()
            self.assertIn("denied", sending.result(timeout=2)["error"])
        self.assertFalse(self.bridge.busy)
        self.assertFalse(self.bridge.state(self.chat)["project_wait"])
        self.assertFalse(self.bridge.store.messages("owner", self.chat))
        self.assertFalse(self.bridge.intelligence_usage()["value"]["recent"])

    def test_key_is_owner_scoped_and_duplicate_substitution_denied(self):
        self.assertIsNone(read_key(self.backend, "someone", "free"))
        with patch("project_intelligence_capabilities.secret_prompt", return_value=SHARED):
            self.assertIn("error", self.bridge.intelligence_key("private"))
        self.assertEqual(read_key(self.backend, "owner", "private"), PRIVATE)
        self.assertTrue(self.bridge.intelligence_key("free", True)["value"])
        self.assertIn("error", self.send("Hello"))
        self.assertFalse(self.requests)

    def test_errors_do_not_leak_or_trigger_retry_or_invalidate_plan(self):
        with patch.object(self.bridge.account, "access_token", AsyncMock(side_effect=AssertionError)) as oauth:
            self.send("hello", handler=lambda _:httpx.Response(403, text=PRIVATE))
            self.assertEqual(len(self.requests), 1)
            self.assertIn("403",self.bridge.error)
            self.assertNotIn(PRIVATE, self.bridge.error)
            self.assertEqual(self.bridge.models,[{"slug":"model"}])
            oauth.assert_not_called()
        self.assertTrue(self.bridge.intelligence_usage()["value"]["models"][0]["held"])

    def test_auto_disabled_keeps_existing_plan_and_local_has_no_model_dependency(self):
        self.bridge.intelligence_budget(4100, expires(), False)
        with patch("app.chat_with_tools", new_callable=AsyncMock) as plan:
            self.send("Explain the sky", "auto")
            self.assertIs(plan.call_args.args[0], self.bridge.account)
        self.bridge.models=[]
        self.assertEqual(self.send("3 * 17", "auto")["local_result"], "51")
        self.assertIn("local_result", self.send("Remind me in 2 minutes to stand", "local"))
        self.assertIn("stand", self.send("list reminders", "local")["local_result"])
        self.assertIn("error", self.send("arbitrary command", "local"))
        self.assertEqual(self.requests, [])

    def test_shared_wire_guard_rejects_injected_tools_and_second_request(self):
        session = ProjectSession(self.bridge.store, self.bridge._project_keys, "owner", "free", MINI,
                                 lambda:"owner", "approved")
        body=[{"role":"user","content":"approved"}]
        transport = httpx.MockTransport(lambda request:answer())
        with self.assertRaises(ChatError):
            asyncio.run(_stream_round(session, MINI, body, print, transport, [{"type":"function"}]))
        with self.assertRaises(ChatError):
            asyncio.run(_stream_round(session, MINI, [*body,*body], print, transport))
        asyncio.run(_stream_round(session, MINI, body, lambda _:None, transport))
        with self.assertRaises(ChatError):
            asyncio.run(_stream_round(session, MINI, body, print, transport))


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path=Path(self.folder.name)/"usage.db"
        self.store=Store(self.path)
        self.addCleanup(self.store.db.close)
        self.t=1_800_000_000
        self.end=dt.datetime.fromtimestamp(self.t,dt.timezone.utc).date()+dt.timedelta(days=8)
        configure(self.store,"u",4100,str(self.end),True,self.t)

    def hold(self, model=FULL, route="free", count=1000):
        return reserve(self.store,"u","first",route,model,count,100,self.t)

    def snapshot(self, t=None):
        return overview(self.store,"u",t or self.t)

    def test_light_and_advanced_have_separate_shared_caps_and_midnight_reset(self):
        self.hold(NANO,count=2_249_800)
        with self.assertRaises(ChatError):self.hold(MINI)
        self.hold(FULL,count=224_900)
        with self.assertRaises(ChatError):self.hold(FULL)
        self.assertEqual(self.snapshot()["pools"]["light"]["used"],2_249_900)
        self.assertFalse(self.snapshot(self.t+86400)["pools"]["advanced"]["used"])
        self.assertEqual(self.snapshot()["cap"],36.9)
        self.assertEqual(overview(self.store,"other",self.t)["spent"],0)
        with self.assertRaises(ChatError):reserve(self.store,"other","a","private",MINI,1,1,self.t)

    def test_pending_survives_restart_and_can_only_be_settled_once(self):
        ticket=self.hold(route="private")
        second=Store(self.path)
        self.addCleanup(second.db.close)
        self.assertGreater(overview(second,"u",self.t)["spent"],0)
        self.assertFalse(settle(second,"u",ticket,{"input_tokens":10}))
        self.assertTrue(settle(second,"u",ticket,{"input_tokens":1000,"output_tokens":100}))
        self.assertFalse(settle(second,"u",ticket,{"input_tokens":1,"output_tokens":1}))
        self.assertEqual(self.snapshot()["spent"],0.004)
        configure(self.store,"u",10000,str(self.end),False,self.t+1)
        self.assertEqual(self.snapshot(self.t+1)["spent"],0.004)
        self.assertEqual(self.snapshot(self.t+1)["cap"],90)
        self.assertFalse(self.snapshot(self.t+10*86400)["active"])
        with self.assertRaises(ChatError):reserve(second,"u","t","free",MINI,10,1,self.t+10*86400)

    def test_concurrent_reservations_share_a_single_limit(self):
        def task(_):
            try:
                self.hold(count=150_000)
                return True
            except ChatError:
                return False
        with ThreadPoolExecutor(max_workers=4) as executor:
            self.assertEqual(sum(executor.map(task,range(4))),1)
        with self.assertRaises(ChatError):
            self.hold(route="private", count=16_000_000)


class ProjectUI(BrowserHarness):
    EXPANDED_SHELL=False
    EXTRA_MOCK="""
    const original=window.pywebview.api;
    window.pywebview.api=new Proxy(original,{get:(a,k)=>k==='intelligence_preview'?async(chat,project,text,options)=>({
        value:{route:options.intelligence==='auto'?(text.startsWith('Explain those')?'private':'free'):options.intelligence,
               model:'gpt-5.4',left:35.9,warnings:[]}
    }):k==='intelligence_usage'?async()=>({
        value:{active:true,cap:36.9,spent:1,left:35.9,grant:4100,expires:1800000000,auto:true,
        reset:1799000000,models:[],recent:[],connected:{free:true,private:false},
        pools:{light:{used:20,limit:2250000},advanced:{used:220000,limit:225000}}}}):a[k]});
    """

    def test_key_and_budget_controls_only_send_settings_to_native_code(self):
        p=self.page
        p.set_default_timeout(4000)
        p.locator("#intel-open").click()
        p.locator("#intel-keys").get_by_text("Connect",exact=True).click()
        p.wait_for_function("uiCalls.some(c=>c.name==='intelligence_key')")
        self.assertEqual(p.evaluate("uiCalls.find(c=>c.name==='intelligence_key').args"),["private",False])
        p.locator("#intel-amount").fill("41.00")
        p.locator("#intel-expiry").fill("2027-01-14")
        p.locator("#intel-save").click()
        p.wait_for_function("uiCalls.some(c=>c.name==='intelligence_budget')")
        self.assertEqual(p.evaluate("uiCalls.find(c=>c.name==='intelligence_budget').args"),[4100,"2027-01-14",True])
        p.locator("#intel-route").select_option("local")
        p.locator("#intel-panel [data-close]").click()
        p.evaluate("uiState.models=[];refreshState()")
        p.locator("#input").fill("2+2")
        self.assertTrue(p.locator("#send").is_enabled())

    def test_unchecked_key_is_never_labelled_missing_and_can_still_be_removed(self):
        p = self.page
        p.set_default_timeout(4000)
        p.evaluate("""() => {
            const api = window.pywebview.api;
            window.pywebview.api = new Proxy(api, {get:(a, k) => k === 'intelligence_usage'
                ? async () => { const r = await a[k](); r.value.connected.free = null; return r; }
                : a[k]});
        }""")
        p.locator("#intel-open").click()
        row = p.locator("#intel-keys .intel-line").filter(has_text="APRIL-FREE")
        row.get_by_text("Checked on first use").wait_for()
        self.assertNotIn("No key", row.inner_text())
        row.get_by_text("Remove", exact=True).click()
        p.wait_for_function("uiCalls.some(c=>c.name==='intelligence_key')")
        self.assertEqual(p.evaluate("uiCalls.find(c=>c.name==='intelligence_key').args"), ["free", True])

    def test_composer_previews_auto_and_keeps_keychain_wait_distinct_from_timeout(self):
        p = self.page
        p.set_default_timeout(4000)
        p.evaluate("uiState.api_auto=true;refreshState()")
        p.locator("#input").fill("What is quantum computing?")
        notice = p.locator("#intel-next")
        notice.get_by_text("Free", exact=True).wait_for()
        self.assertIn("train", notice.inner_text())
        p.evaluate("""uiState.messages=[{id:1,role:'user',body:'First question'}];refreshState()""")
        p.locator("#input").fill("Explain neural networks.")
        notice.get_by_text("Free", exact=True).wait_for()
        p.locator("#input").fill("Explain those networks.")
        notice.get_by_text("Private", exact=True).wait_for()
        self.assertIn("credits", notice.inner_text())
        self.assertIn("$35.90", notice.inner_text())
        p.evaluate("uiState.project_wait='private';uiState.busy=true;refreshState()")
        notice.get_by_text("Waiting for Keychain", exact=True).wait_for()
        self.assertTrue(p.locator("#load-problem").is_hidden())
        self.assertNotIn("Connecting", p.locator("#error").inner_text())
        self.assertFalse(p.evaluate("uiCalls.some(c=>c.name==='send')"))

    def test_choose_and_send_without_credentials_in_webview(self):
        p=self.page
        p.set_default_timeout(4000)
        p.locator("#intel-open").click()
        p.wait_for_selector("#intel-meters progress")
        self.assertIn("Running low",p.locator("#intel-meters").inner_text())
        self.assertEqual(p.locator("#intel-panel input[type=password]").count(),0)
        p.locator("#intel-route").select_option("free")
        p.locator("#intel-model").select_option("advanced")
        p.locator("#intel-panel [data-close]").click()
        p.locator("#input").fill("What is a pulsar?")
        p.locator("#send").click()
        p.wait_for_function("uiCalls.some(c=>c.name==='send')")
        opts=p.evaluate("uiCalls.find(c=>c.name==='send').args[3]")
        self.assertEqual((opts["intelligence"], opts["api_model"]), ("free","advanced"))
        self.assertEqual(opts["displayed_destination"], ["free", "gpt-5.4"])
