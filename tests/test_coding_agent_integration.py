"""Real bridge repair turns retain unrelated staged composer materials."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from attachments import prepare_file
from tests import test_capability_integration as integration


class CodingAgentIntegrationTests(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown

    def test_repair_turn_neither_sends_nor_consumes_main_composer_materials(self):
        with tempfile.TemporaryDirectory() as selected_folder:
            folder = Path(selected_folder)
            self.bridge.code_workspace.enable("owner", folder, lambda _: True)
            grant = SimpleNamespace(workspace=folder)
            self.bridge.execution = SimpleNamespace(_require=lambda owner: grant,
                status=lambda: {"enabled": True, "running": False, "workspace": str(folder)},
                stage_attachments=Mock(return_value=[]), revoke=Mock(), cancel=Mock())
            attachment_path = Path(self.temp.name) / "composer.txt"
            attachment_path.write_text("PRIVATE_COMPOSER_ATTACHMENT")
            attachment = prepare_file(attachment_path)
            files = [attachment]
            workspace = {"name": "Composer folder", "files": {"notes.txt": "PRIVATE_COMPOSER_FOLDER"}, "limited": False}
            self.bridge.pending_files = files
            self.bridge.pending_workspace = workspace
            analysis = {"source_digest": "a" * 64, "head": "b" * 40,
                "failures": [{"id": "failure-one", "command": "python -m unittest", "cwd": str(folder), "exit_code": 1,
                    "output": "AssertionError: expected ready", "suggested_investigation": "Read the failing assertion"}]}
            observed = []
            async def respond(account, model, prompt, delta, **kwargs):
                options = kwargs["options"]
                observed.append(options)
                self.assertEqual(options["_turn_files"], [])
                self.assertNotIn("workspace_snapshot", options)
                self.assertNotIn("PRIVATE_COMPOSER", json.dumps(prompt) + options["personalization"])
                self.assertTrue(options["execute"])
                self.assertEqual(options["providers"], ())
                delta("The repair task is ready for source inspection.")
            with patch.object(self.bridge, "_code_failure_analysis", return_value=analysis), \
                    patch("app.chat_with_tools", respond), patch("app.threading.Thread", integration.ImmediateThread):
                result = self.bridge.run_code_repair(self.chat, "failure-one", "a" * 64, "model")
            self.assertTrue(result.get("value"), result)
            self.assertEqual(len(observed), 1)
            self.assertIs(self.bridge.pending_files, files)
            self.assertIs(self.bridge.pending_workspace, workspace)
            messages = self.bridge.store.messages("owner", self.chat)
            self.assertEqual(messages[-1]["status"], "complete")
            self.assertEqual(self.bridge.store._files(messages[0]["id"]), [])
            self.bridge.execution.stage_attachments.assert_not_called()


if __name__ == "__main__":
    unittest.main()
