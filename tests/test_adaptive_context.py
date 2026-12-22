"""Follow-up retrieval and compound-task routing using real local stores."""
import copy
import unittest
from unittest.mock import patch

from conversation_context import retrieval_query
from task_guidance import composer_suggestions, execution_plan, execution_guidance, task_intents, workflow_guidance
from workspace import WorkspaceStore


def message(text, ident=1, role="user", status="complete"):
    return {"id": ident, "role": role, "status": status, "body": text}


class FollowupQueryTests(unittest.TestCase):
    def test_short_progress_questions_keep_goal_and_deferred_work(self):
        rows = [message("Check the desktop release"), message("Keep the mobile work for later.", 2)]
        for query in ("How far are we?", "How far along are we?", "How far have we come?"):
            result = retrieval_query(query, rows)
            self.assertEqual(result["followup_kind"], "status")
            self.assertEqual(result["source_message_ids"], [1, 2])
        self.assertFalse(retrieval_query("How far are we from London?", rows)["used_history"])

    def test_followup_uses_nearest_user_goal_and_recent_correction(self):
        rows = [message("Plan a holiday in Iceland", 1), message("Compare APRIL memory and retrieval", 2),
                message("Use only reviewed decisions for that", 3), message("Assistant speculation", 4, "assistant"),
                message("Unfinished unrelated project", 5, status="streaming")]
        value = retrieval_query("Now implement those changes", rows)
        self.assertTrue(value["used_history"])
        self.assertIn("APRIL memory", value["query"])
        self.assertIn("reviewed decisions", value["query"])
        self.assertNotIn("Iceland", value["query"])
        self.assertNotIn("speculation", value["query"])
        self.assertNotIn("Unfinished", value["query"])
        self.assertEqual(value["source_message_ids"], [2, 3])
        self.assertTrue(value["query"].endswith("Now implement those changes"))

    def test_standalone_or_reset_request_does_not_retrieve_old_topic(self):
        rows = [message("Investigate tax regulations")]
        for query in ("Explain photosynthesis", "New topic: explain that photograph", "Forget the previous topic and tell me more about stars"):
            with self.subTest(query=query):
                self.assertEqual(retrieval_query(query, rows)["query"], query)
                self.assertFalse(retrieval_query(query, rows)["used_history"])

    def test_only_completed_user_rows_and_current_message_is_not_duplicated(self):
        rows = [message("Old assistant claim", role="assistant"), message("Failed old user", status="failed"),
                {"role": "user", "body": "Unverified lifecycle"}, message("What about that?")]
        self.assertFalse(retrieval_query("What about that?", rows)["used_history"])
        value = retrieval_query("What about that?", [message("Selected project " + "x" * 7000)])
        self.assertLessEqual(len(value["query"]), 6000)
        self.assertEqual(value["query"].count("What about that?"), 1)

    def test_goal_survives_several_short_followups_without_retrieving_every_prior_turn(self):
        rows = [message("Compare APRIL retrieval approaches", 1)]
        rows.extend(message(text, index + 2) for index, text in enumerate(
            ["Tell me more", "What about that?", "Make it shorter", "Yes, use the same constraints", "Now continue"]))
        value = retrieval_query("Implement those changes", rows)
        self.assertIn("APRIL retrieval", value["query"])
        self.assertIn("same constraints", value["query"])
        self.assertNotIn("Tell me more", value["query"])
        self.assertEqual(value["source_message_ids"], [1, 5, 6])

    def test_unicode_followup_and_budgets_are_bounded(self):
        result = retrieval_query("ഇത് വിശദീകരിക്കൂ", [message("APRIL memory project")], max_chars=500)
        self.assertTrue(result["used_history"])
        self.assertLessEqual(len(result["query"]), 500)
        for budget in (True, 100, 12001):
            with self.assertRaises(ValueError): retrieval_query("that", [], max_chars=budget)


class ContextStoreIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)
        self.store.save_project("owner", "APRIL", "")
        self.store.save_project("owner", "Holiday", "")
        self.chat = self.store.create("owner", "APRIL")

    def turn(self, query):
        mid, _, _ = self.store.begin_turn("owner", self.chat, query)
        self.store.save("owner", self.chat, mid, "Acknowledged.", "complete")

    def test_followup_retrieves_reviewed_relevant_memory_without_crossing_project_or_owner(self):
        self.store.memory_save("owner", "retrieval decision", "APRIL retrieval uses reviewed sources and keyword matching", policy={"scope_project": "APRIL", "expires_at": None, "pinned": False})
        self.store.memory_save("owner", "holiday retrieval", "Holiday retrieval private travel plan", policy={"scope_project": "Holiday", "expires_at": None, "pinned": True})
        self.store.memory_save("another", "APRIL", "Another owner's private detail")
        self.turn("Compare APRIL retrieval approaches")
        value = self.store.personalization("owner", self.chat, "What about those tradeoffs?")
        self.assertIn("reviewed sources and keyword", value)
        self.assertNotIn("private travel plan", value)
        self.assertNotIn("Another owner's private", value)
        self.assertNotIn("reviewed sources and keyword", self.store.personalization("owner", self.chat, "Explain photosynthesis"))

    def test_expanded_query_reaches_project_and_recall_hooks_only_under_existing_opt_ins(self):
        self.turn("Compare APRIL retrieval approaches")
        with patch.object(self.store, "project_file_context", return_value="") as project, patch("workspace.recall_passages", return_value=[]) as recall:
            self.store.personalization("owner", self.chat, "Now explain those choices")
            self.assertIn("APRIL retrieval", project.call_args.args[2])
            recall.assert_not_called()
        self.store.save_settings("owner", {**self.store.settings("owner"), "recall": True})
        with patch("workspace.recall_passages", return_value=[]) as recall:
            self.store.personalization("owner", self.chat, "Now explain those choices")
            self.assertIn("APRIL retrieval", recall.call_args.args[0])
        self.assertEqual(self.store.messages("owner", self.chat)[0]["body"], "Compare APRIL retrieval approaches")


class AdaptiveRoutingTests(unittest.TestCase):
    def test_compound_request_keeps_research_data_and_writing_intents(self):
        query = "Compare current evidence, analyze the dataset, and write a report"
        self.assertEqual(task_intents(query), ["research", "data", "write"])
        suggestions = composer_suggestions(query, {"web", "datasets"})
        self.assertEqual([row["capability"] for row in suggestions["suggestions"]], ["web", "datasets"])
        self.assertEqual(suggestions["intents"], ["research", "data", "write"])
        guidance = workflow_guidance(query, {})
        self.assertIn("dated sources", guidance)
        self.assertIn("true row coverage", guidance)
        self.assertIn("audience and tone", guidance)

    def test_plan_uses_only_actual_schemas_and_does_not_mutate_options(self):
        options = {"web": False, "execute": False, "providers": ("gmail",)}
        before = copy.deepcopy(options)
        schemas = [{"type": "namespace", "name": "datasets", "tools": [{"name": "analyze", "type": "function"}]},
                   {"type": "namespace", "name": "connected_search", "tools": [{"name": "search", "type": "function"}]}]
        plan = execution_plan("Compare the evidence and analyze the dataset", options, schemas)
        self.assertEqual([step["phase"] for step in plan["steps"]], ["gather", "compute"])
        self.assertEqual(plan["steps"][0]["tools"], ["connected_search.search"])
        self.assertEqual(plan["steps"][1]["tools"], ["datasets.analyze"])
        self.assertFalse(plan["grants_changed"])
        self.assertEqual(options, before)
        self.assertNotIn("execution.run", execution_guidance("Analyze the dataset", options, schemas))

    def test_simple_writing_and_simple_exchange_do_not_force_code_workflows(self):
        self.assertNotIn("code", task_intents("Fix the grammar and rewrite my email"))
        self.assertEqual(execution_plan("Hello", {}, [])["steps"], [])
        self.assertIn("Answer directly", execution_guidance("Hello", {}, []))
        plan = execution_plan("Write a concise report", {"mode": "research"}, [])
        self.assertEqual(plan["intents"], ["research", "write"])


if __name__ == "__main__":
    unittest.main()
