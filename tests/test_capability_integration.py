"""Offline desktop bridge checks: selection, execution evidence and reviewed writes."""
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from app import Bridge
from chat import ChatError
from connections import Connections, ConnectionError


class Keychain:
    def __init__(self):
        self.data = {}

    def get_password(self, service, key):
        return self.data.get((service, key))

    def set_password(self, service, key, value):
        self.data[service, key] = value

    def delete_password(self, service, key):
        self.data.pop((service, key), None)


class Account:
    def read(self):
        return {"subject": "owner", "email": "owner@example.test"}

    def status(self):
        return {"plan_usage_enabled": True}

    async def access_token(self):
        return "test-plan-token"


class ImmediateThread:
    def __init__(self, target, args=(), **kwargs):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class CapabilityIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.backend = Keychain()
        with patch("app.Connections", lambda: Connections(self.backend)), \
                patch("app.MacOSKeychain", Mock), \
                patch("app.ChatGPTAccount", lambda *args, **kwargs: Account()), \
                patch("app.Speaker", lambda: SimpleNamespace(stop=Mock(return_value=True),
                       speak=Mock(return_value=True), speaking=Mock(return_value=False))):
            self.bridge = Bridge(Path(self.temp.name))
        self.bridge.models = [{"slug": "model"}]
        self.bridge._window = SimpleNamespace(create_confirmation_dialog=Mock(return_value=True))
        self.chat = self.bridge.new_chat()["value"]

    def tearDown(self):
        self.bridge.close_capabilities()
        self.bridge.store.db.close()
        self.bridge.temporary.db.close()
        self.temp.cleanup()

    def send(self, text, options, responder):
        with patch("app.chat_with_tools", responder), patch("app.threading.Thread", ImmediateThread):
            return self.bridge.send(self.chat, text, "model", options)

    def test_reminder_shows_the_exact_proposal_and_rechecks_expiry_after_review(self):
        from datetime import datetime

        confirm = self.bridge._window.create_confirmation_dialog
        now = datetime.fromisoformat("2026-12-22T13:00:00+00:00").timestamp()
        args = ("Review the Cedar brief", "2026-12-23T09:00:00+05:30")
        with patch("workspace.time.time", return_value=now) as clock:
            self.assertIn("error", self.bridge.add_reminder(args[0], "2026-12-09T09:00:00+05:30"))
            self.assertIn("error", self.bridge.add_reminder(args[0], "2026-12-23T09:00:00"))
            confirm.assert_not_called()
            confirm.return_value = False
            self.assertEqual(self.bridge.add_reminder(*args), {"value": False})
            message = confirm.call_args.args[1]
            for text in (args[0], "One time", "2026-12-23 09:00:00+05:30", "03:30:00 UTC", "on this Mac"):
                self.assertIn(text, message)
            self.assertEqual(self.bridge.store.reminders("owner"), [])

            def approve_late(*_):
                clock.return_value = now + 86400
                return True

            confirm.side_effect = approve_late
            self.assertIn("error", self.bridge.add_reminder(*args))
            self.assertEqual(self.bridge.store.reminders("owner"), [])

    def test_encrypted_bridge_pause_is_durable_resumable_and_allows_a_later_send(self):
        import storage_vault as vault
        from work_continuation import tool_budget

        keys = {}
        credentials = SimpleNamespace(get=keys.get, set=keys.__setitem__)
        path = Path(self.temp.name) / "chats.sqlite3"
        vault.enable(self.bridge.store, path, credentials)
        partial = "Partial calculation before the tool budget boundary."

        async def exhausted_round(token, model, context, delta, *args):
            delta(partial)
            calls = [{"type": "function_call", "namespace": "april", "name": "calculate",
                      "arguments": json.dumps({"expression": str(index)}), "call_id": "budget-" + str(index)}
                     for index in range(tool_budget("work")["call_limit"] + 1)]
            return calls, len(partial)

        # Keep the real chat_with_tools budget, pause callback and Bridge worker
        # finalization; only the provider response and thread scheduling are fake.
        with patch("chat._stream_round", exhausted_round), patch("app.threading.Thread", ImmediateThread):
            result = self.bridge.send(self.chat, "Calculate these values", "model", {"mode": "work"})
        self.assertEqual(result, {"value": True})
        self.assertFalse(self.bridge.busy)
        self.assertEqual(self.bridge.error, "")
        paused = self.bridge.store.messages("owner", self.chat)[-1]
        self.assertEqual(paused["status"], "paused")
        self.assertIn(partial, paused["body"])
        self.assertTrue(self.bridge.ledger.resume_plan("owner", self.chat)["can_continue"])
        persisted = sqlite3.connect(":memory:")
        try:
            persisted.deserialize(vault._decrypt(vault.vault_path(path).read_bytes(), self.bridge.store.db._vault_key))
            row = persisted.execute("SELECT body,status FROM messages WHERE id=?", (paused["id"],)).fetchone()
            self.assertEqual(row, (paused["body"], "paused"))
        finally:
            persisted.close()

        contexts = []
        async def completed_round(token, model, context, delta, *args):
            contexts.append(context)
            delta("Completed continuation")
            return [], len("Completed continuation")

        with patch("chat._stream_round", completed_round), patch("app.threading.Thread", ImmediateThread):
            self.assertEqual(self.bridge.resume_work(self.chat, "model"), {"value": True})
            self.assertEqual(self.bridge.send(self.chat, "A new request", "model", {}), {"value": True})
        self.assertFalse(self.bridge.busy)
        self.assertEqual(self.bridge.error, "")
        answers = [row for row in self.bridge.store.messages("owner", self.chat) if row["role"] == "assistant"]
        self.assertEqual([row["status"] for row in answers], ["paused", "complete", "complete"])
        for context in contexts:
            completed_context = [row.get("content") for row in context if row.get("role") == "assistant"]
            self.assertNotIn(partial, json.dumps(completed_context))

    def test_selected_repair_reuses_thread_and_stops_when_the_same_source_fails_again(self):
        import subprocess, shutil
        if not shutil.which("git"):
            self.skipTest("Requires local Git")
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root).resolve()
            (folder / "app.py").write_text("pass\n")
            for command in (["init","-b","main"], ["add","app.py"],
                            ["-c","user.name=Test","-c","user.email=test@example.invalid","commit","-m","base"]):
                subprocess.run(["git",*command],cwd=folder,check=True,capture_output=True)
            grant = SimpleNamespace(workspace=folder)
            calls, outputs = [], []
            async def run(owner, model, prompt, token, delta, event, approve, **kwargs):
                calls.append((kwargs["thread_id"], prompt))
                item={"id":"check","type":"commandExecution","command":"python -m unittest","cwd":str(folder)}
                event({"kind":"tool","phase":"started","item":item})
                event({"kind":"tool","phase":"completed","item":{**item,"status":"failed","exitCode":1,
                    "aggregatedOutput":"untrusted failure text"}})
                return {"thread_id":"thread_test","status":"completed","text":"Verification failed."}
            self.bridge.execution=SimpleNamespace(status=lambda:{"enabled":True,"running":False,"workspace":str(folder)},
                _require=lambda owner:grant,stage_attachments=lambda *_:[],run=run,revoke=Mock(),cancel=Mock())
            async def respond(account, model, prompt, delta, **kwargs):
                result=await kwargs["execute"]({"namespace":"execution","name":"run",
                    "arguments":json.dumps({"task":"Repair the test failure"})})
                outputs.append(result)
                delta("Unable to verify")
            self.send("Fix this", {"mode":"code","execute":True,"repair_attempts":2},respond)
            self.assertEqual(len(calls),2,outputs)
            self.assertEqual(calls[1][0],"thread_test")
            self.assertIn("Repair pass 1",calls[1][1])
            self.assertNotIn("untrusted failure text",calls[1][1])
            self.assertEqual(outputs[0]["text"],"Verification failed.")

    def test_execution_selection_effort_thread_and_saved_evidence(self):
        observed = []

        async def run(owner, model, prompt, token, delta, event, approve, **kwargs):
            self.assertEqual((owner, model, token), ("owner", "model", "test-plan-token"))
            self.assertIsNone(kwargs["effort"])
            self.assertFalse(kwargs["ephemeral"])
            observed.append(kwargs["thread_id"])
            event({"kind": "thread", "thread_id": "thread_test"})
            event({"kind": "tool", "command": "python -m unittest", "exit_code": 0})
            return {"thread_id": "thread_test", "status": "completed", "text": "Tests passed."}

        self.bridge.execution = SimpleNamespace(status=lambda: {"enabled": True, "running": False},
            stage_attachments=lambda owner, files: [], run=run, revoke=Mock(), cancel=Mock())

        async def respond(account, model, prompt, delta, **kwargs):
            opts = kwargs["options"]
            self.assertIn("execution", {tool["name"] for tool in opts["_extra_tools"]})
            result = await kwargs["execute"]({"namespace": "execution", "name": "run",
                "arguments": json.dumps({"task": "Fix and test the selected project"})})
            self.assertEqual(result["status"], "completed")
            opts["_on_tool_result"]({"namespace": "execution", "name": "run"}, result)
            delta("Implemented the change; tests passed in the selected workspace.")

        for text in ("Fix it", "Continue"):
            self.assertTrue(self.send(text, {"mode": "code", "execute": True, "effort": "auto"}, respond)["value"])
        self.assertEqual(observed, [None, "thread_test"])
        details = self.bridge.work_details(self.chat)["value"]
        self.assertEqual(details["runs"][0]["status"], "awaiting_review")
        self.assertTrue(any(step["kind"] == "execution" for step in details["runs"][0]["steps"]))
        self.assertFalse(self.bridge.busy)
        self.assertEqual(self.bridge.store.messages("owner", self.chat)[-1]["status"], "complete")

    def test_unselected_capability_and_injected_options_are_rejected(self):
        run = AsyncMock()
        self.bridge.execution.run = run

        async def respond(account, model, prompt, delta, **kwargs):
            result = await kwargs["execute"]({"namespace": "execution", "name": "run",
                "arguments": '{"task":"run a command"}'})
            self.assertIn("not enabled", result["error"])
            delta("Local work needs to be enabled for this turn.")

        self.send("Hi", {}, respond)
        run.assert_not_awaited()
        count = len(self.bridge.store.messages("owner", self.chat))
        result = self.bridge.send(self.chat, "Hi", "model", {"_extra_tools": ["injected"]})
        self.assertIn("error", result)
        self.assertEqual(len(self.bridge.store.messages("owner", self.chat)), count)
        self.assertFalse(self.bridge.busy)

    def test_reviewed_action_is_one_use_and_receipt_is_reused_in_context(self):
        self.bridge.connections.set("owner", "github", {"token": "github_pat_test", "allow_reviewed_writes": True})
        self.bridge.write_state["github"] = True
        spec = {"provider": "github", "action": "comment_issue", "arguments": {
            "repository": "owner/repo", "number": 7, "body": "Approved update"}}
        ident = self.bridge.prepare_external_action(spec, self.chat)["value"]["id"]
        invoke = AsyncMock(return_value={"provider": "github", "operation": "comment_issue",
            "verified": True, "url": "https://github.com/owner/repo/issues/7#issuecomment-1"})
        with patch("app.execute_action", invoke):
            self.assertIn("value", self.bridge.approve_external_action(ident))
            self.assertIn("error", self.bridge.approve_external_action(ident))
        invoke.assert_awaited_once()
        receipt = self.bridge.work_details(self.chat)["value"]["receipts"][0]
        self.assertEqual(receipt["status"], "succeeded")
        context = self.bridge.ledger.context("owner", self.chat)
        self.assertIn("Do not repeat successful writes", context)
        self.assertIn("issuecomment-1", context)
        self.assertNotIn("github_pat_test", context)

    def test_uncertain_external_action_and_temporary_scope(self):
        self.bridge.connections.set("owner", "github", {"token": "github_pat_test", "allow_reviewed_writes": True})
        self.bridge.write_state["github"] = True
        spec = {"provider": "github", "action": "comment_issue", "arguments": {
            "repository": "owner/repo", "number": 7, "body": "Approved update"}}
        temp_chat = self.bridge.new_chat(True)["value"]
        self.assertIn("error", self.bridge.prepare_external_action(spec, temp_chat))
        ident = self.bridge.prepare_external_action(spec, self.chat)["value"]["id"]
        with patch("app.execute_action", AsyncMock(side_effect=ConnectionError("Outcome unavailable"))):
            self.assertIn("error", self.bridge.approve_external_action(ident))
        receipt = self.bridge.work_details(self.chat)["value"]["receipts"][0]
        self.assertEqual(receipt["status"], "uncertain")

    def test_polling_caches_sync_and_survives_unavailable_folder(self):
        status = Mock(return_value={"available_projects": ["Project"], "snapshots": 1})
        self.bridge._sync_session = SimpleNamespace(status=status)
        with patch("background.tick"):
            first = self.bridge.state(self.chat)
            second = self.bridge.state(self.chat)
        status.assert_called_once()
        self.assertEqual(first["capabilities"]["sync"], second["capabilities"]["sync"])
        self.bridge._capability_cache.clear()
        status.side_effect = OSError("folder disconnected")
        with patch("background.tick"):
            state = self.bridge.state(self.chat)
        self.assertIn("error", state["capabilities"]["sync"])
        self.assertTrue(state["current_valid"])

    def test_live_work_details_and_voice_stop(self):
        self.bridge.ledger.begin("owner", self.chat)
        self.bridge.busy = True
        self.assertEqual(len(self.bridge.work_details(self.chat)["value"]["runs"]), 1)
        self.bridge._voice_context = {"owner": "owner", "generation": 10}
        generation = self.bridge._voice_generation
        self.bridge.end_voice()
        self.assertIsNone(self.bridge._voice_context)
        self.assertGreater(self.bridge._voice_generation, generation)
        self.assertEqual(self.bridge._voice.status()["state"], "idle")

    def test_setup_failure_closes_message_and_run_for_retry(self):
        with patch.object(self.bridge.store, "personalization", side_effect=ChatError("Index unavailable")):
            result = self.bridge.send(self.chat, "Please investigate", "model", {})
        self.assertIn("error", result)
        self.assertEqual(self.bridge.store.messages("owner", self.chat)[-1]["status"], "failed")
        with patch("app.threading.Thread") as thread:
            thread.return_value.start.side_effect = RuntimeError("thread unavailable")
            result = self.bridge.send(self.chat, "Try again", "model", {})
        self.assertIn("error", result)
        self.assertFalse(self.bridge.busy)
        self.assertEqual(self.bridge.store.messages("owner", self.chat)[-1]["status"], "failed")
        self.assertEqual(self.bridge.work_details(self.chat)["value"]["runs"][0]["status"], "failed")

    def test_stopping_voice_during_playback_check_cannot_reopen_microphone(self):
        self.bridge._voice_context = {"owner": "owner", "generation": 12, "locale": "en-IN"}
        def playback_state():
            self.bridge.end_voice()
            return False
        self.bridge._speaker.speaking.side_effect = playback_state
        with patch.object(self.bridge._voice, "start") as start:
            self.bridge._resume_voice(12)
        start.assert_not_called()
        self.assertIsNone(self.bridge._voice_context)

    def test_voice_resume_timeout_releases_session(self):
        self.bridge._voice_context = {"owner": "owner", "generation": 12, "locale": "en-IN"}
        with patch("capabilities.time.monotonic", side_effect=[0, 181]):
            self.bridge._resume_voice(12)
        self.assertIsNone(self.bridge._voice_context)
        self.assertIn("Voice paused", self.bridge.error)

    def test_late_voice_callbacks_cannot_submit_into_a_new_chat_session(self):
        class Voice:
            def __init__(self, **callbacks):
                self.callbacks, self.state, self.locale = callbacks, "idle", "en-US"
            def status(self):
                return {"available": True, "state": self.state, "text": "", "locale": self.locale}
            def start(self, locale):
                self.locale, self.state = locale, "listening"
                self.callbacks["on_update"](self.status())
            def stop(self):
                self.state = "idle"
                self.callbacks["on_update"](self.status())
        with patch("capabilities.VoiceSession", Voice):
            self.assertTrue(self.bridge.start_voice(self.chat,"model",{},"en-US")["value"])
            old = self.bridge._voice
            self.bridge.end_voice()
            other = self.bridge.new_chat()["value"]
            self.assertTrue(self.bridge.start_voice(other,"model",{},"en-IN")["value"])
            current = self.bridge._voice
            with patch.object(self.bridge,"_start",return_value={"value":True}) as submit:
                old.callbacks["on_final"]("Old transcript")
                old.callbacks["on_error"]("Old recognition failed")
                old.callbacks["on_update"]({"state":"listening","text":"Old transcript"})
                submit.assert_not_called()
                self.assertEqual(self.bridge._voice_context["chat_id"],other)
                self.assertEqual(self.bridge._voice_state["locale"],"en-IN")
                current.callbacks["on_final"]("Current transcript")
                self.assertEqual(submit.call_args.args[:3],(other,"Current transcript","model"))


if __name__ == "__main__":
    unittest.main()
