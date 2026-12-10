"""Offline native-bridge privacy workflows; never asks for real credentials."""
import asyncio
import inspect
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app import Bridge
from connections import Connections
from native_bridge import NativeAPI, UI_METHODS
from private_chats import IDLE_SECONDS, PrivateChatError
from tests.test_capability_integration import Account, ImmediateThread, Keychain


PASSWORD = "native-only passphrase 7e12"
SECRET = "PRIVATE-BRIDGE-SOURCE-97c21"


class PrivateBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.backend = Keychain()
        with patch("app.Connections", lambda: Connections(self.backend)), \
                patch("app.MacOSKeychain", Mock), \
                patch("app.ChatGPTAccount", lambda *args, **kwargs: Account()), \
                patch("app.Speaker", lambda: SimpleNamespace(stop=Mock(return_value=True),
                    speak=Mock(return_value=True), speaking=Mock(return_value=False))):
            self.bridge = Bridge(self.folder)
        self.bridge.models = [{"slug": "model", "label": "Test model"}]
        self.bridge._window = SimpleNamespace(create_confirmation_dialog=Mock(return_value=True), evaluate_js=Mock())
        self.api = NativeAPI(self.bridge)
        self.now = 1000.0
        self.bridge._private_chats.clock = lambda: self.now

    def tearDown(self):
        self.bridge.close_capabilities()
        self.bridge.store.db.close()
        self.bridge.temporary.db.close()
        self.temp.cleanup()

    def create(self):
        with patch("private_chat_capabilities.secret_prompt", side_effect=[PASSWORD, PASSWORD]) as prompt:
            result = self.api.new_private_chat()
        self.assertNotIn("error", result)
        self.assertEqual(prompt.call_count, 2)
        self.chat = result["value"]
        self.api.state(self.chat)
        return self.chat

    def test_all_methods_remain_discoverable_with_pywebview_argument_introspection(self):
        # pywebview uses ismethod/getfullargspec, not only inspect.signature.
        discovered = {name: inspect.getfullargspec(method).args[1:]
                      for name, method in inspect.getmembers(self.api)
                      if not name.startswith("_") and inspect.ismethod(method)}
        self.assertEqual(set(discovered), UI_METHODS)
        for name in UI_METHODS:
            expected = inspect.getfullargspec(getattr(self.bridge, name))
            actual = inspect.getfullargspec(getattr(self.api, name))
            self.assertEqual(discovered[name], expected.args[1:], name)
            self.assertEqual(actual.defaults, expected.defaults, name)
            self.assertEqual(actual.kwonlyargs, expected.kwonlyargs, name)
        self.assertEqual(discovered["send"], ["chat_id", "text", "model", "options"])
        self.assertEqual(discovered["unlock_private_chats"], [])
        self.assertEqual(self.api.calculate("2+2"), self.bridge.calculate("2+2"))

    def test_native_authentication_no_webview_secret_and_restart_starts_locked(self):
        chat = self.create()
        state = self.api.state(chat)
        self.assertTrue(state["private_chat"])
        self.assertEqual(state["chats"], [])
        self.assertEqual(state["private_chats"][0]["id"], chat)
        self.assertNotIn(PASSWORD, json.dumps(state))
        self.assertEqual(str(inspect.signature(self.api.unlock_private_chats)), "()")
        self.assertEqual(str(inspect.signature(self.api.new_private_chat)), "()")
        if sys.platform != "darwin":
            self.assertFalse(state["privacy"]["native_relock"])
            self.assertIn("unavailable", state["privacy"]["native_relock_note"])
            self.assertIn("unavailable", state["privacy"]["lock_note"])
        self.api.lock_private_chats()
        locked = self.api.state(chat)
        self.assertFalse(locked["current_valid"])
        self.assertEqual(locked["private_chats"], [])
        self.assertTrue(locked["privacy"]["configured"])
        self.assertFalse(locked["privacy"]["unlocked"])
        from private_chats import PrivateChats
        restarted = PrivateChats(self.folder)
        self.assertFalse(restarted.status("owner")["unlocked"])
        self.assertTrue(restarted.status("owner")["configured"])

    def test_cancel_and_mismatch_never_create_or_unlock_vault(self):
        with patch("private_chat_capabilities.secret_prompt", return_value=None):
            self.assertFalse(self.api.new_private_chat()["value"])
        self.assertFalse(self.bridge._private_chats.configured("owner"))
        with patch("private_chat_capabilities.secret_prompt", side_effect=[PASSWORD, PASSWORD + "different"]):
            self.assertIn("did not match", self.api.new_private_chat()["error"])
        self.assertFalse(self.bridge._private_chats.configured("owner"))

    def test_private_response_and_adversarial_tools_cannot_write_shared_stores(self):
        self.bridge.store.save_settings("owner", {**self.bridge.store.settings("owner"), "instructions": "MAIN-INSTRUCTIONS-ONLY",
            "memory": "MAIN-MEMORY-ONLY", "auto_memory": True})
        chat = self.create()
        blocked = [
            ("memory", "propose"), ("knowledge", "search"), ("images", "generate"),
            ("artifacts", "inspect_export"), ("execution", "run"), ("code_projects", "run"),
            ("analytics", "run"), ("extensions", "call"), ("connected_gmail", "search"),
            ("live_info", "stock_quote"), ("unknown_future_tool", "save"),
        ]
        observed = []
        async def respond(account, model, prompt, delta, **kwargs):
            options = kwargs["options"]
            self.assertTrue(options["_private_chat"])
            self.assertIn(SECRET, json.dumps(prompt))
            self.assertNotIn("MAIN-INSTRUCTIONS-ONLY", options["personalization"])
            self.assertNotIn("MAIN-MEMORY-ONLY", options["personalization"])
            tools = {row["name"] for row in options["_extra_tools"]}
            self.assertFalse(tools & {"artifacts", "memory", "knowledge", "images", "execution", "analytics"})
            for namespace, name in blocked:
                result = await kwargs["execute"]({"namespace": namespace, "name": name,
                    "arguments": json.dumps({"text": SECRET})})
                self.assertIn("error", result, namespace)
            numeric = await kwargs["execute"]({"namespace": "april", "name": "calculate", "arguments": '{"expression":"3+4"}'})
            self.assertEqual(numeric["value"], 7)
            options["_on_tool_result"]({"namespace": "april", "name": "calculate"}, numeric)
            observed.append(options["mode"])
            delta(SECRET + " answer")
        with patch("app.chat_with_tools", respond), patch("app.threading.Thread", ImmediateThread):
            result = self.api.send(chat, "Implement a Python function for " + SECRET, "model", {"auto_route": True})
        self.assertTrue(result["value"])
        self.assertEqual(observed, ["chat"])
        private = self.bridge._chat_store("owner", chat)
        self.assertEqual(private.messages("owner", chat)[-1]["status"], "complete")
        self.assertEqual(len(private.private_ledger.detail("owner", chat)["runs"]), 1)
        self.assertNotIn(SECRET.encode(), self.bridge.store.db.serialize())
        self.assertEqual(self.bridge.store.list("owner", SECRET), [])
        self.assertEqual(self.bridge.store.library_search("owner", SECRET), [])
        self.assertEqual(self.bridge.store.db.execute("SELECT count(*) FROM completion_notifications").fetchone()[0], 0)

    def test_private_api_default_denies_durable_shared_actions_and_modes(self):
        chat = self.create()
        self.assertIn("error", self.api.add_reminder(SECRET, "2030-01-01T10:00:00"))
        self.assertIn("error", self.api.export_project("Public"))
        self.assertIn("error", self.api.prepare_external_action({"text": SECRET}, chat))
        self.assertIn("error", self.api.start_voice(chat, "model", {}))
        for options in ({"execute": True}, {"images": True}, {"mode": "work"}, {"mode": "code"},
                        {"speak": True}, {"auto_continue": True}, {"study": True}):
            self.assertIn("error", self.api.send(chat, SECRET, "model", options))
        self.assertEqual(self.bridge._private_store("owner", chat).messages("owner", chat), [])
        self.assertNotIn(SECRET.encode(), self.bridge.store.db.serialize())

    def test_lock_cancels_active_request_clears_attachments_and_revokes_stale_apis(self):
        chat = self.create()
        private = self.bridge._private_store("owner", chat)
        mid, _, _ = private.begin_turn("owner", chat, SECRET)
        private.save("owner", chat, mid, SECRET + " partial", "streaming")
        task = self.bridge.tasks.start("owner", chat, {})
        task.activity = SECRET
        task.loop, task.task = Mock(), SimpleNamespace(cancel=Mock())
        self.bridge.pending_files = [{"name": SECRET, "size": 3, "part": {"type": "input_text", "text": SECRET}}]
        self.bridge._message_render_cache.render("owner", chat, {"id": mid, "body": SECRET, "status": "complete"}, lambda s: s)
        self.assertTrue(self.api.lock_private_chats()["value"])
        self.assertTrue(task.cancelled)
        task.loop.call_soon_threadsafe.assert_called_once_with(task.task.cancel)
        self.assertEqual(self.bridge.pending_files, [])
        self.bridge._window.evaluate_js.assert_called()
        state = self.api.state(chat)
        self.assertNotIn(SECRET, json.dumps(state))
        self.assertEqual(state["running_tasks"], [])
        self.assertIn("error", self.api.rename_chat(chat, SECRET))
        self.assertIn("error", self.api.get_document(chat, "stale-document"))
        self.assertIn("error", self.api.export_file({"format": "txt", "title": SECRET, "body": SECRET}, chat, mid))
        with self.assertRaises(PrivateChatError):
            private.messages("owner", chat)
        self.bridge.tasks.finish(task, "stopped")
        with patch("private_chat_capabilities.secret_prompt", return_value=PASSWORD):
            self.assertTrue(self.api.unlock_private_chats()["value"])
        self.assertEqual(self.api.state(chat)["messages"][-1]["body"], SECRET + " partial")

    def test_expiry_and_native_revoke_cannot_be_extended_by_polling(self):
        chat = self.create()
        self.now += IDLE_SECONDS - 1
        self.assertTrue(self.api.state(chat)["privacy"]["unlocked"])
        self.now += 2
        self.assertFalse(self.api.private_chat_activity()["value"])
        self.assertFalse(self.api.state(chat)["privacy"]["unlocked"])
        with patch("private_chat_capabilities.secret_prompt", return_value=PASSWORD):
            self.api.unlock_private_chats()
        private = self.bridge._private_store("owner", chat)
        self.bridge._private_chats.invalidate()
        with self.assertRaises(PrivateChatError):
            private.messages("owner", chat)
        self.bridge._request_private_lock("screen locked")
        self.assertFalse(self.api.state(chat)["current_valid"])

    def test_account_switch_and_export_dialog_expiry_fail_closed(self):
        chat = self.create()
        private = self.bridge._private_store("owner", chat)
        mid, _, _ = private.begin_turn("owner", chat, SECRET)
        private.save("owner", chat, mid, SECRET, "complete")
        target = self.folder / "should-not-export.txt"
        def expires(*args, **kwargs):
            self.now += IDLE_SECONDS + 1
            return (str(target),)
        self.bridge._window.create_file_dialog = Mock(side_effect=expires)
        with patch.dict(sys.modules, {"webview": SimpleNamespace(FileDialog=SimpleNamespace(SAVE=1))}), patch("app.write_selected") as write:
            result = self.api.export_file({"format": "txt", "title": "Private export", "body": SECRET}, chat, mid)
            write.assert_not_called()
        self.bridge._window.create_file_dialog.assert_called_once()
        self.assertRegex(result.get("error", ""), "(?i)(locked|unlock|expired)")
        self.assertFalse(target.exists())
        self.bridge.owner = "other-owner"
        self.assertFalse(self.api.state(chat)["current_valid"])
        self.assertIn("error", self.api.rename_chat(chat, "new"))
        self.assertEqual(self.api.state(chat)["private_chats"], [])

    def test_omitted_export_chat_id_still_checks_private_lease_before_write(self):
        self.create()
        target = self.folder / "omitted-source.txt"
        def revoke(*args, **kwargs):
            self.bridge._private_chats.invalidate()
            return (str(target),)
        self.bridge._window.create_file_dialog = Mock(side_effect=revoke)
        with patch.dict(sys.modules, {"webview": SimpleNamespace(FileDialog=SimpleNamespace(SAVE=1))}), patch("app.write_selected") as write:
            result = self.api.export_file({"format": "txt", "title": "Private export", "body": SECRET})
            write.assert_not_called()
        self.bridge._window.create_file_dialog.assert_called_once()
        self.assertRegex(result.get("error", ""), "(?i)(locked|unlock|expired)")
        self.assertFalse(target.exists())

    def test_private_view_cannot_target_a_regular_store(self):
        regular = self.bridge.store.create("owner")
        self.create()
        with patch("app.write_selected") as write, patch("app.threading.Thread") as thread:
            self.assertIn("error", self.api.export_file({"format": "txt", "title": "Private export", "body": SECRET}, regular))
            self.assertIn("error", self.api.send(regular, SECRET, "model", {}))
            write.assert_not_called()
            thread.assert_not_called()
        self.assertEqual(self.bridge.store.messages("owner", regular), [])

    def test_export_rechecks_active_private_lease_independently_of_regular_source(self):
        regular = self.bridge.store.create("owner")
        self.create()
        def revoke(*args, **kwargs):
            self.bridge._private_chats.invalidate()
            return (str(self.folder / "regular-source.txt"),)
        self.bridge._window.create_file_dialog = Mock(side_effect=revoke)
        with patch.dict(sys.modules, {"webview": SimpleNamespace(FileDialog=SimpleNamespace(SAVE=1))}), patch("app.write_selected") as write:
            result = self.bridge.export_file({"format": "txt", "title": "Private export", "body": SECRET}, regular)
            write.assert_not_called()
        self.bridge._window.create_file_dialog.assert_called_once()
        self.assertRegex(result.get("error", ""), "(?i)(locked|unlock|expired)")


if __name__ == "__main__":
    unittest.main()
