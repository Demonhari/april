"""Credential lifetime visibility and fail-closed worker recovery tests."""
import asyncio
import copy
import json
from pathlib import Path
import tempfile
import unittest

from remote_worker import RemoteError, Worker, namespace, validate_accounts
from test_remote_worker import KEY, OWNER, PROVIDER_TOKEN, SPEC, TOKEN, configuration, fake_inference


class RemoteHealthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.now = 1000.0
        self.owner = namespace(OWNER)
        self.config = configuration()
        self.config["accounts"][0]["chatgpt_expires_at"] = 2000
        self.config["accounts"][0]["provider_expires_at"] = {"github": 9000}
        self.worker = Worker(Path(self.temp.name) / "worker.sqlite3", self.config,
                             inference=fake_inference, clock=lambda: self.now)
        self.headers = {"Authorization": "Bearer " + KEY, "X-April-Owner": self.owner}

    def tearDown(self):
        self.worker.db.close(); self.temp.cleanup()

    def test_health_is_authenticated_scoped_and_contains_no_token(self):
        value = self.worker.route("GET", "/v1/health", self.headers)
        self.assertEqual(value["credentials"]["chatgpt"]["state"], "expiring")
        self.assertEqual(value["credentials"]["providers"]["github"]["state"], "valid")
        self.assertFalse(value["credentials"]["live_authorization_verified"])
        for token in (KEY, TOKEN, PROVIDER_TOKEN):
            self.assertNotIn(token, json.dumps(value))
        with self.assertRaises(RemoteError):
            self.worker.route("GET", "/v1/health", {})
        self.now = 2000
        self.assertEqual(self.worker.route("GET", "/v1/health", self.headers)["credentials"]["chatgpt"]["state"], "expired")

    def test_expired_plan_rejects_new_work_and_fails_queued_work_without_inference(self):
        job = self.worker.submit(self.owner, SPEC, "before-expiry")
        self.now = 2001
        with self.assertRaisesRegex(RemoteError, "expired"):
            self.worker.submit(self.owner, SPEC, "after-expiry")
        calls = []
        async def inference(*args, **kwargs):
            calls.append(True)
        self.worker.inference = inference
        self.worker.run_once()
        receipt = self.worker.detail(self.owner, job["id"])
        self.assertEqual(receipt["state"], "failed")
        self.assertIn("expired", receipt["error"])
        self.assertFalse(calls)
        self.assertFalse(self.worker.run_once())

    def test_expired_unselected_provider_does_not_block_other_scopes(self):
        self.worker.accounts[self.owner]["provider_expires_at"]["github"] = 999
        self.worker.submit(self.owner, SPEC, "no-provider-used")
        self.assertTrue(self.worker.run_once())
        with self.assertRaisesRegex(RemoteError, "provider credential has expired"):
            self.worker.submit(self.owner, {**SPEC, "providers": ["github"]}, "expired-provider")

    def test_expiry_is_rechecked_when_the_inference_adapter_requests_a_token(self):
        job = self.worker.submit(self.owner, SPEC, "midrun-expiry")
        async def inference(account, *args, **kwargs):
            self.now = 2001
            await account.access_token()
            raise AssertionError("An expired token was returned")
        self.worker.inference = inference
        self.worker.run_once()
        self.assertIn("expired", self.worker.detail(self.owner, job["id"])["error"])

    def test_schedule_pauses_when_expiry_blocks_submission(self):
        schedule = self.worker.add_schedule(self.owner, SPEC, "expiry-schedule", 2500, 300)
        self.now = 2500
        self.assertFalse(self.worker.run_once())
        self.assertFalse(self.worker.schedules(self.owner)[0]["enabled"])
        self.assertEqual(self.worker.schedules(self.owner)[0]["id"], schedule["id"])
        self.assertFalse(self.worker.list_jobs(self.owner))

    def test_unknown_expiry_stays_unknown_and_invalid_metadata_fails_config(self):
        self.worker.accounts[self.owner].pop("chatgpt_expires_at")
        self.worker.accounts[self.owner]["provider_expires_at"]["github"] = None
        value = self.worker.route("GET", "/v1/health", self.headers)
        self.assertEqual(value["credentials"]["chatgpt"]["state"], "unknown")
        self.worker.submit(self.owner, {**SPEC, "providers": ["github"]}, "unknown-expiry")
        for expiry in (True, "2000", -1, float("nan"), float("inf")):
            config = copy.deepcopy(self.config); config["accounts"][0]["chatgpt_expires_at"] = expiry
            with self.assertRaises(RemoteError):
                validate_accounts(config)
        config = copy.deepcopy(self.config); config["accounts"][0]["provider_expires_at"] = {"gmail": 9000}
        with self.assertRaises(RemoteError):
            validate_accounts(config)


if __name__ == "__main__":
    unittest.main()
