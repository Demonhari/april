"""Account catalog refresh, inference rejection and picker recovery, entirely offline."""
import json
import threading
import unittest
from unittest.mock import patch

import httpx

from chat import ChatError, ModelUnavailable, NoModelsAvailable, discover, stream
from tests import test_capability_integration as base
from tests.test_chat import FakeAccount
from tests.test_ui_workspace import BrowserHarness


class CatalogProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_visible_models_in_server_order_with_account_limits(self):
        rows = [
            {"slug": "gpt-6.3-astra", "visibility": "hide"},
            {"slug": "unknown-next", "visibility": "list", "display_name": "New model"},
            {"slug": "gpt-6.2-sol", "visibility": "list", "supported_reasoning_levels": ["low"],
             "capabilities": {"supports_reasoning": False}},
            {"slug": "unknown-next", "visibility": "list"},
            {"slug": "gpt-6.1-terra", "visibility": "list", "context_window": 16000},
            {"slug": "gpt-6-luna", "visibility": "list"},
        ]
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"models": rows}))
        models = await discover(FakeAccount(), transport)
        self.assertEqual([m["slug"] for m in models],
                         ["unknown-next", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna"])
        self.assertEqual(models[0], {"slug": "unknown-next", "label": "New model"})
        self.assertEqual(models[1]["reasoning_levels"], [])
        self.assertEqual(models[2]["context_window"], 16000)
        self.assertEqual(models[3]["context_window"], 1050000)
        self.assertEqual(models[3]["max_output_tokens"], 128000)

    async def test_model_rejections_are_typed_and_never_replayed(self):
        for status, error in [
            (404, {"code": "model_not_found"}), (403, {"code": "model_not_permitted"}),
            (400, {"code": "subscription_sharing_unsupported_capability", "param": "model"}),
            (200, {"code": "model_not_available"}),
        ]:
            with self.subTest(status=status):
                sent = []
                def handler(request):
                    sent.append(json.loads(request.content)["model"])
                    body = {"error": {**error, "message": "PRIVATE"}}
                    if status == 200:
                        event = {"type": "response.failed", "response": body}
                        return httpx.Response(200, text="data: " + json.dumps(event) + "\n\n")
                    return httpx.Response(status, json=body)
                with self.assertRaises(ModelUnavailable) as caught:
                    await stream(FakeAccount(), "selected", [], self.fail, httpx.MockTransport(handler))
                self.assertEqual(sent, ["selected"])
                self.assertNotIn("PRIVATE", str(caught.exception))

    async def test_non_model_errors_do_not_mark_a_model_unavailable(self):
        for status, error in [
            (400, {"code": "subscription_sharing_unsupported_capability", "param": "tools[0]"}),
            (400, {"code": "subscription_sharing_unsupported_capability", "param": "reasoning.effort"}),
            (403, {"code": "permission_denied"}), (404, {"message": "model_not_found"}),
            (404, {"code": "model_not_found", "message": "x" * 9000}),
            (429, {"code": "subscription_sharing_usage_limit_exceeded"}),
        ]:
            with self.subTest(status=status):
                response = httpx.Response(status, json={"error": error})
                with self.assertRaises(ChatError) as caught:
                    await stream(FakeAccount(), "selected", [], self.fail, httpx.MockTransport(lambda _: response))
                self.assertNotIsInstance(caught.exception, ModelUnavailable)


class CatalogRefreshTests(unittest.TestCase):
    setUp = base.CapabilityIntegrationTests.setUp
    tearDown = base.CapabilityIntegrationTests.tearDown
    send = base.CapabilityIntegrationTests.send

    def test_rejection_removes_only_routed_model_even_if_discovery_lags(self):
        bridge = self.bridge
        catalog = [{"slug": "model"}, {"slug": "deep"}]
        bridge.models = catalog
        self.assertTrue(bridge.set_model_pair("model", "deep")["value"])
        seen = []
        async def reject(account, model, *args, **kwargs):
            seen.append(model)
            raise ModelUnavailable("Choose another model.")
        self.send("Implement a Python module and test the code", {"auto_route": True}, reject)
        self.assertEqual(bridge.models, catalog[:1])
        state = bridge.state(self.chat)
        self.assertTrue(state["models_refresh_due"])
        self.assertEqual(state["messages"][-1]["status"], "failed")
        with patch("app.discover", return_value=catalog) as lookup:
            bridge.refresh_models(True)
            bridge.refresh_models(True)
            lookup.assert_awaited_once()
            self.assertEqual(bridge.models, catalog[:1])
            self.assertIn("Choose another model", bridge.state(self.chat)["error"])
            bridge.refresh_models()
            self.assertEqual(bridge.models, catalog)
        self.assertEqual(seen, ["deep"])

    def test_background_refresh_does_not_block_chat_or_revive_a_concurrent_rejection(self):
        bridge = self.bridge
        bridge._models_due = 0
        waiting, release = threading.Event(), threading.Event()
        async def slow(account):
            waiting.set()
            release.wait(5)
            return [{"slug": "model"}, {"slug": "new"}]
        with patch("app.discover", slow):
            thread = threading.Thread(target=bridge.refresh_models, args=(True,))
            thread.start()
            try:
                self.assertTrue(waiting.wait(2))
                state = bridge.state(self.chat)
                self.assertFalse(state["busy"])
                self.assertTrue(state["models_refreshing"])
                self.assertEqual(state["models"], [{"slug": "model"}])
                self.assertIn("error", bridge.refresh_models())
                bridge._reject_model("owner", "model")
            finally:
                release.set()
                thread.join(3)
        self.assertEqual(bridge.models, [{"slug": "new"}])
        self.assertFalse(bridge._models_refreshing)

    def test_refresh_expiry_failure_and_account_reset(self):
        bridge = self.bridge
        with patch("app.discover", return_value=bridge.models), patch("app.time.monotonic", return_value=100):
            bridge.refresh_models()
        with patch("app.time.monotonic", return_value=699):
            self.assertFalse(bridge._models_refresh_due())
        with patch("app.time.monotonic", return_value=700), patch("app.discover", side_effect=httpx.ReadTimeout("PRIVATE")):
            self.assertTrue(bridge._models_refresh_due())
            bridge.refresh_models(True)
            self.assertEqual(bridge.models, [{"slug": "model"}])
            self.assertIn("last available list", bridge._models_notice)
            self.assertFalse(bridge._models_refresh_due())
        bridge._models_due = 0
        with patch("app.discover", side_effect=NoModelsAvailable("No models available.")):
            bridge.refresh_models(True)
        self.assertEqual(bridge.models, [])
        bridge._reject_model("owner", "model")
        bridge._identity()
        self.assertFalse(bridge._rejected_models)
        self.assertTrue(bridge._models_refresh_due())
        self.assertFalse(bridge._models_notice)


class CatalogPickerTests(BrowserHarness):
    EXPANDED_SHELL = False
    EXTRA_MOCK = """
    uiState.models.push({slug:'second',label:'Second',reasoning_levels:['low','high']});
    uiState.model_pair={everyday:'second',complex:'model1'};
    """

    def test_selection_survives_reorder_but_removal_requires_a_new_choice(self):
        p = self.page
        p.locator("#model").select_option("second")
        p.evaluate('() => { $("effort").value="high";uiState.models.reverse();return refreshState(); }')
        self.assertEqual(p.locator("#model").input_value(), "second")
        self.assertEqual(p.locator("#effort").input_value(), "high")
        p.locator("#input").fill("Keep this draft")
        p.evaluate('''() => {uiState.models.shift();
            uiState.messages=[{role:"assistant",body:"",id:1,status:"failed"}];return refreshState();}''')
        self.assertEqual(p.locator("#model").input_value(), "")
        self.assertIn("Everyday model unavailable", p.locator("#model-pair-status").text_content())
        self.assertEqual(p.locator("#effort").input_value(), "auto")
        self.assertTrue(p.locator("#send").is_disabled())
        retry = p.locator("#messages").get_by_role("button", name="Retry", exact=True)
        self.assertTrue(retry.is_disabled())
        p.locator("#model").select_option("model1")
        self.assertTrue(retry.is_enabled())
        self.assertTrue(p.locator("#send").is_enabled())
        self.assertEqual(p.locator("#input").input_value(), "Keep this draft")
        self.assertFalse(p.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='retry')"))

    def test_background_check_is_single_and_account_switch_resets_selection(self):
        p = self.page
        p.locator("#model").select_option("second")
        p.evaluate("uiHoldActions.push('refresh_models');uiState.models_refresh_due=true;refreshState()")
        p.wait_for_function("!!uiPendingActions.refresh_models", timeout=3000)
        p.evaluate("refreshState()")
        self.assertTrue(p.locator("#input").is_enabled())
        self.assertEqual(p.evaluate("uiCalls.filter(c=>c.name==='refresh_models').map(c=>c.args)"), [[True]])
        p.evaluate("""() => {uiState.models_refresh_due=false;uiPendingActions.refresh_models({value:null});
            uiState.email='new@example.invalid';return refreshState();}""")
        p.wait_for_function("state.email==='new@example.invalid'&&!checkingModels", timeout=3000)
        self.assertEqual(p.locator("#model").input_value(), "model1")

    def test_idle_discovery_recovers_after_starting_busy_with_no_models(self):
        p = self.page
        p.evaluate("""() => {uiState.models=[];uiState.global_busy=true;
            uiState.models_refresh_due=true;return refreshState();}""")
        self.assertFalse(p.evaluate("uiCalls.some(c=>c.name==='refresh_models')"))
        p.evaluate("""() => {uiState.global_busy=false;uiState.models_refreshing=true;
            uiState.models_refresh_due=false;return refreshState();}""")
        self.assertIn("Loading models", p.locator("#model").text_content())
        p.evaluate("""() => {uiState.models_refreshing=false;return refreshState();}""")
        self.assertIn("No available models", p.locator("#model").text_content())
        self.assertEqual(p.locator("#model").input_value(), "")
        p.evaluate("""() => {uiState.models_refresh_due=true;return refreshState();}""")
        p.wait_for_function("uiCalls.some(c=>c.name==='refresh_models')", timeout=3000)
