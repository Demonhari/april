"""No live account, network, browser profile or plan needed."""
import asyncio
import json
from unittest import TestCase

import httpx

from chat import ChatError, _stream_round
from tests import test_capability_integration as base
from tests.test_ui_workspace import BrowserHarness
from usage_signals import observe_rates, rate_windows, recent_rates


class Session(TestCase):
    setUp = base.CapabilityIntegrationTests.setUp
    tearDown = base.CapabilityIntegrationTests.tearDown
    send = base.CapabilityIntegrationTests.send

    def test_pair_is_verified_owner_only_and_effort_or_mode_takes_precedence(self):
        bridge = self.bridge
        bridge.models = [{"slug":v, "reasoning_levels":["low", "medium", "high"]} for v in ("model","deep")]
        confirm = bridge._window.create_confirmation_dialog
        self.assertIn("error",bridge.set_model_pair("model","unknown"))
        self.assertIn("error",bridge.set_model_pair("model","model"))
        confirm.return_value=False
        self.assertFalse(bridge.set_model_pair("model","deep")["value"])
        self.assertIsNone(bridge.state(self.chat).get("model_pair"))
        confirm.return_value=True
        self.assertTrue(bridge.set_model_pair("model","deep")["value"])
        import model_routing
        self.assertIsNone(model_routing.preferences(bridge.store,"other"))
        self.assertEqual(bridge.state(self.chat)["model_pair"], {"everyday":"model","complex":"deep"})
        seen=[]
        async def answer(account,model,prompt,delta,**kw):
            opts=kw["options"]
            seen.append((model,opts["_effective_effort"],opts["_model_capabilities"]["slug"]))
            self.assertFalse(opts.get("providers"))
            self.assertFalse(opts.get("web"))
            delta("Done")
        auto=dict(auto_route=True)
        self.assertEqual(self.send("Hello",auto,answer)["selection"]["selected"],"model")
        question="Implement a Python module and test the code"
        self.assertEqual(self.send(question,auto,answer)["selection"]["selected"],"deep")
        self.assertEqual(seen,[("model","low","model"),("deep","high","deep")])
        steps=bridge.work_details(self.chat)["value"]["runs"][0]["steps"]
        self.assertTrue(any(s["label"]=="Model selection" and s["evidence"]["selected"]=="deep" for s in steps))
        for options in (auto|{"effort":"low"},dict(mode="code")):
            self.assertNotIn("selection", self.send(question,options,answer))
            self.assertEqual(seen[-1][0],"model")
        bridge.models[1]["context_window"]=8192
        self.assertIn("budget",self.send(question,auto,answer)["selection"]["reason"])
        bridge.models.pop()
        self.assertIn("unavailable",self.send(question,auto,answer)["selection"]["reason"])
        self.chat = bridge.new_chat(True)["value"]
        self.assertNotIn("selection",self.send(question,auto,answer))
        self.assertEqual(seen[-1][0],"model")
        self.assertTrue(bridge.set_model_pair("","")["value"])
        self.assertIsNone(model_routing.preferences(bridge.store,"owner"))

    def test_request_rate_limits_and_subscription_errors_are_separate(self):
        headers={"x-ratelimit-limit-tokens":"60000","x-ratelimit-remaining-tokens":"15000",
                 "x-ratelimit-reset-tokens":"1m3.25s","x-ratelimit-limit-requests":"20",
                 "x-ratelimit-remaining-requests":"18","x-ratelimit-reset-requests":"450ms",
                 "Retry-After":"120","Authorization":"private"}
        recorded=[]
        def receive(values):
            observe_rates(self.bridge.store,"owner","m",values,now=100)
        response=httpx.Response(429,headers=headers,json={"error":{"code":"subscription_sharing_usage_limit_exceeded","message":"private"}})
        with self.assertRaises(ChatError):
            asyncio.run(_stream_round("unused","m",[],lambda _:None,httpx.MockTransport(lambda _:response),
                options={"_on_rate_windows":receive,"_on_plan_signal":lambda *row:recorded.append(row)}))
        self.assertEqual(recorded,[("limit","120")])
        rates=recent_rates(self.bridge.store,"owner",now=100)
        self.assertEqual([(r["kind"],r["remaining"],r["reset"]) for r in rates],
                         [("requests",18,101),("tokens",15000,164)])
        self.assertNotIn("private",json.dumps(rates))
        self.assertFalse(recent_rates(self.bridge.store,"someone",now=101))
        self.assertEqual(len(recent_rates(self.bridge.store,"owner",now=101)),1)
        self.assertFalse(recent_rates(self.bridge.store,"owner",now=164))
        self.assertIsNone(self.bridge.usage_overview()["value"]["snapshot"])

    def test_ignores_bad_rate_headers_and_private_data(self):
        for invalid in ("1", "90d", "1m junk", "-2s", "", "0s", "1.9min", "1e8s"):
            self.assertFalse(rate_windows({"x-ratelimit-limit-requests":"100","x-ratelimit-remaining-requests":"40",
                                           "x-ratelimit-reset-requests":invalid}))
        self.assertFalse(rate_windows({"x-ratelimit-limit-requests":"8","x-ratelimit-remaining-requests":"9",
                                      "x-ratelimit-reset-requests":"20ms"}))
        with self.assertRaises(ChatError):
            from generation import generation_options
            generation_options({"_on_rate_windows":True})


class PairUI(BrowserHarness):
    EXTRA_MOCK = """
    uiState.models.push({slug:'second',label:'Other'});
    const beforePair=pywebview.api;
    pywebview.api=new Proxy(beforePair,{get(target,key){
      if(key==='set_model_pair')return async(everyday,complex)=>{
        uiState.model_pair=everyday?{everyday,complex}:null;return {value:true};
      };
      if(key==='send')return async()=>({value:true,selection:{selected:'second',effort:'high'}});
      return target[key];
    }});
    """

    def test_composer_reflects_real_choice_and_resets(self):
        p=self.page
        p.set_default_timeout(5000)
        p.locator("#turn-options").click()
        p.locator("#pair-options summary").click()
        p.locator("#pair-complex").select_option("second")
        p.locator("#pair-save").click()
        p.wait_for_function("state.model_pair?.complex==='second'&&!localBusy")
        p.locator('[data-close="turn-options-dialog"]').click()
        self.assertIn("model1 / second",p.locator("#pair-selection").inner_text())
        p.locator("#input").fill("Review code")
        p.locator("#send").click()
        p.wait_for_function('$("pair-selection").textContent.includes("second · high")')
        p.locator("#experience").select_option("chat")
        self.assertTrue(p.locator("#auto-picker").is_hidden())
        p.evaluate("uiState.model_pair=null;uiState.email='other@example.test';refreshState()")
        p.wait_for_function("!state.model_pair")
        self.assertNotIn("high",p.locator("#pair-selection").text_content())
