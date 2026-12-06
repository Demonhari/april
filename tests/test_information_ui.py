"""Real offline WebView interaction for new data-only cards and research filters."""
import json

from rich import render_block
from tests.test_information_components import checked, source
from tests.test_ui_workspace import BrowserHarness


class InformationBrowserTests(BrowserHarness):
    def show(self, html):
        self.page.evaluate("html => {uiState.messages=[{id:91,role:'assistant',body:'Information response',html,status:'complete',attachments:[]}]; return refreshState();}", html)

    def test_remote_image_and_map_cards_make_no_automatic_requests(self):
        requested = []
        self.page.on("request", lambda request: requested.append(request.url))
        cards = render_block("april-images", json.dumps({"title": "Reviewed references", "images": [
            {"title": "Reference", "alt": "A source caption", "image_url": "https://images.example/test.jpg", "source": source()}]}))
        cards += render_block("april-places", json.dumps({"title": "Place", "places": [
            {"name": "Example place", "address": "1 Example Street", "source": source()}]}))
        self.show(cards)
        self.assertEqual(requested, [])
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='open_link').length"), 0)
        self.page.get_by_role("button", name="Open image", exact=True).click()
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='open_link').args"), ["https://images.example/test.jpg"])
        self.page.get_by_role("button", name="Open map", exact=True).click()
        self.assertIn("https://maps.apple.com/", self.page.evaluate("uiCalls.filter(c=>c.name==='open_link').at(-1).args[0]"))
        self.assertEqual(requested, [])

    def test_timeline_filter_and_coverage_survive_repaint_and_clear_on_account_change(self):
        html = render_block("april-timeline", json.dumps({"title": "Delivery", "coverage": {
            "checked": ["Supplied milestones"], "missing": ["Exact dates"], "as_of": checked()}, "events": [
            {"when": "December", "title": "Pilot completed", "status": "reported"},
            {"when": "January", "title": "Expansion", "status": "planned"}]}))
        self.show(html)
        self.page.locator(".timeline-filter").select_option("planned")
        self.page.locator(".research-coverage summary").click()
        self.assertEqual(self.page.locator("li[data-timeline-status]:visible").count(), 1)
        self.assertEqual(self.page.locator(".timeline-count").text_content(), "1 event")
        self.page.evaluate("() => {uiState.activity='Repaint';return refreshState();}")
        self.assertEqual(self.page.locator(".timeline-filter").input_value(), "planned")
        self.assertTrue(self.page.locator(".research-coverage").get_attribute("open") is not None)
        self.page.evaluate("() => {uiState.email='another@example.invalid';return refreshState();}")
        self.page.evaluate("select('chat1')")
        self.show(html)
        self.assertEqual(self.page.locator(".timeline-filter").input_value(), "all")
        self.assertIsNone(self.page.locator(".research-coverage").get_attribute("open"))
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='send').length"), 0)

    def test_age_label_updates_on_repaint_without_refetching_or_rewriting_data(self):
        html = render_block("april-products", json.dumps({"title": "Product", "criteria": ["Weight"], "products": [
            {"name": "Example", "values": ["400 g"], "source": source(hours=25)}]}))
        self.show(html)
        self.assertIn("Older snapshot", self.page.locator(".information-freshness").text_content())
        self.page.evaluate("() => {uiState.activity='Updated';return refreshState();}")
        self.assertIn("Older snapshot", self.page.locator(".information-freshness").text_content())
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>['open_link','send'].includes(c.name)).length"), 0)
