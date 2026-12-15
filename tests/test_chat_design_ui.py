"""Offline interaction tests for the default macOS conversation layout."""
import unittest
from pathlib import Path

from tests.test_ui_workspace import BrowserHarness
from ui_bundle import ASSETS, load_ui


class DesktopAssetTests(unittest.TestCase):
    def test_packaged_assets_are_sufficient_for_the_offline_view(self):
        import tempfile

        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            for filename in ("april.html", *ASSETS):
                Path(folder, filename).write_bytes((root / filename).read_bytes())
            html = load_ui(folder)
        self.assertEqual(html, load_ui())
        self.assertIn((root / "chat_design.css").read_text(), html)


class ChatDesignTests(BrowserHarness):
    EXPANDED_SHELL = False
    EXTRA_MOCK = """
    uiState.models[0].reasoning_levels=['low'];
    uiState.models.push({slug:'second',label:'Another model',reasoning_levels:['medium','high']});
    uiState.chats.push({id:'chat2',title:'Archived discussion',archived:1});
    """

    def setUp(self):
        super().setUp()
        self.page.set_default_timeout(4500)

    def test_home_at_mac_window_size_and_resizing_a_draft(self):
        p = self.page
        p.set_viewport_size({"width": 1094, "height": 726})
        p.evaluate("""() => {
            uiState.chats.push(...Array.from({length:40},(_,n)=>({id:'c'+n,title:'Conversation '+n,archived:0})));
            uiState.settings.theme='dark';
            return refreshState();
        }""")
        self.assertFalse(p.locator("#hint").is_visible())
        self.assertFalse(p.locator("#share-chat").is_visible())
        self.assertFalse(p.locator("#private-unlock").is_visible())
        self.assertTrue(p.locator("#history").evaluate("n=>n.clientHeight>=200 && n.scrollHeight>n.clientHeight"))
        self.assertTrue(p.locator("#side").evaluate("n=>n.scrollHeight===n.clientHeight"))
        profile = p.locator("#shell-account-toggle").bounding_box()
        p.locator("#history").evaluate("n=>n.scrollTop=n.scrollHeight")
        self.assertEqual(profile, p.locator("#shell-account-toggle").bounding_box())
        self.assertLessEqual(p.locator(".composer").bounding_box()["height"], 60)
        self.assertTrue(p.locator("#voice-open").is_visible())
        p.locator("#input").fill("A message\nwith two lines")
        self.assertFalse(p.locator("#voice-open").is_visible())
        self.assertTrue(p.locator("#send").is_visible())
        self.assertGreater(p.locator(".composer").bounding_box()["height"], 90)
        p.locator("#input").fill("")
        self.assertLessEqual(p.locator(".composer").bounding_box()["height"], 60)

    def test_account_model_effort_and_mode_reach_the_existing_send_handler(self):
        p = self.page
        p.locator("#input").fill("Check this draft")
        p.locator("#model-picker").click()
        p.locator(".model-choices").get_by_text("Another model").click()
        p.locator("#model-picker").click()
        self.assertFalse(p.locator(".effort-choices").get_by_text("Low", exact=True).count())
        p.locator(".effort-choices").get_by_text("High", exact=True).click()
        p.locator("#experience-picker").click()
        p.locator("header .choice-menu").get_by_text("Chat", exact=True).click()
        self.assertEqual(p.locator("#input").input_value(), "Check this draft")
        p.locator("#send").click()
        p.wait_for_function("uiCalls.some(c=>c.name==='send') && !localBusy")
        _, text, model, options = p.evaluate("uiCalls.find(c=>c.name==='send').args")
        self.assertEqual((text, model, options["effort"], options["mode"]), ("Check this draft", "second", "high", "chat"))

    def test_catalog_changes_while_menu_open_and_private_mode_limits(self):
        p = self.page
        p.locator("#model-picker").click()
        p.evaluate("uiState.models.pop();refreshState()")
        p.wait_for_function("document.querySelectorAll('.model-choices button').length===1")
        self.assertNotIn("Another model", p.locator(".model-menu").text_content())
        p.keyboard.press("Escape")
        self.assertTrue(p.locator("#model-picker").evaluate("n=>n===document.activeElement"))
        p.evaluate("uiState.private_chat=true;refreshState()")
        p.wait_for_function("state.private_chat")
        self.assertTrue(p.locator("#composer-mic").is_disabled())
        p.locator("#experience-picker").click()
        self.assertTrue(p.locator("header .choice-menu").get_by_role("button", name="Code").is_disabled())

    def test_filters_archive_and_history_actions_fit_the_viewport(self):
        p = self.page
        p.locator(".project-link").first.click()
        self.assertEqual(p.locator("#project-filter").input_value(), "Work")
        p.locator(".project-link").first.click()
        p.locator(".history-heading button").click()
        self.assertTrue(p.locator("#private-unlock").is_visible())
        p.locator("#archived").click()
        p.locator("#history").get_by_text("Archived discussion", exact=True).wait_for()
        p.locator("#history summary").click()
        actions = p.locator("#history .chat-menu-actions")
        self.assertTrue(actions.get_by_role("button", name="Restore chat").is_visible())
        self.assertTrue(actions.evaluate("n=>n.getBoundingClientRect().bottom<=innerHeight"))
        self.assertEqual(p.locator("#history").evaluate("n=>n.scrollLeft"), 0)

    def test_settings_tabs_preserve_fields_and_require_explicit_save(self):
        p = self.page
        for decision in ("cancel", "save"):
            p.locator("#shell-account-toggle").click()
            p.locator("#preferences").click()
            p.locator("#pref-theme").select_option("dark")
            p.locator('[data-section="personalization"]').click()
            p.locator("#pref-instructions").fill("Concise replies")
            p.locator('[data-section="memory"]').click()
            p.locator("#pref-memory").fill("My notes")
            p.locator('[data-section="apps"]').click()
            p.locator('[data-control="connected-apps"]').click()
            p.locator("#connections-close").click()
            self.assertTrue(p.locator("#settings-dialog").is_visible())
            p.locator(f'#settings-dialog button[value="{decision}"]').click()
            if decision == "cancel":
                self.assertFalse(p.evaluate("uiCalls.some(c=>c.name==='save_preferences')"))
        p.wait_for_function("uiCalls.some(c=>c.name==='save_preferences')")
        calls = p.evaluate("uiCalls.filter(c=>c.name==='save_preferences')")
        self.assertEqual(len(calls), 1)
        prefs = calls[0]["args"][0]
        self.assertEqual((prefs["theme"], prefs["instructions"], prefs["memory"]), ("dark", "Concise replies", "My notes"))

    def test_small_window_can_reach_pickers_and_tools_from_the_composer(self):
        p = self.page
        p.set_viewport_size({"width": 390, "height": 610})
        for trigger, panel in (("#model-picker", ".model-menu"), ("#shell-tools-toggle", "#shell-tools-menu")):
            p.locator(trigger).click()
            self.assertTrue(p.locator(panel).evaluate("""n=>{
                const r=n.getBoundingClientRect();
                return r.left>=0 && r.top>=0 && r.right<=innerWidth && r.bottom<=innerHeight;
            }"""))
            p.keyboard.press("Escape")
            self.assertFalse(p.locator(panel).is_visible())
