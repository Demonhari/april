"""Composer drafts and guides require separate explicit choices."""
from test_ui_workspace import BrowserHarness
from test_production_ui import UPGRADE_MOCK


class VoiceGuideUI(BrowserHarness):
    EXTRA_MOCK = UPGRADE_MOCK

    def test_request_long_form_hide_and_review(self):
        page = self.page
        page.locator("#voice-open").click()
        page.locator("#voice-dictate-long").click()
        page.wait_for_function("state.capabilities.dictation?.state==='holding' && !localBusy")
        self.assertTrue(page.evaluate("uiCalls.find(c=>c.name==='start_dictation').args[2]"))
        page.locator("#dictation-visibility").click()
        self.assertFalse(page.locator("#dictation-text").is_visible())
        page.locator("#dictation-finish").click()
        page.wait_for_function("!document.getElementById('dictation-use').disabled && !localBusy")
        self.assertTrue(page.locator("#dictation-text").is_visible())
        self.assertEqual(page.locator("#input").input_value(), "")
        page.locator("#dictation-close").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='cancel_dictation')")
        self.assertFalse(page.evaluate("uiCalls.some(c=>['take_dictation','send'].includes(c.name))"))

    def test_desktop_guide_grant_is_explicit_and_one_time(self):
        page = self.page
        page.locator("#capabilities").click()
        page.locator("#desktop-refresh").click()
        page.wait_for_function("document.getElementById('desktop-app').options.length===2")
        page.locator("#desktop-app").select_option("native-app-id")
        self.assertFalse(page.locator("#desktop-guide").is_checked())
        page.locator("#desktop-guide").check()
        page.locator("#desktop-enable").click()
        page.wait_for_function("state.capabilities.desktop.enabled && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='enable_desktop_apps').args"),
                         [["native-app-id"], True])
        self.assertFalse(page.locator("#desktop-guide").is_checked())
