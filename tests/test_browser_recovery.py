"""Fresh evidence after uncertain actions, with no replay or inferred success."""
import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from browser_tools import BrowserSession, BrowserError, _origin
from browser_recovery import recovery_status
from browser_interactions import enhanced_action
from tests import test_browser_rediscovery as rediscovery_helpers
from tests import test_browser_expansion as expansion_helpers


class BrowserRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def fixture(self):
        session, handles = rediscovery_helpers.RediscoveryTests().fixture(["Save draft"])
        session._tabs = {1: session._page}; session.owner = "owner"
        return session, handles[0]

    async def test_primitive_timeout_consumes_control_and_reports_uncertainty_without_retry(self):
        session, handle = self.fixture()
        snapshot = await session._snapshot(); ident = snapshot["controls"][0]["id"]
        handle.click.side_effect = TimeoutError("The site may have saved before the timeout")
        result = await session._perform("click", {"element": ident})
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(result["outcome"], "uncertain")
        self.assertEqual(session._elements, {})
        self.assertTrue(result["recovery"]["requires_inspection"])
        handle.click.assert_awaited_once()
        with self.assertRaises(BrowserError): await session._perform("click", {"element": ident})
        handle.click.assert_awaited_once()

    async def test_recovery_reads_new_controls_and_never_replays_or_erases_uncertainty(self):
        session, handle = self.fixture()
        snapshot = await session._snapshot(); ident = snapshot["controls"][0]["id"]
        handle.click.side_effect = RuntimeError("Response lost")
        await session._perform("click", {"element": ident})
        session._selected_frame = object()  # A detached prior frame must not survive.
        result = await session._perform("recover", {})
        self.assertFalse(result["replayed"]); self.assertFalse(result["reloaded"])
        self.assertFalse(result["retry_authorized"])
        self.assertEqual(result["prior_action"]["outcome"], "uncertain")
        self.assertIsNone(session._selected_frame)
        fresh = result["snapshot"]["controls"][0]["id"]
        self.assertNotEqual(fresh, ident)
        handle.click.assert_awaited_once()
        self.assertEqual(session._confirm.await_count, 1)
        # A subsequent deliberately proposed action still gets a new native
        # review that calls out the earlier uncertain effect.
        handle.click.side_effect = None
        await session._perform("click", {"element": fresh})
        self.assertEqual(handle.click.await_count, 2)
        self.assertEqual(session._confirm.await_count, 2)
        self.assertIn("may already have changed", session._confirm.call_args.args[1])

    async def test_snapshot_failure_after_click_does_not_turn_into_a_repeatable_failure(self):
        session, handle = self.fixture()
        snapshot = await session._snapshot(); ident = snapshot["controls"][0]["id"]
        session._snapshot = AsyncMock(side_effect=RuntimeError("Navigation replaced the document"))
        result = await session._perform("click", {"element": ident})
        handle.click.assert_awaited_once()
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(result["recovery"]["stage"], "verification")
        self.assertEqual(session._elements, {})

    async def test_cancellation_after_dispatch_invalidates_controls_and_preserves_uncertainty(self):
        session, handle = self.fixture()
        snapshot = await session._snapshot(); ident = snapshot["controls"][0]["id"]
        handle.click.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError): await session._perform("click", {"element": ident})
        self.assertEqual(session._elements, {})
        self.assertEqual(recovery_status(session)["outcome"], "uncertain")

    async def test_recovery_never_reads_an_owner_handoff_or_unapproved_origin(self):
        session, handle = self.fixture()
        session._snapshot = AsyncMock()
        session._handoff = {"handoff_id": "manual", "reason": "Sign in", "origin": "https://example.com", "status": "awaiting_user"}
        paused = await session._perform("recover", {})
        self.assertTrue(paused["requires_user_input"])
        session._snapshot.assert_not_awaited()
        session._handoff = None; session._page.url = "https://unapproved.example/private"
        with self.assertRaisesRegex(BrowserError, "origin"): await session._perform("recover", {})
        session._snapshot.assert_not_awaited(); handle.click.assert_not_awaited()

    async def test_navigation_during_recovery_discards_the_entire_snapshot(self):
        session, _ = self.fixture()
        async def changed():
            session._page.url = "https://changed.example/"
            return {"text": "Stale private page", "controls": []}
        session._snapshot = changed
        with self.assertRaisesRegex(BrowserError, "changed during recovery"):
            await session._perform("recover", {})
        self.assertEqual(session._elements, {})
        self.assertIsNone(session._snapshot_url)

    async def test_blocked_popup_is_reported_without_inspecting_or_following_its_url(self):
        session, _ = self.fixture(); session._creating_page = False
        class Popup:
            close = AsyncMock()
            @property
            def url(self): raise AssertionError("Unrequested popup must not be inspected")
        popup = Popup()
        await session._close_popup(popup)
        popup.close.assert_awaited_once()
        result = await session._perform("recover", {})
        self.assertEqual(result["prior_action"]["blocked_popups"], 1)
        self.assertEqual(session._domains, {_origin("https://example.com/form")})
        session._confirm.assert_not_awaited()

    async def test_enhanced_disabled_or_readonly_fields_are_rejected_before_approval(self):
        helper = expansion_helpers.BrowserExpansionTests()
        for state in ({"disabled": True}, {"readonly": True}):
            session = helper.session(); handle, _ = helper.control(session, 1, **state)
            with self.subTest(state=state), self.assertRaisesRegex(BrowserError, "disabled or read-only"):
                await enhanced_action(session, "fill_fields", {"operations": [{"element": 1, "kind": "type", "value": "new"}]})
            session._confirm.assert_not_awaited(); handle.fill.assert_not_awaited()

    async def test_failed_submit_reports_attempted_activation_as_unknown(self):
        helper = expansion_helpers.BrowserExpansionTests(); session = helper.session()
        helper.control(session, 1); button, _ = helper.control(session, 2, tag="button", label="Save")
        button.click.side_effect = RuntimeError("Timed out after dispatch")
        result = await enhanced_action(session, "fill_and_click", {"operations": [{"element": 1, "kind": "type", "value": "draft"}], "element": 2})
        self.assertEqual(result["status"], "uncertain")
        self.assertTrue(result["activation_attempted"])
        self.assertIsNone(result["activated"])
        self.assertEqual(result["applied_controls"], [1])
        button.click.assert_awaited_once()

    def test_recovery_status_has_no_private_page_or_field_values(self):
        session = SimpleNamespace(_recovery={"id": "one", "operation": "type", "outcome": "uncertain", "stage": "action"})
        value = recovery_status(session)
        self.assertEqual(set(value), {"id", "operation", "outcome", "stage", "requires_inspection", "blocked_popups"})


class BrowserDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.session = BrowserSession("owner", lambda *_: True)

    async def asyncTearDown(self):
        self.session.close()
        await asyncio.to_thread(self.session.thread.join, 2)
        self.assertFalse(self.session.thread.is_alive())

    async def test_public_dispatch_accepts_advertised_rediscovery_and_recovery(self):
        self.session._perform_serial = AsyncMock(return_value={"fresh": True})
        for name, args in (("find_controls", {"query": "Save draft", "offset": 0}), ("recover", {})):
            with self.subTest(name=name):
                result = await self.session.run("owner", {"name": "browser." + name, "arguments": json.dumps(args)})
                self.assertEqual(result, {"fresh": True})
                self.session._perform_serial.assert_awaited_with(name, args)

    async def test_late_browser_result_does_not_cross_account_boundary(self):
        async def changed(*_):
            self.session.owner = "other"
            return {"text": "Private old account page"}
        self.session._perform_serial = changed
        result = await self.session.run("owner", {"name": "browser.snapshot", "arguments": "{}"})
        self.assertIn("error", result)
        self.assertNotIn("Private old account", str(result))
