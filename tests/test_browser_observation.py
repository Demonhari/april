"""Read-only browser observation stays within fresh granted page/frame scope."""
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from browser_tools import BrowserError, BrowserSession
from browser_recovery import recovery_status
from tests import test_browser_recovery as recovery_helpers


class BrowserObservationTests(unittest.IsolatedAsyncioTestCase):
    fixture = recovery_helpers.BrowserRecoveryTests.fixture

    async def test_observation_reads_fresh_controls_without_replaying_uncertain_action(self):
        session, handle = self.fixture()
        snapshot = await session._snapshot()
        old = snapshot["controls"][0]["id"]
        handle.click.side_effect = TimeoutError()
        await session._perform("click", {"element": old})
        session._page.locator = lambda *_: SimpleNamespace(inner_text=AsyncMock(return_value="Saved draft"))
        result = await session._perform("wait_for_text", {"text": "saved   DRAFT", "timeout_ms": 0})
        self.assertEqual(result["observation"], "matched")
        self.assertFalse(result["replayed"])
        self.assertFalse(result["retry_authorized"])
        self.assertEqual(result["prior_action"]["outcome"], "uncertain")
        self.assertNotEqual(result["snapshot"]["controls"][0]["id"], old)
        handle.click.assert_awaited_once()
        self.assertEqual(session._confirm.await_count, 1)

    async def test_missing_or_fleeting_text_is_not_claimed_as_current_success(self):
        session, handle = self.fixture()
        session._page.locator = lambda *_: SimpleNamespace(inner_text=AsyncMock(return_value="Still pending"))
        result = await session._perform("wait_for_text", {"text": "saved", "timeout_ms": 0})
        self.assertEqual(result["observation"], "not_observed")
        self.assertFalse(result["seen_during_wait"])
        reads = AsyncMock(side_effect=["Saved", "Still pending"])
        session._page.locator = lambda *_: SimpleNamespace(inner_text=reads)
        result = await session._perform("wait_for_text", {"text": "saved", "timeout_ms": 0})
        self.assertEqual(result["observation"], "not_observed")
        self.assertTrue(result["seen_during_wait"])
        handle.click.assert_not_awaited()

    async def test_navigation_handoff_or_account_change_suppresses_observed_content(self):
        for change in ("navigation", "handoff", "account"):
            session, _ = self.fixture()
            async def changed(**_):
                if change == "navigation": session._page.url = "https://unapproved.example/"
                elif change == "handoff": session._handoff = {"status": "awaiting_user"}
                else: session.owner = "other"
                return "Private changed-context text"
            session._page.locator = lambda *_: SimpleNamespace(inner_text=changed)
            with self.subTest(change=change), self.assertRaises(BrowserError):
                await session._perform("wait_for_text", {"text": "changed", "timeout_ms": 0})
            self.assertEqual(session._elements, {})
            self.assertIsNone(session._snapshot_url)

    async def test_unapproved_origin_and_invalid_bounds_do_not_read_the_page(self):
        session, _ = self.fixture()
        reader = AsyncMock(return_value="private")
        session._page.locator = lambda *_: SimpleNamespace(inner_text=reader)
        for args in ({"text": "ok", "timeout_ms": 8001}, {"text": "", "timeout_ms": 0}, {"text": "x" * 161, "timeout_ms": 0}):
            with self.assertRaises(BrowserError): await session._perform("wait_for_text", args)
        session._domains.clear()
        with self.assertRaises(BrowserError): await session._perform("wait_for_text", {"text": "ok", "timeout_ms": 0})
        reader.assert_not_awaited()

    async def test_cancellation_discards_all_old_and_partial_controls(self):
        session, _ = self.fixture()
        await session._snapshot()
        session._page.locator = lambda *_: SimpleNamespace(inner_text=AsyncMock(side_effect=asyncio.CancelledError()))
        with self.assertRaises(asyncio.CancelledError):
            await session._perform("wait_for_text", {"text": "ok", "timeout_ms": 100})
        self.assertEqual(session._elements, {})
        self.assertIsNone(session._snapshot_url)

    async def test_fresh_snapshot_rechecks_origin_approval_before_and_after_read(self):
        session, _ = self.fixture()
        session._domains.clear()
        with self.assertRaisesRegex(BrowserError, "origins"):
            await session._snapshot()
        session._page.query_selector_all.assert_not_awaited()
        session, _ = self.fixture()
        async def revoked_title():
            session._domains.clear()
            return "Private old grant"
        session._page.title = revoked_title
        with self.assertRaisesRegex(BrowserError, "changed during the read"):
            await session._snapshot()
        self.assertEqual(session._elements, {})


class ObservationDispatchTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = recovery_helpers.BrowserDispatchTests.asyncSetUp
    asyncTearDown = recovery_helpers.BrowserDispatchTests.asyncTearDown

    async def test_advertised_tool_is_reachable_and_rejects_extra_arguments(self):
        self.session._perform_serial = AsyncMock(return_value={"observation": "matched"})
        result = await self.session.run("owner", {"name": "browser.wait_for_text", "arguments": json.dumps({"text": "saved", "timeout_ms": 100})})
        self.assertEqual(result["observation"], "matched")
        self.session._perform_serial.assert_awaited_once()
        result = await self.session.run("owner", {"name": "browser.wait_for_text", "arguments": json.dumps({"text": "saved", "timeout_ms": 100, "click": True})})
        self.assertIn("error", result)
        self.session._perform_serial.assert_awaited_once()
