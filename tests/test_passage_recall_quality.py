"""Passage-cache lifecycle, source coordinates and current-task continuity."""
import sqlite3
import sys
import types
import unittest
from unittest.mock import patch

from conversation_context import is_contextual_followup, retrieval_query
from recall_index import initialize, extend_index, indexed_matches, passage_spans, clear_owner, merge_matches
from semantic_recall import _system_embedder, cosine, score_candidates


class PassageRecallTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
            CREATE TABLE chats(id TEXT PRIMARY KEY,owner TEXT,project TEXT,title TEXT,archived INTEGER DEFAULT 0);
            CREATE TABLE messages(id INTEGER PRIMARY KEY,chat_id TEXT REFERENCES chats(id) ON DELETE CASCADE,
                role TEXT,body TEXT,status TEXT);
            INSERT INTO chats VALUES('source','owner','project','Source',0);
            INSERT INTO chats VALUES('current','owner','project','Current',0);
            INSERT INTO chats VALUES('private','other','project','Private',0);
            INSERT INTO chats VALUES('elsewhere','owner','other-project','Elsewhere',0);
        """)
        initialize(self.db)

    @staticmethod
    def embed(text):
        return [1., 0.] if "orchard" in text else [0., 1.]

    def insert(self, text, ident=1, chat="source", role="user", status="complete"):
        self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?)", (ident, chat, role, text, status))

    def extend(self, **kwargs):
        return extend_index(self.db, "owner", "project", "current", "orchard", embedder=self.embed,
                            model_key="en:revision-1:dimension-2", **kwargs)

    def matches(self, **kwargs):
        return indexed_matches(self.db, "owner", "project", "current", "orchard", embedder=self.embed,
                               model_key="en:revision-1:dimension-2", **kwargs)

    def test_tail_is_indexed_early_with_exact_unicode_source_coordinates(self):
        body = "ഇതൊരു പഴയ വിശദീകരണം. " * 500 + "The orchard launch date is June 14."
        self.insert(body)
        self.assertEqual(self.extend(budget=2), 2)
        before = self.db.total_changes
        result = self.matches()
        self.assertEqual(self.db.total_changes, before)
        self.assertEqual(len(result["hits"]), 1)
        hit = result["hits"][0]
        self.assertGreater(hit["start"], 900)
        self.assertEqual(hit["end"], len(body))
        self.assertEqual(body[hit["start"]:hit["end"]], hit["passage"])
        self.assertIn("characters %d–%d" % (hit["start"] + 1, hit["end"]), result["matches"][0][0])
        self.assertEqual(result["eligible"], 8)
        self.assertEqual(result["indexed"], 2)
        self.assertEqual(result["eligible_messages"], 1)
        self.assertLess(result["sampled_characters"], result["source_characters"])
        self.assertEqual(result["sampled_messages"], 1)
        self.assertFalse(result["exhaustive"])
        self.assertFalse(result["grants_changed"])
        self.assertEqual(self.extend(), 6)
        self.assertEqual(self.extend(), 0)

    def test_continuous_short_coverage_and_explicit_long_sampling(self):
        for length in (1, 899, 900, 901, 2000, 6000):
            spans = passage_spans(length)
            covered = {index for start, end in spans for index in range(start, end)}
            self.assertEqual(len(covered), length)
            self.assertLessEqual(len(spans), 8)
        spans = passage_spans(200000)
        self.assertEqual(spans[0][0], 0)
        self.assertEqual(spans[-1][1], 200000)
        self.assertEqual(sum(end - start for start, end in spans), 7200)
        for length in (True, -1, 2.5):
            with self.assertRaises(ValueError):
                passage_spans(length)

    def test_whole_message_edit_and_every_scope_change_invalidates_passages(self):
        original = "first " * 1500 + " orchard"
        self.insert(original)
        self.extend()
        # Same-length edit outside the matching tail invalidates all passages.
        self.db.execute("UPDATE messages SET body=? WHERE id=1", ("OTHER " + original[6:],))
        self.assertEqual(self.db.execute("SELECT count(*) FROM recall_vectors").fetchone()[0], 0)
        for sql, reset in (
            ("UPDATE chats SET project='elsewhere' WHERE id='source'", "UPDATE chats SET project='project' WHERE id='source'"),
            ("UPDATE chats SET archived=1 WHERE id='source'", "UPDATE chats SET archived=0 WHERE id='source'"),
            ("UPDATE chats SET owner='other' WHERE id='source'", "UPDATE chats SET owner='owner' WHERE id='source'"),
            ("UPDATE messages SET status='stopped' WHERE id=1", "UPDATE messages SET status='complete' WHERE id=1"),
            ("UPDATE messages SET role='tool' WHERE id=1", "UPDATE messages SET role='user' WHERE id=1"),
        ):
            self.assertGreater(self.extend(), 0)
            self.db.execute(sql)
            self.assertEqual(self.matches()["hits"], [])
            self.assertEqual(self.db.execute("SELECT count(*) FROM recall_vectors").fetchone()[0], 0)
            self.db.execute(reset)
        self.extend()
        self.db.execute("DELETE FROM chats WHERE id='source'")
        self.assertEqual(self.db.execute("SELECT count(*) FROM recall_vectors").fetchone()[0], 0)

    def test_other_account_project_current_and_incomplete_history_never_enter_index(self):
        self.insert("orchard visible")
        self.insert("orchard private", 2, "private")
        self.insert("orchard elsewhere", 3, "elsewhere")
        self.insert("orchard current", 4, "current")
        self.insert("orchard incomplete", 5, status="streaming")
        self.insert("orchard tool", 6, role="tool")
        self.assertEqual(self.extend(), 1)
        self.assertEqual([hit["message_id"] for hit in self.matches()["hits"]], [1])
        extend_index(self.db, "other", "project", "none", "orchard", embedder=self.embed, model_key="test")
        clear_owner(self.db, "owner")
        self.assertEqual([row[0] for row in self.db.execute("SELECT owner FROM recall_vectors")], ["other"])

    def test_hash_corruption_and_model_revision_dimension_mismatch_fail_closed(self):
        self.insert("orchard")
        self.extend()
        changed = indexed_matches(self.db, "owner", "project", "current", "orchard", embedder=self.embed,
                                  model_key="en:revision-2:dimension-2")
        self.assertEqual(changed["indexed"], 0)
        wrong_dimension = indexed_matches(self.db, "owner", "project", "current", "orchard",
                                           embedder=lambda _: [1, 0, 0], model_key="en:revision-1:dimension-2")
        self.assertEqual(wrong_dimension["indexed"], 0)
        self.db.execute("UPDATE recall_vectors SET digest='incorrect'")
        self.assertEqual(self.matches()["indexed"], 0)
        self.assertEqual(self.extend(), 1)
        self.db.execute("UPDATE recall_vectors SET vector=?", (b"broken",))
        self.assertEqual(self.matches()["indexed"], 0)
        self.assertEqual(self.extend(), 1)
        self.assertEqual(self.matches()["indexed"], 1)

    def test_unsupported_vectors_are_bounded_but_transient_errors_are_retried(self):
        self.insert("orchard")
        calls = []
        def unsupported(text):
            calls.append(text)
            return None
        args = (self.db, "owner", "project", "current", "orchard")
        self.assertEqual(extend_index(*args, embedder=unsupported, model_key="unsupported"), 1)
        self.assertEqual(extend_index(*args, embedder=unsupported, model_key="unsupported"), 0)
        self.assertEqual(len(calls), 1)
        def broken(_):
            raise RuntimeError("Transient native model failure")
        self.assertEqual(extend_index(*args, embedder=broken, model_key="retry"), 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM recall_vectors WHERE model_key='retry'").fetchone()[0], 0)
        self.assertEqual(extend_index(*args, embedder=self.embed, model_key="retry"), 1)

    def test_build_and_owner_storage_bounds_and_nonduplicate_results(self):
        for ident in range(1, 15):
            self.insert("orchard " * 300, ident)
        with patch("recall_index.MAX_OWNER", 3):
            self.assertEqual(self.extend(budget=4), 4)
            self.assertEqual(self.db.execute("SELECT count(*) FROM recall_vectors").fetchone()[0], 3)
        self.extend()
        ids = [hit["message_id"] for hit in self.matches()["hits"]]
        self.assertTrue(all(ids.count(ident) <= 2 for ident in ids))
        for value in (True, 0, 49):
            with self.assertRaises(ValueError):
                self.extend(budget=value)
        merged = merge_matches([("Source · user message 1", "same passage")],
                               [("Source · user message 1 · characters 1–12 of 12", "same passage")])
        self.assertEqual(len(merged), 1)
        self.assertIn("characters 1–12", merged[0][0])

    def test_legacy_prefix_migration_is_idempotent_and_preserves_caller_transaction(self):
        self.db.execute("DROP TABLE recall_vectors")
        self.db.execute("CREATE TABLE recall_vectors(message_id INTEGER PRIMARY KEY,owner TEXT NOT NULL,model_key TEXT NOT NULL,digest TEXT NOT NULL,vector BLOB)")
        self.insert("orchard")
        self.db.execute("INSERT INTO recall_vectors VALUES(1,'owner','old','old',NULL)")
        self.db.commit()
        initialize(self.db)
        self.assertEqual(self.db.execute("SELECT body FROM messages WHERE id=1").fetchone()[0], "orchard")
        self.assertEqual(self.db.execute("SELECT count(*) FROM recall_vectors").fetchone()[0], 0)
        self.extend()
        count = self.db.execute("SELECT count(*) FROM recall_vectors").fetchone()[0]
        initialize(self.db)
        self.assertEqual(self.db.execute("SELECT count(*) FROM recall_vectors").fetchone()[0], count)
        self.db.commit()
        self.insert("uncommitted", 2)
        initialize(self.db)
        self.assertTrue(self.db.in_transaction)
        self.db.rollback()
        self.assertIsNone(self.db.execute("SELECT id FROM messages WHERE id=2").fetchone())


class InstalledLanguageTests(unittest.TestCase):
    def test_installed_model_does_not_conflate_different_language_spaces(self):
        class Recognizer:
            @staticmethod
            def dominantLanguageForString_(text):
                return "ta" if "தமிழ்" in text else "en"
        class Model:
            def vectorForString_(self, _): return [1, 0]
            def revision(self): return 7
            def dimension(self): return 2
        framework = types.SimpleNamespace(NLLanguageRecognizer=Recognizer,
            NLEmbedding=types.SimpleNamespace(sentenceEmbeddingForLanguage_=lambda language: Model() if language == "en" else None))
        with patch("semantic_recall.sys.platform", "darwin"), patch.dict(sys.modules, {"NaturalLanguage": framework}):
            embed, reason = _system_embedder("orchard query")
            self.assertEqual(embed("orchard passage"), [1., 0.])
            self.assertIsNone(embed("தமிழ் passage"))
            self.assertIn("apple-nl:en:7:2:", embed.recall_model_key)
            self.assertFalse(embed.recall_cross_language)
            self.assertIn("No model download", reason)
            result = score_candidates("orchard query", ["orchard passage", "தமிழ் passage"], enabled=True)
            self.assertEqual(result["usable_vectors"], 1)
            self.assertEqual(list(result["scores"]), [0])
            self.assertEqual(result["model_language"], "en")
            self.assertIsNone(_system_embedder("தமிழ் query")[0])

    def test_similarity_is_stable_for_large_finite_vectors_and_rejects_invalid_values(self):
        self.assertAlmostEqual(cosine([1e300, 1e300], [1e300, 1e300]), 1.)
        self.assertIsNone(cosine([10 ** 1000], [1]))
        self.assertIsNone(cosine([True], [1]))
        self.assertIsNone(cosine([float("nan")], [1]))


class TaskContinuityQualityTests(unittest.TestCase):
    @staticmethod
    def row(text, ident=1):
        return {"id": ident, "body": text, "role": "user", "status": "complete"}

    def test_late_constraints_survive_budgeting_with_exact_original_spans(self):
        goal = "Build a calendar export.\n" + "Background context about schedules. " * 100
        goal += "\nDo not upload private files.\nKeep the original time zones."
        result = retrieval_query("Continue those changes", [self.row(goal)], max_chars=500)
        self.assertLessEqual(len(result["query"]), 500)
        self.assertIn("Build a calendar", result["query"])
        self.assertIn("Do not upload private files", result["query"])
        self.assertIn("Keep the original time zones", result["query"])
        self.assertTrue(result["context_truncated"])
        for span in result["sources"][0]["spans"]:
            self.assertEqual(goal[span["start"]:span["end"]], span["excerpt"])
        self.assertEqual(result["task_anchor"]["message_id"], 1)
        self.assertFalse(result["grants_changed"])

    def test_long_correction_and_status_keep_the_original_goal(self):
        steering = "Use only the selected files. " + "Preserve the date labels. " * 30
        self.assertTrue(is_contextual_followup(steering))
        rows = [self.row("Build the calendar export", 1), self.row(steering, 2)]
        result = retrieval_query("Are you still working?", rows)
        self.assertIn("Build the calendar export", result["query"])
        self.assertEqual(result["followup_kind"], "status")
        reset = retrieval_query("New topic: what about poetry?", rows)
        self.assertFalse(reset["used_history"])

    def test_opening_goal_with_a_demonstrative_survives_a_long_continuation_chain(self):
        rows = [self.row("Build this calendar client", 1)]
        rows += [self.row("Tell me more", index) for index in range(2, 18)]
        result = retrieval_query("Now continue", rows)
        self.assertIn("Build this calendar client", result["query"])
        self.assertEqual(result["task_anchor"]["message_id"], 1)
        self.assertIn("preceding context may be absent", result["anchor_resolution"])


if __name__ == "__main__":
    unittest.main()
