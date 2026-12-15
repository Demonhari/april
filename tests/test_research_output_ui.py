"""Offline interaction checks for source review and bounded chart controls."""
import json

from chart_render import render_chart
from chat import render
from citations import annotate_response, source_receipt
from rich import render_block
from tests.test_ui_workspace import BrowserHarness


class ResearchOutputBrowserTests(BrowserHarness):
    def show_response(self, html):
        self.page.evaluate("html => {uiState.messages=[{id:77,role:'assistant',body:'Evidence response',html,status:'complete',attachments:[]}]; return refreshState();}", html)

    def test_source_chips_open_only_on_click_and_details_survive_refresh(self):
        text = "Supported claim."
        items = [{"type":"message","content":[{"type":"output_text","text":text,"annotations":[
            {"type":"url_citation","start_index":0,"end_index":16,"url":"https://example.com/claim","title":"Claim source"}]}]}]
        self.show_response(render(annotate_response(text,items) + source_receipt(items)))
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='open_link').length"), 0)
        self.page.locator(".source-citation").click()
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='open_link').args"), ["https://example.com/claim"])
        self.page.locator(".response-sources summary").click()
        self.assertTrue(self.page.locator(".source-list").is_visible())
        self.page.evaluate("() => {uiState.activity='Updated';return refreshState();}")
        self.assertTrue(self.page.locator(".source-list").is_visible())
        self.assertEqual(self.page.locator(".source-passage p").text_content(), text)

    def test_source_disclosure_persists_before_toggle_events_and_ignores_detached_nodes(self):
        self.show_response(render_block("april-sources", json.dumps({"sources":[
            {"title":"Claim source", "url":"https://example.com/claim"}]})))
        # Activity-only paints retain completed nodes. Change the message
        # HTML explicitly before exercising queued events from detached nodes.
        states = self.page.evaluate("""() => {
            const repaint = label => {
                state.activity = uiState.activity = label;
                paintMessages();
                return document.querySelector('.response-sources details');
            };
            const first = document.querySelector('.response-sources details');
            first.querySelector('summary').click();
            const retained = repaint('Opened sources immediately');
            const result = {retainedOnActivity:first===retained, openedAfterActivity:retained.open};
            state.messages[0].html += '<p>Changed message content</p>';
            uiState.messages[0].html = state.messages[0].html;
            const opened = repaint('Rebuilt after content changed');
            result.detachedOldNode = !first.isConnected && opened!==first;
            result.openAfterRebuild = opened.open;
            opened.querySelector('summary').click();
            const closed = repaint('Closed sources immediately');
            result.retainedAfterClose = closed===opened;
            result.closed = closed.open;
            // A queued toggle from the detached, still-open disclosure must
            // not restore its stale value after a newer close has been saved.
            first.dispatchEvent(new Event('toggle'));
            result.afterStaleToggle = repaint('After stale toggle').open;
            first.querySelector('summary').click();
            result.afterDetachedActivation = repaint('After detached activation').open;
            return result;
        }""")
        self.assertEqual(states, {"retainedOnActivity":True, "openedAfterActivity":True,
            "detachedOldNode":True, "openAfterRebuild":True, "retainedAfterClose":True,
            "closed":False, "afterStaleToggle":False, "afterDetachedActivation":False})
        self.assertFalse(self.page.locator(".source-list").is_visible())
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='open_link').length"), 0)

    def test_source_disclosure_keyboard_activation_persists_and_account_change_clears(self):
        html = render_block("april-sources", json.dumps({"sources":[
            {"title":"Claim source", "url":"https://example.com/claim"}]}))
        self.show_response(html)
        self.page.locator(".response-sources summary").focus()
        self.page.keyboard.press("Enter")
        self.assertTrue(self.page.locator(".source-list").is_visible())
        self.page.evaluate("() => {uiState.activity='Keyboard opened';return refreshState();}")
        self.assertTrue(self.page.locator(".source-list").is_visible())
        self.page.locator(".response-sources summary").focus()
        self.page.keyboard.press("Space")
        self.assertFalse(self.page.locator(".source-list").is_visible())
        self.page.locator(".response-sources summary").click()
        self.assertTrue(self.page.locator(".source-list").is_visible())
        self.page.evaluate("() => {uiState.email='other@example.invalid';return refreshState();}")
        self.page.evaluate("select('chat1')")
        self.show_response(html)
        self.assertFalse(self.page.locator(".source-list").is_visible())

    def test_evidence_filter_retains_uncertainty_and_clears_on_account_change(self):
        html = render_block("april-evidence", json.dumps({"title":"Review", "claims":[
            {"claim":"Known", "status":"supported", "sources":[{"title":"Evidence","url":"https://example.com/source"}]},
            {"claim":"Unknown", "status":"uncertain", "assessment":"Needs a live check."}]}))
        self.show_response(html)
        self.page.locator(".evidence-filter").select_option("uncertain")
        self.assertEqual(self.page.locator(".evidence-claim:visible").count(), 1)
        self.assertEqual(self.page.locator(".evidence-claim:visible h4").text_content(), "Unknown")
        self.page.evaluate("() => {uiState.activity='Refresh';return refreshState();}")
        self.assertEqual(self.page.locator(".evidence-filter").input_value(), "uncertain")
        self.page.evaluate("() => {uiState.email='other@example.invalid';return refreshState();}")
        self.page.evaluate("select('chat1')")
        self.show_response(html)
        self.assertEqual(self.page.locator(".evidence-filter").input_value(), "all")
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='send').length"), 0)

    def test_chart_series_hide_without_rescaling_or_losing_data_and_copy_is_native(self):
        html = render_chart({"type":"line","title":"Results","labels":["=unsafe", "B"],"series":[
            {"name":"Plan","values":[10,20]}, {"name":"Actual","values":[9,25]}]})
        self.show_response(html)
        before = self.page.locator(".data-chart svg").get_attribute("viewBox")
        self.page.locator('[data-chart-toggle="1"]').uncheck()
        self.assertTrue(self.page.locator('g[data-chart-series="1"]').is_hidden())
        self.assertFalse(self.page.locator('g[data-chart-series="0"]').is_hidden())
        self.assertEqual(self.page.locator(".data-chart svg").get_attribute("viewBox"), before)
        self.page.locator(".chart-data summary").click()
        self.assertIn("Actual", self.page.locator(".chart-data").text_content())
        self.assertIn("25", self.page.locator(".chart-data").text_content())
        self.page.locator(".chart-copy-data").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='copy_text')")
        copied = self.page.evaluate("uiCalls.find(c=>c.name==='copy_text').args[0]")
        self.assertIn("'=unsafe,10,9", copied)
        self.page.evaluate("() => {uiState.activity='Updated chart';return refreshState();}")
        self.assertFalse(self.page.locator('[data-chart-toggle="1"]').is_checked())
        self.assertTrue(self.page.locator('g[data-chart-series="1"]').is_hidden())
