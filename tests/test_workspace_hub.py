"""Completion durability, permission boundaries and safe local file previews."""
import unittest
from unittest.mock import patch

import httpx

from assistant_profiles import ASSISTANT_TEMPLATES
from capability_directory import directory
from chat import ChatError
from completion_inbox import CompletionInbox, MAX_RECORDS
from live_information import execute_live_tool
from workspace import WorkspaceStore
import test_capability_integration as integration_tests
from test_live_information import call, forecast


class InboxStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.inbox = CompletionInbox(self.store, clock=lambda: 1000)
        self.chat = self.store.create("alice")

    def tearDown(self):
        self.store.db.close()

    def test_owner_scope_idempotence_and_chat_deletion(self):
        self.assertTrue(self.inbox.record("alice", "run:1", "research", "complete", self.chat))
        row = self.inbox.state("alice")["items"][0]
        self.inbox.mark("alice", [row["id"]])
        self.assertFalse(self.inbox.record("alice", "run:1", "research", "complete", self.chat))
        self.assertEqual(self.inbox.state("alice")["unread"], 0)
        self.assertEqual(self.inbox.state("bob")["items"], [])
        with self.assertRaises(ChatError): self.inbox.mark("bob", [row["id"]])
        with self.assertRaises(ChatError): self.inbox.record("bob", "other", "research", "complete", self.chat)
        self.store.delete("alice", self.chat)
        self.assertEqual(self.inbox.state("alice", True)["items"], [])

    def test_bounded_retention_clear_read_and_batch_atomicity(self):
        for index in range(MAX_RECORDS + 3):
            self.inbox.record("alice", "run:" + str(index), "work", "awaiting_review", self.chat)
        value = self.inbox.state("alice")
        self.assertEqual(value["unread"], MAX_RECORDS)
        self.assertEqual(len(value["items"]), 100)
        ids = [row["id"] for row in value["items"][:2]]
        with self.assertRaises(ChatError): self.inbox.mark("alice", [ids[0], "f" * 32])
        self.assertEqual(self.inbox.state("alice")["unread"], MAX_RECORDS)
        self.inbox.mark("alice", ids)
        self.assertEqual(self.inbox.clear_read("bob"), {"removed": 0})
        self.assertEqual(self.inbox.clear_read("alice"), {"removed": 2})
        self.assertEqual(self.inbox.state("alice")["unread"], MAX_RECORDS - 2)

    def test_preferences_are_private_and_strict(self):
        self.assertEqual(self.inbox.preferences("alice"), {"desktop": False, "include_chat": False})
        self.inbox.configure("alice", {"desktop": True, "include_chat": True})
        self.assertFalse(self.inbox.preferences("bob")["desktop"])
        for value in ({"desktop": 1, "include_chat": False}, {"desktop": True}, {"desktop": True, "include_chat": False, "token": "not-permitted"}):
            with self.assertRaises(ChatError): self.inbox.configure("alice", value)
        for source in ([], "external"):
            with self.assertRaises(ChatError): self.inbox.record("alice", "bad", source, "complete")


class HubBridgeTests(unittest.TestCase):
    setUp = integration_tests.CapabilityIntegrationTests.setUp
    tearDown = integration_tests.CapabilityIntegrationTests.tearDown
    send = integration_tests.CapabilityIntegrationTests.send

    def test_completed_work_is_persistent_and_normal_chat_is_opt_in(self):
        async def answer(account, model, prompt, delta, **kwargs): delta("Ready for review.")
        self.assertTrue(self.send("Do the task", {"mode": "work"}, answer)["value"])
        value = self.bridge.list_notifications()["value"]
        self.assertEqual((value["unread"], value["items"][0]["status"]), (1, "awaiting_review"))
        self.send("Say hello", {}, answer)
        self.assertEqual(self.bridge.list_notifications()["value"]["unread"], 1)
        self.bridge.configure_notifications({"desktop": True, "include_chat": True})
        with patch("workspace_hub_capabilities.notify_completion") as notify:
            self.send("Another reply", {}, answer)
            notify.assert_called_once_with()
        self.assertEqual(self.bridge.list_notifications()["value"]["unread"], 2)
        fresh = CompletionInbox(self.bridge.store)
        self.assertEqual(fresh.state("owner")["unread"], 2)

    def test_temporary_and_late_account_completions_have_no_durable_side_effect(self):
        self.bridge.configure_notifications({"desktop": True, "include_chat": True})
        with patch("workspace_hub_capabilities.notify_completion") as notify:
            self.assertFalse(self.bridge._record_completion("owner", "temporary", "work", "complete", self.chat, saved=False))
            self.assertFalse(self.bridge._record_completion("other", "late", "work", "complete", self.chat))
            temporary = self.bridge.new_chat(True)["value"]
            self.chat = temporary
            async def answer(account, model, prompt, delta, **kwargs): delta("Temporary answer")
            self.send("Keep this temporary", {"mode": "work"}, answer)
            notify.assert_not_called()
        self.assertEqual(self.bridge.list_notifications()["value"]["items"], [])

    def test_stale_assistant_does_not_mutate_history_or_consume_materials(self):
        first = self.bridge.save_assistant(dict(ASSISTANT_TEMPLATES[0]))["value"]
        selected = {"id": first["id"], "revision": first["revision"]}
        self.bridge.save_assistant({**dict(ASSISTANT_TEMPLATES[0]), "title": "Updated"}, first["id"], first["revision"])
        self.bridge.pending_files = [{"name": "selected.txt", "size": 1, "part": {"type": "input_text", "text": "x"}}]
        result = self.bridge.send(self.chat, "Research this", "model", {"assistant": selected})
        self.assertIn("error", result)
        self.assertEqual(self.bridge.store.messages("owner", self.chat), [])
        self.assertEqual(len(self.bridge.pending_files), 1)

    def test_profile_context_and_study_do_not_enable_recommended_tools(self):
        profile = self.bridge.save_assistant(dict(ASSISTANT_TEMPLATES[1]))["value"]
        seen = []
        async def answer(account, model, prompt, delta, execute, options, **kwargs):
            seen.append(options)
            delta("How familiar are you with this code?")
        self.send("Teach me", {"assistant": {"id": profile["id"], "revision": profile["revision"]}, "study": True}, answer)
        self.assertIn("Code reviewer", seen[0]["personalization"])
        self.assertIn("Study mode", seen[0]["personalization"])
        self.assertNotIn("execution", {row.get("name") for row in seen[0]["_extra_tools"]})
        self.assertEqual(seen[0]["providers"], ())
        self.assertTrue(seen[0]["_intelligence_fingerprint"])

    def test_live_weather_requires_web_and_saves_exact_success_receipt(self):
        seen = []
        async def disabled(account, model, prompt, delta, execute, options, **kwargs):
            self.assertNotIn("live_info", {row.get("name") for row in options["_extra_tools"]})
            result = await execute(call())
            self.assertIn("error", result)
            delta("Enable web to retrieve weather.")
        with patch("live_information.httpx.AsyncClient", side_effect=AssertionError("No request allowed")):
            self.send("Weather", {}, disabled)
        async def fake_live(request, *, enabled, transport=None, credential=None, request_guard=None):
            seen.append(enabled)
            return await execute_live_tool(request, enabled=enabled, credential=credential, request_guard=request_guard,
                                           transport=httpx.MockTransport(lambda request: httpx.Response(200, json=forecast())))
        async def enabled(account, model, prompt, delta, execute, options, **kwargs):
            self.assertIn("live_info", {row.get("name") for row in options["_extra_tools"]})
            result = await execute(call())
            options["_on_tool_result"](call(), result)
            delta("The returned model estimate is 24.3 °C.")
        with patch("information_capabilities.execute_live_tool", fake_live):
            self.send("Weather with Web", {"web": True}, enabled)
        answer = self.bridge.store.messages("owner", self.chat)[-1]
        self.assertEqual(answer["status"], "complete")
        self.assertEqual(answer["body"].count("```april-weather"), 1)
        self.assertIn("https://api.open-meteo.com/v1/forecast?", answer["body"])
        self.assertEqual(seen, [True])

    def test_library_preview_returns_only_bounded_local_excerpt(self):
        body = "<script>private</script>" + "x" * 20000
        ident = self.bridge.store.library_add("owner", [{"name": "notes.txt", "size": len(body),
            "part": {"type": "input_text", "text": body}, "index": {"text": body, "status": "Indexed", "truncated": False}}])[0]
        before = list(self.bridge.pending_files)
        preview = self.bridge.preview_library_file(ident)["value"]
        self.assertEqual(len(preview["text"]), 16000)
        self.assertTrue(preview["truncated"])
        self.assertNotIn("part", preview)
        self.assertEqual(self.bridge.pending_files, before)
        self.bridge.owner = "other"
        self.assertIn("error", self.bridge.preview_library_file(ident))

    def test_local_connection_read_failure_does_not_break_workspace_state(self):
        from connections import ConnectionError
        self.bridge.connection_state={"github":True}
        self.bridge._connection_checks={("owner","github","connection-1"):{"provider":"github","state":"ready"}}
        with patch.object(self.bridge.connections,"get",side_effect=ConnectionError("Keychain is unavailable")):
            value=self.bridge._workspace_hub_state({})
        rows={row["id"]:row for row in value["capability_directory"]["items"]}
        self.assertEqual(rows["provider:github"]["state"],"needs_attention")
        self.assertFalse(rows["provider:github"]["last_check"]["live_verified"])
        self.assertEqual(value["inbox"]["items"],[])


class DirectoryTests(unittest.TestCase):
    def test_local_inventory_distinguishes_setup_from_provider_check(self):
        caps = {"execution": {"available": True, "enabled": False}, "remote_worker": {"connected": False},
                "extensions": [{"id": "mine", "name": "Selected extension", "url": "https://example.test/mcp", "tools": 0, "discovered_tools": 2}]}
        value = directory(caps, {"github": True}, {}, signed_in=True,
            checks=[{"provider": "github", "state": "expired", "checked_at": 1}])
        rows = {row["id"]: row for row in value["items"]}
        self.assertFalse(value["network_checked"])
        self.assertEqual(rows["coding"]["state"], "needs_setup")
        self.assertEqual(rows["remote"]["state"], "needs_setup")
        self.assertEqual(rows["provider:github"]["state"], "needs_attention")
        self.assertEqual(rows["extension:mine"]["state"], "needs_setup")
        self.assertEqual(rows["research"]["state"], "ready")
