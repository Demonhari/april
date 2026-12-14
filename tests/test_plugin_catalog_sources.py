"""Catalog exchange never installs, broadens permissions or trusts publisher text."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from chat import ChatError
from extension_skills import InstructionSkills
from plugin_catalog_sources import catalog_bytes, catalog_digest, catalog_url, decode_catalog, fetch_catalog, validate_catalog
from plugin_packages import PluginPackages
from tests.test_plugin_packages import Host, example
from workspace import WorkspaceStore

URL = "https://raw.githubusercontent.com/example/workflows/main/catalog.json"


def catalog():
    return {"schema_version": 1, "title": "Community workflows", "packages": [{"category": "research", "manifest": example()}]}


class CatalogValidationTests(unittest.TestCase):
    def test_signed_catalog_pins_publisher_and_bytes(self):
        from catalog_signature import sign
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        item,pin=sign(Ed25519PrivateKey.generate(),catalog())
        self.assertEqual(decode_catalog(catalog_bytes(item),pin),validate_catalog(catalog()))
        for source,digest in [(item,"b"*64),(catalog(),pin),(item,None)]:
            with self.assertRaises(ChatError):
                decode_catalog(catalog_bytes(source),digest)
        item["catalog"]["packages"][0]["manifest"]["instructions"]="tampered"
        with self.assertRaises(ChatError):
            decode_catalog(catalog_bytes(item),pin)


    def test_roundtrip_digest_and_executable_duplicate_or_oversized_input(self):
        value = validate_catalog(catalog())
        self.assertEqual(decode_catalog(catalog_bytes(value)), value)
        self.assertEqual(catalog_digest(value), catalog_digest(decode_catalog(catalog_bytes(value))))
        cases = [{**catalog(), "script": "alert(1)"}, {**catalog(), "packages": []},
                 {**catalog(), "packages": catalog()["packages"] * 2}]
        value = catalog(); value["packages"][0]["manifest"]["permissions"] = ["all"]; cases.append(value)
        value = catalog(); value["packages"][0]["url"] = URL; cases.append(value)
        for value in cases:
            with self.assertRaises(ChatError):
                validate_catalog(value)
        for raw in (b'{"schema_version":1,"schema_version":1}', b'x' * (512 * 1024 + 1)):
            with self.assertRaises(ChatError):
                decode_catalog(raw)

    def test_exact_public_raw_origins_only_no_tokens_or_ambiguous_urls(self):
        self.assertEqual(catalog_url(URL), URL)
        for value in ("http://raw.githubusercontent.com/a/b/main/c.json", "https://example.test/catalog.json",
                      URL + "?token=secret", URL + "#section", URL.replace("https://", "https://me:secret@"),
                      URL.replace(".com/", ".com:443/"), URL.replace("main/", "../"),
                      URL.replace("main/", "%2e%2e/"), "https://127.0.0.1/a/b/c/d.json"):
            with self.subTest(value=value), self.assertRaises(ChatError):
                catalog_url(value)


class CatalogDownloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_bounded_request_has_no_ambient_credentials_and_validates_every_manifest(self):
        requests, guards = [], []
        def handler(request):
            requests.append(request)
            return httpx.Response(200, content=catalog_bytes(catalog()), headers={"content-type": "text/plain; charset=utf-8"})
        result = await fetch_catalog(URL, transport=httpx.MockTransport(handler), request_guard=lambda: guards.append(True))
        self.assertEqual(result, validate_catalog(catalog()))
        self.assertEqual(len(requests), 1)
        self.assertNotIn("authorization", requests[0].headers)
        self.assertNotIn("cookie", requests[0].headers)
        self.assertEqual(str(requests[0].url), URL)
        self.assertGreaterEqual(len(guards), 2)

    async def test_redirect_failure_content_type_size_and_revocation_fail_closed(self):
        responses = [httpx.Response(302, headers={"location": "https://private.example/"}),
                     httpx.Response(403), httpx.Response(200, text="<html>not JSON</html>", headers={"content-type": "text/html"}),
                     httpx.Response(200, content=b"x" * (512 * 1024 + 1), headers={"content-type": "text/plain"})]
        for response in responses:
            requests = []
            def handler(request):
                requests.append(request); return response
            with self.assertRaises(ChatError):
                await fetch_catalog(URL, transport=httpx.MockTransport(handler))
            self.assertEqual(len(requests), 1)
        state = {"current": True}
        def revoked(request):
            state["current"] = False
            return httpx.Response(200, json=catalog())
        def guard():
            if not state["current"]:
                raise ChatError("Account changed")
        with self.assertRaisesRegex(ChatError, "Account changed"):
            await fetch_catalog(URL, transport=httpx.MockTransport(revoked), request_guard=guard)


class CatalogBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = WorkspaceStore(Path(self.tmp.name) / "history.db")
        self.path = Path(self.tmp.name) / "catalog.json"
        self.path.write_bytes(catalog_bytes(catalog()))
        self.host = Host(self.store, self.path)
        self.packages = PluginPackages(self.store)

    def tearDown(self):
        self.store.db.close(); self.tmp.cleanup()

    def test_signed_origin_survives_review_and_install(self):
        from catalog_signature import sign
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        envelope,pin=sign(Ed25519PrivateKey.generate(),catalog())
        Path(self.path).write_bytes(catalog_bytes(envelope))
        loaded=self.host.plugin_catalog_import(pin)["value"]
        row=next(row for row in self.host.plugin_packages_discover()["value"]["items"] if row["origin"]=="external")
        self.assertEqual(row["signing_fingerprint"],pin)
        review=self.host.review_catalog_package("personal.research",loaded["digest"])["value"]
        self.host._confirm_native=lambda *_:True
        result=self.host.install_plugin_package(review["review_id"])
        self.assertIn("value",result)
        self.assertEqual(self.packages.list("owner")[0]["origin"]["signing_fingerprint"],pin)

    def test_load_discover_exact_review_install_and_select_separate_skill(self):
        loaded = self.host.plugin_catalog_import()["value"]
        self.assertFalse(loaded["installed"])
        discovered = self.host.plugin_packages_discover()["value"]
        row = next(row for row in discovered["items"] if row["origin"] == "external")
        self.assertEqual(row["catalog_digest"], loaded["digest"])
        self.assertEqual(self.packages.list("owner"), [])
        review = self.host.review_catalog_package("personal.research", loaded["digest"])["value"]
        self.assertEqual(review["catalog_source"]["source"], "catalog.json")
        messages = []
        self.host._confirm_native = lambda title, message: messages.append(message) or True
        installed = self.host.install_plugin_package(review["review_id"])["value"]
        self.assertIn(loaded["digest"], messages[0])
        skills = InstructionSkills(self.store)
        self.assertEqual(skills.context("owner", []), "")
        self.assertIn("Cite each material source", skills.context("owner", [installed["skill_id"]]))
        self.assertEqual(self.host.extensions.list("owner"), [])
        self.assertEqual(self.host.connection_state, {})
        self.assertIn("error", self.host.install_plugin_package(review["review_id"]))

    def test_catalog_and_account_change_invalidate_selection_or_pending_install(self):
        loaded = self.host.plugin_catalog_import()["value"]
        self.assertIn("error", self.host.review_catalog_package("personal.research", "changed"))
        pending = self.host.review_catalog_package("personal.research", loaded["digest"])["value"]
        self.host.plugin_catalog_clear()
        self.assertIn("error", self.host.install_plugin_package(pending["review_id"]))
        self.host.plugin_catalog_import()
        self.host.owner = "other"
        self.assertFalse(self.host.plugin_packages_discover()["value"]["external_loaded"])
        self.assertIn("error", self.host.review_catalog_package("personal.research", loaded["digest"]))
        self.assertEqual(self.packages.list("owner"), [])

    def test_native_fetch_decline_and_account_switch_make_no_network_request(self):
        with patch("plugin_catalog_sources.fetch_catalog", side_effect=AssertionError("No request")):
            self.host.approve = False
            self.assertIsNone(self.host.plugin_catalog_fetch(URL)["value"])
            self.host.approve = True
            def change_account(*args):
                self.host.owner = "other"; return True
            self.host._confirm_native = change_account
            self.assertIn("error", self.host.plugin_catalog_fetch(URL))
        self.assertFalse(hasattr(self.host, "_plugin_catalog_snapshot"))

    def test_catalog_replacement_during_native_install_review_invalidates_approval(self):
        loaded = self.host.plugin_catalog_import()["value"]
        pending = self.host.review_catalog_package("personal.research", loaded["digest"])["value"]
        def replace(*args):
            self.host.plugin_catalog_clear(); return True
        self.host._confirm_native = replace
        self.assertIn("error", self.host.install_plugin_package(pending["review_id"]))
        self.assertEqual(self.packages.list("owner"), [])

    def test_export_is_snapshot_not_remote_refetch_and_rechecks_owner_after_picker(self):
        self.host.plugin_catalog_import()
        saved = []
        self.host._save_bytes = lambda path, raw: saved.append(raw) or True
        self.assertTrue(self.host.plugin_catalog_export()["value"])
        self.assertEqual(decode_catalog(saved[0]), validate_catalog(catalog()))
        def switch(*args, **kwargs):
            self.host.owner = "other"; return self.path
        self.host._pick = switch
        self.assertIn("error", self.host.plugin_catalog_export())
        self.assertEqual(len(saved), 1)
