import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from browser_tools import BrowserSession, BrowserError, browser_url, network_url, _origin, _sensitive


class BrowserAddressTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_dns_and_numeric_aliases_are_rejected_before_fetch(self):
        async def private(_host, _port):
            return ["127.0.0.1"]
        for address in ("https://public-looking.example", "https://2130706433", "https://127.1"):
            with self.subTest(address=address), self.assertRaises(BrowserError):
                await network_url(address, resolver=private)
        async def mixed(_host, _port):
            return ["8.8.8.8", "10.0.0.1"]
        with self.assertRaises(BrowserError):
            await network_url("https://example.com", resolver=mixed)

    async def test_only_explicit_loopback_preview_ports_and_public_https(self):
        for address in ("file:///etc/passwd", "http://example.com", "https://192.168.1.1",
                        "https://user:pass@example.com", "https://example.com\\@127.0.0.1",
                        "http://localhost:80", "http://localhost", "https://example.com:8443"):
            with self.subTest(address=address), self.assertRaises(BrowserError):
                browser_url(address, allow_local=True)
        self.assertEqual(browser_url("http://localhost:3000", True), "http://localhost:3000")
        with self.assertRaises(BrowserError):
            browser_url("http://localhost:3000")
        async def public(_host, _port):
            return ["8.8.8.8"]
        self.assertEqual(await network_url("https://example.com", resolver=public), "https://example.com")


class BrowserRouteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.session = BrowserSession.__new__(BrowserSession)
        self.session.allow_local = True
        self.session._closed = False
        self.session._domains = {_origin("https://example.com"), _origin("http://localhost:3000")}
        self.session._last_network_error = ""
        self.frame = SimpleNamespace(parent_frame=None)
        self.session._page = SimpleNamespace(main_frame=self.frame, url="https://example.com")
        self.session._confirm = AsyncMock()

    def route(self, url, *, navigation=True, redirect=None):
        request = SimpleNamespace(url=url, frame=self.frame, redirected_from=redirect,
            is_navigation_request=lambda: navigation)
        return SimpleNamespace(request=request, continue_=AsyncMock(), abort=AsyncMock())

    async def test_public_redirect_cannot_access_even_a_preapproved_local_port(self):
        route = self.route("http://localhost:3000/admin", redirect=SimpleNamespace(url="https://example.com"))
        await self.session._route(route)
        route.abort.assert_awaited_once()
        route.continue_.assert_not_awaited()

    async def test_public_page_cannot_fetch_local_subresources(self):
        route = self.route("http://localhost:3000/api", navigation=False)
        await self.session._route(route)
        route.abort.assert_awaited_once()
        route.continue_.assert_not_awaited()

    async def test_explicit_local_preview_is_allowed_but_file_redirect_is_not(self):
        route = self.route("http://localhost:3000")
        await self.session._route(route)
        route.continue_.assert_awaited_once()
        forbidden = self.route("file:///etc/passwd")
        await self.session._route(forbidden)
        forbidden.abort.assert_awaited_once()
        forbidden.continue_.assert_not_awaited()

    async def test_dns_block_applies_to_subresources_not_only_page_open(self):
        route = self.route("https://assets.example/image.png", navigation=False)
        with patch("browser_tools.network_url", new=AsyncMock(side_effect=BrowserError("blocked"))):
            await self.session._route(route)
        route.abort.assert_awaited_once()
        route.continue_.assert_not_awaited()

    async def test_cross_origin_navigation_gets_its_own_native_approval(self):
        route = self.route("https://other.example")
        with patch("browser_tools.network_url", new=AsyncMock()):
            await self.session._route(route)
        self.session._confirm.assert_awaited_once()
        route.continue_.assert_awaited_once()


class BrowserControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_control_changed_to_password_during_approval_is_never_filled(self):
        session = BrowserSession.__new__(BrowserSession)
        session._closed = False
        session._page = SimpleNamespace(url="https://example.com")
        session._snapshot_url = session._page.url
        original = {"tag": "input", "type": "text", "label": "Search", "name": "q", "autocomplete": "", "href": ""}
        changed = {**original, "type": "password"}
        handle = SimpleNamespace(evaluate=AsyncMock(side_effect=[original, changed]), fill=AsyncMock())
        session._elements = {1: (handle, original)}
        session._ensure = AsyncMock()
        session._confirm = AsyncMock()
        with self.assertRaisesRegex(BrowserError, "changed during approval"):
            await session._perform("type", {"element": 1, "text": "some text"})
        handle.fill.assert_not_awaited()

    async def test_session_revoked_while_native_approval_is_open(self):
        session = BrowserSession.__new__(BrowserSession)
        session._closed = False
        def approve(_title, _message):
            session._closed = True
            return True
        session.approve = approve
        with self.assertRaisesRegex(BrowserError, "session ended"):
            await session._confirm("Click?", "Details")

    async def test_sensitive_non_password_fields_are_excluded(self):
        for info in ({"type": "text", "label": "API key"},
                     {"type": "number", "autocomplete": "cc-number"},
                     {"type": "text", "autocomplete": "one-time-code"},
                     {"type": "file"}):
            self.assertTrue(_sensitive(info))
        self.assertFalse(_sensitive({"type": "text", "label": "Search documents"}))
