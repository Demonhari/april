"""Native profile drafting never enters the app's general tools or memory path."""
import json
from unittest.mock import AsyncMock, patch
import unittest

from tests import test_capability_integration as foundation


class MemoryProfileBridgeTests(unittest.TestCase):
    def setUp(self):
        foundation.CapabilityIntegrationTests.setUp(self)
        self.first = self.bridge.store.memory_save("owner", "device", "I use a MacBook.")
        self.second = self.bridge.store.memory_save("owner", "style", "Short answers please.", "preference")
        self.revisions = [{"id": self.first, "revision": 1}, {"id": self.second, "revision": 1}]
        self.value = {"version": 1, "statements": [{"section": "context", "text": "Uses a MacBook.",
            "sources": [{"id": self.first, "quote": "use a MacBook"}]}]}

    tearDown = foundation.CapabilityIntegrationTests.tearDown

    def start(self, respond):
        with patch("memory_profile_capabilities.stream", respond), \
                patch("memory_profile_capabilities.threading.Thread", foundation.ImmediateThread), \
                patch("app.chat_with_tools", AsyncMock()) as general:
            value = self.bridge.start_memory_profile(self.revisions, "model")
        general.assert_not_awaited()
        return value

    def test_native_source_review_then_bounded_plain_stream_then_separate_approval(self):
        self.bridge.store.memory_save("owner", "secret unrelated record", "Unselected personal context.")
        self.bridge.store.save_settings("owner", {**self.bridge.store.settings("owner"), "auto_memory": True})
        seen = []
        async def respond(account, model, prompt, delta, **kwargs):
            seen.append(str(prompt))
            self.assertNotIn("Unselected personal context", str(prompt))
            self.assertFalse(kwargs["options"]["web"])
            self.assertNotIn("execute", kwargs)
            self.assertEqual(await account.access_token(), "test-plan-token")
            delta(json.dumps(self.value))
        with patch("memory.memory_candidates") as extract:
            draft = self.start(respond)["value"]
            extract.assert_not_called()
        self.assertEqual(len(seen), 1)
        self.assertFalse(self.bridge.busy)
        self.assertEqual(self.bridge.memory_profile_state()["value"]["profiles"], [])
        review = self.bridge.prepare_memory_profile(draft["id"])["value"]
        self.assertTrue(self.bridge.approve_memory_profile(review["review_id"])["value"]["approved"])
        self.assertEqual(self.bridge._window.create_confirmation_dialog.call_count, 2)

    def test_source_change_at_token_refresh_or_chunk_stops_partial_draft(self):
        async def respond(account, model, prompt, delta, **kwargs):
            delta('{"version":1,')
            self.bridge.store.memory_save("owner", "device", "Changed while drafting", "fact", self.first, 1)
            delta('"statements":[]}')
        draft = self.start(respond)["value"]
        self.assertFalse(self.bridge.busy)
        self.assertIn("changed", self.bridge.error)
        message = self.bridge.store.messages("owner", draft["chat_id"])[-1]
        self.assertEqual(message["status"], "failed")
        self.assertEqual(message["body"], '{"version":1,')
        self.assertIn("error", self.bridge.prepare_memory_profile(draft["id"]))

    def test_decline_and_unknown_model_never_start_inference(self):
        self.bridge._window.create_confirmation_dialog.return_value = False
        respond = AsyncMock()
        self.assertFalse(self.start(respond)["value"])
        respond.assert_not_awaited()
        self.assertIn("error", self.bridge.start_memory_profile(self.revisions, "not-available"))
        self.assertEqual(self.bridge.memory_profile_state()["value"]["drafts"], [])


if __name__ == "__main__":
    unittest.main()
