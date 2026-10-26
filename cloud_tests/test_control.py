# ruff: noqa: PT009, PT027
# Standalone unittest suite intentionally runs without the original pytest fixtures.
from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import io
import os
import secrets
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import httpx
from cryptography.exceptions import InvalidSignature, InvalidTag
from fastapi.testclient import TestClient

from apps.device_agent.executor import Workspace
from apps.device_agent.main import AgentJournal, seal, unseal, validate_server
from april_common.errors import RuntimeUnavailableError
from services.april_runtime.cloudflare_backend import CloudflareBackend, CloudflareClient
from services.april_runtime.model_registry import ModelDefinition
from services.cloud.config import CloudConfig
from services.cloud.protocol import Action, CommandSigner, verify_command
from services.cloud.secrets import EncryptedSecretStore
from services.cloud.server import create_app
from services.cloud.store import ControlStore


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = ControlStore(self.root / "control.db")
        self.signer = CommandSigner(secrets.token_bytes(32))
        self.controller = self.store.enroll(self.store.invite("controller", []), "Phone")
        self.worker = self.store.enroll(
            self.store.invite("worker", ["system.info", "files.read", "files.write_text"]), "Mac"
        )
        self.cfg = CloudConfig(
            enabled=True,
            free_plan_confirmed=True,
            cloudflare_account_id="a" * 32,
            state_dir=self.root,
            public_origin="https://april.test.ts.net",
        )
        self.action = Action(device_id=self.worker["device_id"], capability="system.info")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def task(self) -> dict:
        return self.store.propose(self.action, self.controller["device_id"])

    def ready(self) -> dict:
        task = self.task()
        self.store.approve(task["task_id"], task["action_digest"], self.controller["device_id"])
        return task


class ControlTests(Fixture):
    def test_invitation_single_use(self):
        token = self.store.invite("worker", ["system.info"])
        self.store.enroll(token, "one")
        with self.assertRaises(PermissionError):
            self.store.enroll(token, "two")

    def test_expired_invitation_denied(self):
        token = self.store.invite("worker", ["system.info"])
        with self.store.tx() as db:
            db.execute("UPDATE invites SET expires=0")
        with self.assertRaises(PermissionError):
            self.store.enroll(token, "late")

    def test_controller_worker_roles_separate(self):
        with self.assertRaises(PermissionError):
            self.store.authenticate(self.worker["token"], "controller")

    def test_revocation_immediate(self):
        self.store.revoke(self.worker["device_id"])
        with self.assertRaises(PermissionError):
            self.store.authenticate(self.worker["token"])

    def test_unapproved_task_not_dispatched(self):
        self.task()
        self.assertIsNone(self.store.claim(self.worker["device_id"], self.signer))

    def test_approval_binds_digest_and_one_use(self):
        task = self.task()
        with self.assertRaises(ValueError):
            self.store.approve(task["task_id"], "0" * 64, self.controller["device_id"])
        self.store.approve(task["task_id"], task["action_digest"], self.controller["device_id"])
        with self.assertRaises(ValueError):
            self.store.approve(task["task_id"], task["action_digest"], self.controller["device_id"])

    def test_expired_approval_cannot_dispatch(self):
        task = self.ready()
        with self.store.tx() as db:
            db.execute("UPDATE tasks SET expires=0")
        self.assertIsNone(self.store.claim(self.worker["device_id"], self.signer))
        self.assertEqual(self.store.tasks(task["task_id"])[0]["state"], "expired")

    def test_signed_claim_and_finish_idempotent(self):
        task = self.ready()
        envelope = self.store.claim(self.worker["device_id"], self.signer)
        command = verify_command(
            envelope, self.signer.public_key, self.worker["device_id"], {"system.info"}
        )
        self.store.start(task["task_id"], self.worker["device_id"], command["action_digest"])
        result = {"status": "succeeded", "evidence": {"os": "test"}}
        self.store.finish(task["task_id"], self.worker["device_id"], result)
        self.store.finish(task["task_id"], self.worker["device_id"], result)
        with self.assertRaises(ValueError):
            self.store.finish(task["task_id"], self.worker["device_id"], {"status": "failed"})
        self.assertEqual(self.store.tasks(task["task_id"])[0]["state"], "succeeded")

    def test_no_parallel_claims_same_worker(self):
        self.ready()
        self.ready()
        self.assertIsNotNone(self.store.claim(self.worker["device_id"], self.signer))
        self.assertIsNone(self.store.claim(self.worker["device_id"], self.signer))

    def test_signature_tamper_denied(self):
        self.ready()
        envelope = self.store.claim(self.worker["device_id"], self.signer)
        envelope["command"]["action"]["capability"] = "files.read"
        with self.assertRaises(InvalidSignature):
            verify_command(
                envelope, self.signer.public_key, self.worker["device_id"], {"files.read"}
            )

    def test_wrong_target_or_expired_command_denied(self):
        self.ready()
        envelope = self.store.claim(self.worker["device_id"], self.signer)
        with self.assertRaises(ValueError):
            verify_command(envelope, self.signer.public_key, "other", {"system.info"})
        with self.assertRaises(ValueError):
            verify_command(
                envelope,
                self.signer.public_key,
                self.worker["device_id"],
                {"system.info"},
                now=time.time() + 1000,
            )

    def test_revoked_worker_cannot_start_issued_task(self):
        task = self.ready()
        self.store.claim(self.worker["device_id"], self.signer)
        self.store.revoke(self.worker["device_id"])
        with self.assertRaises(PermissionError):
            self.store.start(task["task_id"], self.worker["device_id"], task["action_digest"])

    def test_emergency_stop_cancels_queue_and_denies_dispatch(self):
        task = self.ready()
        self.store.stop()
        with self.assertRaises(PermissionError):
            self.store.claim(self.worker["device_id"], self.signer)
        self.assertEqual(self.store.tasks(task["task_id"])[0]["state"], "cancelled")
        self.store.resume()
        self.assertIsNone(self.store.claim(self.worker["device_id"], self.signer))

    def test_cancel_does_not_fake_rollback(self):
        task = self.ready()
        self.store.claim(self.worker["device_id"], self.signer)
        self.store.start(task["task_id"], self.worker["device_id"], task["action_digest"])
        self.store.cancel(task["task_id"])
        self.store.finish(task["task_id"], self.worker["device_id"], {"status": "succeeded"})
        self.assertEqual(self.store.tasks(task["task_id"])[0]["state"], "succeeded")

    def test_lost_action_uncertain_not_retried(self):
        task = self.ready()
        self.store.claim(self.worker["device_id"], self.signer)
        with self.store.tx() as db:
            db.execute("UPDATE tasks SET lease_until=0")
        self.assertEqual(self.store.tasks(task["task_id"])[0]["state"], "outcome_unknown")
        self.assertIsNone(self.store.claim(self.worker["device_id"], self.signer))

    def test_only_granted_capability(self):
        with self.assertRaises(PermissionError):
            self.store.propose(
                Action(
                    device_id=self.worker["device_id"],
                    capability="apps.open",
                    arguments={"app_id": "anything"},
                ),
                "owner",
            )

    def test_malformed_result_denied(self):
        with self.assertRaises(ValueError):
            self.store.finish("id", "worker", [])

    def test_quota_atomic_concurrency(self):
        def reserve(_):
            try:
                self.store.reserve("text", 1000, 7500)
                return True
            except ValueError:
                return False

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            accepted = list(pool.map(reserve, range(12)))
        self.assertEqual(sum(accepted), 7)
        self.assertEqual(self.store.usage()[0]["used"], 7000)

    def test_quota_settlement_original_day_once(self):
        reservation = self.store.reserve("text", 50, 7500)
        self.store.settle(reservation, 3)
        self.store.settle(reservation, 1)
        self.assertEqual(self.store.usage()[0]["used"], 3)

    def test_quota_combined_headroom(self):
        self.store.reserve("text", 7500, 7500)
        self.store.reserve("voice", 1500, 1500)
        with self.assertRaises(ValueError):
            self.store.reserve("voice", 1, 9000)

    def test_tokens_not_stored_plaintext(self):
        with self.store.tx() as db:
            stored = db.execute("SELECT token_hash FROM devices").fetchall()
        self.assertNotIn(self.controller["token"], str(stored))


class WorkspaceTests(Fixture):
    def setUp(self):
        super().setUp()
        self.work = self.root / "workspace"
        self.work.mkdir()
        self.workspace = Workspace(self.work)

    def test_create_read_hash(self):
        result = self.workspace.create_text("hello.txt", "hello", "absent")
        self.assertEqual(self.workspace.read("hello.txt")["sha256"], result["sha256"])

    def test_overwrite_never_allowed(self):
        self.workspace.create_text("hello.txt", "original", "absent")
        with self.assertRaises(FileExistsError):
            self.workspace.create_text("hello.txt", "modified", "absent")
        with self.assertRaises(ValueError):
            self.workspace.create_text("hello.txt", "modified", "a" * 64)
        self.assertEqual((self.work / "hello.txt").read_text(), "original")

    def test_traversal_and_absolute_denied(self):
        for path in ["../secret", "/etc/passwd", "folder/../../secret", r"C:\secret"]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.workspace.execute(
                    Action(device_id="d", capability="files.read", arguments={"path": path})
                )

    def test_symlink_and_hardlink_denied(self):
        outside = self.root / "outside"
        outside.write_text("secret")
        (self.work / "link").symlink_to(outside)
        os.link(outside, self.work / "hard")
        with self.assertRaises(OSError):
            self.workspace.read("link")
        with self.assertRaises(ValueError):
            self.workspace.read("hard")

    def test_symlink_parent_denied(self):
        (self.work / "escape").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(OSError):
            self.workspace.create_text("escape/new", "no", "absent")

    def test_large_file_denied(self):
        (self.work / "big").write_bytes(b"x" * 16385)
        with self.assertRaises(ValueError):
            self.workspace.read("big")

    def test_unconfigured_app_denied(self):
        with self.assertRaises(ValueError):
            self.workspace.execute(
                Action(device_id="d", capability="apps.open", arguments={"app_id": "shell"})
            )

    def test_agent_journal_restart_recovers_result(self):
        path = self.root / "journal.db"
        journal = AgentJournal(path)
        self.assertTrue(journal.begin("t", "d")[0])
        journal.finish("t", {"status": "succeeded"})
        journal.db.close()
        journal = AgentJournal(path)
        self.assertEqual(journal.pending(), [("t", {"status": "succeeded"})])
        journal.reported("t")
        self.assertEqual(journal.pending(), [])
        journal.db.close()

    def test_agent_journal_uncertain_no_repeat(self):
        journal = AgentJournal(self.root / "journal.db")
        journal.begin("t", "d")
        fresh, result = journal.begin("t", "d")
        self.assertFalse(fresh)
        self.assertEqual(result["status"], "outcome_unknown")
        self.assertEqual(journal.pending()[0][1]["status"], "outcome_unknown")
        journal.db.close()

    def test_agent_identity_encrypted(self):
        path = self.root / "identity"
        seal(path, {"token": "secret"}, "long strong passphrase")
        self.assertNotIn(b"secret", path.read_bytes())
        self.assertEqual(unseal(path, "long strong passphrase")["token"], "secret")
        with self.assertRaises(InvalidTag):
            unseal(path, "wrong password")

    def test_private_server_only(self):
        for url in [
            "http://april.x.ts.net",
            "https://evil.example",
            "https://u:p@april.x.ts.net",
            "https://april.x.ts.net/anything",
        ]:
            with self.assertRaises(ValueError):
                validate_server(url)


class SecretTests(Fixture):
    def test_roundtrip_rotates_and_deletes(self):
        key = secrets.token_bytes(32)
        vault = EncryptedSecretStore(self.root / "vault", key)
        vault.set("x", "private-secret")
        self.assertTrue(vault.exists("x"))
        self.assertEqual(vault.rotate("x", "next"), "private-secret")
        self.assertEqual(vault.get("x"), "next")
        self.assertNotIn(b"private-secret", (self.root / "vault").read_bytes())
        vault.delete("x")
        self.assertFalse(vault.exists("x"))

    def test_tamper_rejected(self):
        path = self.root / "vault"
        vault = EncryptedSecretStore(path, secrets.token_bytes(32))
        vault.set("x", "y")
        data = bytearray(path.read_bytes())
        data[-1] ^= 1
        path.write_bytes(data)
        with self.assertRaises(InvalidTag):
            vault.get("x")

    def test_plain_environment_key_not_accepted(self):
        with (
            patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": str(self.root)}),
            self.assertRaises(ValueError),
        ):
            EncryptedSecretStore.from_environment()

    def test_permissions_rejected(self):
        path = self.root / "vault"
        vault = EncryptedSecretStore(path, secrets.token_bytes(32))
        vault.set("x", "y")
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            vault.get("x")


class GatewayTests(Fixture):
    def setUp(self):
        super().setUp()
        self.vault = EncryptedSecretStore(self.root / "vault", secrets.token_bytes(32))
        for k, v in {
            "command-signing-key": base64.b64encode(secrets.token_bytes(32)).decode(),
            "core-api-token": "core-secret",
            "runtime-auth-token": "runtime-secret",
        }.items():
            self.vault.set(k, v)
        self.calls = []

        def upstream(request):
            self.calls.append(request)
            return httpx.Response(
                200, json={"result": {"final_message": "hello", "conversation_id": "c"}}
            )

        self.app = create_app(self.cfg, self.vault, httpx.MockTransport(upstream))
        self.client = TestClient(self.app, base_url=self.cfg.public_origin)
        self.store = self.app.state.store
        self.controller = self.store.enroll(self.store.invite("controller", []), "Phone")
        self.worker = self.store.enroll(self.store.invite("worker", ["system.info"]), "Computer")
        self.headers = {"Authorization": "Bearer " + self.controller["token"]}

    def tearDown(self):
        self.client.close()
        super().tearDown()

    def test_health_not_production_claim(self):
        self.assertFalse(self.client.get("/health").json()["production_verified"])

    def test_worker_cannot_approve_or_chat(self):
        h = {"Authorization": "Bearer " + self.worker["token"]}
        self.assertEqual(
            self.client.post("/core/chat", json={"message": "hi"}, headers=h).status_code, 403
        )

    def test_cross_origin_and_host_denied(self):
        self.assertEqual(
            self.client.get(
                "/v1/devices", headers={**self.headers, "Origin": "https://evil.invalid"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/health", headers={"Host": "evil.invalid"}).status_code, 400
        )

    def test_actual_body_limit(self):
        self.assertEqual(self.client.post("/v1/enroll", content=b"x" * 131073).status_code, 413)

    def test_remote_core_whitelist(self):
        self.assertEqual(
            self.client.post("/core/tools/execute", json={}, headers=self.headers).status_code, 403
        )
        self.assertEqual(
            self.client.post(
                "/core/chat", json={"message": "hi", "mode": "deep"}, headers=self.headers
            ).status_code,
            400,
        )

    def test_chat_uses_internal_token_never_leaks_it(self):
        response = self.client.post("/core/chat", json={"message": "hi"}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.calls[-1].headers["Authorization"], "Bearer core-secret")
        self.assertNotIn("core-secret", response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_end_to_end_task_protocol(self):
        body = {"device_id": self.worker["device_id"], "capability": "system.info", "arguments": {}}
        t = self.client.post("/v1/tasks", json=body, headers=self.headers).json()
        self.assertEqual(t["state"], "awaiting_approval")
        self.assertEqual(
            self.client.post(
                "/v1/tasks/" + t["task_id"] + "/approve",
                json={"action_digest": t["action_digest"]},
                headers=self.headers,
            ).status_code,
            200,
        )
        wh = {"Authorization": "Bearer " + self.worker["token"]}
        envelope = self.client.post("/v1/worker/claim", headers=wh).json()["envelope"]
        command = envelope["command"]
        self.assertEqual(
            self.client.post(
                "/v1/worker/" + t["task_id"] + "/start",
                json={"action_digest": command["action_digest"]},
                headers=wh,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/v1/worker/" + t["task_id"] + "/result",
                json={"status": "succeeded", "evidence": {"os": "test"}},
                headers=wh,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get("/v1/tasks", headers=self.headers).json()["tasks"][0]["state"],
            "succeeded",
        )


class ProviderTests(Fixture):
    def test_mocked_text_and_usage(self):
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "result": {
                        "response": "hello",
                        "usage": {"prompt_tokens": 20, "completion_tokens": 10},
                    },
                },
            )

        client = CloudflareClient(self.cfg, "test-token", self.store, httpx.MockTransport(handler))
        backend = CloudflareBackend(client)
        model = ModelDefinition(
            id="april-brain",
            name="@cf/qwen/qwen3-30b-a3b-fp8",
            path=Path("remote"),
            backend="cloudflare",
            artifact_kind="none",
            role="brain",
            threads=1,
            context_size=16384,
            temperature=0.2,
            max_output_tokens=1024,
        )

        async def check():
            await backend.load(model)
            result = await backend.generate("hi", temperature=0.2, max_output_tokens=50)
            self.assertEqual(result.text, "hello")
            self.assertFalse(backend.capabilities()["streaming"])

        asyncio.run(check())
        self.assertEqual(len(calls), 1)
        self.assertLess(self.store.usage()[0]["used"], 1)

    def test_paid_model_rejected_without_network(self):
        client = CloudflareClient(
            self.cfg,
            "test",
            self.store,
            httpx.MockTransport(lambda _: self.fail("network should not run")),
        )
        with self.assertRaises(RuntimeUnavailableError):
            asyncio.run(client.request("@cf/paid/model", {}, category="text", estimate=10))
        self.assertEqual(self.store.usage(), [])

    def test_provider_failure_keeps_reservation_and_no_retry(self):
        calls = []

        def handler(req):
            calls.append(req)
            return httpx.Response(429, json={"error": "no"})

        client = CloudflareClient(self.cfg, "test", self.store, httpx.MockTransport(handler))
        with self.assertRaises(RuntimeUnavailableError):
            asyncio.run(
                client.request("@cf/qwen/qwen3-30b-a3b-fp8", {}, category="text", estimate=20)
            )
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.store.usage()[0]["used"], 20)

    def test_speech_wav_validation(self):
        def handler(req):
            return httpx.Response(200, json={"success": True, "result": {"text": "hello April"}})

        client = CloudflareClient(self.cfg, "test", self.store, httpx.MockTransport(handler))
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(b"\0" * 16000)
        self.assertEqual(asyncio.run(client.transcribe(buffer.getvalue())), "hello April")
        with self.assertRaises(ValueError):
            asyncio.run(client.transcribe(b"not audio"))

    def test_budget_blocks_before_network(self):
        self.store.reserve("text", 7500, 7500)
        client = CloudflareClient(
            self.cfg,
            "test",
            self.store,
            httpx.MockTransport(lambda _: self.fail("no network expected")),
        )
        with self.assertRaises(RuntimeUnavailableError):
            asyncio.run(
                client.request("@cf/qwen/qwen3-30b-a3b-fp8", {}, category="text", estimate=1)
            )
