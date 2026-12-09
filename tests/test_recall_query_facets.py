"""Current-turn semantic relevance stays bounded, exact and model-scoped."""
import sqlite3
import sys
import types
import unittest
from unittest.mock import patch

from conversation_context import retrieval_query
from recall_queries import query_facets, model_query
from recall_index import initialize, extend_index, indexed_matches
from semantic_recall import score_candidates, rerank_recall, _system_embedder


class RecallQueryFacetTests(unittest.TestCase):
    @staticmethod
    def embed(text):
        return [1., 0., 0.] if "accessibility" in text else [0., 1., 0.] if "calendar" in text else [0., 0., 1.]

    def test_latest_steering_and_opening_goal_have_exact_bounded_spans(self):
        goal = "Build the calendar integration. " + "Background requirements. " * 160
        latest = "Use only accessibility-approved components instead."
        context = retrieval_query(latest, [{"id": 1, "role": "user", "status": "complete", "body": goal}])
        query = context["query"]
        self.assertGreater(len(query), 1200)
        self.assertNotIn("accessibility", query[:1200])
        samples, coverage = query_facets(query)
        self.assertEqual(samples[0], latest)
        self.assertTrue(any("calendar" in sample for sample in samples))
        self.assertLessEqual(len(samples), 4)
        self.assertTrue(all(len(sample) <= 1200 for sample in samples))
        for sample, span in zip(samples, coverage["facets"]):
            self.assertEqual(sample, query[span["start"]:span["end"]])
        self.assertLessEqual(coverage["covered_chars"], coverage["source_chars"])
        self.assertFalse(context["grants_changed"])

    def test_memory_similarity_and_history_ranking_find_latest_only_concepts(self):
        query = "calendar background " * 180 + "\nUse only accessibility review."
        candidates = ["accessibility checklist", "unrelated weather"]
        scores = score_candidates(query, candidates, embedder=self.embed)
        self.assertIn(0, scores["scores"])
        self.assertNotIn(1, scores["scores"])
        self.assertTrue(scores["query_coverage"]["latest_usable"])
        history = [{"title": "Design review", "body": candidates[0]}]
        result = rerank_recall(query, history, [], embedder=self.embed)
        self.assertEqual(result["mode"], "semantic")
        self.assertEqual(result["matches"], [("Design review", candidates[0])])
        self.assertGreater(result["query_coverage"]["usable_facets"], 1)

    def test_indexed_recall_uses_latest_facet_and_stays_read_only_scoped(self):
        db = sqlite3.connect(":memory:"); self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""CREATE TABLE chats(id TEXT PRIMARY KEY,owner TEXT,project TEXT,title TEXT,archived INTEGER DEFAULT 0);
            CREATE TABLE messages(id INTEGER PRIMARY KEY,chat_id TEXT,role TEXT,body TEXT,status TEXT);
            INSERT INTO chats VALUES('current','owner','project','Current',0);
            INSERT INTO chats VALUES('old','owner','project','Design',0);
            INSERT INTO chats VALUES('private','other','project','Private',0);
            INSERT INTO messages VALUES(1,'old','user','accessibility checklist','complete');
            INSERT INTO messages VALUES(2,'private','user','accessibility private fact','complete');""")
        initialize(db)
        extend_index(db, "owner", "project", "current", "calendar", embedder=self.embed, model_key="test-v1")
        before = db.total_changes
        result = indexed_matches(db, "owner", "project", "current", "calendar " * 400 + "\nOnly accessibility", embedder=self.embed, model_key="test-v1")
        self.assertEqual(db.total_changes, before)
        self.assertEqual([hit["message_id"] for hit in result["hits"]], [1])
        self.assertTrue(result["query_coverage"]["latest_usable"])
        self.assertFalse(result["grants_changed"])

    def test_native_language_uses_latest_correction_and_never_compares_spaces(self):
        correction = "ഇനി മലയാളത്തിൽ മാത്രം മറുപടി പറയണം."
        query = "English calendar task. " * 100 + "\n" + correction
        class Recognizer:
            @staticmethod
            def dominantLanguageForString_(text):
                return "ml" if "മലയാള" in text else "en"
        class Model:
            def vectorForString_(self, _): return [1., 0.]
            def revision(self): return 1
            def dimension(self): return 2
        requested = []
        def installed(language):
            requested.append(language)
            return Model()
        framework = types.SimpleNamespace(NLLanguageRecognizer=Recognizer,
            NLEmbedding=types.SimpleNamespace(sentenceEmbeddingForLanguage_=installed))
        with patch("semantic_recall.sys.platform", "darwin"), patch.dict(sys.modules, {"NaturalLanguage": framework}):
            embed, _ = _system_embedder(query)
            self.assertEqual(model_query(query), correction)
            self.assertEqual(requested, ["ml"])
            self.assertIsNone(embed("English same numbers from a different language model"))
            result = score_candidates(query, ["മലയാളം മുൻഗണന", "English calendar"], embedder=embed)
        self.assertEqual(list(result["scores"]), [0])
        self.assertFalse(result["cross_language"])
        self.assertLess(result["query_coverage"]["usable_facets"], len(result["query_coverage"]["facets"]))

    def test_sampled_coverage_and_unavailable_latest_facet_are_honest(self):
        query = "start " * 5000 + "\nമലയാളം തിരുത്തൽ"
        _, coverage = query_facets(query)
        self.assertTrue(coverage["sampled"])
        self.assertLessEqual(coverage["covered_chars"], 4800)
        result = score_candidates(query, ["start result"], embedder=lambda text: None if "മലയാള" in text else [1., 0.])
        self.assertEqual(result["mode"], "semantic")
        self.assertFalse(result["query_coverage"]["latest_usable"])
        self.assertFalse(result["query_coverage"]["cross_language_assumed"])
        short, short_coverage = query_facets("short request")
        self.assertEqual(short, ["short request"])
        self.assertFalse(short_coverage["sampled"])


if __name__ == "__main__":
    unittest.main()
