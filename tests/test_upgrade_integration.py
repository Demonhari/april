"""Regression checks across account changes, temporary work and history failure."""
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from chat import ChatError
from generation import generation_options
from storage_vault import VaultError
import test_capability_integration as capability_fixtures


class UpgradeIntegrationTests(unittest.TestCase):
    setUp = capability_fixtures.CapabilityIntegrationTests.setUp
    tearDown = capability_fixtures.CapabilityIntegrationTests.tearDown
    send = capability_fixtures.CapabilityIntegrationTests.send

    def test_runtime_checkpoint_does_not_replace_the_editors_selected_folder(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            editor, runtime = folder / "editor", folder / "runtime"
            editor.mkdir(); runtime.mkdir()
            (editor / "editing.txt").write_text("editor contents")
            (runtime / "main.py").write_text("before runtime")
            self.bridge.code_workspace.enable("owner", editor, lambda _: True)
            self.bridge.execution = SimpleNamespace(_require=lambda owner: SimpleNamespace(workspace=runtime), revoke=Mock(), cancel=Mock())
            checkpoint = self.bridge._code_checkpoint("owner", "Before runtime")
            self.assertEqual(self.bridge.code_workspace.folder, editor)
            (runtime / "main.py").write_text("after runtime")
            self.bridge._seal_code_checkpoint("owner", checkpoint["id"])
            self.assertEqual(self.bridge.code_workspace.folder, editor)
            row = self.bridge.store.db.execute("SELECT folder,after_json FROM code_checkpoints WHERE id=?", (checkpoint["id"],)).fetchone()
            self.assertEqual(row["folder"], str(runtime))
            self.assertIn("main.py", json.loads(row["after_json"]))
            self.assertFalse(self.bridge._runtime_checkpoints)

    def test_temporary_execution_never_creates_a_durable_checkpoint(self):
        self.chat = self.bridge.new_chat(True)["value"]
        self.bridge.execution = SimpleNamespace(status=lambda: {"enabled": True, "running": False},
            stage_attachments=lambda owner, files: [], run=AsyncMock(return_value={"status":"completed","text":"Done"}),
            revoke=Mock(), cancel=Mock())
        async def responder(account, model, prompt, delta, **kwargs):
            result = await kwargs["execute"]({"namespace":"execution","name":"run","arguments":'{"task":"Inspect the selected project"}'})
            self.assertEqual(result["status"], "completed")
            delta("Inspected the project.")
        with patch.object(self.bridge, "_code_checkpoint") as checkpoint:
            self.assertTrue(self.send("Inspect", {"execute":True,"mode":"code"}, responder)["value"])
            checkpoint.assert_not_called()
        self.assertTrue(self.bridge.execution.run.call_args.kwargs["ephemeral"])
        self.assertEqual(self.bridge.store.db.execute("SELECT count(*) FROM work_runs WHERE chat_id=?", (self.chat,)).fetchone()[0], 0)
        self.assertEqual(self.bridge.temporary.db.execute("SELECT count(*) FROM work_runs WHERE chat_id=?", (self.chat,)).fetchone()[0], 1)

    def test_explicit_and_automatic_read_aloud_apply_saved_preferences(self):
        self.bridge._speaker.configure = Mock()
        preferences = {"voice":"", "rate":205, "volume":.6, "silence_seconds":1.2, "initial_timeout":15, "locale":"en-IN"}
        with self.bridge.store.db:
            self.bridge.store.db.execute("INSERT INTO voice_preferences VALUES(?,?)", ("owner",json.dumps(preferences)))
        self.assertTrue(self.bridge.speak_text("Read this")["value"])
        self.bridge._speaker.configure.assert_called_with("",205,.6)
        predicate = self.bridge._speaker.speak.call_args.kwargs["can_start"]
        self.assertTrue(predicate())
        self.bridge.owner = "another"
        self.assertFalse(predicate())
        self.bridge.owner = "owner"
        self.bridge._voice_preference_cache = None
        async def responder(account, model, prompt, delta, **kwargs): delta("Spoken answer")
        self.send("Answer", {"speak":True}, responder)
        self.assertEqual(self.bridge._speaker.speak.call_args.args[0], "Spoken answer")
        self.assertEqual(self.bridge._speaker.configure.call_count,2)

    def test_poisoned_vault_state_shows_recovery_without_reading_records_or_scheduling(self):
        database = self.bridge.store.db
        self.bridge.store.db = SimpleNamespace(_vault_poisoned=True)
        try:
            with patch("background.tick") as scheduled, patch.object(self.bridge,"_tick_auto_sync") as sync, patch.object(self.bridge.store,"list") as listing:
                value = self.bridge.state(self.chat)
            self.assertTrue(value["connected"])
            self.assertEqual(value["email"], "owner@example.test")
            self.assertEqual(value["capabilities"]["account_scope"], hashlib.sha256(b"owner").hexdigest())
            self.assertTrue(value["storage_paused"])
            self.assertTrue(value["capabilities"]["vault"]["paused"])
            self.assertIn("Reopen APRIL", value["error"])
            self.assertEqual(value["chats"],[])
            self.assertEqual(value["messages"],[])
            self.assertEqual(value["models"],[])
            scheduled.assert_not_called(); sync.assert_not_called(); listing.assert_not_called()
        finally:
            self.bridge.store.db = database

    def test_vault_read_failure_is_reported_as_paused_instead_of_disconnect(self):
        with patch("background.tick"), patch.object(self.bridge.store,"list",side_effect=VaultError("History is paused. Reopen APRIL.")):
            value = self.bridge.state(self.chat)
        self.assertTrue(value["connected"])
        self.assertTrue(value["storage_paused"])
        self.assertIn("Reopen APRIL", value["error"])

    def test_identity_reset_revokes_desktop_and_drops_pending_app_selection(self):
        desktop = SimpleNamespace(close=Mock())
        self.bridge.desktop = desktop
        self.bridge._desktop_candidates = {"old-app":{"pid":1}}
        self.bridge._identity()
        desktop.close.assert_called_once()
        self.assertIsNone(self.bridge.desktop)
        self.assertEqual(self.bridge._desktop_candidates,{})

    def test_desktop_flag_and_instruction_limit_are_validated(self):
        with self.assertRaises(ChatError): generation_options({"desktop":1})
        with self.assertRaises(ChatError): generation_options({"skills":["skill"+str(index) for index in range(7)]})
        self.assertEqual(len(generation_options({"skills":["skill"+str(index) for index in range(6)]})["skills"]),6)


if __name__ == "__main__":
    unittest.main()
