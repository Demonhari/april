"""Bounded current desktop discovery and recovery without implicit replay."""
import copy
import json
import unittest

from desktop_tools import DesktopSession
from desktop_workspace import DesktopWorkspace
from tests import test_desktop_upgrade as desktop_helpers


class DesktopDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    setUp = desktop_helpers.DesktopTests.setUp
    call = desktop_helpers.DesktopTests.call

    async def test_window_list_excludes_foreign_handles_before_reading_titles(self):
        self.adapter.windows = lambda app: [5, 1]
        describe = self.adapter.describe
        def check(ref):
            self.assertNotEqual(ref, 5)
            return describe(ref)
        self.adapter.describe = check
        self.assertEqual((await self.call("windows"))["windows"], [{"id": 1, "title": "Document"}])

    async def test_window_change_during_approval_invalidates_the_control(self):
        snap = await self.call("snapshot")
        self.session.approve = lambda *_: self.adapter.nodes[1].update(label="Different document") or True
        args = {"snapshot": snap["snapshot"], "element": 2, "action": "press"}
        self.assertIn("window changed", (await self.call("act", args))["error"])
        self.adapter.nodes[1]["label"] = "Document"
        self.assertIn("error", await self.call("act", args))
        self.assertFalse(self.adapter.actions)

    async def test_closed_window_is_not_a_current_snapshot_even_when_app_survives(self):
        snap = await self.call("snapshot")
        self.adapter.windows = lambda _: []
        self.assertIn("error", await self.call("snapshot"))
        self.assertIn("error", await self.call("set_text", {
            "snapshot": snap["snapshot"], "element": 3, "text": "Replacement"}))
        self.assertEqual(self.adapter.actions, [])
        self.assertEqual(self.reviews, [])

    async def test_changed_window_or_empty_capture_returns_no_image(self):
        def screenshot(*_):
            self.adapter.nodes[1]["label"] = "Different document"
            return b"discarded"
        self.adapter.screenshot = screenshot
        self.assertIn("error", await self.call("screenshot"))
        self.adapter.screenshot = lambda *_: b""
        self.assertIn("error", await self.call("screenshot"))

    async def test_label_search_returns_fresh_tokens_and_never_secure_or_foreign_controls(self):
        old = await self.call("snapshot")
        found = await self.call("find_controls", {"query": "save", "offset": 0})
        self.assertEqual([row["label"] for row in found["controls"]], ["Save"])
        self.assertNotEqual(found["snapshot"], old["snapshot"])
        result = await self.call("act", {"snapshot": old["snapshot"], "element": 2, "action": "press"})
        self.assertIn("error", result)
        for query in ("password", "other application", "never read"):
            result = await self.call("find_controls", {"query": query, "offset": 0})
            self.assertEqual(result["controls"], [])
            self.assertNotIn("never read", json.dumps(result.get("controls")))
        self.assertEqual(self.adapter.actions, [])

    async def test_paged_search_finds_later_controls_with_honest_ambiguity(self):
        for group in range(10):
            self.adapter.nodes[100 + group] = {"role": "AXGroup", "label": "Section", "actions": []}
            for number in range(40):
                index = 200 + group * 40 + number
                self.adapter.nodes[index] = {"role": "AXButton", "label": "Export" if group == 9 else "Earlier", "actions": ["press"]}
        def children(ref):
            return list(range(100, 110)) if ref == 1 else list(range(200 + (ref - 100) * 40, 240 + (ref - 100) * 40)) if 100 <= ref < 110 else []
        self.adapter.children = children
        first = await self.call("find_controls", {"query": "Export", "offset": 0})
        self.assertEqual(first["controls"], [])
        self.assertEqual(first["coverage"]["next_offset"], 350)
        second = await self.call("find_controls", {"query": "Export", "offset": 350})
        self.assertEqual(len(second["controls"]), 40)
        self.assertTrue(all(row["ambiguous"] for row in second["controls"]))
        self.assertNotEqual(first["snapshot"], second["snapshot"])
        self.assertIsNone(second["coverage"]["next_offset"])

    async def test_uncertain_action_cannot_replay_and_recovery_preserves_evidence(self):
        before = await self.call("snapshot")
        def lost_result(ref, action):
            self.adapter.actions.append((ref, action))
            self.adapter.nodes[2]["label"] = "Saved"
            raise TimeoutError("private adapter exception")
        self.adapter.act = lost_result
        args = {"snapshot": before["snapshot"], "element": 2, "action": "press"}
        result = await self.call("act", args)
        self.assertEqual(result["status"], "uncertain")
        self.assertNotIn("private adapter", str(result))
        self.assertIn("error", await self.call("act", args))
        recovered = await self.call("recover")
        self.assertEqual(recovered["prior_action"]["outcome"], "uncertain")
        self.assertFalse(recovered["retry_authorized"])
        self.assertFalse(recovered["replayed"])
        self.assertIn("Saved", [row["label"] for row in recovered["snapshot"]["controls"]])
        self.assertEqual(len(self.adapter.actions), 1)
        self.assertEqual(len(self.reviews), 1)
        self.assertEqual(set(self.session.status()["recovery"]), {"id", "operation", "outcome", "requires_inspection"})

    async def test_late_discovery_result_is_not_returned_after_account_or_grant_change(self):
        original = self.adapter.describe
        def changed(ref):
            value = original(ref)
            self.session.owner = "other"
            return value
        self.adapter.describe = changed
        result = await self.call("find_controls", {"query": "Save", "offset": 0})
        self.assertIn("error", result)
        self.assertNotIn("controls", result)


class DesktopApplicationDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_granted_app_discovery_does_not_switch_or_expand_scope(self):
        adapter = desktop_helpers.FakeAX()
        reviews = []
        workspace = DesktopWorkspace("owner", [{"name": "Editor", "pid": 100, "bundle_id": "app.editor"},
            {"name": "Browser", "pid": 200, "bundle_id": "app.browser"}], lambda *args: reviews.append(args) or True, adapter)
        try:
            active = workspace.active
            result = await workspace.run("owner", {"name": "find_applications", "arguments": json.dumps({"query": "browser"})})
            self.assertEqual([row["name"] for row in result["applications"]], ["Browser"])
            self.assertEqual(result["applications"][0]["windows"], [{"id": 1, "title": "Document"}])
            self.assertEqual(workspace.active, active)
            self.assertFalse(result["grants_changed"])
            self.assertEqual(adapter.actions, [])
            self.assertEqual(reviews, [])
            refused = await workspace.run("other", {"name": "find_applications", "arguments": json.dumps({"query": "browser"})})
            self.assertIn("error", refused)
            self.assertNotIn("applications", refused)
            missing = await workspace.run("owner", {"name": "find_applications", "arguments": json.dumps({"query": "Unselected app"})})
            self.assertEqual(missing["applications"], [])
        finally:
            workspace.close()
