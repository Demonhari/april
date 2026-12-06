"""Offline boundaries for optional retrieval and explicit memory reconciliation."""
import time
import unittest
from unittest.mock import patch

from chat import ChatError
from knowledge_retrieval import retrieve_passages
from memory_selection import rank_memories
from semantic_recall import score_candidates
from workspace import WorkspaceStore


def memory_row(ident, content, **extra):
    return {"id": ident, "memory_key": "working device", "content": content, "state": "active",
            "scope_project": "", "expires_at": None, "pinned": False, "updated": 1,
            "revision": 1, **extra}


class HybridMemoryTests(unittest.TestCase):
    def test_paraphrase_is_retrieved_only_with_explicit_local_embedding_selection(self):
        rows = [memory_row("device", "I develop on a workstation"),
                memory_row("travel", "Holiday plans include Iceland", memory_key="holiday")]
        query = "Which computer should compile this?"
        def embed(text):
            return [1, 0] if text == query or "workstation" in text else [0, 1]
        self.assertFalse(rank_memories(rows, query)["records"])
        result = rank_memories(rows, query, semantic=True, embedder=embed)
        self.assertEqual([row["id"] for row in result["records"]], ["device"])
        self.assertIn("semantic", result["method"])
        self.assertIn("Similar meaning", result["records"][0]["reasons"][0])
        self.assertFalse(result["records"][0]["provenance"]["verified_fact"])
        self.assertEqual(result["coverage"]["semantic_examined"], 2)

    def test_expired_other_project_and_conflicting_text_never_reach_embedder(self):
        rows = [memory_row("ok", "Visible workstation", scope_project="Build"),
                memory_row("expired", "PRIVATE expired", expires_at=2),
                memory_row("other", "PRIVATE other project", scope_project="Trip"),
                memory_row("a", "PRIVATE conflict one", memory_key="conflict"),
                memory_row("b", "PRIVATE conflict two", memory_key="conflict")]
        seen = []
        def embed(text):
            seen.append(text)
            return [1, 0]
        result = rank_memories(rows, "computer", "Build", 3, semantic=True, embedder=embed)
        self.assertEqual([row["id"] for row in result["records"]], ["ok"])
        self.assertNotIn("PRIVATE", " ".join(seen))
        self.assertEqual(result["omitted"]["conflicting"], 2)

    def test_multilingual_lexical_concepts_and_explicit_fallback_are_visible(self):
        rows = [memory_row("budget", "Our budget is 800 pounds", memory_key="project budget")]
        with patch("semantic_recall._system_embedder", return_value=(None, "No installed language embedding.")):
            result = rank_memories(rows, "പ്രോജക്റ്റ് ബജറ്റ് എത്രയാണ്?", semantic=True)
        self.assertEqual(result["selected"], 1)
        self.assertEqual(result["retrieval"]["mode"], "keyword")
        self.assertIn("lexical fallback", result["method"])
        self.assertIn("No installed", result["retrieval"]["reason"])
        self.assertIn("budget", result["records"][0]["matched_terms"])

    def test_embedding_failure_invalid_vectors_and_no_similarities_preserve_lexical_mode(self):
        for embed in (lambda text: None, lambda text: [float("nan")], lambda text: [0, 0]):
            value = score_candidates("query", ["candidate"], enabled=True, embedder=embed)
            self.assertEqual(value["mode"], "keyword")
            self.assertFalse(value["scores"])
        def fail(text):
            raise RuntimeError("PRIVATE provider error")
        value = score_candidates("query", ["candidate"], enabled=True, embedder=fail)
        self.assertNotIn("PRIVATE", str(value))
        chunks = [{"file_id": "f", "ordinal": 1, "start": 0, "end": 20,
                   "text": "budget is 800 pounds", "name": "budget", "location": "line 1"}]
        value = retrieve_passages("budget", chunks, semantic=True,
                                  embedder=lambda text: [1, 0] if text == "budget" else [0, 1])
        self.assertEqual(value["method"], "keyword")
        self.assertEqual(len(value["matches"]), 1)
        self.assertIn("threshold", value["semantic_reason"])

    def test_local_embedding_and_output_budgets_are_reported_and_enforced(self):
        rows = [memory_row(str(i), "device " + str(i), memory_key="device " + str(i), updated=i) for i in range(200)]
        result = rank_memories(rows, "device", semantic=True, embedder=lambda text: [1, 0])
        self.assertEqual(result["retrieval"]["examined"], 160)
        self.assertTrue(result["retrieval"]["truncated"])
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(result["selected"], 24)
        self.assertLessEqual(result["budget"]["characters_used"], 9000)
        for limit in (0, -1, True):
            with self.assertRaises(ValueError): retrieve_passages("query", [], limit=limit)


class ReviewedMemoryTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)
        self.store.save_project("owner", "Build", "")
        self.store.save_project("owner", "Trip", "")

    def save(self, key, text, **policy):
        return self.store.memory_save("owner", key, text,
            policy={"scope_project": "", "expires_at": None, "pinned": False, **policy})

    def expected(self, *ids):
        records = {row["id"]: row for row in self.store.memory_list("owner")}
        return [{"id": ident, "revision": records[ident]["revision"]} for ident in ids]

    def test_owner_can_combine_paraphrases_with_exact_final_wording_and_preserved_sources(self):
        first = self.save("working computer", "I build on an Intel MacBook")
        second = self.save("build device", "My development laptop runs macOS", pinned=True)
        expected = self.expected(first, second)
        result = self.store.memory_reconcile("owner", expected, "build device", "I build on an Intel MacBook running macOS", "fact")
        self.assertEqual(result["kept"], first)
        self.assertEqual(result["sources_preserved"], 2)
        self.assertTrue(result["result"]["pinned"])
        records = {row["id"]: row for row in self.store.memory_list("owner")}
        self.assertEqual(records[first]["content"], "I build on an Intel MacBook running macOS")
        self.assertEqual(records[second]["state"], "superseded")
        history = self.store.memory_reconciliation_history("owner")
        self.assertEqual({row["content"] for row in history[0]["sources"]},
                         {"I build on an Intel MacBook", "My development laptop runs macOS"})
        self.assertEqual(self.store.memory_reconciliation_history("other"), [])
        with self.assertRaisesRegex(ChatError, "changed"):
            self.store.memory_reconcile("owner", expected, "build device", "stale edit")

    def test_latest_explicit_correction_requires_review_and_then_supersedes_old_preference(self):
        old = self.save("response language", "I prefer Tamil replies")
        self.store.save_settings("owner", {**self.store.settings("owner"), "auto_memory": True})
        chat = self.store.create("owner")
        quote = "ഇനി തമിഴിലല്ല, മലയാളത്തിൽ തന്നെ മറുപടി പറയണം."
        assistant, _, _ = self.store.begin_turn("owner", chat, quote)
        self.store.save("owner", chat, assistant, "Understood.", "complete")
        pending = next(row for row in self.store.memory_list("owner") if row["state"] == "suggested")
        self.assertIn("Tamil replies", self.store.memory_context("owner", "language"))
        self.assertTrue(self.store.memory_review_groups("owner"))
        self.store.memory_reconcile("owner", self.expected(pending["id"], old), "response language", quote, "preference", "corrects")
        result = self.store.memory_context_details("owner", "language")
        self.assertIn(quote, result["text"])
        self.assertNotIn("Tamil replies", result["text"])
        self.assertEqual(result["records"][0]["provenance"]["original_quote"], quote)
        self.assertEqual(self.store.memory_reconciliation_history("owner")[0]["kind"], "corrects")

    def test_other_owner_scope_expiration_and_unselected_conflict_block_the_entire_change(self):
        first = self.save("first", "Initial statement")
        second = self.save("second", "A related statement")
        expected = self.expected(first, second)
        with self.assertRaises(ChatError): self.store.memory_reconcile("other", expected, "first", "replacement")
        scoped = self.save("scoped", "Project statement", scope_project="Build")
        with self.assertRaisesRegex(ChatError, "same project"):
            self.store.memory_reconcile("owner", self.expected(first, scoped), "first", "replacement")
        self.save("final key", "Unselected current statement")
        with self.assertRaisesRegex(ChatError, "Include it"):
            self.store.memory_reconcile("owner", expected, "final key", "replacement")
        expires = time.time() + 100
        expiring = self.save("expiring", "Expires soon", expires_at=expires)
        with patch("memory.time.time", return_value=expires + 1):
            with self.assertRaisesRegex(ChatError, "Expired"):
                self.store.memory_reconcile("owner", self.expected(first, expiring), "first", "replacement")
        self.assertEqual(next(row for row in self.store.memory_list("owner") if row["id"] == first)["revision"], 1)
        self.assertEqual(self.store.memory_reconciliation_history("owner"), [])

    def test_reconciliation_preserves_the_earliest_expiry_without_extending_it(self):
        expires = time.time() + 100
        first = self.save("first", "First wording")
        second = self.save("second", "Other wording", expires_at=expires)
        result = self.store.memory_reconcile("owner", self.expected(first, second), "combined", "Combined wording")
        self.assertEqual(result["result"]["expires_at"], expires)

    def test_relationships_require_explicit_evidence_and_never_expand_unrelated_recall(self):
        first = self.save("build environment", "Build uses Intel macOS")
        second = self.save("build budget", "Build budget is 800 pounds")
        third = self.save("travel", "Holiday in Iceland")
        with self.assertRaises(ChatError): self.store.memory_link("owner", self.expected(first, second), "related_to", "")
        with self.assertRaises(ChatError): self.store.memory_link("other", self.expected(first, second), "related_to", "Owner evidence")
        link = self.store.memory_link("owner", self.expected(first, second), "related_to", "Both requirements belong to my build plan")
        self.store.memory_link("owner", self.expected(first, third), "related_to", "I explicitly related these records")
        result = self.store.memory_context_details("owner", "build")
        self.assertEqual([row["id"] for row in result["relationships"]], [link])
        self.assertNotIn("Iceland", result["text"])
        self.assertIn("Owner-noted relationship", result["text"])
        self.assertEqual(self.store.memory_relationships("other"), [])

    def test_editing_or_expiring_a_linked_memory_invalidates_the_relationship(self):
        first = self.save("build environment", "Build uses Intel macOS")
        second = self.save("build budget", "Build budget is 800 pounds")
        expected = self.expected(first, second)
        link = self.store.memory_link("owner", expected, "depends_on", "The environment choice must fit the budget")
        self.store.memory_save("owner", "build budget", "Build budget is 900 pounds", ident=second, expected_revision=1)
        self.assertEqual(self.store.memory_relationships("owner")[0]["state"], "needs_review")
        self.assertFalse(self.store.memory_context_details("owner", "build")["relationships"])
        with self.assertRaisesRegex(ChatError, "changed"):
            self.store.memory_link("owner", expected, "depends_on", "Stale evidence")
        self.store.memory_link("owner", self.expected(first, second), "depends_on", "Reviewed after the budget changed")
        with self.assertRaisesRegex(ChatError, "changed"):
            self.store.memory_unlink("owner", link, 1)
        self.assertTrue(self.store.memory_unlink("owner", link, 2))


class MemoryBridgeBoundaryTests(unittest.TestCase):
    from tests.test_capability_integration import CapabilityIntegrationTests as _Harness
    setUp = _Harness.setUp
    tearDown = _Harness.tearDown

    def test_temporary_preview_and_cross_account_reconciliation_do_not_read_persistent_memory(self):
        store = self.bridge.store
        first = store.memory_save("owner", "device", "PRIVATE Intel device")
        second = store.memory_save("owner", "other", "PRIVATE build detail")
        temporary = self.bridge.new_chat(True)["value"]
        preview = self.bridge.preview_memory_context(temporary, "Intel build")["value"]
        self.assertEqual(preview["text"], "")
        self.assertEqual(preview["coverage"]["stored"], 0)
        self.bridge.owner = "another"
        result = self.bridge.reconcile_memories([{"id": first, "revision": 1}, {"id": second, "revision": 1}], "merged", "Malicious replacement")
        self.assertIn("error", result)
        self.assertEqual(self.bridge.memory_state()["value"]["records"], [])


if __name__ == "__main__":
    unittest.main()
