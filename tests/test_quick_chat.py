"""Quick chat isolates one text turn from materials queued in the main composer."""
import inspect
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

from attachments import prepare_file
from chat import ChatError
from native_bridge import NativeAPI
from tests import test_capability_integration as integration


class QuickChatTests(unittest.TestCase):
    setUp = integration.CapabilityIntegrationTests.setUp
    tearDown = integration.CapabilityIntegrationTests.tearDown

    def queue_materials(self):
        path = Path(self.temp.name) / "main-notes.txt"
        path.write_text("PRIVATE_MAIN_ATTACHMENT", encoding="utf-8")
        attachment = prepare_file(path)
        attachment["artifact_review_chat_id"] = self.chat
        files = [attachment]
        workspace = {"name":"Main folder", "files":{"notes.txt":"PRIVATE_MAIN_WORKSPACE"}, "limited":False}
        self.bridge.pending_files = files
        self.bridge.pending_workspace = workspace
        return files, workspace

    def test_quick_turn_omits_materials_and_next_normal_send_still_consumes_them(self):
        files, workspace = self.queue_materials()
        self.bridge.store.save_project("owner", "Main project", "PRIVATE_MAIN_PROJECT")
        self.bridge.store.set_project("owner", self.chat, "Main project")
        seen = []

        async def respond(account, model, prompt, delta, **kwargs):
            options = kwargs["options"]
            seen.append((prompt, options))
            if len(seen) == 1:
                self.assertNotIn("PRIVATE_MAIN", json.dumps(prompt) + options["personalization"])
                self.assertEqual(options["_turn_files"], [])
                self.assertNotIn("workspace_snapshot", options)
                self.assertEqual(options["providers"], ())
                self.assertEqual(options["datasets"], [])
                for option in ("execute", "browser", "desktop", "images", "web", "speak", "auto_continue"):
                    self.assertFalse(options.get(option))
                self.assertEqual((options["mode"], options["effort"]), ("chat", "auto"))
                result = await kwargs["execute"]({"namespace":"workspace", "name":"read_file",
                    "arguments":json.dumps({"path":"notes.txt", "start":1, "end":1})})
                self.assertIn("error", result)
            else:
                self.assertIn("PRIVATE_MAIN_ATTACHMENT", json.dumps(prompt))
                self.assertIn("PRIVATE_MAIN_PROJECT", options["personalization"])
                self.assertEqual(options["_turn_files"], files)
                self.assertIs(options["workspace_snapshot"], workspace)
            delta("Done.")

        with patch("app.chat_with_tools", respond), patch("app.threading.Thread", integration.ImmediateThread):
            result = self.bridge.quick_chat("Explain the result", "model")
            self.assertIn("value", result, result)
            quick_id = result["value"]
            self.assertNotEqual(quick_id, self.chat)
            self.assertEqual(self.bridge.store._require("owner", quick_id)["project"], "")
            quick_messages = self.bridge.store.messages("owner", quick_id)
            self.assertEqual(quick_messages[-1]["status"], "complete", self.bridge.tasks.view("owner", quick_id))
            self.assertEqual(self.bridge.store._files(quick_messages[0]["id"]), [])
            self.assertIs(self.bridge.pending_files, files)
            self.assertIs(self.bridge.pending_workspace, workspace)
            self.assertTrue(self.bridge.send(self.chat, "Review my queued materials", "model", {})["value"])
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.bridge.pending_files, [])
        self.assertIsNone(self.bridge.pending_workspace)
        main_messages = self.bridge.store.messages("owner", self.chat)
        self.assertEqual(main_messages[-1]["status"], "complete", self.bridge.tasks.view("owner", self.chat))
        self.assertEqual(self.bridge.store._files(main_messages[0]["id"])[0]["name"], "main-notes.txt")

    def test_native_entry_validates_account_model_text_and_has_no_option_override(self):
        files, workspace = self.queue_materials()
        before = self.bridge.store.list("owner")
        for text, model in (("", "model"), (None, "model"), ("x" * 16001, "model"), ("Hello", "unknown")):
            with self.subTest(text_type=type(text).__name__, model=model):
                self.assertIn("error", self.bridge.quick_chat(text, model))
                self.assertEqual(self.bridge.store.list("owner"), before)
        self.bridge.owner = None
        try:
            self.assertIn("Continue with ChatGPT", self.bridge.quick_chat("Hello", "model")["error"])
        finally:
            self.bridge.owner = "owner"
        self.bridge.busy = True
        self.assertIn("error", self.bridge.quick_chat("Hello", "model"))
        self.bridge.busy = False
        native = NativeAPI(self.bridge)
        self.assertEqual(list(inspect.signature(native.quick_chat).parameters), ["text", "model"])
        self.assertFalse(hasattr(native, "_start"))
        with self.assertRaises(TypeError):
            native.quick_chat("Hello", "model", {"execute":True})
        self.assertIn("error", self.bridge.send(self.chat, "Hello", "model", {"_turn_materials":([], None)}))
        self.assertEqual(self.bridge.store.list("owner"), before)
        self.assertIs(self.bridge.pending_files, files)
        self.assertIs(self.bridge.pending_workspace, workspace)

    def test_setup_and_worker_start_failures_preserve_main_materials(self):
        files, workspace = self.queue_materials()
        failures = (
            patch.object(self.bridge.store, "personalization", side_effect=ChatError("Index unavailable")),
            patch("app.threading.Thread.start", side_effect=RuntimeError("Thread unavailable")),
        )
        for failure in failures:
            before = {row["id"] for row in self.bridge.store.list("owner")}
            with failure:
                self.assertIn("error", self.bridge.quick_chat("Explain this", "model"))
            created = [row["id"] for row in self.bridge.store.list("owner") if row["id"] not in before]
            self.assertEqual(len(created), 1)
            messages = self.bridge.store.messages("owner", created[0])
            self.assertEqual(self.bridge.store._files(messages[0]["id"]), [])
            self.assertEqual(messages[-1]["status"], "failed")
            self.assertIs(self.bridge.pending_files, files)
            self.assertIs(self.bridge.pending_workspace, workspace)
            self.assertFalse(self.bridge.tasks.active())
            self.assertFalse(self.bridge.busy)

    def test_cancelling_queued_quick_task_preserves_composer_and_other_task(self):
        files, workspace = self.queue_materials()
        main_task = self.bridge.tasks.start("owner", self.chat, {"execute":True})
        self.bridge.busy = True
        queued = []

        class QueuedThread:
            def __init__(self, target, args=(), **kwargs):
                self.target, self.args = target, args
            def start(self):
                queued.append(self)

        responder = AsyncMock()
        with patch("app.threading.Thread", QueuedThread), patch("app.chat_with_tools", responder):
            result = self.bridge.quick_chat("Explain this", "model")
            quick_id = result["value"]
            self.assertEqual(len(queued), 1)
            self.assertTrue(self.bridge.stop(quick_id)["value"])
            queued[0].target(*queued[0].args)
        responder.assert_not_awaited()
        self.assertEqual(self.bridge.store.messages("owner", quick_id)[-1]["status"], "stopped")
        self.assertIs(self.bridge.pending_files, files)
        self.assertIs(self.bridge.pending_workspace, workspace)
        self.assertEqual(self.bridge.tasks.active(), [main_task])
        self.assertFalse(main_task.cancelled)
        self.bridge.tasks.finish(main_task, "complete")
        self.bridge.busy = False


if __name__ == "__main__": unittest.main()
