"""Offline browser workflows with actual Python draft transforms and data renderers."""
import json

from plugin_catalog import discover
from rich import render_block
from space_editing import transform
from tests.test_information_components import source
from tests.test_space_ui import MOCK as SPACE_MOCK
from tests.test_space_workspace import WORKBOOK
from tests.test_ui_workspace import BrowserHarness


class CompositionBrowserTests(BrowserHarness):
    def show(self, kind, value):
        html = render_block(kind, json.dumps(value))
        self.assertIsNotNone(html)
        self.page.evaluate("html=>{uiState.messages=[{id:701,role:'assistant',body:'Supplied data',html,status:'complete',attachments:[]}];return refreshState();}", html)
        return html

    def test_chart_table_switch_preserves_inspection_after_repaint(self):
        self.show("april-data", {"title": "Totals", "headers": ["Team", "Amount"], "rows": [["North", 10], ["South", 20]]})
        self.assertTrue(self.page.locator(".data-view-chart").is_visible())
        self.assertFalse(self.page.locator(".data-view-table").is_visible())
        self.page.get_by_role("button", name="Complete table", exact=True).click()
        self.assertTrue(self.page.locator(".data-view-table").is_visible())
        self.page.locator(".data-view-table .table-filter").fill("South")
        self.assertEqual(self.page.locator(".data-view-table tbody tr:visible").count(), 1)
        self.page.evaluate("snapshot='';paintMessages()")
        self.assertTrue(self.page.locator(".data-view-table").is_visible())
        self.assertFalse(self.page.locator(".data-view-chart").is_visible())
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>['send','open_link','export_file'].includes(c.name)).length"), 0)

    def test_product_currency_budget_and_selection_use_only_displayed_snapshot(self):
        products = [
            {"name": "US low", "price": {"amount": 50, "currency": "USD"}},
            {"name": "US high", "price": {"amount": 100, "currency": "USD"}},
            {"name": "India", "price": {"amount": 1, "currency": "INR"}},
            {"name": "US zero", "price": {"amount": 0, "currency": "USD"}},
            {"name": "Unknown"},
        ]
        spec = {"title": "Options", "criteria": ["Weight"], "products": [{**row, "values": ["400 g"], "source": source()} for row in products]}
        html = self.show("april-products", spec)
        requests = []; self.page.on("request", lambda request: requests.append(request.url))
        self.assertTrue(self.page.locator(".product-budget").is_disabled())
        self.page.locator(".product-currency").select_option("USD")
        self.page.locator(".product-budget").fill("50")
        self.assertEqual(self.page.locator(".product-cards>article:visible h4").all_text_contents(), ["US low", "US zero"])
        self.page.locator(".product-comparison summary").click()
        self.assertEqual(self.page.locator(".product-comparison thead th:visible").all_text_contents(), ["Criterion", "US low", "US zero"])
        self.page.get_by_label("Compare US zero", exact=True).uncheck()
        self.assertFalse(self.page.locator(".product-comparison").is_visible())
        self.page.evaluate("snapshot='';paintMessages()")
        self.assertEqual(self.page.locator(".product-budget").input_value(), "50")
        self.assertFalse(self.page.get_by_label("Compare US zero", exact=True).is_checked())
        self.page.locator(".product-budget").fill("0")
        self.assertEqual(self.page.locator(".product-cards>article:visible h4").all_text_contents(), ["US zero"])
        self.page.locator(".product-reset").click()
        self.assertEqual(self.page.locator(".product-cards>article:visible").count(), 5)
        self.page.locator(".product-currency").select_option("USD")
        self.page.locator(".product-sort").select_option("price-desc")
        self.assertEqual(self.page.locator(".product-cards>article:visible h4").all_text_contents(), ["US high", "US low", "US zero"])
        self.page.locator(".product-query").fill("high")
        self.assertEqual(self.page.locator(".product-cards>article:visible").count(), 1)
        self.page.evaluate("()=>{uiState.email='other@example.invalid';return refreshState();}")
        self.page.evaluate("select('chat1')")
        self.page.evaluate("html=>{uiState.messages=[{id:701,role:'assistant',body:'Supplied data',html,status:'complete',attachments:[]}];return refreshState();}", html)
        self.assertEqual(self.page.locator(".product-query").input_value(), "")
        self.assertEqual(self.page.locator(".product-cards>article:visible").count(), 5)
        self.assertEqual(requests, [])
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>['send','open_link','info_provider_check'].includes(c.name)).length"), 0)

    def test_bundled_discovery_prepares_an_editable_draft_without_installing_or_grants(self):
        self.page.expose_function("localWorkflowCatalog", lambda: {"value": discover(connected_providers=["github"])})
        self.page.evaluate("""()=>{const previous=window.pywebview.api;window.pywebview.api=new Proxy(previous,{get:(target,name)=>{
          if(name==='plugin_packages_list')return async(...args)=>{uiCalls.push({name,args});return {value:[]};};
          if(name==='plugin_packages_discover')return async(...args)=>{uiCalls.push({name,args});return localWorkflowCatalog();};
          return target[name];}});} """)
        self.page.locator("#capabilities").click(); self.page.locator("#plugin-packages-open").click()
        self.page.locator("#plugin-package-discover").click()
        self.page.wait_for_function("document.querySelector('#plugin-discovery-list').children.length===13")
        self.assertEqual(self.page.locator("#plugin-discovery-list h4").all_text_contents()[-2:],
                         ["Writing brief panel", "Study guide"])
        self.page.locator("#plugin-discovery-search").fill("github")
        self.assertEqual(self.page.locator("#plugin-discovery-list h4").all_text_contents(), ["Repository change review"])
        self.assertIn("live access unverified", self.page.locator("#plugin-discovery-list").inner_text())
        self.page.locator("#plugin-discovery-list").get_by_role("button", name="Edit template", exact=True).click()
        self.assertEqual(self.page.locator("#plugin-draft-id").input_value(), "april.code-review")
        self.assertIn("exact diff", self.page.locator("#plugin-draft-instructions").input_value())
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>['install_plugin_package','review_plugin_draft','connect_extension','set_extension_tools','send','info_provider_check'].includes(c.name)).length"), 0)
        self.page.evaluate("()=>{uiState.email='other@example.invalid';return refreshState();}")
        self.assertFalse(self.page.locator("#plugin-packages-dialog").evaluate("node=>node.open"))
        self.assertEqual(self.page.locator("#plugin-discovery-list").text_content(), "")


class SpaceDraftBrowserTests(BrowserHarness):
    EXTRA_MOCK = SPACE_MOCK

    def setUp(self):
        super().setUp()
        self.page.expose_function("localDraftTransform", lambda args: {"value": transform(*args)})
        self.page.evaluate("""()=>{const previous=window.pywebview.api;window.pywebview.api=new Proxy(previous,{get:(target,name)=>{
          if(name!=='space_transform')return target[name];return async(...args)=>{
            uiCalls.push({name,args:structuredClone(args)});
            if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>uiPendingActions[name]=resolve);delete uiPendingActions[name];return result;}
            return localDraftTransform(args);
          };}});} """)

    def open_item(self, ident):
        self.page.locator("#space-open").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='space_sources')&&!localBusy")
        self.page.locator('[data-space-id="' + ident + '"]').click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='space_get')&&!localBusy")

    def test_pivot_and_format_prepare_drafts_then_save_an_exact_new_revision(self):
        self.open_item("book1")
        self.page.get_by_text("Summarize and format this worksheet", exact=True).click()
        self.page.get_by_role("button", name="Add pivot summary to draft", exact=True).click()
        self.page.wait_for_function("document.querySelector('#space-status').textContent.includes('Added 2 groups')&&!localBusy")
        self.assertEqual(self.page.get_by_label("Worksheet name", exact=True).input_value(), "Summary 1")
        self.assertEqual(self.page.evaluate("uiSpace.book1.content.sheets.length"), 1)
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='space_save')"))
        self.page.get_by_text("Summarize and format this worksheet", exact=True).click()
        self.page.get_by_label("Cell range", exact=True).fill("B2:B3")
        self.page.get_by_label("Number format", exact=True).select_option("$#,##0.00")
        self.page.get_by_role("button", name="Apply number format to draft", exact=True).click()
        self.page.wait_for_function("document.querySelector('#space-status').textContent.includes('Formatted 2 literal cells')&&!localBusy")
        self.page.locator("#space-save").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='space_save')&&!localBusy")
        saved = self.page.evaluate("uiSpace.book1")
        self.assertEqual(saved["revision"], 2)
        self.assertEqual(saved["content"]["sheets"][0]["rows"], WORKBOOK["sheets"][0]["rows"])
        self.assertEqual(saved["content"]["sheets"][1]["rows"][1], ["Services", {"value": 25, "number_format": "$#,##0.00"}])
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='space_export')"))

    def test_selected_passage_replacement_uses_actual_text_and_requires_save(self):
        self.open_item("page1")
        self.page.get_by_text("Replace a selected passage", exact=True).click()
        self.page.get_by_label("Page text (Markdown)", exact=True).evaluate("node=>{node.focus();node.setSelectionRange(0,8);}")
        self.page.get_by_role("button", name="Capture page selection", exact=True).click()
        self.assertEqual(self.page.get_by_label("Selected passage", exact=True).input_value(), "Original")
        self.page.get_by_label("Replacement passage", exact=True).fill("Revised")
        self.page.get_by_role("button", name="Replace passage in draft", exact=True).click()
        self.page.wait_for_function("document.querySelector('[aria-label=\"Page text (Markdown)\"]').value==='Revised paragraph'&&!localBusy")
        self.assertEqual(self.page.evaluate("uiSpace.page1.content.body"), "Original paragraph")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='space_save'||c.name==='send')"))
        self.page.locator("#space-save").click()
        self.page.wait_for_function("uiSpace.page1.revision===2&&!localBusy")
        self.assertEqual(self.page.evaluate("uiSpace.page1.content.body"), "Revised paragraph")

    def test_late_transform_cannot_cross_account_or_replace_a_new_draft(self):
        self.open_item("book1")
        self.page.evaluate("uiHoldActions=['space_transform']")
        self.page.get_by_text("Summarize and format this worksheet", exact=True).click()
        self.page.get_by_role("button", name="Add pivot summary to draft", exact=True).click()
        self.page.wait_for_function("!!uiPendingActions.space_transform")
        self.page.evaluate("uiState.capabilities.account_scope='space-owner-b';refreshState()")
        self.page.wait_for_function("!document.querySelector('#space-dialog').open")
        result = transform("workbook", "Budget", WORKBOOK, {"type": "pivot", "sheet": 0, "group_column": 0, "value_column": 1, "aggregate": "sum", "name": "Summary 1"})
        self.page.evaluate("value=>{uiHoldActions=[];uiPendingActions.space_transform({value});}", result)
        self.page.wait_for_function("!uiPendingActions.space_transform&&!localBusy")
        self.assertFalse(self.page.locator("#space-dialog").evaluate("node=>node.open"))
        self.assertEqual(self.page.locator("#space-content").text_content(), "")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='space_save')"))
