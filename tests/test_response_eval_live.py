"""Live-evaluation orchestration is exercised with a deterministic offline stream."""
import asyncio
from unittest.mock import patch
import unittest

from tests import test_capability_integration as integration
from response_evaluation_store import ResponseRuns


class LiveEvaluationTests(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown

    def run_case(self, responder, selected=None):
        with patch("response_evaluation_capabilities.stream", responder), patch("response_evaluation_capabilities.threading.Thread", integration.ImmediateThread):
            return self.bridge.run_response_evaluation(selected or ["answer_before_detail"], "model", "auto")

    def test_explicit_run_captures_actual_text_and_settings_without_private_context(self):
        self.bridge.store.save_settings("owner", {**self.bridge.store.settings("owner"), "memory": "PRIVATE USER MEMORY", "instructions": "PRIVATE INSTRUCTIONS"})
        seen = []
        async def response(account, model, prompt, delta, **kwargs):
            seen.append(prompt)
            self.assertIs(account, self.bridge.account)
            self.assertFalse(kwargs["options"]["web"])
            self.assertNotIn("PRIVATE", str(prompt))
            self.assertEqual(self.bridge.tasks.active()[0].accepting_input, False)
            delta("69 items remain.")
        result = self.run_case(response)
        self.assertIn("value", result)
        ident = result["value"]["id"]
        report = self.bridge.response_evaluation_report(ident)["value"]
        self.assertEqual(report["run"]["status"], "complete")
        record = report["run"]["captures"][0]
        self.assertEqual(record["response"], "69 items remain.")
        self.assertEqual(record["tools"], [])
        self.assertEqual(record["memory"], "off")
        self.assertEqual(len(record["guidance_sha256"]), 64)
        self.assertEqual(report["report"]["summary"]["failed_checks"], 0)
        self.assertFalse(self.bridge.busy)
        self.assertEqual(len(seen), 1)

    def test_cancel_keeps_partial_output_incomplete_and_never_starts_next_case(self):
        called = []
        async def response(account, model, prompt, delta, **kwargs):
            called.append(1)
            delta("Partial answer")
            raise asyncio.CancelledError()
        result = self.run_case(response, ["answer_before_detail", "context_constraints"])
        report = self.bridge.response_evaluation_report(result["value"]["id"])["value"]
        self.assertEqual(called, [1])
        self.assertEqual(report["run"]["status"], "stopped")
        self.assertEqual(report["run"]["captures"][0]["status"], "stopped")
        self.assertEqual(report["report"]["summary"]["complete_captures"], 0)
        messages = self.bridge.store.messages("owner", result["value"]["chat_id"])
        self.assertEqual(messages[-1]["status"], "stopped")
        self.assertEqual(messages[-1]["body"], "Partial answer")

    def test_unapproved_unknown_tool_cases_or_models_do_not_run(self):
        async def response(*args, **kwargs): self.fail("Must not run")
        for selected in (["source_honesty"], ["unknown"], ["answer_before_detail"] * 2, []):
            with patch("response_evaluation_capabilities.stream", response):
                self.assertIn("error", self.bridge.run_response_evaluation(selected, "model", "auto"))
        self.assertIn("error", self.bridge.run_response_evaluation(["answer_before_detail"], "unknown-model", "auto"))
        self.bridge._window.create_confirmation_dialog.return_value = False
        self.assertFalse(self.run_case(response)["value"])
        self.assertEqual(self.bridge.response_evaluation_runs()["value"], [])

    def test_startup_failure_releases_task_slot_and_retains_failed_run(self):
        with patch("response_evaluation_capabilities.threading.Thread") as thread:
            thread.return_value.start.side_effect = RuntimeError("Cannot start")
            result = self.bridge.run_response_evaluation(["answer_before_detail"], "model", "auto")
        self.assertIn("error", result)
        self.assertFalse(self.bridge.tasks.active())
        self.assertFalse(self.bridge.busy)
        self.assertEqual(self.bridge.response_evaluation_runs()["value"][0]["status"], "failed")
        with patch.object(self.bridge._evaluation_store(), "begin", side_effect=RuntimeError("Database unavailable")):
            result = self.bridge.run_response_evaluation(["answer_before_detail"], "model", "auto")
        self.assertIn("error", result)
        self.assertFalse(self.bridge.tasks.active())

    def test_account_change_cancels_and_does_not_expose_old_capture(self):
        async def response(account, model, prompt, delta, **kwargs):
            delta("Private old account answer")
            self.bridge.owner = "other"
            delta("Should never be saved")
        result = self.run_case(response)
        self.assertEqual(self.bridge.response_evaluation_runs()["value"], [])
        self.assertIn("error", self.bridge.response_evaluation_report(result["value"]["id"]))
        self.bridge.owner = "owner"
        run = self.bridge.response_evaluation_report(result["value"]["id"])["value"]["run"]
        self.assertEqual(run["status"], "stopped")
        self.assertNotIn("Should never", run["captures"][0]["response"])
