"""Website-dialog decisions are visible, bounded, owner-reviewed and one-use."""
import asyncio
import importlib.util
import os
from pathlib import Path
import shutil
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from browser_dialogs import (capture_dialog, dialog_snapshot, respond_to_dialog,
    perform_observing_dialog, LIFETIME_SECONDS)
from browser_recovery import begin_action, uncertain_action, recovery_status, action_snapshot
from browser_tools import BrowserError, BrowserSession, _origin


def session_fixture(page=None):
    session = BrowserSession.__new__(BrowserSession)
    page = page or SimpleNamespace(url="https://example.com/editor?access_token=private-value", frames=[])
    session.owner = "owner"; session._closed = False; session.allow_local = False
    session._page = page; session._tabs = {1: page}; session._dialogs = {}; session._handoff = None
    session._elements = {1: "old"}; session._frames = {}; session._selected_frame = None
    session._snapshot_url = page.url; session._visual_snapshot = "old"; session._recovery = None
    session._blocked_popups = 0; session._domains = {_origin(page.url)}
    session._confirm = AsyncMock(); session._ensure = AsyncMock(); session._persist = AsyncMock()
    session._snapshot = AsyncMock(return_value={"text": "Fresh page", "controls": []})
    session._operation_lock = asyncio.Lock()
    return session


def dialog_fixture(kind="confirm", message="Remove this draft?"):
    return SimpleNamespace(type=kind, message=message, accept=AsyncMock(), dismiss=AsyncMock())


class BrowserDialogTests(unittest.IsolatedAsyncioTestCase):
    async def test_dialog_is_preserved_and_snapshot_invalidates_prior_controls(self):
        session = session_fixture(); dialog = dialog_fixture()
        await capture_dialog(session, dialog, session._page)
        snapshot = await BrowserSession._snapshot(session)
        self.assertEqual(snapshot["dialog"]["message"], "Remove this draft?")
        self.assertTrue(snapshot["dialog"]["reviewable"])
        self.assertEqual(session._elements, {}); self.assertIsNone(session._visual_snapshot)
        self.assertNotIn("private-value", str(snapshot))
        dialog.accept.assert_not_awaited(); dialog.dismiss.assert_not_awaited()
        self.assertEqual(await session._perform("click", {"element": 1}), snapshot)

    async def test_native_review_has_exact_decision_and_consumed_id_cannot_repeat(self):
        session = session_fixture(); dialog = dialog_fixture()
        prior = begin_action(session, "click"); uncertain_action(session, prior)
        await capture_dialog(session, dialog, session._page)
        ident = dialog_snapshot(session)["dialog"]["id"]
        value = await respond_to_dialog(session, ident, True)
        message = session._confirm.call_args.args[1]
        self.assertIn("Exact website message (untrusted):\nRemove this draft?", message)
        self.assertIn("Decision: Accept.", message)
        dialog.accept.assert_awaited_once(); dialog.dismiss.assert_not_awaited()
        self.assertEqual(value["decision"], "accepted")
        self.assertEqual(value["prior_action"]["outcome"], "uncertain")
        self.assertEqual(recovery_status(session)["id"], prior["id"])
        self.assertEqual(recovery_status(session)["outcome"], "uncertain")
        with self.assertRaises(BrowserError): await respond_to_dialog(session, ident, True)
        dialog.accept.assert_awaited_once()

    async def test_prompts_unreviewed_frames_and_handoff_never_read_message(self):
        class PrivateDialog:
            type = "prompt"
            @property
            def message(self): raise AssertionError("Private dialog text must not be inspected")
        for case in ("prompt", "frame", "handoff"):
            session = session_fixture(); dialog = PrivateDialog()
            if case == "frame":
                dialog.type = "confirm"
                session._page.frames = [SimpleNamespace(url="https://unreviewed.invalid/")]
            elif case == "handoff": session._handoff = {"active": True}
            await capture_dialog(session, dialog, session._page)
            snapshot = dialog_snapshot(session)
            if case == "handoff": self.assertIsNone(snapshot)
            else:
                self.assertTrue(snapshot["requires_user_input"])
                self.assertFalse(snapshot["dialog"]["reviewable"])
                with self.assertRaises(BrowserError):
                    await respond_to_dialog(session, snapshot["dialog"]["id"], True)
            session._confirm.assert_not_awaited()

    async def test_sensitive_oversized_and_expired_dialogs_require_owner(self):
        for text in ("Enter your password", "API key: sk-" + "x" * 50, "x" * 2001):
            session = session_fixture(); dialog = dialog_fixture(message=text)
            await capture_dialog(session, dialog, session._page)
            snapshot = dialog_snapshot(session)
            self.assertFalse(snapshot["dialog"]["reviewable"])
            self.assertNotIn(text, str(snapshot))
        session = session_fixture(); dialog = dialog_fixture()
        with patch("browser_dialogs.time.monotonic", return_value=10):
            await capture_dialog(session, dialog, session._page)
        with patch("browser_dialogs.time.monotonic", return_value=11 + LIFETIME_SECONDS):
            snapshot = dialog_snapshot(session)
            self.assertTrue(snapshot["dialog"]["expired"])
            with self.assertRaises(BrowserError):
                await respond_to_dialog(session, snapshot["dialog"]["id"], False)
        session._confirm.assert_not_awaited()

    async def test_changed_owner_tab_url_frame_or_expiry_during_review_never_acts(self):
        for change in ("owner", "tab", "url", "frame", "expired", "closed", "handoff"):
            session = session_fixture(); dialog = dialog_fixture()
            await capture_dialog(session, dialog, session._page)
            ident = dialog_snapshot(session)["dialog"]["id"]
            async def review(*_, kind=change):
                if kind == "owner": session.owner = "other"
                elif kind == "tab": session._page = SimpleNamespace(url="https://example.com/other", frames=[])
                elif kind == "url": session._page.url = "https://example.com/other"
                elif kind == "frame": session._page.frames = [SimpleNamespace(url="https://example.com/frame")]
                elif kind == "expired": session._dialogs[id(session._page)]["created"] -= LIFETIME_SECONDS + 1
                elif kind == "closed": session._closed = True
                else: session._handoff = {"active": True}
            session._confirm.side_effect = review
            with self.subTest(change=change), self.assertRaises(BrowserError):
                await respond_to_dialog(session, ident, True)
            dialog.accept.assert_not_awaited(); dialog.dismiss.assert_not_awaited()

    async def test_decline_is_not_acted_on_or_automatically_reasked(self):
        session = session_fixture(); dialog = dialog_fixture()
        await capture_dialog(session, dialog, session._page)
        ident = dialog_snapshot(session)["dialog"]["id"]
        session._confirm.side_effect = BrowserError("Browser action declined.")
        with self.assertRaises(BrowserError): await respond_to_dialog(session, ident, False)
        session._confirm.side_effect = None
        with self.assertRaises(BrowserError): await respond_to_dialog(session, ident, False)
        session._confirm.assert_awaited_once(); dialog.dismiss.assert_not_awaited()

    async def test_uncertain_response_is_consumed_and_never_retried(self):
        session = session_fixture(); dialog = dialog_fixture()
        await capture_dialog(session, dialog, session._page)
        ident = dialog_snapshot(session)["dialog"]["id"]
        dialog.dismiss.side_effect = TimeoutError("provider detail must not escape")
        result = await respond_to_dialog(session, ident, False)
        self.assertEqual(result["status"], "uncertain")
        self.assertNotIn("provider detail", str(result))
        with self.assertRaises(BrowserError): await respond_to_dialog(session, ident, False)
        dialog.dismiss.assert_awaited_once()

    async def test_blocked_local_action_waiter_is_cancelled_and_uncertainty_preserved(self):
        session = session_fixture(); dialog = dialog_fixture(); cancelled = asyncio.Event()
        async def action(*_):
            row = begin_action(session, "click")
            await capture_dialog(session, dialog, session._page)
            try: await asyncio.Event().wait()
            except asyncio.CancelledError:
                uncertain_action(session, row); cancelled.set(); raise
        session._perform = action
        result = await asyncio.wait_for(perform_observing_dialog(session, "click", {"element": 1}), 2)
        self.assertTrue(cancelled.is_set())
        self.assertTrue(result["dialog"]["reviewable"])
        self.assertEqual(result["prior_action"]["outcome"], "uncertain")
        self.assertFalse(result["replayed"])
        dialog.dismiss.assert_not_awaited(); dialog.accept.assert_not_awaited()

    async def test_dialog_opening_after_action_returns_still_keeps_result_uncertain(self):
        session = session_fixture(); row = begin_action(session, "click")
        await capture_dialog(session, dialog_fixture(), session._page)
        session._snapshot.return_value = dialog_snapshot(session)
        result = await action_snapshot(session, row)
        self.assertTrue(result["dialog"]["reviewable"])
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(recovery_status(session)["outcome"], "uncertain")


@unittest.skipUnless(importlib.util.find_spec("playwright") or os.environ.get("APRIL_REQUIRE_UI_BROWSER") == "1", "Local offline browser driver unavailable")
class BrowserDialogIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_chromium_confirmation_resumes_once_after_its_own_review(self):
        from playwright.async_api import async_playwright
        async with async_playwright() as driver:
            managed = driver.chromium.executable_path
            executable = managed if Path(managed).exists() else shutil.which("chromium")
            if not executable:
                if os.environ.get("APRIL_REQUIRE_UI_BROWSER") == "1": self.fail("Required Chromium unavailable")
                self.skipTest("Local Chromium unavailable")
            try:
                browser = await driver.chromium.launch(executable_path=executable, headless=True,
                    args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"])
            except Exception as exc:
                if os.environ.get("APRIL_REQUIRE_UI_BROWSER") == "1":
                    raise RuntimeError("Required Chromium must be runnable") from exc
                self.skipTest("Local Chromium cannot launch; required CI mode fails this condition")
            try:
                page = await browser.new_page()
                await page.route("**/*", lambda route: route.fulfill(content_type="text/html", body="""<!doctype html><title>Local dialog fixture</title><button onclick="window.attempts=(window.attempts||0)+1;if(confirm('Remove this draft?'))document.getElementById('status').textContent='Removed'">Remove draft</button><p id="status">Ready</p>"""))
                await page.goto("https://example.com/editor")
                session = session_fixture(page)
                session._snapshot = BrowserSession._snapshot.__get__(session)
                page.on("dialog", lambda dialog: session._dismiss_dialog(dialog, page))
                snapshot = await session._snapshot()
                ident = snapshot["controls"][0]["id"]
                blocked = await asyncio.wait_for(session._perform_serial("click", {"element": ident}), 4)
                self.assertTrue(blocked["dialog"]["reviewable"])
                self.assertEqual(blocked["prior_action"]["outcome"], "uncertain")
                result = await asyncio.wait_for(session._perform_serial("respond_to_dialog", {"dialog": blocked["dialog"]["id"], "accept": True}), 4)
                self.assertEqual(result["decision"], "accepted")
                self.assertIn("Removed", result["snapshot"]["text"])
                self.assertEqual(await page.evaluate("window.attempts"), 1)
                self.assertEqual(session._confirm.await_count, 2)
                self.assertEqual(session._confirm.call_args.args[0], "Accept website dialog?")
                self.assertEqual(recovery_status(session)["outcome"], "uncertain")
            finally:
                await browser.close()


if __name__ == "__main__":
    unittest.main()
