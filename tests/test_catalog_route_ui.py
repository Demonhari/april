"""Offline browser use of actual catalog reviews and data-only route controls."""
import json
from pathlib import Path
import tempfile

from plugin_catalog_sources import catalog_bytes
from rich import render_block
from tests.test_information_components import source
from tests.test_plugin_catalog_sources import catalog
from tests.test_plugin_packages import Host
from tests.test_route_information import STOPS
from tests.test_ui_workspace import BrowserHarness
from workspace import WorkspaceStore


class CatalogRouteBrowserTests(BrowserHarness):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.store = WorkspaceStore(Path(self.tmp.name) / "store.db"); self.addCleanup(self.store.db.close)
        path = Path(self.tmp.name) / "catalog.json"; path.write_bytes(catalog_bytes(catalog()))
        self.host = Host(self.store, path)
        self.reviews = []
        self.host._confirm_native = lambda title, text: self.reviews.append((title, text)) or True
        supported = {"plugin_packages_list", "plugin_packages_discover", "plugin_catalog_import", "plugin_catalog_clear", "review_catalog_package", "review_plugin_draft", "install_plugin_package"}
        self.page.expose_function("nativeCatalogAction", lambda name, args: getattr(self.host, name)(*args) if name in supported else {"error": "Unsupported"})
        self.page.evaluate("""()=>{const previous=window.pywebview.api;window.pywebview.api=new Proxy(previous,{get:(target,name)=>{
          if(!['plugin_packages_list','plugin_packages_discover','plugin_catalog_import','plugin_catalog_clear','review_catalog_package','review_plugin_draft','install_plugin_package'].includes(name))return target[name];
          return async(...args)=>{uiCalls.push({name,args});
            if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>uiPendingActions[name]=resolve);delete uiPendingActions[name];return result;}
            return nativeCatalogAction(name,args);};}});} """)

    def open_catalog(self):
        self.page.locator("#capabilities").click(); self.page.locator("#plugin-packages-open").click()
        self.page.locator("#plugin-package-discover").click()
        self.page.wait_for_function("document.querySelector('#plugin-discovery-list').children.length===13")
        self.assertEqual(self.page.locator("#plugin-discovery-list h4").all_text_contents()[-2:],
                         ["Writing brief panel", "Study guide"])
        self.page.locator("#plugin-catalog-controls summary").click()

    def test_provider_template_stages_exact_review_without_automatic_install(self):
        self.open_catalog()
        self.page.locator("#plugin-discovery-search").fill("clickup")
        self.page.get_by_role("button",name="Review template",exact=True).click(timeout=5000)
        self.page.locator("#plugin-package-install").wait_for(timeout=5000)
        self.assertIn("ClickUp and Linear handoff",self.page.locator("#plugin-package-review").inner_text())
        self.assertEqual(self.host._packages().list("owner"),[])
        self.assertEqual(self.reviews,[])
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>['connect_extension','set_extension_tools','send'].includes(c.name))"))

    def test_catalog_import_inspection_install_and_provider_setup_are_distinct_actions(self):
        requests = []; self.page.on("request", lambda request: requests.append(request.url))
        self.open_catalog()
        self.page.locator("#plugin-catalog-import").click()
        self.page.get_by_role("button", name="Review catalog package", exact=True).wait_for()
        self.assertEqual(self.host._packages().list("owner"), [])
        self.assertIn("Community workflows", self.page.locator("#plugin-discovery-list").inner_text())
        self.assertIn("identity unverified", self.page.locator("#plugin-discovery-list").inner_text())
        self.page.get_by_role("button", name="Review catalog package", exact=True).click()
        self.page.locator("#plugin-package-install").wait_for()
        self.assertIn("catalog.json", self.page.locator("#plugin-package-review").inner_text())
        self.assertEqual(self.reviews, [])
        self.page.locator("#plugin-package-install").click()
        self.page.wait_for_function("document.querySelector('#plugin-package-status').textContent.includes('Installed Research')&&!localBusy")
        self.assertEqual(len(self.host._packages().list("owner")), 1)
        self.assertEqual(len(self.reviews), 1)
        self.assertIn("Catalog SHA-256", self.reviews[0][1])
        self.assertEqual(self.page.evaluate("genOptions().skills"), [])
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>['connect_extension','set_extension_tools','send'].includes(c.name))"))
        self.assertEqual(requests, [])

    def test_delayed_catalog_result_cannot_reopen_review_in_another_account(self):
        self.open_catalog()
        self.page.evaluate("uiHoldActions=['plugin_catalog_import']")
        self.page.locator("#plugin-catalog-import").click()
        self.page.wait_for_function("!!uiPendingActions.plugin_catalog_import")
        self.page.evaluate("()=>{uiState.email='another@example.invalid';return refreshState();}")
        self.page.evaluate("uiPendingActions.plugin_catalog_import({value:{notice:'Old private catalog'}})")
        self.page.wait_for_function("!uiPendingActions.plugin_catalog_import&&!localBusy")
        self.assertFalse(self.page.locator("#plugin-packages-dialog").evaluate("node=>node.open"))
        self.assertEqual(self.page.locator("#plugin-package-status").text_content(), "")
        self.assertEqual(self.page.locator("#plugin-discovery-list").text_content(), "")

    def test_retrieved_route_zoom_and_instructions_never_fetch_map_tiles(self):
        card = {"title": "Walking route", "profile": "foot-walking", "stops": STOPS,
            "geometry": [[8.681495, 49.41461], [8.686507, 49.41943]], "waypoints": [0, 1],
            "distance_m": 1200.5, "duration_s": 840, "geometry_simplified": False, "omitted_steps": 0,
            "steps": [{"instruction": "Head <east> & continue", "distance_m": 1200.5, "duration_s": 840}], "source": source()}
        html = render_block("april-route", json.dumps(card))
        requests = []; self.page.on("request", lambda request: requests.append(request.url))
        self.page.evaluate("html=>{uiState.messages=[{id:731,role:'assistant',body:'Route',html,status:'complete',attachments:[]}];return refreshState();}", html)
        svg = self.page.locator(".information-route svg")
        initial = svg.get_attribute("viewBox")
        self.page.get_by_role("button", name="Zoom in", exact=True).click()
        self.assertNotEqual(svg.get_attribute("viewBox"), initial)
        self.page.get_by_role("button", name="Reset view", exact=True).click()
        self.assertEqual([float(v) for v in svg.get_attribute("viewBox").split()], [0, 0, 600, 280])
        self.page.get_by_text("Route instructions", exact=True).click()
        self.assertIn("Head <east> & continue", self.page.locator(".information-route details").inner_text())
        self.assertEqual(requests, [])
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>['open_link','send'].includes(c.name))"))
