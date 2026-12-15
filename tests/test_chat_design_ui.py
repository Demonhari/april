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


class ShortcutLayoutTests(BrowserHarness):
    EXPANDED_SHELL = False
    EXTRA_MOCK = """
    uiState.settings.theme='dark';
    uiState.models[0].label='GPT-6.3-Astra';
    uiState.chats.push(...Array.from({length:30},(_,i)=>({
      id:'more'+i,title:'Another conversation '+i,archived:0
    })));
    const delegate=window.pywebview.api;
    window.pywebview.api=new Proxy(delegate,{get:(api,key)=>key==='send'?async(...args)=>{
        uiCalls.push({name:'send',args});
        return {value:true,local_result:'1200'};
    }:api[key]});
    """

    def setUp(self):
        super().setUp()
        self.page.set_default_timeout(4500)

    def test_expanded_controls_fit_and_keep_chats_accessible_at_different_widths(self):
        p = self.page
        p.locator("#shell-expanded").click()
        p.locator("#input").fill("Keep this draft")
        for width, height in ((1913,1022), (1094,726), (900,600), (720,480), (1440,850)):
            with self.subTest(width=width):
                p.set_viewport_size({"width":width,"height":height})
                p.wait_for_function(f'!!document.querySelector("#side .shortcut-tray")==={str(width<1040).lower()}')
                self.assertEqual(p.locator(".shortcut-tray:visible").count(),1)
                self.assertTrue(p.locator("#side").evaluate("n=>n.scrollHeight<=n.clientHeight+1"))
                self.assertTrue(p.locator("#history").evaluate("n=>n.clientHeight>=80 && n.scrollHeight>n.clientHeight"))
                self.assertTrue(p.locator("#main").evaluate("n=>n.scrollWidth<=n.clientWidth"))
                self.assertTrue(p.locator(".shortcut-scroll").evaluate("n=>n.scrollWidth<=n.clientWidth"))
                self.assertTrue(p.locator(".workspace-nav button").evaluate_all(
                    "nodes=>nodes.length>0 && nodes.every(n=>n.querySelectorAll('svg').length===1)"))
                self.assertTrue(p.locator("#shell-tools-menu button").evaluate_all(
                    "nodes=>nodes.every(b=>b.offsetWidth && b.title && b.getAttribute('aria-label'))"))
                self.assertTrue(p.locator("#voice-open").is_visible())
                self.assertTrue(p.locator("#send").is_visible())
                profile = p.locator("#shell-account-toggle").bounding_box()
                p.locator("#shell-account-toggle").click()
                self.assertTrue(p.locator("#preferences").evaluate("n=>document.activeElement===n"))
                self.assertEqual(profile,p.locator("#shell-account-toggle").bounding_box())
                p.locator("#history .chat-row > button").first.hover()
                self.assertTrue(p.locator("#history .chat-row > button").first.evaluate("""n=>{
                    const box=n.getBoundingClientRect();
                    return n.contains(document.elementFromPoint(box.x+box.width/2,box.y+box.height/2));
                }"""))
                self.assertEqual(p.locator("#input").input_value(),"Keep this draft")
        p.get_by_role("button",name="Close shortcuts",exact=True).last.click()
        self.assertFalse(p.locator("#shortcut-tray").is_visible())
        self.assertEqual(p.locator("#input").input_value(),"Keep this draft")
        p.locator("#shell-nav-toggle").click()
        self.assertTrue(p.locator("#project-knowledge").is_visible())
        p.keyboard.press("Escape")
        p.locator("#shell-header-more").click()
        self.assertTrue(p.locator("#command-open").is_visible())

    def test_studio_and_shortcuts_share_the_window_and_restore_the_draft(self):
        p = self.page
        p.set_viewport_size({"width":1480,"height":900})
        p.locator("#shell-expanded").click()
        p.locator("#input").fill("A draft to keep")
        p.locator("#studio-open").click()
        p.locator("#side #shortcut-tray").wait_for(state="visible")
        for width in (1480,1280,1100):
            p.set_viewport_size({"width":width,"height":850})
            main = p.locator("#main").bounding_box()
            studio = p.locator("#studio").bounding_box()
            self.assertGreaterEqual(studio["x"]+1, main["x"]+main["width"])
            self.assertLessEqual(studio["x"]+studio["width"], width+1)
            self.assertTrue(p.locator(".composer").evaluate("n=>n.scrollWidth<=n.clientWidth"))
        p.locator("#studio-close").click()
        p.locator("body > #shortcut-tray").wait_for(state="visible")
        self.assertEqual(p.locator("#input").input_value(),"A draft to keep")

    def test_local_result_stays_aligned_while_switching_layouts_and_clears_on_navigation(self):
        p = self.page
        p.set_viewport_size({"width":1913,"height":1022})
        p.locator("#shell-expanded").click()
        p.locator("#input").fill("25 * 48")
        p.locator("#send").click()
        p.wait_for_function("!localBusy && !document.querySelector('.intel-local').hidden")
        card = p.locator(".intel-local")
        self.assertEqual(card.locator(".intel-question").inner_text(),"25 * 48")
        self.assertEqual(card.locator(".intel-answer").inner_text(),"1200")
        self.assertFalse(p.locator("#empty").is_visible())
        self.assertFalse(p.locator("#messages .turn").count())
        for width in (1913,1094,720,1094):
            p.set_viewport_size({"width":width,"height":720})
            p.wait_for_function(f'!!document.querySelector("#side .shortcut-tray")==={str(width<1040).lower()}')
            message = card.bounding_box()
            composer = p.locator(".composer").bounding_box()
            self.assertAlmostEqual(message["x"],composer["x"],delta=1)
            self.assertAlmostEqual(message["width"],composer["width"],delta=1)
            self.assertLess(message["y"]+message["height"],composer["y"])
        p.locator("#shell-expanded").click()
        self.assertEqual(card.bounding_box()["width"],p.locator(".composer").bounding_box()["width"])
        card.get_by_text("Copy",exact=True).click()
        p.wait_for_function("uiCalls.some(t=>t.name==='copy_text' && t.args[0]==='1200')")
        p.locator("#input").fill("Keep me")
        card.get_by_text("Dismiss").click()
        self.assertTrue(p.locator("#empty").is_visible())
        self.assertEqual(p.locator("#input").input_value(),"Keep me")
        p.locator("#send").click()
        card.wait_for(state="visible")
        p.get_by_role("button",name="Another conversation 0",exact=True).click()
        card.wait_for(state="hidden")
        self.assertEqual(card.locator(".intel-question").get_attribute("title"),"")
        self.assertEqual(card.locator(".intel-answer").text_content(),"")
