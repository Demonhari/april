"""Behavioral coverage for unified routing and permission-preserving resumes."""
import copy
import unittest
from unittest.mock import patch

from chat import ChatError
from generation import generation_options
from work_continuation import safe_options
from workflow_router import resolve_workflow, route_options
from tests import test_capability_integration as integration


class WorkflowRouterTests(unittest.TestCase):
    def test_routes_real_requests_and_preserves_manual_explanations(self):
        cases = [
            ("Hello, how are you?", {}, "chat"),
            ("Explain what a git repository is", {}, "chat"),
            ("Teach me how correlation works", {}, "chat"),
            ("Fix this repository and run the tests", {}, "code"),
            ("Write a Python function to normalize a phone number", {}, "code"),
            ("ഈ കോഡിലെ പിശക് ശരിയാക്കൂ", {}, "code"),
            ("Calculate totals from the attached spreadsheet", {}, "work"),
            ("Create a presentation about our Q4 results", {}, "work"),
            ("Compare the latest API documentation", {"web": True}, "research"),
            ("Compare the latest API documentation", {"web": False}, "work"),
        ]
        for request, options, expected in cases:
            with self.subTest(request=request):
                self.assertEqual(resolve_workflow(request, {"auto_route": True, **options})["mode"], expected)
        self.assertEqual(resolve_workflow("Fix this repository", {"mode": "chat"})["mode"], "chat")

    def test_router_cannot_enable_tools_change_model_or_widen_limits(self):
        options = generation_options({"mode": "chat", "auto_route": True, "web": False,
            "effort": "low", "max_segments": 2, "max_minutes": 3,
            "connector": "", "execute": False, "extensions": [], "code_projects": []})
        original = copy.deepcopy(options)
        routed = route_options("Implement the app, browse sources and email the result", options)
        self.assertEqual(options, original)
        self.assertFalse(routed["_workflow_route"]["grants_changed"])
        self.assertEqual({key: value for key, value in routed.items() if key not in {"mode", "_workflow_route"}},
                         {key: value for key, value in original.items() if key != "mode"})

    def test_continuation_keeps_original_workflow_and_option_validation(self):
        saved = safe_options(route_options("Fix the code", generation_options({"auto_route": True})))
        self.assertTrue(saved["auto_route"])
        self.assertNotIn("_workflow_route", saved)
        resumed = route_options("Please explain these sources", saved, resumed=True)
        self.assertEqual(resumed["mode"], "code")
        self.assertEqual(resumed["_workflow_route"]["source"], "continuation")
        for value in (1, "true", {}, None):
            with self.assertRaises(ChatError): generation_options({"auto_route": value})
        with self.assertRaises(ChatError): generation_options({"_workflow_route": {"mode": "code"}})

    def test_late_constraint_and_selected_material_are_considered(self):
        request = "Background information. " * 1000 + "\nFix the code and run its tests."
        self.assertEqual(resolve_workflow(request, {"auto_route": True})["mode"], "code")
        self.assertEqual(resolve_workflow("Help with this", {"auto_route": True}, has_materials=True)["mode"], "work")


class WorkflowRouterBridgeTests(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown

    def test_auto_executes_actual_workflow_with_audit_receipt_and_no_web_grant(self):
        captured = {}
        async def respond(account, model, prompt, delta, **kwargs):
            captured.update(kwargs["options"])
            delta("Inspected the supplied task.")
        with patch("app.chat_with_tools", respond), patch("app.threading.Thread", integration.ImmediateThread):
            result = self.bridge.send(self.chat, "Compare the latest API documentation", "model",
                                     {"mode": "research", "auto_route": True, "web": False})
        self.assertIn("value", result)
        self.assertEqual(captured["mode"], "work")
        self.assertFalse(captured["web"])
        steps = self.bridge.work_details(self.chat)["value"]["runs"][0]["steps"]
        self.assertTrue(any(row["kind"] == "configuration" and row["label"] == "Workflow" for row in steps))

    def test_preview_uses_same_policy_without_starting_any_work(self):
        result = self.bridge.preview_task_settings("Compare current sources", "model",
                    {"auto_route": True, "mode": "chat", "web": False})["value"]
        self.assertEqual(result["routing"]["mode"], "work")
        self.assertFalse(result["grants_changed"])
        self.assertEqual(self.bridge.store.messages("owner", self.chat), [])
        self.assertEqual(self.bridge.tasks.active(), [])
