"""Exercise actual turn registration and routing, not just standalone modules."""
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from code_projects import CodeProjects
from tests import test_capability_integration as integration
from tests.test_code_projects import FakeAgent


class CoordinatedCapabilityIntegrationTests(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown
    send = integration.CapabilityIntegrationTests.send

    def test_selected_repository_tool_reaches_actual_coordinator_and_saved_receipts(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            self.bridge.code_projects = CodeProjects(Path(self.temp.name), factory=FakeAgent)
            view = self.bridge.code_projects.add("owner", folder, "API", lambda _: True)
            ident = view["projects"][0]["id"]
            async def respond(account, model, prompt, delta, **kwargs):
                self.assertIn("code_projects", {row.get("name") for row in kwargs["options"]["_extra_tools"]})
                call = {"namespace": "code_projects", "name": "run", "arguments": json.dumps({"tasks": [
                    {"id": "change", "project": ident, "task": "Inspect the selected code", "depends_on": []}]})}
                value = await kwargs["execute"](call)
                self.assertEqual(value["status"], "completed")
                kwargs["options"]["_on_tool_result"](call, value)
                delta("Repository task finished. Its observed command result is in Activity.")
            result = self.send("Implement the selected repository task", {"mode": "code", "code_projects": [ident]}, respond)
            self.assertTrue(result.get("value"), result)
            steps = self.bridge.store.db.execute("SELECT kind,evidence FROM work_steps WHERE owner='owner'").fetchall()
            self.assertTrue(any(row["kind"] == "code_projects" for row in steps))
            self.assertIn("Observed check", str([row["evidence"] for row in steps]))

    def test_analytics_is_only_registered_for_current_bound_session(self):
        ident = "b" * 48
        session = SimpleNamespace(id=ident, owner="owner", chat_id=self.chat, _require_live=Mock(), close=Mock(),
                                  status=lambda: {"active": True, "session_id": ident, "chat_id": self.chat})
        self.bridge._analytics = session
        observations = []
        finished = threading.Event()
        async def respond(account, model, prompt, delta, **kwargs):
            names = {row.get("name") for row in kwargs["options"]["_extra_tools"]}
            observations.append(names)
            if "analytics" in names:
                result = await kwargs["execute"]({"namespace": "analytics", "name": "status", "arguments": "{}"})
                self.assertEqual(result["session_id"], ident)
            delta("Inspected only the selected capability.")
        def send_async(text, options):
            # Analytics deliberately leaves the worker event loop for native
            # review. A synchronous Thread double would hold _start's RLock
            # while the review thread tries to check account identity.
            with patch("app.chat_with_tools", respond):
                result = self.bridge.send(self.chat, text, "model", options)
                deadline = time.monotonic() + 3
                while self.bridge.tasks.active("owner", self.chat) and time.monotonic() < deadline:
                    finished.wait(.01)
                self.assertFalse(self.bridge.tasks.active("owner", self.chat), "The worker did not complete")
                return result
        self.assertTrue(send_async("Compute with Python", {"analytics": ident}).get("value"))
        self.assertTrue(send_async("Just explain it", {}).get("value"))
        self.assertIn("analytics", observations[0]); self.assertNotIn("analytics", observations[1])
        wrong = self.bridge.new_chat()["value"]
        with patch("app.threading.Thread", integration.ImmediateThread):
            denied = self.bridge.send(wrong, "Use the other chat's session", "model", {"analytics": ident})
        self.assertIn("error", denied)

    def test_unselected_repository_namespace_never_dispatches(self):
        async def respond(account, model, prompt, delta, **kwargs):
            self.assertNotIn("code_projects", {row.get("name") for row in kwargs["options"]["_extra_tools"]})
            result = await kwargs["execute"]({"namespace": "code_projects", "name": "list", "arguments": "{}"})
            self.assertIn("error", result)
            delta("No repository was selected.")
        self.assertTrue(self.send("Explain the architecture", {}, respond).get("value"))


if __name__ == "__main__":
    unittest.main()
