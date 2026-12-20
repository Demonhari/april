import asyncio
import hashlib
import unittest
from unittest.mock import AsyncMock, Mock, patch

from browser_tools import BrowserSession
from chat import ChatError
from site_acceptance import validate_checks, observe_checks, check_browser
from tests import test_website_release as foundation


class SiteObservationTests(unittest.IsolatedAsyncioTestCase):
    def checks(self):
        return validate_checks("https://site.onrender.com", [
            {"path": "/", "text": "Welcome home"}, {"path": "/about", "text": "Our team"}])

    def runner(self, change=None):
        calls, current = [], {}
        async def run(name, args):
            calls.append((name, args))
            if name in {"new_tab", "open"}:
                current.update(url=args["url"], frame_url=args["url"], tab=4,
                               text="Welcome  HOME" if args["url"].endswith("/") else "No team here",
                               coverage={"text_truncated": False})
                result = dict(current)
            else:
                result = {"observation": "matched", "snapshot": dict(current)}
            return change(name, result) if change else result
        return run, calls

    async def test_only_visible_evidence_counts_and_no_form_actions_run(self):
        run, calls = self.runner()
        result = await observe_checks(run, self.checks(), lambda: None)
        self.assertFalse(result["all_matched"])
        self.assertEqual([True, False], [row["matched"] for row in result["checks"]])
        self.assertEqual(result["checks"][0]["text_sha256"], hashlib.sha256(b"Welcome  HOME").hexdigest())
        self.assertEqual([name for name, _ in calls], ["new_tab", "wait_for_text", "open", "wait_for_text"])
        self.assertNotIn("Welcome  HOME", str(result))

    async def test_redirect_different_tab_frame_and_dialog_cannot_pass(self):
        for changes in ({"url": "https://elsewhere.example/"}, {"tab": 9},
                        {"frame_url": "https://site.onrender.com/embedded"}, {"dialog": {"id": "blocked"}}):
            with self.subTest(changes=changes):
                def change(name, result):
                    if name == "wait_for_text":
                        result["snapshot"].update(changes)
                    return result
                run, calls = self.runner(change)
                with self.assertRaises(ChatError):
                    await observe_checks(run, self.checks(), lambda: None)
                self.assertEqual(len(calls), 2)

    async def test_account_change_stops_before_next_page(self):
        run, calls = self.runner()
        def current():
            if len(calls) == 2:
                raise ChatError("Account changed")
        with self.assertRaisesRegex(ChatError, "Account changed"):
            await observe_checks(run, self.checks(), current)
        self.assertEqual(len(calls), 2)

    async def test_full_sequence_holds_actual_browser_lock_and_blocks_handoff(self):
        session = BrowserSession("owner", lambda *args: True)
        try:
            run, calls = self.runner()
            async def perform(name, args):
                self.assertTrue(session._operation_lock.locked())
                return await run(name, args)
            with patch.object(session, "_perform", perform), patch.object(session, "_persist", AsyncMock()):
                result = await check_browser(session, "owner", self.checks(), lambda: None)
                self.assertEqual(len(result["checks"]), 2)
                self.assertFalse(session._operation_lock.locked())
                with patch.object(session, "status", return_value={"handoff": {"active": True}}):
                    with self.assertRaisesRegex(ChatError, "handoff"):
                        await check_browser(session, "owner", self.checks(), lambda: None)
                self.assertEqual(len(calls), 4)
        finally:
            session.close()

    def test_path_and_text_boundaries(self):
        for path in ("https://elsewhere.example", "//elsewhere.example", "/../secret", "/a/./b", "/%2f%2fevil", "/?token=x", "/a\\b"):
            with self.subTest(path=path), self.assertRaises(ChatError):
                validate_checks("https://site.onrender.com", [{"path": path, "text": "Welcome"}])
        for checks in ([], [{"path": "/", "text": "x"}] * 7,
                       [{"path": "/", "text": ""}], [{"path": "/", "text": "x"}] * 2):
            with self.assertRaises(ChatError):
                validate_checks("https://site.onrender.com", checks)
        with self.assertRaises(ChatError):
            validate_checks("http://127.0.0.1", [{"path": "/", "text": "Welcome"}])
        for text in (" " * 10000 + "welcome", "welcome\ud800", "welcome\u202e", "welcome\x7f"):
            with self.subTest(text=text[:20]), self.assertRaises(ChatError):
                validate_checks("https://site.onrender.com", [{"path": "/", "text": text}])


class DeployedSiteChecksTests(unittest.TestCase):
    setUp = foundation.WebsiteReleaseTests.setUp
    tearDown = foundation.WebsiteReleaseTests.tearDown
    git = foundation.WebsiteReleaseTests.git
    handle = foundation.WebsiteReleaseTests.handle

    def host(self):
        host = foundation.WebsiteReleaseTests.host(self)
        host.browser = object()
        host._site_deploy_receipts = {"dep-test": {"owner": "owner", "folder": str(self.folder),
            "service_id": "srv-test", "commit": "a" * 40, "url": "https://site.onrender.com",
            "chat_id": self.chat, "connection_id": "render-connection"}}
        return host

    def test_exact_live_commit_checked_after_review_and_after_observation(self):
        host = self.host()
        status = {"status": "live", "commit": {"id": "a" * 40}}
        seen = {"checks": [{"path": "/", "text": "Welcome", "matched": False}], "all_matched": False}
        with patch("connections.read_connected", AsyncMock(return_value=status)) as read, \
                patch("site_acceptance.check_browser", AsyncMock(return_value=seen)) as observe:
            result = host.check_site_pages("dep-test", [{"path": "/", "text": "Welcome"}])
        self.assertFalse(result["all_matched"])
        self.assertEqual(result["commit"], "a" * 40)
        self.assertEqual(read.await_count, 2)
        observe.assert_awaited_once()
        host.ledger.receipt.assert_called_once()
        self.assertEqual(host.ledger.receipt.call_args.args[4], "failed")
        self.assertIn("Welcome", host._confirm_native.call_args.args[1])

    def test_unverified_commit_cancel_and_connection_swap_prevent_browser_reads(self):
        for scenario in ("wrong_commit", "cancel", "connection"):
            with self.subTest(scenario=scenario):
                host = self.host()
                if scenario == "cancel": host._confirm_native.return_value = False
                if scenario == "connection":
                    def confirm(*args):
                        host.connection_records["render"]["connection_id"] = "replacement"
                        return True
                    host._confirm_native = confirm
                with patch("connections.read_connected", AsyncMock(return_value={"status": "live", "commit": {"id": "b" * 40}})), \
                        patch("site_acceptance.check_browser", AsyncMock()) as observe:
                    if scenario == "cancel":
                        self.assertFalse(host.check_site_pages("dep-test", [{"path": "/", "text": "Welcome"}]))
                    else:
                        with self.assertRaises(ChatError):
                            host.check_site_pages("dep-test", [{"path": "/", "text": "Welcome"}])
                    observe.assert_not_awaited()
                    host.ledger.receipt.assert_not_called()

    def test_deployment_change_or_account_switch_during_observation_discards_result(self):
        for scenario in ("deployment", "account"):
            with self.subTest(scenario=scenario):
                host = self.host()
                async def observe(*args):
                    if scenario == "account": host.owner = "other"
                    return {"checks": [], "all_matched": True}
                with patch("connections.read_connected", AsyncMock(side_effect=[
                        {"status": "live", "commit": {"id": "a" * 40}},
                        {"status": "deactivated", "commit": {"id": "a" * 40}}])), \
                        patch("site_acceptance.check_browser", observe):
                    with self.assertRaises(ChatError):
                        host.check_site_pages("dep-test", [{"path": "/", "text": "Welcome"}])
                host.ledger.receipt.assert_not_called()
