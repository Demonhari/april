"""Default assistant revisions persist without supplying hidden grants."""
import hashlib
import tempfile
import unittest
from pathlib import Path

from assistant_profiles import AssistantProfiles
from chat import ChatError
from tests.test_intelligence import PROFILE, TestBridge
from workspace import WorkspaceStore


class AssistantDefaultTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "workspace.db"
        self.store = WorkspaceStore(self.path)
        self.addCleanup(lambda: self.store.db.close())
        self.profiles = AssistantProfiles(self.store)
        self.row = self.profiles.save("a", PROFILE)
        self.selection = {"id": self.row["id"], "revision": 1}

    def test_default_persists_and_is_account_scoped_without_profile_content(self):
        self.assertEqual(self.profiles.default("a")["revision"], 0)
        value = self.profiles.set_default("a", self.selection, 0)
        self.assertEqual(value["selection"], self.selection)
        self.assertFalse(value["grants_changed"])
        self.assertNotIn("instructions", value)
        self.assertNotIn("knowledge", value)
        self.assertIsNone(self.profiles.default("b")["selection"])
        with self.assertRaises(ChatError): self.profiles.set_default("b", self.selection, 0)
        self.store.db.close(); self.store = WorkspaceStore(self.path)
        self.profiles = AssistantProfiles(self.store)
        self.assertEqual(self.profiles.default("a"), value)

    def test_edits_and_deletion_invalidate_instead_of_adopting_new_instructions(self):
        self.profiles.set_default("a", self.selection, 0)
        changed = self.profiles.save("a", {**PROFILE, "instructions": "Different instructions."}, self.row["id"], 1)
        value = self.profiles.default("a")
        self.assertIsNone(value["selection"])
        self.assertEqual((value["revision"], value["status"]), (2, "profile_changed"))
        with self.assertRaises(ChatError): self.profiles.set_default("a", self.selection, 2)
        self.profiles.set_default("a", {"id": changed["id"], "revision": 2}, 2)
        self.profiles.remove("a", changed["id"], 2)
        value = self.profiles.default("a")
        self.assertIsNone(value["selection"])
        self.assertEqual((value["revision"], value["status"]), (4, "profile_removed"))

    def test_stale_default_changes_fail_and_other_profiles_do_not_invalidate(self):
        selected = self.profiles.set_default("a", self.selection, 0)
        other = self.profiles.save("a", {**PROFILE, "title": "Other"})
        self.profiles.save("a", {**PROFILE, "title": "Other revised"}, other["id"], 1)
        self.assertEqual(self.profiles.default("a"), selected)
        for revision in (0, True, "1", None):
            with self.assertRaises(ChatError): self.profiles.set_default("a", None, revision)
        self.assertEqual(self.profiles.default("a"), selected)
        cleared = self.profiles.set_default("a", None, 1)
        self.assertIsNone(cleared["selection"])
        self.assertEqual(cleared["status"], "cleared")

    def test_native_state_binds_account_but_default_never_changes_background_options(self):
        bridge = TestBridge(self.store)
        result = bridge.set_default_assistant(self.selection, 0)["value"]
        self.assertEqual(result["account_scope"], hashlib.sha256(b"a").hexdigest())
        self.assertEqual(bridge._intelligence_state()["default_assistant"], result)
        self.assertEqual(bridge.list_assistants()["value"]["default_assistant"], result)
        options = {"assistant": None, "study": False}
        self.assertNotIn(PROFILE["instructions"], bridge._intelligence_guidance("a", options, "Compare"))
        self.assertIsNone(options["assistant"])
        explicit = {"assistant": self.selection, "study": False}
        self.assertIn(PROFILE["instructions"], bridge._intelligence_guidance("a", explicit, "Compare"))
        self.assertIn("not grants", bridge._intelligence_guidance("a", explicit, "Compare"))
        bridge.owner = "b"
        self.assertIsNone(bridge._intelligence_state()["default_assistant"]["selection"])
        self.assertIn("error", bridge.set_default_assistant(self.selection, 0))

    def test_out_of_band_revision_changes_fail_closed_on_read(self):
        self.profiles.set_default("a", self.selection, 0)
        self.store.db.execute("UPDATE assistant_profiles SET revision=revision+1 WHERE id=?", (self.row["id"],))
        before = self.store.db.total_changes
        value = self.profiles.default("a")
        self.assertIsNone(value["selection"])
        self.assertEqual(value["status"], "profile_changed")
        self.assertEqual(self.store.db.total_changes, before)


if __name__ == "__main__":
    unittest.main()
