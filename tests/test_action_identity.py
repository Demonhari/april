"""Reviewed provider writes remain bound across native dialogs and token renewal."""
import json
import unittest
from unittest.mock import AsyncMock, patch

from tests import test_capability_integration as foundation


class ActionIdentityTests(unittest.TestCase):
    setUp = foundation.CapabilityIntegrationTests.setUp
    tearDown = foundation.CapabilityIntegrationTests.tearDown

    def prepare(self):
        self.bridge.connections.set("owner", "github", {
            "token": "github_pat_test", "allow_reviewed_writes": True})
        self.bridge.write_state["github"] = True
        self.spec = {"provider": "github", "action": "comment_issue", "arguments": {
            "repository": "owner/repo", "number": 7, "body": "Only this reviewed comment"}}
        return self.bridge.prepare_external_action(self.spec, self.chat)["value"]["id"]

    def test_full_payload_is_reviewed_and_receipt_has_no_credentials(self):
        ident = self.prepare()
        execute = AsyncMock(return_value={"verified": True, "id": 9})
        with patch("app.execute_action", execute):
            self.assertEqual(self.bridge.approve_external_action(ident)["value"]["id"], 9)
        message = self.bridge._window.create_confirmation_dialog.call_args.args[1]
        self.assertIn(json.dumps(self.spec, ensure_ascii=False, indent=2), message)
        self.assertNotIn("github_pat_test", message)
        execute.assert_awaited_once_with(self.spec, "github_pat_test")

    def test_replaced_connection_cannot_use_an_earlier_review(self):
        ident = self.prepare()
        self.bridge.connections.set("owner", "github", {
            "token": "github_pat_replaced", "allow_reviewed_writes": True})
        with patch("app.execute_action", AsyncMock()) as execute:
            self.assertIn("connection changed", self.bridge.approve_external_action(ident)["error"])
            execute.assert_not_awaited()

    def test_native_dialog_revocation_prevents_request_and_consumes_review(self):
        for change in ("account", "permission", "connection", "stored_permission"):
            with self.subTest(change=change):
                self.bridge.owner = "owner"
                ident = self.prepare()
                def confirm(*args):
                    if change == "account": self.bridge.owner = "other"
                    if change == "permission": self.bridge.write_state["github"] = False
                    if change == "connection": self.bridge.connections.remove("owner", "github")
                    if change == "stored_permission":
                        record = self.bridge.connections.get("owner", "github")
                        self.bridge.connections.set("owner", "github", {**record, "allow_reviewed_writes": False})
                    return True
                self.bridge._window.create_confirmation_dialog.side_effect = confirm
                with patch("app.execute_action", AsyncMock()) as execute:
                    result = self.bridge.approve_external_action(ident)
                    self.assertTrue(result.get("error") or result.get("value") is False)
                    self.bridge.owner = "owner"
                    self.assertIn("error", self.bridge.approve_external_action(ident))
                    execute.assert_not_awaited()

    def test_token_refresh_cannot_replace_reviewed_identity(self):
        ident = self.prepare()
        def token(*args):
            self.bridge.connections.set("owner", "github", {
                "token": "github_pat_replacement", "allow_reviewed_writes": True})
            return "github_pat_replacement"
        with patch.object(self.bridge.connections, "token", token), patch("app.execute_action", AsyncMock()) as execute:
            self.assertIn("error", self.bridge.approve_external_action(ident))
            execute.assert_not_awaited()

    def test_account_change_after_confirmed_write_keeps_original_receipt_only(self):
        ident = self.prepare()
        async def execute(*args):
            self.bridge.owner = "other"
            return {"verified": True, "id": 9}
        with patch("app.execute_action", execute):
            self.assertIn("error", self.bridge.approve_external_action(ident))
        receipt = self.bridge.ledger.detail("owner", self.chat)["receipts"][0]
        self.assertEqual(receipt["status"], "succeeded")

    def test_ui_permission_cache_cannot_override_stored_revocation(self):
        self.prepare()
        record = self.bridge.connections.get("owner", "github")
        self.bridge.connections.set("owner", "github", {**record, "allow_reviewed_writes": False})
        self.assertIn("error", self.bridge.prepare_external_action(self.spec, self.chat))
