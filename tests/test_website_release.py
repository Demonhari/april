import asyncio
import hashlib
import io
import json
import time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
import zipfile

import httpx
from chat import ChatError
from connections import ConnectionError as AppConnectionError
from coding_lifecycle_capabilities import CodingLifecycleMixin
from git_workspace import capture_source
from publication_checks import publication_checks as read_publication_checks
from tests import test_coding_workflow as foundation
from website_release import SiteReleases, build_settings, capture_static, check_target, read_static_service


class WebsiteReleaseTests(unittest.TestCase):
    setUp = foundation.CodingWorkflowTests.setUp
    tearDown = foundation.CodingWorkflowTests.tearDown
    git = foundation.CodingWorkflowTests.git
    handle = foundation.CodingWorkflowTests.handle

    def build(self):
        folder = self.folder / "dist"; folder.mkdir(exist_ok=True)
        (folder / "index.html").write_text('<!doctype html><title>Reviewed site</title><script src="site.js"></script>')
        (folder / "site.js").write_text('document.title="Reviewed site";')
        return folder

    def host(self):
        class Host(CodingLifecycleMixin):
            owner = "owner"
            def _require(self): return self.owner
            def _action(self, fn): return fn()
            def _save_bytes(self, path, data): self.saved = (path, data); return True
        host = Host(); host.store = self.store; host.code_workspace = self.workspace; host.code_workflow = self.workflow
        host.execution = SimpleNamespace(status=lambda: {"enabled": True, "workspace": str(self.folder)})
        host.connection_records = {provider: {"connection_id": provider+"-connection", "token": "fake-"+provider+"-token",
            "allow_reviewed_writes": provider == "render"} for provider in ("github", "render")}
        host.connections = SimpleNamespace(get=lambda owner, provider: host.connection_records.get(provider),
            token=lambda owner, provider: host.connection_records[provider]["token"],
            write_status=lambda owner: {provider: row.get("allow_reviewed_writes", False) for provider, row in host.connection_records.items()})
        host.write_state = {"render": True}; host._confirm_native = Mock(return_value=True)
        host.ledger = SimpleNamespace(receipt=Mock(return_value="receipt"), receipt_update=Mock())
        host.saved = None
        return host

    @staticmethod
    def fresh_ci(publication):
        return {"publication_id": publication["id"], "repository": publication["repository"], "commit": publication["commit"],
            "ci_state": "passed", "checked_at": time.time(), "partial": False, "errors": {},
            "checks": [{"name": "Verified suite", "state": "success", "kind": "check"}], "pull_requests": []}

    def prepared(self):
        output = self.build(); host = self.host(); host._pick = lambda *args, **kwargs: output
        summary = host.prepare_site_release("owner/repo", "main", "npm ci && npm run build")
        plan = host._site_release_cache().get("owner", self.workspace, summary["id"])
        publication = {"id": "publication", "repository": "owner/repo", "branch": "april/review-123", "base_branch": "main",
            "commit": "a"*40, "source_digest": plan["source_digest"], "chat_id": self.chat}
        ci = self.fresh_ci(publication)
        # Deliberately keep a very old saved green receipt. Deployment must
        # replace it with a live read at preparation and again after approval.
        host._site_publication = lambda owner, selected: (publication, {**ci, "checked_at": 123})
        host.live_ci = AsyncMock(side_effect=lambda receipt, token: self.fresh_ci(receipt))
        patcher = patch("publication_checks.publication_checks", host.live_ci)
        patcher.start(); self.addCleanup(patcher.stop)
        service = {"id": "srv-test", "name": "Website", "repo": "https://github.com/owner/repo", "branch": "main", "rootDir": "",
            "suspended": "not_suspended", "updatedAt": "2026-12-06T00:00:00Z", "buildCommand": plan["build_command"],
            "publishPath": "dist", "url": "https://reviewed.onrender.com"}
        return host, summary, plan, publication, ci, service

    def test_confirmed_site_publication_status_marker_and_rollback(self):
        from site_gateway import release
        from site_host import gateway
        host, summary, plan, *_ = self.prepared()
        host._chat_store = lambda *_: self.store
        domain = "site.example.org"
        folder = self.root / "versions"
        folder.mkdir()
        def endpoint(req):
            result = release(folder, json.loads(req.content))
            return httpx.Response(200, json=result | {"host": domain, "access": "restricted"})
        async def connect(hostname, key, body):
            return await gateway(hostname, key, body, httpx.MockTransport(endpoint))
        def request(action, target=""):
            return host.managed_site(self.chat, domain.upper(), action, summary["id"], target)
        with (patch("native_secrets.secret_prompt", return_value="A"*43),
              patch("site_host.gateway", connect),
              patch("site_host.live_digest", return_value=summary["build_digest"]) as marker):
            host._confirm_native.return_value = False
            self.assertFalse(request("publish"))
            self.assertEqual(request("status")["current"], "none")
            host._confirm_native.return_value = True
            first = request("publish")["current"]
            self.assertEqual(first, summary["build_digest"])
            self.assertTrue(host.check_site_release(summary["id"], domain.upper())["matched"])
            marker.assert_awaited_once_with(domain)
            original = plan["build"]["files"]["site.js"]
            self.assertEqual((folder/"live/site.js").read_bytes(), original)
            (self.folder/"dist/site.js").write_bytes(b"// second version")
            summary = host.prepare_site_release("owner/repo", "main")
            self.assertNotEqual(request("publish")["current"], first)
            self.assertEqual(request("activate", first)["current"], first)
            self.assertEqual((folder/"live/site.js").read_bytes(), original)

    def test_archive_contains_exact_static_bytes_manifest_and_inert_configuration(self):
        host, summary, plan, *_ = self.prepared()
        host._pick = lambda *args, **kwargs: self.root / "site.zip"
        result = host.export_site_release(summary["id"])
        self.assertTrue(result["saved"])
        self.assertFalse(result["deployed"])
        with zipfile.ZipFile(io.BytesIO(host.saved[1])) as archive:
            self.assertEqual(archive.read("site/site.js"), (self.folder / "dist/site.js").read_bytes())
            manifest = json.loads(archive.read("manifest.json"))
            for file in manifest["files"]:
                self.assertEqual(hashlib.sha256(archive.read("site/" + file["path"])).hexdigest(), file["sha256"])
            blueprint = archive.read("render.yaml").decode()
            self.assertIn('autoDeployTrigger: "off"', blueprint)
            self.assertIn('staticPublishPath: "dist"', blueprint)
            self.assertNotIn("fake-token", host.saved[1].decode("latin1"))
            self.assertIn("has not created a public URL", archive.read("README.md").decode())
            self.assertNotIn("owner", manifest)
            self.assertNotIn("folder", manifest)
        self.assertEqual(result["sha256"], hashlib.sha256(host.saved[1]).hexdigest())
        host._confirm_native.assert_not_called()

    def test_optional_host_config_only_serves_the_approved_static_directory(self):
        host, summary, plan, *_ = self.prepared()
        host._pick = lambda *args, **kwargs: self.root / "site.zip"
        result = host.export_site_release(summary["id"], "demo.example.org", "restricted")
        self.assertFalse(result["deployed"])
        with zipfile.ZipFile(io.BytesIO(host.saved[1])) as archive:
            self.assertIn("demo.example.org", archive.read("Caddyfile").decode())
            self.assertIn("./site:/srv:ro", archive.read("compose.yaml").decode())
            self.assertIn("SITE_PASSWORD_HASH", archive.read("HOSTING.md").decode())
            self.assertEqual(archive.read("site/index.html"), (self.folder / "dist/index.html").read_bytes())

    def test_source_and_output_changes_invalidate_handoff(self):
        host, summary, *_ = self.prepared()
        host._pick = lambda *args, **kwargs: self.root / "site.zip"
        (self.folder / "dist/site.js").write_text("changed output")
        with self.assertRaisesRegex(ChatError, "build changed"):
            host.export_site_release(summary["id"])
        self.assertIsNone(host.saved)
        host, summary, *_ = self.prepared()
        (self.folder / "app.py").write_text("changed source\n")
        with self.assertRaisesRegex(ChatError, "source changed"):
            host.export_site_release(summary["id"])
        self.assertIsNone(host.saved)

    def test_account_switch_or_change_during_save_blocks_export(self):
        host, summary, *_ = self.prepared()
        def pick(*args, **kwargs):
            host.owner = "other"
            return self.root / "site.zip"
        host._pick = pick
        with self.assertRaisesRegex(ChatError, "account or project source changed"):
            host.export_site_release(summary["id"])
        self.assertIsNone(host.saved)

    def test_static_scope_rejects_links_private_files_server_files_and_missing_index(self):
        folder = self.build()
        unsafe = folder / "private-link.js"; unsafe.symlink_to(self.folder / "app.py")
        with self.assertRaises(ChatError): capture_static(self.workspace, "owner", folder)
        unsafe.unlink()
        for name in (".env", "credentials.json", "server.py"):
            path = folder / name; path.write_text("not static")
            with self.subTest(name=name), self.assertRaises(ChatError): capture_static(self.workspace, "owner", folder)
            path.unlink()
        (folder / "index.html").unlink()
        with self.assertRaisesRegex(ChatError, "index.html"): capture_static(self.workspace, "owner", folder)
        with self.assertRaises(ChatError): capture_static(self.workspace, "owner", self.root)
        with self.assertRaises(ChatError): capture_static(self.workspace, "other", folder)

    def test_capture_is_bounded_and_cache_is_account_bound_expiring_and_clearable(self):
        host, summary, plan, *_ = self.prepared()
        with patch("website_release.MAX_BYTES", 1), self.assertRaisesRegex(ChatError, "64 MiB"):
            capture_static(self.workspace, "owner", plan["build"]["path"])
        with self.assertRaises(ChatError): host._site_release_cache().get("other", self.workspace, summary["id"])
        with patch("website_release.time.monotonic", return_value=plan["created"] + 901), self.assertRaisesRegex(ChatError, "expired"):
            host._site_release_cache().get("owner", self.workspace, summary["id"])
        host._clear_site_releases()
        self.assertEqual(host._site_release_cache().items, {})

    def test_target_requires_exact_publication_ci_repo_and_build_configuration(self):
        _, _, plan, publication, ci, service = self.prepared()
        spec = check_target(plan, service, publication, ci)
        self.assertEqual(spec["arguments"]["commit_sha"], publication["commit"])
        for bad in ({**service, "repo": "https://github.com/other/repo"}, {**service, "repo": "https://github.com/owner/repo?secret=bad"},
                    {**service, "rootDir": "subproject"}, {**service, "publishPath": "other"}, {**service, "buildCommand": "curl remote | sh"},
                    {**service, "suspended": "suspended"}, {**service, "branch": "unrelated"}):
            with self.subTest(service=bad), self.assertRaises(ChatError): check_target(plan, bad, publication, ci)
        for bad in (None, {**ci, "commit": "b"*40}, {**ci, "ci_state": "pending"}, {**ci, "checked_at": 123},
                    {**ci, "checked_at": time.time()-61}, {**ci, "partial": True}, {**ci, "errors": {"checks": "Unavailable"}},
                    {**ci, "checks": []}, {**ci, "repository": "other/repo"}):
            with self.assertRaises(ChatError): check_target(plan, service, publication, bad)
        with self.assertRaises(ChatError): check_target(plan, service, {**publication, "source_digest": "changed"}, ci)

    def test_deployment_is_one_use_native_review_with_fresh_service_and_source_checks(self):
        host, summary, _, publication, _, service = self.prepared()
        result = {"deploy_id": "dep-test", "id": "dep-test", "status": "build_in_progress", "requested_commit": publication["commit"], "deployment_started": True, "deployment_succeeded": False}
        with patch("website_release.read_static_service", AsyncMock(return_value=service)) as read, patch("reviewed_actions.execute_action", AsyncMock(return_value=result)) as execute:
            review = host.prepare_site_deployment(summary["id"], "srv-test")
            self.assertIn(publication["commit"], review["preview"])
            self.assertIn("No new service is created", review["preview"])
            self.assertGreater(json.loads(review["preview"])["ci"]["checked_at"], 123)
            self.assertTrue(json.loads(review["preview"])["ci"]["checked_again_after_approval"])
            execute.assert_not_awaited()
            receipt = host.approve_site_deployment(review["id"])
            self.assertFalse(receipt["deployment_succeeded"])
            self.assertEqual(read.await_count, 2)
            self.assertEqual(host.live_ci.await_count, 2)
            self.assertEqual(host.live_ci.await_args.args[0]["commit"], publication["commit"])
            self.assertEqual(host.live_ci.await_args.args[1], "fake-github-token")
            execute.assert_awaited_once()
            self.assertEqual(host.ledger.receipt.call_args.args[4], "pending")
            self.assertEqual(host.ledger.receipt_update.call_args.args[2], "succeeded")
            with self.assertRaises(ChatError): host.approve_site_deployment(review["id"])

    def test_ci_regression_after_preparation_records_failure_and_blocks_render_post(self):
        host, summary, _, publication, _, service = self.prepared()
        with patch("website_release.read_static_service", AsyncMock(return_value=service)), patch("reviewed_actions.execute_action", AsyncMock()) as execute:
            review = host.prepare_site_deployment(summary["id"], "srv-test")
            host.live_ci.side_effect = lambda receipt, token: {**self.fresh_ci(receipt), "ci_state": "failed", "checks": [{"name": "Suite", "state": "failure"}]}
            with self.assertRaisesRegex(ChatError, "Fresh, complete GitHub CI"):
                host.approve_site_deployment(review["id"])
            execute.assert_not_awaited(); host.ledger.receipt.assert_not_called()
            self.assertEqual(host.live_ci.await_count, 2)
            row = self.store.db.execute("SELECT payload FROM coding_ci_receipts WHERE owner=? AND publication_id=?", ("owner", publication["id"])).fetchone()
            self.assertEqual(json.loads(row["payload"])["ci_state"], "failed")
            with self.assertRaises(ChatError): host.approve_site_deployment(review["id"])

    def test_fresh_pending_incomplete_absent_or_unavailable_ci_never_uses_saved_pass(self):
        for state in ("pending", "incomplete", "not_reported", "unavailable"):
            with self.subTest(state=state):
                host, summary, _, _, _, service = self.prepared()
                if state == "unavailable":
                    host.live_ci.side_effect = AppConnectionError("GitHub unavailable")
                else:
                    host.live_ci.side_effect = lambda receipt, token, state=state: {**self.fresh_ci(receipt), "ci_state": state}
                with patch("website_release.read_static_service", AsyncMock(return_value=service)), patch("reviewed_actions.execute_action", AsyncMock()) as execute:
                    with self.assertRaises((ChatError, AppConnectionError)):
                        host.prepare_site_deployment(summary["id"], "srv-test")
                    execute.assert_not_awaited(); host.ledger.receipt.assert_not_called()
                    self.assertFalse(getattr(host, "_site_deploy_reviews", {}))

    def test_github_key_replacement_before_during_approval_or_ci_read_blocks_post(self):
        for phase in ("before_approval", "native_confirmation", "ci_read"):
            with self.subTest(phase=phase):
                host, summary, _, _, _, service = self.prepared()
                def replace():
                    host.connection_records["github"] = {"connection_id": "replacement-github", "token": "replacement-token"}
                with patch("website_release.read_static_service", AsyncMock(return_value=service)), patch("reviewed_actions.execute_action", AsyncMock()) as execute:
                    review = host.prepare_site_deployment(summary["id"], "srv-test")
                    if phase == "before_approval":
                        replace()
                    elif phase == "native_confirmation":
                        host._confirm_native.side_effect = lambda *args: (replace(), True)[1]
                    else:
                        def changed(receipt, token):
                            replace()
                            return self.fresh_ci(receipt)
                        host.live_ci.side_effect = changed
                    with self.assertRaisesRegex(ChatError, "GitHub connection changed"):
                        host.approve_site_deployment(review["id"])
                    execute.assert_not_awaited(); host.ledger.receipt.assert_not_called()
                    with self.assertRaises(ChatError): host.approve_site_deployment(review["id"])

    def test_real_exact_commit_read_helper_refreshes_both_github_ci_endpoints(self):
        host, summary, _, publication, _, service = self.prepared()
        requests = []; failed = False
        async def read(url, token, params=None, **kwargs):
            requests.append((url, token))
            if url.endswith("/check-runs"):
                return {"total_count": 1, "check_runs": [{"name": "Suite", "status": "completed", "conclusion": "failure" if failed else "success"}]}
            if url.endswith("/status"):
                return {"total_count": 0, "statuses": []}
            return []
        # Exercise the real existing helper with controlled provider reads,
        # rather than the fixture's direct result stub.
        with patch("publication_checks.publication_checks", read_publication_checks), patch("publication_checks._request", side_effect=read), \
                patch("website_release.read_static_service", AsyncMock(return_value=service)), patch("reviewed_actions.execute_action", AsyncMock()) as execute:
            review = host.prepare_site_deployment(summary["id"], "srv-test")
            failed = True
            with self.assertRaisesRegex(ChatError, "Fresh, complete GitHub CI"):
                host.approve_site_deployment(review["id"])
            execute.assert_not_awaited()
        ci_reads = [url for url, _ in requests if "/commits/" in url]
        self.assertEqual(len(ci_reads), 4)
        self.assertTrue(all("/commits/"+publication["commit"]+"/" in url for url in ci_reads))
        self.assertTrue(all(token == "fake-github-token" for _, token in requests))

    def test_post_confirmation_service_drift_and_cancel_prevent_deployment(self):
        host, summary, _, _, _, service = self.prepared()
        with patch("website_release.read_static_service", AsyncMock(side_effect=[service, {**service, "updatedAt": "changed"}])), patch("reviewed_actions.execute_action", AsyncMock()) as execute:
            review = host.prepare_site_deployment(summary["id"], "srv-test")
            with self.assertRaisesRegex(ChatError, "configuration changed"):
                host.approve_site_deployment(review["id"])
            execute.assert_not_awaited()
        host._confirm_native.return_value = False
        with patch("website_release.read_static_service", AsyncMock(return_value=service)), patch("reviewed_actions.execute_action", AsyncMock()) as execute:
            review = host.prepare_site_deployment(summary["id"], "srv-test")
            self.assertFalse(host.approve_site_deployment(review["id"]))
            execute.assert_not_awaited()

    def test_source_change_during_native_confirmation_prevents_deployment(self):
        host, summary, _, _, _, service = self.prepared()
        def confirm(*args): (self.folder / "app.py").write_text("late source edit\n"); return True
        host._confirm_native = confirm
        with patch("website_release.read_static_service", AsyncMock(return_value=service)), patch("reviewed_actions.execute_action", AsyncMock()) as execute:
            review = host.prepare_site_deployment(summary["id"], "srv-test")
            with self.assertRaisesRegex(ChatError, "source changed"):
                host.approve_site_deployment(review["id"])
            execute.assert_not_awaited()

    def test_stored_render_permission_revoked_during_native_confirmation_blocks_deployment(self):
        host, summary, _, _, _, service = self.prepared()
        def confirm(*args):
            host.connection_records["render"]["allow_reviewed_writes"] = False
            return True
        host._confirm_native = confirm
        with patch("website_release.read_static_service", AsyncMock(return_value=service)), patch("reviewed_actions.execute_action", AsyncMock()) as execute:
            review = host.prepare_site_deployment(summary["id"], "srv-test")
            with self.assertRaisesRegex(ChatError, "authorization changed"):
                host.approve_site_deployment(review["id"])
            execute.assert_not_awaited()

    def test_uncertain_deployment_is_recorded_without_retry(self):
        host, summary, _, _, _, service = self.prepared()
        with patch("website_release.read_static_service", AsyncMock(return_value=service)), patch("reviewed_actions.execute_action", AsyncMock(side_effect=RuntimeError("unconfirmed"))) as execute:
            review = host.prepare_site_deployment(summary["id"], "srv-test")
            with self.assertRaises(RuntimeError): host.approve_site_deployment(review["id"])
            self.assertEqual(host.ledger.receipt_update.call_args.args[2], "uncertain")
            with self.assertRaises(ChatError): host.approve_site_deployment(review["id"])
            execute.assert_awaited_once()

    def test_live_status_requires_the_requested_commit(self):
        host = self.host()
        host._site_deploy_receipts = {"dep-test": {"owner": "owner", "folder": str(self.folder), "service_id": "srv-test", "commit": "a"*40, "url": "https://site.onrender.com"}}
        with patch("connections.read_connected", AsyncMock(return_value={"id": "dep-test", "status": "live", "commit": {"id": "b"*40}})):
            result = host.site_deployment_status("dep-test")
            self.assertFalse(result["deployment_succeeded"])
            self.assertFalse(result["commit_matches"])
        with patch("connections.read_connected", AsyncMock(return_value={"id": "dep-test", "status": "live", "commit": {"id": "a"*40}})):
            self.assertTrue(host.site_deployment_status("dep-test")["deployment_succeeded"])
        host.owner = "other"
        with self.assertRaises(ChatError): host.site_deployment_status("dep-test")


class WebsiteProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_is_fixed_origin_bounded_and_returns_no_secrets(self):
        calls = []
        def handle(request):
            calls.append(request)
            return httpx.Response(200, json={"id": "srv-test", "type": "static_site", "name": "Site", "repo": "https://github.com/a/b", "rootDir": "",
                "suspended": "not_suspended", "environmentVariables": [{"value": "secret-token"}], "serviceDetails": {"buildCommand": "npm run build", "publishPath": "dist", "url": "https://site.onrender.com"}})
        result = await read_static_service("srv-test", "fake", httpx.MockTransport(handle))
        self.assertEqual(calls[0].method, "GET")
        self.assertEqual(str(calls[0].url), "https://api.render.com/v1/services/srv-test")
        self.assertNotIn("secret-token", json.dumps(result))
        for bad in ("https://evil.test", "srv-../secrets", ""):
            with self.assertRaises(ChatError): await read_static_service(bad, "fake", httpx.MockTransport(handle))
        self.assertEqual(len(calls), 1)
