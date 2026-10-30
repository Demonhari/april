# ruff: noqa: PT009
"""Exercise the new profile through existing Core policy, storage and Runtime contracts."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from april_common.config_validation import validate_configuration
from april_common.settings import load_settings
from cloud_tests.support import isolated_april_environment
from services.api.dependencies import build_container
from services.cloud.admin import create_profile
from services.cloud.config import CloudConfig
from services.cloud.secrets import EncryptedSecretStore
from services.cloud.store import ControlStore


class CloudCoreIntegrationTests(unittest.TestCase):
    def test_production_profile_proposes_but_cannot_approve_or_execute_remote_action(self):
        self._verify_production_profile()

    def test_cloud_fixture_isolates_and_restores_inherited_local_settings(self) -> None:
        # Deliberately hostile local settings reproduce the Mac failure. They
        # must neither override the temporary cloud YAML nor reach host Keychain.
        local = {
            "APRIL_HOME": "/not-the-cloud-test-home",
            "APRIL_RUNTIME_BACKEND": "llama_cpp",
            "APRIL_ENVIRONMENT": "development",
            "APRIL_CREDENTIAL_STORE": "keychain",
            "APRIL_TOOL_WORKER_ENABLED": "true",
            "APRIL_JOB_WORKER_ENABLED": "true",
            "APRIL_DEVELOPMENT_UNSANDBOXED_OVERRIDE": "true",
            "APRIL_DATABASE_PATH": "/not-the-cloud-test-database",
        }
        with patch.dict(os.environ, local):
            before = dict(os.environ)
            self._verify_production_profile()
            self.assertEqual(dict(os.environ), before)

    def _verify_production_profile(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home"
            create_profile(Path(__file__).resolve().parents[1], home)
            cfg = CloudConfig(
                enabled=True,
                free_plan_confirmed=True,
                cloudflare_account_id="a" * 32,
                public_origin="https://april.integration.ts.net",
                state_dir=root / "state",
            )
            path = root / "cloud.yaml"
            path.write_text(yaml.safe_dump(cfg.model_dump(mode="json")))
            vault = EncryptedSecretStore(root / "secrets.enc", b"a" * 32)
            vault.set("core-api-token", "integration-test-not-a-development-default-token")
            vault.set("runtime-auth-token", "integration-runtime-not-a-development-default-token")
            with (
                isolated_april_environment(
                    {
                        "APRIL_HOME": str(home),
                        "APRIL_CLOUD_CONFIG": str(path),
                        "APRIL_ENV": "production",
                    }
                ),
                patch.object(EncryptedSecretStore, "from_environment", return_value=vault),
            ):
                self.assertEqual(validate_configuration(home), [])
                settings = load_settings(root=home)
                self.assertEqual(settings.runtime.backend, "cloudflare")
                self.assertFalse(settings.workers.tool_worker_enabled)
                self.assertFalse(settings.workers.development_unsandboxed_override)
                self.assertFalse(settings.evolution.enabled)
                store = ControlStore(cfg.database)
                worker = store.enroll(store.invite("worker", ["system.info"]), "test worker")

                async def verify():
                    container = await build_container(settings)
                    try:
                        context = await container.tool_executor.context(
                            request_id="cloud-integration",
                            actor="owner",
                            agent_id="general_agent",
                            source="agent",
                        )
                        outcome = await container.tool_executor.request_or_execute(
                            tool="request_device_action",
                            args={
                                "device_id": worker["device_id"],
                                "capability": "system.info",
                                "arguments": {},
                            },
                            context=context,
                        )
                        self.assertIsNotNone(outcome.result)
                        self.assertTrue(outcome.result.ok, outcome.result.stderr)
                        proposal = json.loads(outcome.result.stdout)
                        self.assertEqual(proposal["state"], "awaiting_approval")
                        self.assertIsNone(store.tasks(proposal["task_id"])[0]["result"])
                        self.assertIsNone(container.tool_registry.get("approve_device_action"))
                        self.assertIsNone(container.tool_registry.get("resume_device_dispatch"))
                    finally:
                        await container.aclose()

                asyncio.run(verify())


if __name__ == "__main__":
    unittest.main()
