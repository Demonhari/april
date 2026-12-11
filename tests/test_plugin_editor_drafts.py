"""Persistent plugin authoring, version provenance and native-review regressions."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from chat import ChatError
from extension_skills import InstructionSkills
from plugin_drafts import PluginDrafts
from plugin_packages import PluginPackages, manifest_digest
from workspace import WorkspaceStore
from test_plugin_packages import Host, example


class PluginDraftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "drafts.db"
        self.store = WorkspaceStore(self.path)
        self.drafts = PluginDrafts(self.store)
        self.packages = PluginPackages(self.store)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_incomplete_draft_survives_restart_and_never_installs(self):
        manifest = example()
        manifest.update(id="personal.", name="", instructions="")
        manifest["extensions"][0].update(endpoint="", id="")
        row = self.drafts.save("owner", manifest)
        self.assertFalse(row["valid"])
        self.assertTrue(row["validation_error"])
        self.assertEqual(self.packages.list("owner"), [])
        self.assertEqual(InstructionSkills(self.store).list("owner"), [])
        self.store.db.close()
        self.store = WorkspaceStore(self.path)
        self.drafts = PluginDrafts(self.store)
        resumed = self.drafts.get("owner", row["id"])
        self.assertEqual(resumed["manifest"], manifest)
        self.assertEqual(resumed["revision"], 1)
        self.assertNotIn("manifest", self.drafts.list("owner")[0])
        with self.assertRaises(ChatError):
            PluginPackages(self.store).prepare("owner", resumed["manifest"])

    def test_revision_conflicts_and_accounts_preserve_latest_draft(self):
        first = self.drafts.save("owner", example())
        modified = example(); modified["instructions"] = "New instructions"
        second = self.drafts.save("owner", modified, first["id"], first["revision"])
        self.assertEqual(second["revision"], 2)
        self.assertEqual(self.drafts.list("other"), [])
        for owner, revision in (("owner", 1), ("other", 2)):
            with self.subTest(owner=owner), self.assertRaises(ChatError):
                self.drafts.save(owner, example(), first["id"], revision)
            with self.subTest(owner=owner), self.assertRaises(ChatError):
                self.drafts.remove(owner, first["id"], revision)
        self.assertEqual(self.drafts.get("owner", first["id"])["manifest"], modified)
        self.drafts.remove("owner", first["id"], 2)
        with self.assertRaises(ChatError):
            self.drafts.get("owner", first["id"])

    def test_draft_validation_feedback_does_not_grant_or_fetch(self):
        manifest = example(); manifest["extensions"][0]["endpoint"] = "file:///private/file"
        row = self.drafts.save("owner", manifest)
        self.assertFalse(row["valid"])
        self.assertIn("HTTPS", row["validation_error"])
        for field in ("script", "hooks", "credentials", "permissions"):
            with self.subTest(field=field), self.assertRaises(ChatError):
                self.drafts.save("owner", {**example(), field: "anything"})
        with self.assertRaises(ChatError):
            self.drafts.save("owner", {**example(), "instructions": "x" * 24001})
        with self.assertRaises(ChatError):
            self.drafts.save("", example())
        self.assertEqual(len(self.drafts.list("owner")), 1)

    def test_bridge_save_invalidates_install_review_and_removal_rechecks_account(self):
        host = Host(self.store, None)
        pending = host.review_plugin_draft(example())["value"]
        row = host.save_plugin_draft(example())["value"]
        self.assertIn("error", host.install_plugin_package(pending["review_id"]))
        self.assertEqual(host.plugin_draft_get(row["id"])["value"]["manifest"], example())
        host.approve = False
        self.assertIsNone(host.remove_plugin_draft(row["id"], row["revision"])["value"])
        host.approve = True
        def change_owner(*_):
            host.owner = "other"
            return True
        host._confirm_native = change_owner
        self.assertIn("error", host.remove_plugin_draft(row["id"], row["revision"]))
        self.assertEqual(len(self.drafts.list("owner")), 1)
        self.assertEqual(host.plugin_drafts_list()["value"], [])

    def test_downgrade_requires_exact_history_and_changes_show_before_after(self):
        first = self.packages.apply("owner", self.packages.prepare("owner", example()))
        newer = example("2.0.0"); newer["instructions"] = "Review changed instructions."
        review = self.packages.prepare("owner", newer)
        changes = {row["field"]: row for row in review["field_changes"]}
        self.assertEqual(changes["instructions"]["before"], example()["instructions"])
        self.assertEqual(changes["instructions"]["after"], newer["instructions"])
        self.packages.apply("owner", review)
        with self.assertRaisesRegex(ChatError, "Version history"):
            self.packages.prepare("owner", example())
        restore = self.packages.prepare_restore("owner", first["id"], 1)
        forged = copy.deepcopy(restore)
        forged["manifest"]["instructions"] = "Older version, different instructions"
        forged["digest"] = manifest_digest(forged["manifest"])
        with self.assertRaisesRegex(ChatError, "exact Version history"):
            self.packages.apply("owner", forged)
        restored = self.packages.apply("owner", restore)
        self.assertEqual(restored["manifest"], example())
        self.assertEqual(restored["origin"], {"kind": "history_restore", "restored_revision": 1, "publisher_verified": False})

    def test_import_editor_and_catalog_provenance_persist_without_identity_claims(self):
        path = Path(self.tmp.name) / "package.json"
        path.write_text(json.dumps(example()))
        host = Host(self.store, path)
        imported = host.install_plugin_package(host.review_plugin_package()["value"]["review_id"])["value"]
        self.assertEqual(imported["origin"], {"kind": "file_import", "source": "package.json", "publisher_verified": False})
        edited = example("1.1.0")
        reviewed = host.review_plugin_draft(edited)["value"]
        installed = host.install_plugin_package(reviewed["review_id"])["value"]
        self.assertEqual(installed["origin"]["kind"], "visual_editor")
        candidate = self.packages.prepare("owner", example("2.0.0"))
        candidate["catalog_source"] = {"title": "Research", "source": "https://raw.githubusercontent.com/example/repo/main/catalog.json", "digest": "a" * 64}
        installed = self.packages.apply("owner", candidate)
        self.assertEqual(installed["origin"]["catalog_digest"], "a" * 64)
        self.assertFalse(installed["origin"]["publisher_verified"])
        self.store.db.close()
        self.store = WorkspaceStore(self.path)
        current = PluginPackages(self.store).get("owner", "personal.research")
        self.assertEqual(current["origin"], installed["origin"])
        self.assertEqual(current["digest"], manifest_digest(example("2.0.0")))


if __name__ == "__main__":
    unittest.main()
