"""Browser fixtures receive DNS-denial rules and retain explicit fulfillment."""

from unittest.mock import patch

from tests.test_ui_workspace import BrowserHarness


class OfflineBrowserTests(BrowserHarness):
    EXPANDED_SHELL = False

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import BrowserType

        launch = BrowserType.launch
        cls.launch_arguments = None

        def observe_launch(browser_type, *args, **kwargs):
            cls.launch_arguments = list(kwargs.get("args", []))
            return launch(browser_type, *args, **kwargs)

        with patch.object(BrowserType, "launch", observe_launch):
            super().setUpClass()

    def test_launch_requires_offline_dns_rules_and_routed_fixture_loads(self):
        resolver = "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"
        # Inspect the actual launch before using an explicitly fulfilled URL;
        # this regression itself remains offline if the configuration changes.
        self.assertIsNotNone(self.launch_arguments)
        self.assertIn(resolver, self.launch_arguments)
        context = self.browser.new_context()
        try:
            page = context.new_page()
            url = "https://april-offline.example.invalid/fixture"
            fulfilled = []

            def fixture(route):
                fulfilled.append(route.request.url)
                route.fulfill(content_type="text/html", body=
                    "<!doctype html><title>Offline fixture</title><h1>Routed without DNS</h1>")

            page.route(url, fixture)
            page.goto(url, timeout=3000)
            self.assertEqual(page.title(), "Offline fixture")
            self.assertEqual(page.locator("h1").inner_text(), "Routed without DNS")
            self.assertEqual(fulfilled, [url])
        finally:
            context.close()
