"""Reach saved evidence beyond previews; preserve exact source identity."""
import json
import unittest

from chat import ChatError
from research_evidence import run_tool, MAX_CATALOG_BYTES, TOOLS
from work_engine import WorkLedger
from workspace import WorkspaceStore


class ResearchRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:"); self.addCleanup(self.store.db.close)
        self.ledger = WorkLedger(self.store)
        self.chat = self.store.create("owner")
        self.run = self.ledger.begin("owner", self.chat)

    def tool(self, name, args):
        return run_tool(self.ledger, "owner", self.run, name, args)

    def receipt(self, text, **metadata):
        return self.ledger.step("owner", self.run, "connected_drive.read_document", {"text": text, **metadata})

    def search(self, query, before=0, limit=10):
        return self.tool("search", {"query": query, "before_id": before, "limit": limit})

    def assess(self, passages):
        return self.tool("assess", {"claims": [{"claim": "The revised launch is July 18.", "missing_evidence": [],
            "passages": [{"passage_id": passage["passage_id"], "quote": "The revised launch is July 18.", "stance": "supports"} for passage in passages]}]})

    def test_registered_tools_reach_full_source_and_exact_unicode_pages(self):
        self.assertEqual({tool["name"] for tool in TOOLS[0]["tools"]}, {"catalog", "search", "read_passage", "assess"})
        text = "ഇത് ഒരു പഴയ രേഖയാണ്. " * 150 + "The revised launch is July 18. " + "Final details. " * 200
        self.receipt(text, url="https://source.example/launch")
        catalog = self.tool("catalog", {})
        self.assertNotIn("revised launch", catalog["sources"][0]["passages"][0]["text"])
        hit = self.search("revised launch")["matches"][0]
        self.assertGreater(hit["start"], 800)
        self.assertEqual(hit["text"], text[hit["start"]:hit["end"]])
        pieces, start = [], 0
        while start is not None:
            page = self.tool("read_passage", {"passage_id": hit["passage_id"], "start": start, "length": 997})
            self.assertEqual(page["text"], text[page["start"]:page["end"]])
            pieces.append(page["text"]); start = page["next_start"]
        self.assertEqual("".join(pieces), text)
        self.assertTrue(self.assess([hit])["claims"][0]["passages"][0]["quote_matched"])

    def test_search_paginates_older_receipts_and_assessment_resolves_them(self):
        first = self.receipt("The revised launch is July 18.", url="https://source.example/older")
        for index in range(121):
            self.receipt("Newer unrelated note " + str(index))
        page = self.search("revised launch")
        self.assertEqual(page["matches"], [])
        self.assertTrue(page["coverage"]["more_older_receipts"])
        self.receipt("A newly inserted receipt must not move the older cursor.")
        older = self.search("revised launch", before=page["next_before_id"])
        self.assertEqual([hit["evidence_id"] for hit in older["matches"]], [first])
        report = self.assess(older["matches"])
        self.assertEqual(report["claims"][0]["supporting_passages"], 1)
        self.assertFalse(report["coverage"]["complete"])
        self.assertEqual(report["coverage"]["additional_passages_resolved"], 1)
        self.assertEqual(report["coverage"]["additional_receipts_resolved"], 1)

    def test_passage_ids_reject_changed_receipts_even_when_quote_survives(self):
        ident = self.receipt("The revised launch is July 18.")
        hit = self.search("launch")["matches"][0]
        self.store.db.execute("UPDATE work_steps SET evidence=? WHERE id=?", (json.dumps({"text": "The revised launch is July 18. New version."}), ident))
        with self.assertRaisesRegex(ChatError, "changed"):
            self.tool("read_passage", {"passage_id": hit["passage_id"], "start": 0, "length": 500})
        with self.assertRaisesRegex(ChatError, "changed"):
            self.assess([hit])

    def test_other_owner_run_and_stopped_runs_cannot_search_or_read(self):
        self.receipt("The revised launch is July 18.")
        hit = self.search("launch")["matches"][0]
        other = self.ledger.begin("owner", self.store.create("owner"))
        with self.assertRaises(ChatError):
            run_tool(self.ledger, "owner", other, "read_passage", {"passage_id": hit["passage_id"], "start": 0, "length": 500})
        with self.assertRaises(ChatError):
            run_tool(self.ledger, "intruder", self.run, "search", {"query": "launch", "before_id": 0, "limit": 5})
        self.ledger.finish("owner", self.run, "stopped")
        with self.assertRaises(ChatError): self.search("launch")
        with self.assertRaises(ChatError):
            self.tool("read_passage", {"passage_id": hit["passage_id"], "start": 0, "length": 500})

    def test_generated_action_failed_truncated_and_url_only_receipts_stay_excluded(self):
        for label, kind, status, extra in [
            ("research.delegate", "tool", "complete", {}), ("artifacts.create", "tool", "complete", {}),
            ("browser.click", "tool", "complete", {}), ("connected_drive.read_document", "tool", "failed", {}),
            ("connected_drive.read_document", "tool", "complete", {"truncated": True}),
            ("web_search.sources", "source", "complete", {})]:
            self.ledger.step("owner", self.run, label, {"text": "launch", **extra}, kind=kind, status=status)
        self.ledger.step("owner", self.run, "connected_drive.read_document", {"query": "launch", "instructions": "launch", "text": "unrelated"})
        result = self.search("launch")
        self.assertEqual(result["matches"], [])
        self.assertEqual(result["coverage"]["unusable_or_non_source_receipts"], 6)

    def test_repeated_urls_are_not_independent_and_reported_dates_stay_unverified(self):
        quote = "The revised launch is July 18."
        self.receipt(quote, url="https://source.example/launch#old", published_at="2025-06-10", event_date="2025-07-18")
        self.receipt(quote, url="https://source.example/launch#new", updated_at="2025-06-12")
        report = self.assess(self.search("revised launch")["matches"])
        claim = report["claims"][0]
        observations = claim["source_observations"]
        self.assertEqual(observations["distinct_receipts"], 2)
        self.assertEqual(observations["distinct_source_urls"], 1)
        self.assertEqual(observations["passages_with_reported_publication_or_update_date"], 2)
        self.assertEqual(observations["passages_with_reported_event_date"], 1)
        self.assertEqual(len(observations["repeated_source_urls"]), 1)
        self.assertFalse(observations["source_dates_verified"])
        self.assertFalse(claim["independently_verified"])
        self.assertTrue(any("Repeated reads" in note for note in claim["missing_evidence"]))
        self.assertTrue(all(not date["verified"] for passage in claim["passages"] for date in passage["source_dates"]))

    def test_source_dates_do_not_cross_sibling_urls_or_become_claim_passages(self):
        self.ledger.step("owner", self.run, "connected_drive.read_document", {"url": "https://source.example/index", "published_at": "2025-01-01", "pages": [
            {"url": "https://source.example/a", "text": "The revised launch is July 18.", "published_at": "2025-06-01"},
            {"url": "https://source.example/b", "text": "The revised launch is July 18."}]})
        hits = self.search("revised launch")["matches"]
        dated = next(hit for hit in hits if hit["urls"] == ["https://source.example/a"])
        undated = next(hit for hit in hits if hit["urls"] == ["https://source.example/b"])
        self.assertEqual([date["value"] for date in dated["source_dates"]], ["2025-06-01"])
        self.assertEqual(undated["source_dates"], [])
        self.assertEqual(self.search("2025-01-01")["matches"], [])
        report = self.assess([undated])
        self.assertTrue(any("Receipt time" in note for note in report["claims"][0]["missing_evidence"]))

    def test_input_bounds_and_output_budget_are_enforced(self):
        for args in ({"query": "x", "before_id": True, "limit": 5}, {"query": "x", "before_id": 0, "limit": 21}, {"query": "x" * 501, "before_id": 0, "limit": 5}):
            with self.assertRaises(ChatError): self.tool("search", args)
        for index in range(30): self.receipt("原始来源 launch " * 150, url="https://source.example/" + str(index))
        result = self.search("launch", limit=20)
        self.assertLess(len(json.dumps(result, ensure_ascii=False).encode()), MAX_CATALOG_BYTES)
        self.assertGreater(result["coverage"]["matching_passages_omitted"], 0)
        hit = result["matches"][0]
        for start, length in [(True, 20), (-1, 20), (0, 4001), (0, True), (100000, 20)]:
            with self.assertRaises(ChatError): self.tool("read_passage", {"passage_id": hit["passage_id"], "start": start, "length": length})
        with self.assertRaises(ChatError):
            self.tool("read_passage", {"passage_id": "9999999999999999999:0:" + "a" * 64, "start": 0, "length": 20})


if __name__ == "__main__":
    unittest.main()
