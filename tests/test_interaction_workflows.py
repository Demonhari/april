"""Real action sequencing boundaries for richer browser and desktop workflows."""
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from browser_interactions import enhanced_action
from browser_tools import BrowserSession, BrowserError, _origin
from desktop_workspace import DesktopWorkspace
from tests.test_desktop_upgrade import FakeAX


class BrowserInteractionTests(unittest.IsolatedAsyncioTestCase):
    def session(self):
        session = BrowserSession.__new__(BrowserSession)
        session._closed = False
        session._selected_frame = None
        session._page = SimpleNamespace(url="https://example.com/form")
        session._snapshot_url = session._page.url
        session._elements = {}
        session._confirm = AsyncMock()
        session._snapshot = AsyncMock(return_value={"text": "fresh snapshot"})
        session.allow_local = False
        session._domains = {_origin(session._page.url)}
        return session

    def control(self, session, ident, **extra):
        info = {"tag": "input", "type": "text", "label": "Field " + str(ident), "name": "field" + str(ident), "autocomplete": "", "href": "", **extra}
        handle = SimpleNamespace(evaluate=AsyncMock(return_value=info), fill=AsyncMock(), press=AsyncMock(), drag_to=AsyncMock())
        session._elements[ident] = (handle, info)
        return handle, info

    async def test_batch_rich_text_fields_have_one_exact_review_and_no_submit(self):
        session = self.session()
        first, _ = self.control(session, 1)
        editor, _ = self.control(session, 2, tag="div", editable=True, role="textbox")
        result = await enhanced_action(session, "fill_fields", {"operations": [
            {"element": 1, "kind": "type", "value": "Exact subject"},
            {"element": 2, "kind": "type", "value": "Rich editor content"}]})
        session._confirm.assert_awaited_once()
        message = session._confirm.call_args.args[1]
        self.assertIn("Exact subject", message); self.assertIn("Rich editor content", message)
        first.fill.assert_awaited_once_with("Exact subject")
        editor.fill.assert_awaited_once_with("Rich editor content")
        first.press.assert_not_awaited(); editor.press.assert_not_awaited()
        self.assertEqual(result["applied_controls"], [1, 2])

    async def test_changed_second_field_aborts_entire_batch_before_first_write(self):
        session = self.session()
        first, _ = self.control(session, 1)
        second, info = self.control(session, 2)
        async def changed(*_): second.evaluate.return_value = {**info, "type": "password"}
        session._confirm.side_effect = changed
        with self.assertRaises(BrowserError):
            await enhanced_action(session, "fill_fields", {"operations": [
                {"element": 1, "kind": "type", "value": "one"}, {"element": 2, "kind": "type", "value": "two"}]})
        first.fill.assert_not_awaited(); second.fill.assert_not_awaited()

    async def test_partial_batch_is_explicit_and_never_retried(self):
        session = self.session()
        first, _ = self.control(session, 1)
        second, _ = self.control(session, 2)
        second.fill.side_effect = RuntimeError("navigation interrupted field update")
        result = await enhanced_action(session, "fill_fields", {"operations": [
            {"element": 1, "kind": "type", "value": "one"}, {"element": 2, "kind": "type", "value": "two"}]})
        self.assertEqual(result["outcome"], "partial_or_uncertain")
        self.assertEqual(result["applied_controls"], [1])
        self.assertEqual(second.fill.await_count, 1)
        self.assertEqual(session._elements, {})

    async def test_control_key_is_reviewed_and_restricted(self):
        session = self.session(); handle, _ = self.control(session, 1)
        for key in ("ControlOrMeta+L", "F12", "Meta+Q", ["Enter"]):
            with self.assertRaises(BrowserError): await enhanced_action(session, "press_key", {"element": 1, "key": key})
        await enhanced_action(session, "press_key", {"element": 1, "key": "Enter"})
        self.assertIn("may activate or submit", session._confirm.call_args.args[1])
        handle.press.assert_awaited_once_with("Enter")

    async def test_frame_origin_review_is_rechecked_after_navigation(self):
        session = self.session()
        frame = SimpleNamespace(url="https://embedded.example/editor", page=session._page, is_detached=lambda: False)
        session._frames = {1: (frame, frame.url)}
        async def changed(*_): frame.url = "https://changed.example/editor"
        session._confirm.side_effect = changed
        with patch("browser_tools.network_url", new=AsyncMock()), self.assertRaisesRegex(BrowserError, "changed during approval"):
            await enhanced_action(session, "select_frame", {"frame": 1})
        self.assertNotIn(_origin("https://embedded.example"), session._domains)

    async def test_frame_navigation_invalidates_old_controls(self):
        session = self.session(); handle, _ = self.control(session, 1)
        session._selected_frame = SimpleNamespace(url="https://embedded.example/new", page=session._page, is_detached=lambda: False)
        session._domains.add(_origin("https://embedded.example"))
        session._snapshot_frame_url = "https://embedded.example/old"
        with self.assertRaisesRegex(BrowserError, "navigated"):
            await enhanced_action(session, "press_key", {"element": 1, "key": "Enter"})
        handle.press.assert_not_awaited(); self.assertEqual(session._elements, {})

    async def test_frame_read_rejects_unapproved_origin_before_reading_dom(self):
        session=self.session()
        frame=SimpleNamespace(url="https://unapproved.example/private",page=session._page,is_detached=lambda:False,
            query_selector_all=AsyncMock())
        session._selected_frame=frame
        with self.assertRaisesRegex(BrowserError,"unapproved origin"):
            await BrowserSession._snapshot(session)
        frame.query_selector_all.assert_not_awaited()
        self.assertIsNone(session._selected_frame)

    async def test_fresh_browser_snapshots_never_recycle_action_ids(self):
        from work_continuation import call_identity
        session=self.session()
        handle,info=self.control(session,1)
        handle.is_visible=AsyncMock(return_value=True)
        session._page.query_selector_all=AsyncMock(return_value=[handle])
        session._page.title=AsyncMock(return_value="Selected page")
        session._page.locator=lambda _:SimpleNamespace(inner_text=AsyncMock(return_value="Visible body"))
        first=await BrowserSession._snapshot(session)
        second=await BrowserSession._snapshot(session)
        before,after=first["controls"][0]["id"],second["controls"][0]["id"]
        self.assertNotEqual(before,after)
        self.assertNotIn(before,session._elements)
        action=lambda ident:call_identity({"namespace":"browser","name":"click","arguments":json.dumps({"element":ident})})
        self.assertNotEqual(action(before)["key"],action(after)["key"])


class DesktopWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    def workspace(self):
        self.adapter = FakeAX(); self.reviews = []
        return DesktopWorkspace("owner", [{"name": "Editor", "pid": 100}, {"name": "Browser", "pid": 200}],
            lambda *args: self.reviews.append(args) or True, self.adapter)

    async def test_switch_stays_within_grants_and_revokes_old_snapshot(self):
        group = self.workspace()
        first = await group.run("owner", {"name": "snapshot", "arguments": "{}"})
        original = group.sessions[group.active]
        identifiers = list(group.sessions)
        result = await group.run("owner", {"name": "select_application", "arguments": json.dumps({"application": identifiers[1]})})
        self.assertIn("snapshot", result)
        self.assertEqual(group.active, identifiers[1])
        self.assertEqual(original._elements, {})
        stale = await original.run("owner", {"name": "act", "arguments": json.dumps({"snapshot": first["snapshot"], "element": 2, "action": "press"})})
        self.assertIn("error", stale); self.assertEqual(self.adapter.actions, [])
        self.assertEqual(len(self.reviews), 1)
        self.assertIn("error", await group.run("other-owner", {"name": "applications", "arguments": "{}"}))
        self.assertIn("error", await group.run("owner", {"name": "select_application", "arguments": '{"application":"ungranted"}'}))

    async def test_revocation_during_switch_prevents_snapshot(self):
        group = self.workspace()
        ident = list(group.sessions)[1]
        def revoked(*_): group.close(); return True
        group.sessions[ident].approve = revoked
        result = await group.run("owner", {"name": "select_application", "arguments": json.dumps({"application": ident})})
        self.assertIn("error", result)
        self.assertFalse(group.status()["enabled"])
        self.assertEqual(self.adapter.actions, [])
