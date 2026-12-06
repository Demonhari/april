"""Manual browser steps suspend reads and require an owner-scoped resume."""
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from browser_handoff import begin_handoff, handoff_status, resume_handoff
from browser_tools import BrowserError, BrowserSession, _origin


class BrowserHandoffTests(unittest.IsolatedAsyncioTestCase):
    def session(self):
        session = BrowserSession.__new__(BrowserSession)
        page = SimpleNamespace(url="https://example.com/login?private=value", bring_to_front=AsyncMock(), is_closed=lambda: False)
        session.owner = "owner"; session._closed = False; session.allow_local = False
        session._page = page; session._tabs = {1: page}; session._handoff = None
        session._elements = {1: "old control"}; session._frames = {1: "old frame"}
        session._selected_frame = "old frame"; session._snapshot_url = page.url; session._visual_snapshot = "old visual"
        session._domains = {_origin(page.url)}; session._confirm = AsyncMock(); session._ensure = AsyncMock()
        session.profile = SimpleNamespace(save=Mock()); session._context = SimpleNamespace(storage_state=AsyncMock())
        return session

    async def test_handoff_invalidates_controls_and_all_model_operations_stay_paused(self):
        session = self.session()
        result = await begin_handoff(session, "Finish signing in in the visible browser.")
        self.assertTrue(result["requires_user_input"]); self.assertEqual(result["origin"], "https://example.com")
        self.assertNotIn("private", str(result)); session._page.bring_to_front.assert_awaited_once()
        self.assertEqual(session._elements, {}); self.assertEqual(session._frames, {})
        self.assertIsNone(session._snapshot_url); self.assertIsNone(session._visual_snapshot)
        for name in ("snapshot", "screenshot", "click", "type", "tabs", "open", "handoff"):
            paused = await BrowserSession._perform(session, name, {})
            self.assertEqual(paused["handoff_id"], result["handoff_id"])
            self.assertTrue(paused["requires_user_input"])
        session._ensure.assert_not_awaited()
        with self.assertRaisesRegex(BrowserError, "paused"):
            await BrowserSession._snapshot(session)
        await session._persist(); session._context.storage_state.assert_not_awaited()

    async def test_resume_requires_matching_owner_token_and_current_tab_confirmation(self):
        session = self.session(); active = await begin_handoff(session, "Complete the manual step.")
        for owner, token in (("other", active["handoff_id"]), ("owner", "stale")):
            with self.assertRaises(BrowserError):
                await resume_handoff(session, owner, token)
        session._confirm.assert_not_awaited()
        with patch("browser_tools.network_url", new=AsyncMock()):
            result = await resume_handoff(session, "owner", active["handoff_id"])
        self.assertEqual(result["status"], "resumed"); self.assertIsNone(handoff_status(session))
        self.assertIn("sign-in success has not been inferred", result["note"])
        self.assertIsNone(session._snapshot_url)
        self.assertEqual(session._elements, {})
        session._confirm.assert_awaited_once()
        self.assertNotIn("private=value", session._confirm.call_args.args[1])
        with self.assertRaises(BrowserError):
            await resume_handoff(session, "owner", active["handoff_id"])

    async def test_navigation_or_account_change_during_review_keeps_handoff_paused(self):
        for change in ("url", "owner", "closed"):
            session = self.session(); active = await begin_handoff(session, "Complete the manual step.")
            async def changed(*_, kind=change):
                if kind == "url": session._page.url = "https://changed.example/private"
                elif kind == "owner": session.owner = "other"
                else: session._closed = True
            session._confirm.side_effect = changed
            with self.subTest(change=change), patch("browser_tools.network_url", new=AsyncMock()), self.assertRaises(BrowserError):
                await resume_handoff(session, "owner", active["handoff_id"])
            self.assertIsNotNone(session._handoff)
            self.assertNotIn(_origin("https://changed.example"), session._domains)

    async def test_status_never_inspects_current_page_and_closed_tab_cannot_resume(self):
        session = self.session(); active = await begin_handoff(session, "Complete the manual step.")
        class SensitivePage:
            @property
            def url(self):
                raise AssertionError("Manual-step status must not inspect the page")
        session._page = SensitivePage()
        self.assertEqual(handoff_status(session)["handoff_id"], active["handoff_id"])
        session._tabs = {}
        with self.assertRaisesRegex(BrowserError, "tab closed"):
            await resume_handoff(session, "owner", active["handoff_id"])

    async def test_manual_download_is_cancelled_before_reading_page_or_download_metadata(self):
        session = self.session(); await begin_handoff(session, "Complete the manual step.")
        download = SimpleNamespace(cancel=AsyncMock(), path=AsyncMock())
        await BrowserSession._receive_download(session, download, object())
        download.cancel.assert_awaited_once(); download.path.assert_not_awaited()
        dialog = SimpleNamespace(dismiss=AsyncMock())
        await BrowserSession._dismiss_dialog(session, dialog); dialog.dismiss.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
