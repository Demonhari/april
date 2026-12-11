"""Hosted email findings enter the existing exact, local provider review path."""
import json
from unittest.mock import AsyncMock, patch
import unittest

from tests import test_capability_integration as foundation


class RemoteEmailActionTests(unittest.TestCase):
    setUp = foundation.CapabilityIntegrationTests.setUp
    tearDown = foundation.CapabilityIntegrationTests.tearDown

    def configured(self, provider="gmail"):
        self.bridge.connections.set("owner", provider, {"token": "offline-mail-token", "allow_reviewed_writes": True,
            "auth_method": "provider_oauth"})
        self.bridge.write_state[provider] = True
        self.draft = {"receipt_id": "a"*64, "job_id": "b"*32, "to": "owner@example.test", "subject": "Re: Findings",
                      "body": "Read-only worker findings", "sent": False, "attachment_omitted": 1}

    def prepare(self, provider="gmail", body="Owner-edited answer"):
        with patch.object(self.bridge.remote_work, "connection_identity", return_value="worker-connection"), \
                patch.object(self.bridge.remote_work, "prepare_email_reply", AsyncMock(return_value=self.draft)):
            return self.bridge.prepare_remote_email_action("a"*64, provider, body)

    def test_prepare_is_unsent_full_payload_and_explicit_approval_uses_local_connection(self):
        self.configured()
        native = self.bridge._window.create_confirmation_dialog
        native.reset_mock()
        with patch("app.execute_action", AsyncMock()) as execute:
            review = self.prepare()["value"]
            execute.assert_not_awaited()
        native.assert_not_called()
        self.assertFalse(review["sent"])
        self.assertIn("new plain-text", review["note"])
        spec = json.loads(review["preview"])
        self.assertEqual(spec, {"provider": "gmail", "action": "send_mail", "arguments": {
            "to": ["owner@example.test"], "subject": "Re: Findings", "body": "Owner-edited answer"}})
        context = self.bridge._review_context[review["id"]]
        self.assertEqual(context["owner"], "owner")
        self.assertTrue(context["connection_id"])
        self.bridge.store._require("owner", review["chat_id"])
        with patch.object(self.bridge.connections, "token", return_value="offline-mail-token"), \
                patch("app.execute_action", AsyncMock(return_value={"id": "provider-result", "accepted": True})) as execute:
            self.assertTrue(self.bridge.approve_external_action(review["id"])["value"]["accepted"])
            execute.assert_awaited_once_with(spec, "offline-mail-token")
            self.assertIn("error", self.bridge.approve_external_action(review["id"]))
        receipt = self.bridge.ledger.detail("owner", review["chat_id"])["receipts"][0]
        self.assertEqual(receipt["status"], "succeeded")
        self.assertIn("Owner-edited answer", native.call_args.args[1])

    def test_microsoft_uses_its_existing_grant_and_long_subject_is_visible(self):
        self.configured("microsoft")
        self.draft["subject"] = "R" * 254
        review = self.prepare("microsoft")["value"]
        self.assertTrue(review["subject_shortened"])
        spec = json.loads(review["preview"])
        self.assertEqual(spec["provider"], "microsoft")
        self.assertEqual(len(spec["arguments"]["subject"]), 250)
        self.assertEqual(spec["action"], "send_mail")

    def test_no_write_grant_bad_provider_or_invalid_body_cannot_prepare(self):
        self.configured()
        with patch.object(self.bridge.remote_work, "connection_identity", return_value="worker-connection"), \
                patch.object(self.bridge.remote_work, "prepare_email_reply", AsyncMock(return_value=self.draft)) as read:
            self.bridge.write_state["gmail"] = False
            self.assertIn("error", self.bridge.prepare_remote_email_action("a"*64, "gmail", "Answer"))
            self.bridge.write_state["gmail"] = True
            for provider, body in (("github", "Answer"), ("gmail", ""), ("gmail", "x"*16001),
                                   ("gmail", " "*16000+"Answer"), ("gmail", None)):
                self.assertIn("error", self.bridge.prepare_remote_email_action("a"*64, provider, body))
            read.assert_not_awaited()
        self.assertEqual(self.bridge.action_reviews.pending, {})

    def test_account_worker_and_local_connection_swaps_fail_before_review(self):
        for change in ("account", "worker", "mail"):
            with self.subTest(change=change):
                self.bridge.owner = "owner"
                self.configured()
                worker = ["first-worker"]
                async def read(*_):
                    if change == "account": self.bridge.owner = "other"
                    if change == "worker": worker[0] = "replacement-worker"
                    if change == "mail": self.bridge.connections.remove("owner", "gmail")
                    return self.draft
                with patch.object(self.bridge.remote_work, "connection_identity", side_effect=lambda *_: worker[0]), \
                        patch.object(self.bridge.remote_work, "prepare_email_reply", read):
                    self.assertIn("error", self.bridge.prepare_remote_email_action("a"*64, "gmail", "Answer"))
                self.assertEqual(self.bridge.action_reviews.pending, {})

    def test_unconfirmed_provider_response_leaves_uncertain_receipt_without_retry(self):
        self.configured()
        review = self.prepare()["value"]
        with patch.object(self.bridge.connections, "token", return_value="offline-mail-token"), \
                patch("app.execute_action", AsyncMock(side_effect=RuntimeError("no confirmed response"))) as execute:
            self.assertIn("error", self.bridge.approve_external_action(review["id"]))
            self.assertIn("error", self.bridge.approve_external_action(review["id"]))
            execute.assert_awaited_once()
        self.assertEqual(self.bridge.ledger.detail("owner", review["chat_id"])["receipts"][0]["status"], "uncertain")


if __name__ == "__main__":
    unittest.main()
