"""Cross-path task choices and resumable manual browser boundaries."""
import hashlib
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from chat import ToolBudgetReached, chat_with_tools
from tests import test_capability_integration as integration


class DelegatedEffortReviewTests(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown

    def test_delegate_uses_the_same_supported_adaptive_effort_as_parent(self):
        model = {"slug": "model", "reasoning_levels": ["low", "medium", "high"]}
        self.bridge.models = [model]
        observed = []
        async def respond(account, selected_model, prompt, delta, **kwargs):
            options = kwargs["options"]
            observed.append((bool(options.get("_delegation_child")), options.get("_effective_effort"), options.get("_model_capabilities")))
            if options.get("_delegation_child"):
                self.assertEqual(options["write_providers"], ())
                delta("Observed the selected source; provider verification is unavailable in this offline test.")
                return
            value = await kwargs["execute"]({"namespace": "research", "name": "delegate",
                "arguments": json.dumps({"tasks": ["Compare the first source", "Compare the second source"]})})
            self.assertEqual(len(value["workers"]), 2)
            delta("Compared the bounded findings.")
        with patch("app.chat_with_tools", respond), patch("app.threading.Thread", integration.ImmediateThread):
            result = self.bridge.send(self.chat, "Research and compare the sources", "model",
                {"mode": "work", "parallel": True, "adaptive_effort": True})
        self.assertIn("value", result)
        self.assertEqual([child for child, _, _ in observed], [False, True, True])
        self.assertTrue(all(effort == "high" and catalog == model for _, effort, catalog in observed))


class RepeatedHandoffReviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_another_manual_step_can_pause_again_after_saved_handoff(self):
        args = {"reason": "Complete sign-in in the visible browser"}
        # An earlier release could persist handoff in its stateful-call ledger.
        # Context-only handoff must remain available when that task resumes.
        old_key = hashlib.sha256(json.dumps(["browser", "handoff", args],
            sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()
        call = {"type": "function_call", "namespace": "browser", "name": "handoff",
                "arguments": json.dumps(args), "call_id": "new-manual-step"}
        execute = AsyncMock(return_value={"requires_user_input": True, "status": "awaiting_user"})
        pauses = []
        account = SimpleNamespace(access_token=AsyncMock(return_value="offline-token"))
        with patch("chat._stream_round", AsyncMock(return_value=([call], 0))):
            with self.assertRaises(ToolBudgetReached):
                await chat_with_tools(account, "model", [{"role": "user", "content": "Continue the saved browser task"}],
                    lambda _: None, execute=execute, options={"browser": True, "_on_pause": pauses.append,
                        "_resume_stateful_calls": [{"key": old_key, "tool": "browser.handoff", "outcome": "recorded"}]})
        execute.assert_awaited_once_with(call)
        self.assertEqual(pauses[0]["reason"], "browser_handoff")


if __name__ == "__main__":
    unittest.main()
