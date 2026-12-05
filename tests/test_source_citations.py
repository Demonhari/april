"""Real response annotation mapping, provenance presentation and URL boundaries."""
import json
import unittest

import httpx

from chat import append_web_sources, render, stream
from citations import annotate_response, annotate_text, annotation_range, source_receipt, source_url
from rich import render_block


def annotation(start, end, url="https://example.com/source", title="Example source"):
    return {"type": "url_citation", "start_index": start, "end_index": end, "url": url, "title": title}


def output(text, annotations):
    return [{"type": "message", "content": [{"type": "output_text", "text": text, "annotations": annotations}]}]


class CitationMappingTests(unittest.TestCase):
    def test_exact_claim_links_are_numbered_and_deduplicated(self):
        text = "First claim. Second claim."
        annotations = [annotation(0, 12), annotation(13, 27, "https://example.org/second"), annotation(0, 12)]
        state = {}
        value = annotate_response(text, output(text, annotations), state)
        self.assertIn('First claim. [1](<https://example.com/source>', value)
        # Out-of-bounds citations stay in the source list, never near a guess.
        self.assertNotIn('[2](', value)
        self.assertEqual(value.count('[1]('), 1)
        receipt = source_receipt(output(text, annotations), state)
        markup = render(value + receipt)
        self.assertIn('source-citation', markup)
        self.assertIn('data-source-number="2"', markup)
        self.assertIn('usable location', markup)
        self.assertIn('Response passage', markup)

    def test_markers_map_codepoint_and_utf16_positions_without_losing_prose(self):
        marker = "\ue200cite\ue202turn0search0\ue201"
        text = "😀 A useful fact. " + marker + " Next sentence."
        start, end = text.index(marker), text.index(marker) + len(marker)
        for first, last in ((start, end), (start + 1, end + 1)):
            value = annotate_response(text, output(text, [annotation(first, last)]))
            self.assertNotIn(marker, value)
            self.assertTrue(value.startswith("😀 A useful fact. [1]("))
            self.assertTrue(value.endswith(" Next sentence."))
        # The same marker with an explicitly inclusive final character is safe.
        value = annotate_response(text, output(text, [annotation(start, end - 1)]))
        self.assertNotIn(marker, value)

    def test_ambiguous_unicode_locations_invalid_indices_and_gateway_mismatch(self):
        text = "😀 Some fact is here."
        for ann in (annotation(3, 10), annotation(-1, 4), annotation(0, 99999), annotation(True, 2), annotation(4, 1)):
            self.assertIsNone(annotation_range(text, ann))
            self.assertEqual(annotate_response(text, output(text, [ann])), text)
        self.assertEqual(annotate_response("Other text", output("Expected text", [annotation(0, 8)])), "Other text")
        self.assertIn('"unlocated":true', source_receipt(output(text, [annotation(3, 10)])))
        self.assertEqual(annotation_range("മലയാളം", annotation(0, 6)), (0, 6))

    def test_markdown_code_is_preserved_and_links_are_outside_code(self):
        text = "Run `print(1)` now."
        value = annotate_response(text, output(text, [annotation(5, 10)]))
        self.assertIn('`print(1)` [1](', value)
        text = "```python\nprint(1)\n```\n"
        value = annotate_response(text, output(text, [annotation(10, 17)]))
        self.assertTrue(value.startswith(text))
        self.assertIn('\n\n [1](', value)
        text = "```python\nprint(1)"
        for end in (15, len(text)):
            self.assertEqual(annotate_response(text, output(text, [annotation(10, end)])), text)
        items = output(text, [annotation(10, len(text))])
        self.assertIn('response-sources', render(text + source_receipt(items)))

    def test_content_part_offsets_resolve_before_cross_part_markdown(self):
        parts = [{"type":"output_text","text":"```python\n","annotations":[]},
                 {"type":"output_text","text":"print(1)\n```\n","annotations":[annotation(0,8)]}]
        text = ''.join(part["text"] for part in parts)
        value = annotate_response(text, [{"type":"message","content":parts}])
        self.assertTrue(value.startswith(text))
        self.assertIn('\n\n [1](', value)

    def test_public_https_only_and_no_embedded_credentials(self):
        for url in ("javascript:alert(1)", "http://example.com", "https://127.0.0.1/a", "https://localhost/a",
                    "https://x.local/a", "https://user:password@example.com/a", "https://example.com:444/a",
                    "https://example.com/?access_token=secret", "https://example.com/?X-Amz-Signature=secret",
                    "https://example.com/?api_key=secret", "https://example.com/\\evil", "https://example.com/\n"):
            self.assertIsNone(source_url(url), url)
            self.assertEqual(source_receipt(output("Fact.", [annotation(0, 5, url)])), "")
        self.assertEqual(source_url("https://example.com/a?q=hello"), "https://example.com/a?q=hello")

    def test_source_receipt_does_not_treat_model_links_as_annotations(self):
        text = "[A claim](https://example.com/claim)"
        self.assertEqual(source_receipt(output(text, [])), "")
        parts = []
        append_web_sources([{"type": "web_search_call"}], parts.append)
        self.assertIn("no usable citation annotations", ''.join(parts))
        value = source_receipt(output("A fact.", [annotation(0, 7, title='</summary><script>alert(1)</script>')]))
        html = render(value)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_source_count_is_bounded_with_explicit_overflow(self):
        rows = [annotation(0, 5, "https://example.com/source/" + str(i)) for i in range(45)]
        value = source_receipt(output("Fact.", rows))
        self.assertIn("5 additional source links", value)
        self.assertEqual(render(value).count('data-source-number='), 40)


class SourceComponentTests(unittest.TestCase):
    def test_evidence_assessment_and_timeline_are_safe_data_only(self):
        value = render_block("april-evidence", json.dumps({"title": "Compare sources", "claims": [
            {"claim": "Release date", "status": "conflicting", "assessment": "Dates disagree.", "sources": [
                {"title": "Release notes", "url": "https://example.com/notes", "note": "Reports December 5."},
                {"title": "Help page", "url": "https://example.org/help", "note": "Reports December 6."}]},
            {"claim": "Other support", "status": "uncertain", "assessment": "No direct evidence."}]}))
        self.assertIn('data-evidence-status="conflicting"', value)
        self.assertIn('data-evidence-status="uncertain"', value)
        self.assertIn('evidence-filter', value)
        timeline = render_block("april-timeline", json.dumps({"title": "Events", "events": [
            {"when": "December 5", "title": "<script>", "detail": "Event.", "source": {"title": "Source", "url": "https://example.com/event"}}]}))
        self.assertIn('response-timeline', timeline)
        self.assertNotIn('<script>', timeline)

    def test_missing_source_conflicts_scripts_and_unknown_fields_are_rejected(self):
        for claim in ({"claim":"A","status":"supported"}, {"claim":"A","status":"conflicting","sources":[{"title":"One","url":"https://example.com"}]},
                      {"claim":"A","status":"verified","sources":[]}, {"claim":"A","status":"uncertain","onclick":"bad"},
                      {"claim":"A","status":"supported","sources":[{"title":"Bad","url":"javascript:bad"}]}):
            self.assertIsNone(render_block("april-evidence", json.dumps({"claims":[claim]})))
        self.assertIsNone(render_block("april-sources", json.dumps({"sources":[{"title":"One","url":[]}] })))
        self.assertIsNone(render_block("april-sources", json.dumps({"sources":[{"title":"One","url":"https://example.com"}]*2})))


class CitationStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_completed_suffix_replaced_once_and_source_cards_persist(self):
        class Account:
            async def access_token(self): return "test"
        message = "A first fact. Another fact."
        items = output(message, [annotation(0, 13)])
        events = [{"type":"response.output_text.delta","delta":message[:8]},
                  {"type":"response.output_text.delta","delta":message[8:]},
                  {"type":"response.output_item.done","item":items[0]},
                  {"type":"response.completed"}]
        transport = httpx.MockTransport(lambda _: httpx.Response(200, headers={"content-type":"text/event-stream"},
            text=''.join('data: ' + json.dumps(event) + '\n\n' for event in events)))
        pieces, replacements = [], []
        def replace(original, replacement):
            self.assertEqual(''.join(pieces), original)
            replacements.append((original, replacement))
            pieces[:] = [replacement]
            return True
        await stream(Account(), "model", [{"role":"user","content":"Search"}], pieces.append, transport,
                     {"web":True, "_replace_response":replace})
        self.assertEqual(len(replacements), 1)
        self.assertIn('A first fact. [1](', ''.join(pieces))
        self.assertIn('april-sources', ''.join(pieces))
        self.assertIn('source-citation', render(''.join(pieces)))


if __name__ == "__main__":
    unittest.main()
