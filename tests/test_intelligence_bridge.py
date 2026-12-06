"""Real bridge lifecycle checks with fake accounts and inference only."""
import unittest
from unittest.mock import patch

from chat import ChatError
from generation import generation_options
from work_continuation import safe_options
from tests import test_capability_integration as integration
from tests import test_continuation_bridge as continuations
from tests.test_intelligence import PROFILE


class IntelligenceBridgeTests(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown
    send = integration.CapabilityIntegrationTests.send
    pause = continuations.ContinuationBridgeTests.pause

    def create_profile(self):
        row = self.bridge.save_assistant(PROFILE)["value"]
        return {"id":row["id"],"revision":row["revision"]}

    def test_explicit_profile_is_sent_for_one_turn_without_recommended_grants(self):
        selection = self.create_profile()
        seen = []
        async def respond(account, model, prompt, delta, **kwargs):
            options = kwargs["options"]
            seen.append(options)
            self.assertEqual(options["providers"], ())
            self.assertFalse(options.get("web"))
            self.assertFalse(options.get("execute"))
            self.assertNotIn("execution", {row["name"] for row in options["_extra_tools"]})
            delta("Reviewed answer.")
        self.assertTrue(self.send("Compare this evidence", {"assistant":selection,"study":True}, respond)["value"])
        self.assertIn(PROFILE["knowledge"], seen[0]["personalization"])
        self.assertIn("owner enabled Study mode", seen[0]["personalization"])
        self.assertTrue(seen[0]["_intelligence_fingerprint"])
        self.assertTrue(self.send("Another question", {}, respond)["value"])
        self.assertNotIn(PROFILE["knowledge"], seen[1]["personalization"])
        self.assertNotIn("owner enabled Study mode", seen[1]["personalization"])

    def test_stale_profile_rejects_before_new_message_or_task(self):
        selection = self.create_profile()
        self.bridge.save_assistant({**PROFILE,"instructions":"Changed instructions"}, selection["id"], 1)
        before = self.bridge.store.messages("owner", self.chat)
        with patch("app.threading.Thread") as worker:
            result = self.bridge.send(self.chat, "Use the reviewed profile", "model", {"assistant":selection})
        self.assertIn("changed", result["error"])
        worker.assert_not_called()
        self.assertEqual(self.bridge.store.messages("owner", self.chat), before)
        self.assertEqual(self.bridge.tasks.active(), [])

    def test_stale_assistant_cannot_resume_or_mutate_paused_history(self):
        selection = self.create_profile()
        self.assertTrue(self.send("Investigate and complete the task", {"mode":"work","assistant":selection,"study":True}, self.pause)["value"])
        before = self.bridge.store.messages("owner", self.chat)
        self.bridge.save_assistant({**PROFILE,"knowledge":"Changed knowledge"}, selection["id"], 1)
        with patch("app.threading.Thread") as worker:
            result = self.bridge.resume_work(self.chat, "model")
        self.assertIn("changed", result["error"])
        worker.assert_not_called()
        self.assertEqual(self.bridge.store.messages("owner", self.chat), before)
        self.assertTrue(self.bridge.get_resume_plan(self.chat)["value"]["can_continue"])

    def test_unchanged_profile_and_study_choice_survive_continuation(self):
        selection = self.create_profile()
        self.assertTrue(self.send("Investigate and complete", {"mode":"work","assistant":selection,"study":True}, self.pause)["value"])
        async def complete(account, model, prompt, delta, **kwargs):
            options = kwargs["options"]
            self.assertEqual(options["assistant"], selection)
            self.assertTrue(options["study"])
            self.assertIn(PROFILE["knowledge"], options["personalization"])
            self.assertEqual(options["_continuation_segment"], 2)
            delta("Completed with the selected assistant.")
        with patch("app.chat_with_tools", complete), patch("app.threading.Thread", integration.ImmediateThread):
            result = self.bridge.resume_work(self.chat, "model")
        self.assertTrue(result["value"])
        self.assertFalse(self.bridge.get_resume_plan(self.chat)["value"]["can_continue"])

    def test_generation_and_checkpoint_fields_only_accept_pinned_profile_choices(self):
        selection = self.create_profile()
        options = {"assistant":selection,"study":True,"_intelligence_fingerprint":"internal"}
        checked = safe_options(options)
        self.assertEqual(checked["assistant"], selection)
        self.assertIsNot(checked["assistant"], selection)
        self.assertNotIn("_intelligence_fingerprint", checked)
        with self.assertRaises(ChatError): generation_options(options)
        for invalid in ({"study":1}, {"assistant":{**selection,"knowledge":"unreviewed"}},
                        {"assistant":{**selection,"revision":True}}, {"assistant":"auto"}):
            with self.subTest(invalid=invalid), self.assertRaises(ChatError): generation_options(invalid)

    def test_composer_readiness_uses_current_project_and_cached_image_state_only(self):
        self.bridge.store.save_project("owner", "Knowledge", "Reviewed project")
        self.bridge.store.set_project("owner", self.chat, "Knowledge")
        self.bridge.store.set_project_retrieval("owner", "Knowledge", True)
        profile = self.bridge.save_assistant({**PROFILE,"recommended_tools":["project_knowledge","images"]})["value"]
        options = {"assistant":{"id":profile["id"],"revision":1}}
        self.bridge._capability_cache[("images","owner")] = (0, True)
        with patch.object(self.bridge.images, "connected", side_effect=AssertionError("Credential lookup during preview")):
            result = self.bridge.composer_guidance("Help with this task", options, self.chat)["value"]
        self.assertNotIn("project_knowledge", [row["capability"] for row in result["suggestions"]])
        self.assertTrue(next(row["ready"] for row in result["suggestions"] if row["capability"] == "images"))
        other_chat = self.bridge.store.create("someone-else")
        self.assertIn("error", self.bridge.composer_guidance("Help", options, other_chat))

