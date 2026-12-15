"""Offline sign-in lifecycle and loopback callback checks."""
import http.client
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from app import ChatError, sign_in
from native_bridge import NativeAPI
from tests import test_capability_integration as foundation


URL = "https://example.invalid/authorize"


def pending_account():
    account = Mock()
    account.read.return_value = None
    account.pending = SimpleNamespace(state="expected-state")
    account.begin.return_value = URL
    account.finish = AsyncMock()
    return account


class SignInTests(unittest.TestCase):
    def test_cancel_releases_callback_wait_within_one_second(self):
        account = pending_account()
        cancel = threading.Event()
        opened = threading.Event()
        on_url = Mock()

        def open_browser(url):
            opened.set()
            return True

        with patch("app.webbrowser.open", side_effect=open_browser):
            with ThreadPoolExecutor(max_workers=1) as worker:
                future = worker.submit(sign_in, account, cancel, on_url)
                try:
                    self.assertTrue(opened.wait(2))
                    on_url.assert_called_once_with(URL)
                    cancel.set()
                    with self.assertRaisesRegex(ChatError, r"^Sign-in cancelled\.$"):
                        future.result(timeout=1)
                finally:
                    cancel.set()
        self.assertIsNone(account.pending)
        account.finish.assert_not_awaited()

    def test_oauth_error_callback_uses_fixed_safe_message(self):
        account = pending_account()
        cancel = threading.Event()
        opened = threading.Event()

        def open_browser(url):
            opened.set()
            return True

        with patch("app.webbrowser.open", side_effect=open_browser):
            with ThreadPoolExecutor(max_workers=1) as worker:
                future = worker.submit(sign_in, account, cancel, Mock())
                try:
                    self.assertTrue(opened.wait(2))
                    port = account.begin.call_args.kwargs["port"]
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                    try:
                        conn.request("GET", "/auth/callback?state=expected-state&error=access_denied&error_description=untrusted-details")
                        response = conn.getresponse()
                        self.assertEqual(response.status, 200)
                        response.read()
                    finally:
                        conn.close()
                    with self.assertRaisesRegex(ChatError, r"^ChatGPT sign-in was declined or failed\. Please try again\.$"):
                        future.result(timeout=1)
                finally:
                    cancel.set()
        self.assertIsNone(account.pending)
        account.finish.assert_not_awaited()


class BridgeSignInTests(unittest.TestCase):
    setUp = foundation.CapabilityIntegrationTests.setUp
    tearDown = foundation.CapabilityIntegrationTests.tearDown

    def test_connect_state_reopen_and_cancel_reset(self):
        bridge = self.bridge
        api = NativeAPI(bridge)
        bridge.account = pending_account()
        opened = threading.Event()

        def open_browser(url):
            opened.set()
            return True

        # A cancelled earlier attempt must not cancel a fresh one.
        api.cancel_sign_in()
        with patch("app.webbrowser.open", side_effect=open_browser) as browser:
            self.assertEqual(api.reopen_sign_in(), {"value": False})
            with ThreadPoolExecutor(max_workers=1) as worker:
                future = worker.submit(api.connect)
                try:
                    self.assertTrue(opened.wait(2))
                    self.assertTrue(bridge.busy)
                    self.assertTrue(api.state()["signing_in"])
                    self.assertNotIn(URL, str(api.state()))
                    self.assertEqual(api.reopen_sign_in(), {"value": True})
                    self.assertEqual(browser.call_count, 2)
                    self.assertEqual(api.cancel_sign_in(), {"value": True})
                    self.assertEqual(future.result(timeout=1), {"error": "Sign-in cancelled."})
                finally:
                    api.cancel_sign_in()
            self.assertFalse(bridge.busy)
            self.assertFalse(bridge.signing_in)
            self.assertFalse(api.state()["signing_in"])
            self.assertIsNone(bridge._signin_url)
            self.assertEqual(api.reopen_sign_in(), {"value": False})
            self.assertEqual(browser.call_count, 2)
