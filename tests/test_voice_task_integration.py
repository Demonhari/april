"""Spoken handoff through the real task worker and saved result lifecycle."""
import asyncio
import threading
import time
import unittest
from unittest.mock import patch

from chat import ToolBudgetReached
from realtime_conversation import ContextRealtimeSession
from tests import test_capability_integration as integration
from tests.test_realtime_voice import Audio


class VoiceTaskIntegrationTests(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp

    def tearDown(self):
        # Completion and an automatic continuation are one guarded transition.
        # Do not close SQLite while a worker is between those two states.
        if self.bridge.tasks.active():
            self.bridge.stop()
        self.wait_until(lambda: not self.bridge.busy)
        integration.CapabilityIntegrationTests.tearDown(self)

    def review(self):
        session = ContextRealtimeSession("unused-offline-token", "owner", Audio(), transcript=True, chat_id=self.chat)
        row = session._caption_row("spoken", "user")
        session._caption_text(row, "Review the project")
        row["status"] = "complete"
        self.bridge._realtime_voice = session
        self.bridge.end_realtime_voice()
        return self.bridge.review_realtime_task(self.chat)["value"]

    def wait_until(self, predicate):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            with self.bridge.guard:
                if predicate():
                    return
            time.sleep(.01)
        with self.bridge.guard:
            self.assertTrue(predicate())

    def test_actual_worker_completion_returns_pinned_saved_result_without_grants(self):
        review = self.review(); observed = []
        async def respond(account, model, prompt, delta, **kwargs):
            options = kwargs["options"]
            observed.append({"providers": options["providers"], "execute": options.get("execute", False), "browser": options.get("browser", False)})
            delta("Verified saved answer from the ordinary worker.")
        with patch("app.chat_with_tools", respond):
            result = self.bridge.run_realtime_task(review["id"], 0, self.chat, "Review only the wording", "model", {"mode": "work"})
            self.assertNotIn("error", result)
            task = result["value"]
            self.wait_until(lambda: not self.bridge.busy)
        saved = self.bridge.realtime_task_result(task["id"], self.chat)["value"]
        self.assertEqual(observed, [{"providers": (), "execute": False, "browser": False}])
        self.assertEqual(saved["text"], "Verified saved answer from the ordinary worker.")
        self.assertEqual(saved["status"], "awaiting_review")
        self.assertTrue(saved["complete"])
        self.assertIsNotNone(saved["run_id"])
        self.assertEqual(saved["message_id"], self.bridge.store.messages("owner", self.chat)[-1]["id"])

    def test_followup_rebinds_receipt_to_the_worker_final_message(self):
        review = self.review(); ready = threading.Event(); release = threading.Event()
        async def respond(account, model, prompt, delta, **kwargs):
            delta("Initial partial answer.")
            ready.set()
            while not release.is_set():
                await asyncio.sleep(.005)
            updates = kwargs["options"]["_drain_followups"]()
            self.assertEqual(len(updates), 1)
            delta("Final answer after the reviewed follow-up.")
        with patch("app.chat_with_tools", respond):
            task = self.bridge.run_realtime_task(review["id"], 0, self.chat, "Review the project", "model", {})["value"]
            try:
                self.assertTrue(ready.wait(2))
                followup = self.bridge.send_followup(self.chat, "Limit the answer to the test plan")
                self.assertNotIn("error", followup)
            finally:
                release.set()
            self.wait_until(lambda: not self.bridge.busy)
        saved = self.bridge.realtime_task_result(task["id"], self.chat)["value"]
        self.assertNotEqual(saved["message_id"], task["message_id"])
        self.assertEqual(saved["text"], "Final answer after the reviewed follow-up.")
        self.assertTrue(saved["complete"])

    def test_authorized_continuation_keeps_voice_receipt_running_until_final_segment(self):
        review = self.review(); segments = []
        async def respond(account, model, prompt, delta, **kwargs):
            options = kwargs["options"]
            segments.append(options.get("_continuation_segment", 1))
            if len(segments) == 1:
                delta("Incomplete first segment.")
                payload = {"budget": {"calls_executed": 1}, "stateful_calls": [], "pending_tools": ["github.read_repository"]}
                options["_on_pause"](payload)
                raise ToolBudgetReached(payload)
            delta("Saved final result from the authorized continuation.")
        with patch("app.chat_with_tools", respond):
            task = self.bridge.run_realtime_task(review["id"], 0, self.chat, "Review the project", "model",
                {"mode": "work", "auto_continue": True, "max_segments": 2})["value"]
            self.wait_until(lambda: not self.bridge.busy)
        self.assertEqual(segments, [1, 2])
        saved = self.bridge.realtime_task_result(task["id"], self.chat)["value"]
        self.assertNotEqual(saved["message_id"], task["message_id"])
        self.assertEqual(saved["text"], "Saved final result from the authorized continuation.")
        self.assertTrue(saved["complete"])
