"""Real setup boundaries and provider probes using offline transports/processes."""
import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from bootstrap_program import PROGRAM
from chat import ChatError
from code_workspace import CodingWorkspace
from connection_checks import PROBES, probe_provider
from connections import Connections
from integration_capabilities import IntegrationCapabilitiesMixin
from setup_bootstrap import dependency_plan, program, runtime_plan
from workspace import WorkspaceStore
from tests.test_connections import FakeKeychain


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_providers_make_only_fixed_reads_and_drop_profile_content(self):
        examples = {"github": {"id": 1, "login": "private-profile"}, "render": [{"service": {"name": "private-project"}}],
            "gmail": {"messagesTotal": 3, "emailAddress": "private@example.invalid"}, "drive": {"storageQuota": {"usage": "123"}},
            "calendar": {"items": []}, "slack": {"ok": True, "user_id": "U123456", "email": "private@example.invalid"},
            "notion": {"id": "user", "name": "private-profile"}, "dropbox": {"account_id": "account", "name": "private-profile"},
            "microsoft": {"id": "account", "displayName": "private-profile"}}
        for provider, body in examples.items():
            with self.subTest(provider=provider):
                calls = []
                def response(request):
                    calls.append(request)
                    self.assertEqual(request.method, PROBES[provider][0])
                    self.assertEqual(str(request.url).split("?", 1)[0], PROBES[provider][1])
                    self.assertEqual(request.headers["Authorization"], "Bearer native-only-token")
                    return httpx.Response(200, json={**body, "secret": "native-only-token"} if isinstance(body, dict) else body)
                result = await probe_provider(provider, "native-only-token", transport=httpx.MockTransport(response))
                self.assertTrue(result["live_verified"])
                self.assertFalse(result["write_permissions_verified"])
                self.assertEqual(len(calls), 1)
                self.assertNotIn("private", json.dumps(result)); self.assertNotIn("native-only-token", json.dumps(result))

    async def test_redirects_denials_and_slack_error_are_never_a_green_check(self):
        for status, state in [(302, "invalid_response"), (401, "expired"), (403, "denied"), (429, "rate_limited")]:
            calls = []
            def response(request):
                calls.append(request)
                return httpx.Response(status, headers={"location": "https://not-the-provider.invalid/"}, json={"secret": "never-display"})
            result = await probe_provider("github", "token", transport=httpx.MockTransport(response))
            self.assertEqual(result["state"], state); self.assertFalse(result["live_verified"])
            self.assertEqual(len(calls), 1); self.assertNotIn("never-display", str(result))
        result = await probe_provider("slack", "token", transport=httpx.MockTransport(lambda _: httpx.Response(200,
            json={"ok": False, "error": "token_revoked", "user_id": "old-user"})))
        self.assertEqual(result["state"], "expired")
        result = await probe_provider("notion", "token", transport=httpx.MockTransport(lambda _: httpx.Response(200, content=b"x" * 66000)))
        self.assertEqual(result["state"], "invalid_response")


class ConnectionBridge(IntegrationCapabilitiesMixin):
    def __init__(self):
        self.owner = "owner"
        self.connections = Connections(FakeKeychain())
        self.write_state = {}

    def _require(self):
        return self.owner

    def _action(self, fn, **kwargs):
        return fn()


class ConnectionHealthTests(unittest.TestCase):
    def setUp(self):
        self.bridge = ConnectionBridge()
        self.bridge.connections.set("owner", "github", {"token": "native-token"})

    def test_stored_status_makes_no_network_call_but_explicit_check_does(self):
        with patch("integration_capabilities.probe_provider", new=AsyncMock(return_value={"provider": "github", "live_verified": True})) as probe:
            self.assertFalse(self.bridge.connection_health("github")["live_verified"])
            probe.assert_not_awaited()
            self.assertTrue(self.bridge.check_connection("github")["live_verified"])
            probe.assert_awaited_once_with("github", "native-token")
            self.assertIsNotNone(self.bridge.connection_health("github")["last_check"])
            self.bridge.connections.set("owner", "github", {"token": "another-account"})
            self.assertIsNone(self.bridge.connection_health("github")["last_check"])

    def test_account_or_connection_switch_discards_inflight_success(self):
        async def change(*args):
            self.bridge.connections.set("owner", "github", {"token": "new-account-token"})
            return {"provider": "github", "live_verified": True}
        with patch("integration_capabilities.probe_provider", new=change):
            with self.assertRaisesRegex(ChatError, "changed"):
                self.bridge.check_connection("github")
        self.assertFalse(getattr(self.bridge, "_connection_checks", {}))
        with self.assertRaises(ChatError):
            self.bridge.check_connections(["github", "github"])


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / "project $(echo do-not-run)"; self.folder.mkdir()
        self.store = WorkspaceStore(":memory:")
        self.workspace = CodingWorkspace(self.store, self.root / "app-data")
        self.workspace.enable("owner", self.folder, lambda _: True)
        (self.folder / "package.json").write_text('{"name":"test"}')
        (self.folder / "package-lock.json").write_text('{"lockfileVersion":3,"packages":{"":{"name":"test"}}}')
        self.plan = dependency_plan(self.workspace, "owner")

    def tearDown(self):
        self.store.db.close(); self.temp.cleanup()

    def runner(self, plan=None):
        scope = {"__name__": "offline_setup", "PLAN": plan or self.plan}
        exec(compile(PROGRAM, "exported_setup", "exec"), scope)
        return scope

    def test_dev_requirement_include_and_npm_shrinkwrap_are_pinned(self):
        (self.folder / "requirements.txt").write_text("httpx==0.28.1\n")
        dev = self.folder / "requirements-dev.txt"
        dev.write_text("-r requirements.txt\npytest==8.0.0\n")
        lock = self.folder / "npm-shrinkwrap.json"
        lock.write_text('{"lockfileVersion":3,"packages":{}}')
        with self.assertRaisesRegex(RuntimeError,"shrinkwrap"):
            self.runner()["checked_root"](self.plan)
        plan = dependency_plan(self.workspace, "owner")
        scope = self.runner(plan)
        with patch("shutil.which", return_value="/usr/bin/npm"):
            commands = scope["setup_commands"](plan, self.folder, {"PATH": "/usr/bin"})
        self.assertIn("requirements-dev.txt", commands[-1])
        self.assertIn("--only-binary=:all:", commands[-1])
        dev.write_text("-r other.txt")
        with self.assertRaises(RuntimeError):
            scope["checked_root"](plan)
        plan = dependency_plan(self.workspace, "owner")
        with patch("shutil.which", return_value="/usr/bin/npm"), self.assertRaises(RuntimeError):
            scope["setup_commands"](plan, self.folder, {"PATH": "/usr/bin"})

    def test_export_is_inspectable_and_cancel_runs_no_commands(self):
        source = program(self.plan).decode()
        self.assertIn(self.plan["manifests"]["package.json"], source)
        scope = self.runner()
        with patch("builtins.input", return_value="CANCEL"), patch("shutil.which", return_value="/usr/bin/npm"), \
                patch("subprocess.run") as run, contextlib.redirect_stdout(io.StringIO()):
            scope["main"]()
        run.assert_not_called()

    def test_changed_or_symlinked_manifest_aborts_before_any_command(self):
        scope = self.runner()
        (self.folder / "package.json").write_text('{"name":"changed"}')
        with patch("subprocess.run") as run:
            with self.assertRaisesRegex(RuntimeError, "changed"):
                scope["main"]()
        run.assert_not_called()
        (self.folder / "package.json").unlink()
        external = self.root / "outside"; external.write_text('{"name":"test"}')
        (self.folder / "package.json").symlink_to(external)
        with self.assertRaises(OSError): scope["checked_root"](self.plan)

    def test_setup_uses_exact_argv_scrubs_secrets_and_disables_install_scripts(self):
        scope = self.runner()
        with patch.dict(os.environ, {"OPENAI_API_KEY":"must-not-inherit", "NPM_TOKEN":"must-not-inherit", "PYTHONPATH":"/untrusted"}), \
                patch("builtins.input", return_value="SET UP"), patch("shutil.which", return_value="/usr/bin/npm"), \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run, contextlib.redirect_stdout(io.StringIO()):
            scope["main"]()
        command = run.call_args.args[0]
        self.assertIsInstance(command, list); self.assertIn("--ignore-scripts", command)
        self.assertEqual(run.call_args.kwargs["cwd"], self.folder)
        self.assertFalse(run.call_args.kwargs["shell"])
        for secret in ("OPENAI_API_KEY", "NPM_TOKEN", "PYTHONPATH"):
            self.assertNotIn(secret, run.call_args.kwargs["env"])

    def test_custom_registry_or_project_configuration_requires_separate_review(self):
        (self.folder / "package-lock.json").write_text(json.dumps({"lockfileVersion":3,"packages":{
            "node_modules/private":{"resolved":"https://private.invalid/package"}}}))
        plan = dependency_plan(self.workspace, "owner")
        scope = self.runner(plan)
        with patch("subprocess.run") as run, patch("shutil.which", return_value="/usr/bin/npm"):
            with self.assertRaisesRegex(RuntimeError, "non-public"):
                scope["main"]()
        run.assert_not_called()
        (self.folder / ".npmrc").write_text("//registry.npmjs.org/:_authToken=private")
        with self.assertRaisesRegex(RuntimeError, "configuration"):
            scope["checked_root"](plan)

    def test_python_bootstrap_rejects_requirement_includes_and_existing_environments(self):
        (self.folder / "requirements.txt").write_text("-r /outside/requirements.txt")
        scope = self.runner(dependency_plan(self.workspace, "owner"))
        with patch("shutil.which", return_value="/usr/bin/npm"):
            with self.assertRaisesRegex(RuntimeError, "Requirements"):
                scope["main"]()
        (self.folder / "requirements.txt").write_text("httpx>=0.28,<1\n")
        (self.folder / ".venv").mkdir()
        scope = self.runner(dependency_plan(self.workspace, "owner"))
        with patch("shutil.which", return_value="/usr/bin/npm"):
            with self.assertRaisesRegex(RuntimeError, "already exists"):
                scope["main"]()

    def test_runtime_installs_official_package_to_local_prefix_after_review(self):
        home = self.root / "home"; home.mkdir()
        scope = self.runner(runtime_plan())
        with patch("pathlib.Path.home", return_value=home), patch("shutil.which", return_value="/usr/bin/npm"), \
                patch("builtins.input", return_value="SET UP"), patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            scope["main"]()
        self.assertIn("@openai/codex@latest", run.call_args.args[0])
        self.assertIn(str(home / ".local/share/april-tools"), run.call_args.args[0])
