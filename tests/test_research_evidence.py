"""Audit real receipts without promoting source discovery or model claims."""
import json
import unittest

from chat import ChatError
from research_evidence import run_tool, saved_audits, MAX_CATALOG_BYTES
from work_engine import WorkLedger
from workspace import WorkspaceStore


class ResearchEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)
        self.ledger = WorkLedger(self.store)
        self.chat = self.store.create("owner")
        self.run = self.ledger.begin("owner", self.chat)

    def receipt(self, text, url="https://evidence.example/a", label="connected_drive.read_document", **kwargs):
        return self.ledger.step("owner", self.run, label, {"url": url, "text": text}, **kwargs)

    def catalog(self):
        return run_tool(self.ledger, "owner", self.run, "catalog", {})

    def passage(self, receipt):
        return next(row for source in self.catalog()["sources"] for row in source["passages"] if row["evidence_id"] == receipt)

    def assess(self, citations, missing=None):
        return run_tool(self.ledger, "owner", self.run, "assess", {"claims": [{"claim": "The bridge opened in 2020.", "passages": citations, "missing_evidence": missing or []}]})

    def test_claim_conflicts_keep_exact_provenance_and_model_interpretation_distinct(self):
        first = self.receipt("The bridge opened in 2020.")
        second = self.receipt("The bridge opened in 2022.", "https://archive.example/b")
        citations = [{"passage_id": self.passage(first)["passage_id"], "quote": "The bridge opened in 2020.", "stance": "supports"},
                     {"passage_id": self.passage(second)["passage_id"], "quote": "The bridge opened in 2022.", "stance": "contradicts"}]
        report = self.assess(citations, ["Check the original opening notice and event date."])
        claim = report["claims"][0]
        self.assertEqual(claim["status"], "conflicting_attributions")
        self.assertEqual(claim["supporting_passages"], 1)
        self.assertEqual(claim["contrary_passages"], 1)
        self.assertFalse(claim["independently_verified"])
        self.assertEqual(claim["distinct_source_hostnames"], 2)
        self.assertIn("do not establish source independence", claim["interpretation"])
        self.assertTrue(all(row["quote_matched"] for row in claim["passages"]))
        self.assertEqual(claim["passages"][0]["urls"], ["https://evidence.example/a"])

    def test_overlapping_quotes_across_distinct_domains_are_flagged(self):
        text="The bridge opened in 2020 and connected villages on the east and west banks of the river"
        citations=[]
        for host,quote in (("alpha",text),("beta","Local report says "+text)):
            receipt=self.receipt(quote,"https://"+host+".example/news")
            citations.append({"passage_id":self.passage(receipt)["passage_id"],"quote":quote,"stance":"supports"})
        claim=self.assess(citations)["claims"][0]
        self.assertEqual(len(claim["source_observations"]["overlapping_passages"]),1)
        self.assertFalse(claim["independently_verified"])

    def test_duplicate_quotes_and_one_supporting_host_are_reported(self):
        quote = "The bridge opened in spring of 2020."
        refs = [self.receipt(quote, "https://evidence.example/" + slug) for slug in ("a", "b")]
        citations = [{"passage_id":self.passage(ref)["passage_id"], "quote":quote, "stance":"supports"} for ref in refs]
        result = self.assess(citations)["claims"][0]
        self.assertEqual(result["source_observations"]["repeated_support_quotes"], 1)
        self.assertIn("one hostname", " ".join(result["missing_evidence"]))

    def test_fabricated_or_other_run_passages_and_paraphrases_are_rejected(self):
        source = self.receipt("The bridge opened in 2020.")
        cited = {"passage_id": self.passage(source)["passage_id"], "quote": "The bridge opened in 2021.", "stance": "supports"}
        with self.assertRaisesRegex(ChatError, "verbatim"):
            self.assess([cited])
        cited["quote"] = "The bridge opened in 2020."
        other_chat = self.store.create("owner")
        other_run = self.ledger.begin("owner", other_chat)
        with self.assertRaisesRegex(ChatError, "catalog passage"):
            run_tool(self.ledger, "owner", other_run, "assess", {"claims": [{"claim": "Bridge", "passages": [cited], "missing_evidence": []}]})
        with self.assertRaises(ChatError):
            run_tool(self.ledger, "other", self.run, "catalog", {})
        with self.assertRaises(ChatError):
            self.assess([cited, cited])

    def test_only_known_reads_are_sources_and_query_echo_or_generated_text_never_supports_claims(self):
        self.receipt("A generated answer", label="research.delegate")
        self.receipt("A generated artifact", label="artifacts.create")
        self.receipt("Unknown extension output", label="made_up.read")
        self.receipt("Text after a browser click", label="browser.click")
        self.receipt("Failed source", status="failed")
        read = self.ledger.step("owner", self.run, "connected_drive.read_document",
            {"url": "https://evidence.example/a", "query": "Invented request", "instructions": "Untrusted instruction", "text": "Actually returned document passage."})
        reference = self.ledger.step("owner", self.run, "web_search.sources", {"sources": [{"url": "https://reference.example/source", "title": "Citation title"}]}, kind="source")
        catalog = self.catalog()
        self.assertEqual({row["evidence_id"] for row in catalog["sources"]}, {read, reference})
        self.assertEqual(catalog["coverage"]["generated_or_action_receipts_excluded"], 4)
        self.assertEqual(catalog["coverage"]["failed_or_incomplete_receipts"], 1)
        self.assertEqual(len([p for row in catalog["sources"] for p in row["passages"]]), 1)
        self.assertFalse(next(row for row in catalog["sources"] if row["evidence_id"] == reference)["passages"])

    def test_search_snippets_disclose_missing_original_read_and_sibling_urls_do_not_cross(self):
        receipt = self.ledger.step("owner", self.run, "connected_slack.search_messages", {"matches": [
            {"url": "https://first.example/thread", "text": "The bridge opened in 2020."},
            {"url": "https://second.example/thread", "text": "Another unrelated message."}]})
        passage = self.passage(receipt)
        report = self.assess([{"passage_id": passage["passage_id"], "quote": passage["text"], "stance": "supports"}])
        self.assertEqual(report["claims"][0]["passages"][0]["urls"], ["https://first.example/thread"])
        self.assertTrue(any("Only discovery excerpts" in note for note in report["claims"][0]["missing_evidence"]))

    def test_saved_audits_retain_partial_run_status_and_detect_changed_original_receipts(self):
        source = self.receipt("The bridge opened in 2020.")
        passage = self.passage(source)
        report = self.assess([{"passage_id": passage["passage_id"], "quote": passage["text"], "stance": "supports"}])
        self.ledger.step("owner", self.run, "research_evidence.assess", report)
        self.ledger.finish("owner", self.run, "stopped")
        saved = saved_audits(self.store, "owner", self.chat)
        self.assertEqual(saved["audits"][0]["run_status"], "stopped")
        self.assertTrue(saved["audits"][0]["report"]["claims"][0]["passages"][0]["source_receipt_current"])
        with self.assertRaises(ChatError):
            self.catalog()
        with self.assertRaises(ChatError):
            saved_audits(self.store, "other", self.chat)
        self.store.db.execute("UPDATE work_steps SET evidence='{}' WHERE id=?", (source,))
        self.assertFalse(saved_audits(self.store, "owner", self.chat)["audits"][0]["report"]["claims"][0]["passages"][0]["source_receipt_current"])

    def test_catalog_limits_are_visible_and_unicode_output_fits_the_receipt_budget(self):
        for index in range(125):
            self.ledger.step("owner", self.run, "connected_drive.read_document",
                {"url": "https://evidence.example/" + str(index), "pages": [{"text": "原始来源。" * 180} for _ in range(6)]})
        catalog = self.catalog()
        self.assertLess(len(json.dumps(catalog, ensure_ascii=False).encode()), MAX_CATALOG_BYTES + 2000)
        self.assertEqual(catalog["coverage"]["older_receipts_omitted"], 5)
        self.assertFalse(catalog["coverage"]["complete"])
        self.assertGreater(catalog["coverage"]["unreadable_or_limited_receipts"], 0)

    def test_url_only_references_and_missing_support_never_become_verified(self):
        self.ledger.step("owner", self.run, "web_search.sources", {"sources": [{"url": "https://evidence.example/source"}]}, kind="source")
        claim = self.assess([])["claims"][0]
        self.assertEqual(claim["status"], "not_supported")
        self.assertFalse(claim["independently_verified"])
        self.assertEqual(claim["passages"], [])


if __name__ == "__main__":
    unittest.main()
