"""Local task interpretation and revision-bound work/memory review boundaries."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chat import ChatError
from conversation_context import retrieval_query
from memory_selection import reconciliation_groups
from semantic_recall import related_pairs
from task_guidance import execution_guidance, task_intents
from task_intelligence import classify_task
from work_engine import WORK_TOOLS, WorkLedger
from workspace import WorkspaceStore


def plan_item(ident, dependencies=(), evidence=True, title=None):
    return {"id": ident, "title": title or "Review " + ident, "depends_on": list(dependencies),
            "acceptance": "Check the result against the selected original evidence.", "evidence_required": evidence}


class NativeTaskMatchingTests(unittest.TestCase):
    def test_multilingual_compound_request_keeps_each_facet_without_native_model(self):
        examples = [
            "താരതമ്യം ചെയ്ത് ഡാറ്റ വിശകലനം ചെയ്ത് റിപ്പോർട്ട് എഴുതുക",
            "ஆராய்ச்சி செய்து தரவு கணக்கிட்டு அறிக்கை எழுதவும்",
            "स्रोत की तुलना करके डेटा गणना और रिपोर्ट लिखिए",
        ]
        with patch("semantic_recall._system_embedder") as native:
            for query in examples:
                self.assertEqual(task_intents(query), ["research", "data", "write"])
            native.assert_not_called()

    def test_native_semantics_adds_an_unmatched_intent_without_changing_grants(self):
        query = "Can you untangle why it keeps falling over?"
        calls = []
        def embed(text):
            calls.append(text)
            return [1, 0] if text == query or "program crashes" in text else [0, 1]
        result = classify_task(query, semantic=True, embedder=embed)
        self.assertEqual(result["intents"], ["code"])
        self.assertEqual(result["semantic_intents"], ["code"])
        self.assertFalse(result["grants_changed"])
        self.assertEqual(result["semantic"]["examined"], 10)
        self.assertEqual(len(calls), 11)
        self.assertNotIn("confidence", result)

    def test_missing_framework_and_invalid_vectors_report_fallback(self):
        with patch("semantic_recall._system_embedder", return_value=(None, "No installed model.")):
            result = classify_task("Compare current reliable sources", semantic=True)
        self.assertEqual(result["intents"], ["research"])
        self.assertEqual(result["semantic"]["mode"], "keyword")
        self.assertIn("No installed", result["semantic"]["reason"])
        result = classify_task("Work out these numbers", semantic=True, embedder=lambda _: [float("nan")])
        self.assertEqual(result["intents"], ["general"])
        self.assertEqual(result["semantic"]["usable_vectors"], 0)

    def test_work_guidance_requires_current_plan_and_receipt_evidence(self):
        schemas = copy.deepcopy(WORK_TOOLS)
        text = execution_guidance("Research sources and write a report", {}, schemas)
        self.assertIn("work.plan_status", text)
        self.assertIn("actual evidence IDs", text)
        self.assertIn("not certified completion", text)
        self.assertEqual(schemas, WORK_TOOLS)


class FollowupRoutingBoundaryTests(unittest.TestCase):
    def test_specific_new_question_is_not_expanded_just_because_it_begins_with_do_or_now(self):
        history = [{"id": 1, "role": "user", "status": "complete", "body": "Compare APRIL data joins"}]
        for query in ("Do birds sleep at night?", "Now explain photosynthesis", "Implement calendar synchronization"):
            self.assertFalse(retrieval_query(query, history)["used_history"])
        self.assertTrue(retrieval_query("Lets implement all thats missing", history)["used_history"])

    def test_long_followup_chain_retains_nearest_goal_with_reported_coverage(self):
        history = [{"id": 1, "role": "user", "status": "complete", "body": "Compare APRIL data joins"}]
        history.extend({"id": index, "role": "user", "status": "complete", "body": "Tell me more"} for index in range(2, 30))
        result = retrieval_query("Implement those changes", history)
        self.assertIn("APRIL data joins", result["query"])
        self.assertEqual(result["history_rows_examined"], 29)
        self.assertFalse(result["history_truncated"])
        history.extend({"id": index, "role": "assistant", "status": "incomplete", "body": "private irrelevant"} for index in range(30, 120))
        result = retrieval_query("Implement those changes", history)
        self.assertTrue(result["history_truncated"])
        self.assertNotIn("private irrelevant", result["query"])


class WorkPlanEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "workspace.sqlite"
        self.store = WorkspaceStore(self.path)
        self.addCleanup(lambda: self.store.db.close())
        self.chat = self.store.create("owner")
        self.ledger = WorkLedger(self.store)
        self.run = self.ledger.begin("owner", self.chat)
        self.items = [plan_item("read"), plan_item("write", ["read"], evidence=False)]

    def save(self):
        return self.ledger.run_tool("owner", self.run, "plan", {"goal": "Prepare a sourced brief", "steps": self.items, "expected_revision": 0})

    def update(self, ident, revision, status, evidence=(), observation="Observed and inspected the recorded result."):
        return self.ledger.run_tool("owner", self.run, "plan_progress", {"item_id": ident, "expected_revision": revision,
                "status": status, "observation": observation, "evidence_ids": list(evidence)})

    def test_test_gate_needs_a_real_command_from_this_run(self):
        self.items[0].update(title="Run API tests", acceptance="All tests pass")
        self.save()
        event = {"kind": "tool", "phase": "completed", "item": {
            "type": "commandExecution", "command": "pytest", "exitCode": 0}}
        for kind, data in (("execution", {"message": "The tests passed"}), ("tool", event),
                           ("code_projects", dict(event, item=dict(event["item"], command="ls")))):
            receipt = self.ledger.step("owner", self.run, "Evidence", data, kind=kind)
            with self.assertRaisesRegex(ChatError, "command receipts"):
                self.update("read", 1, "ready_for_review", [receipt])
        receipt = self.ledger.step("owner", self.run, "Command", event, kind="code_projects")
        self.assertEqual(self.update("read", 1, "ready_for_review", [receipt])["next_steps"], ["write"])
        self.store.db.execute("UPDATE work_steps SET evidence='{}' WHERE id=?", (receipt,))
        review = self.ledger.run_tool("owner", self.run, "review", {})
        self.assertEqual(review["unfinished_steps"][0]["missing_checks"], ["test"])

    def test_persisted_plan_routes_dependencies_and_actual_evidence_without_auto_completion(self):
        plan = self.save()
        self.assertEqual(plan["next_steps"], ["read"])
        with self.assertRaisesRegex(ChatError, "prerequisite"):
            self.update("write", 1, "running")
        with self.assertRaisesRegex(ChatError, "link required evidence"):
            self.update("read", 1, "ready_for_review")
        receipt = self.ledger.step("owner", self.run, "github.read_file", {"path": "README.md", "content": "Actual fetched evidence"})
        plan = self.update("read", 1, "ready_for_review", [receipt])
        self.assertEqual(plan["next_steps"], ["write"])
        self.assertEqual(plan["evidence"][0]["id"], receipt)
        plan = self.update("write", 2, "ready_for_review")
        self.assertEqual(plan["next_steps"], [])
        self.assertFalse(plan["verified_complete"])
        self.assertIn("Prepare a sourced brief", self.ledger.context("owner", self.chat))
        self.assertEqual(self.ledger.detail("owner", self.chat)["runs"][0]["plan"]["revision"], 3)
        self.store.db.close()
        self.store = WorkspaceStore(self.path)
        restarted = WorkLedger(self.store)
        loaded = restarted.plans.get("owner", self.run)
        self.assertEqual(loaded["revision"], 3)
        self.assertEqual(loaded["run_status"], "stopped")
        self.assertEqual(loaded["items"][0]["evidence_ids"], [receipt])

    def test_stale_cross_account_cross_run_failed_and_self_referential_receipts_are_rejected(self):
        self.save()
        other_run = self.ledger.begin("owner", self.chat)
        foreign = self.ledger.step("owner", other_run, "github.read_file", {"file": "other run"})
        failed = self.ledger.step("owner", self.run, "github.read_file", {"error": "Unavailable"}, "failed")
        self_claim = self.ledger.step("owner", self.run, "work.checkpoint", {"summary": "I completed it"})
        for evidence in (foreign, failed, self_claim, 999999):
            with self.subTest(evidence=evidence), self.assertRaises(ChatError):
                self.update("read", 1, "ready_for_review", [evidence])
        with self.assertRaises(ChatError): self.ledger.plans.get("other", self.run)
        self.update("read", 1, "running")
        with self.assertRaisesRegex(ChatError, "plan changed"):
            self.update("read", 1, "blocked")
        with self.assertRaises(ChatError): self.update("read", 2, "complete")
        self.ledger.finish("owner", self.run, "stopped")
        with self.assertRaisesRegex(ChatError, "no longer active"):
            self.update("read", 2, "ready_for_review", [failed])

    def test_replanning_invalidates_changed_prerequisites_and_preserves_prior_revision(self):
        self.save()
        receipt = self.ledger.step("owner", self.run, "github.read_file", {"path": "README.md"})
        self.update("read", 1, "ready_for_review", [receipt])
        self.update("write", 2, "ready_for_review")
        edited = copy.deepcopy(self.items)
        edited[0]["acceptance"] = "Inspect a newer exact source revision."
        result = self.ledger.plans.save("owner", self.run, "Prepare a sourced brief", edited, 3)
        self.assertEqual([item["status"] for item in result["items"]], ["pending", "pending"])
        self.assertTrue(all(not item["evidence_ids"] for item in result["items"]))
        self.assertEqual(result["history"][0]["revision"], 3)
        self.assertEqual(result["history"][0]["items"][0]["evidence_ids"], [receipt])

    def test_reopening_prerequisite_invalidates_downstream_readiness(self):
        self.save()
        receipt = self.ledger.step("owner", self.run, "github.read_file", {"path": "README.md"})
        self.update("read", 1, "ready_for_review", [receipt])
        self.update("write", 2, "ready_for_review")
        result = self.update("read", 3, "blocked", observation="The source changed; inspect it again.")
        self.assertEqual(result["items"][1]["status"], "pending")
        self.assertEqual(result["next_steps"], [])

    def test_changed_goal_invalidates_all_associations(self):
        self.save()
        receipt = self.ledger.step("owner", self.run, "github.read_file", {"path": "README.md"})
        self.update("read", 1, "ready_for_review", [receipt])
        changed = self.ledger.plans.save("owner", self.run, "Prepare a different project report", self.items, 2)
        self.assertEqual(changed["items"][0]["status"], "pending")
        self.assertEqual(changed["items"][0]["evidence_ids"], [])

    def test_cycles_invalid_types_and_unexpected_fields_cannot_replace_a_saved_plan(self):
        self.save()
        invalid = [[], [plan_item("one", ["one"])], [plan_item("one", ["missing"])],
                   [plan_item("one"), plan_item("one")], [plan_item("one", ["two"]), plan_item("two", ["one"])],
                   [{**plan_item("one"), "shell": "untrusted"}], [{**plan_item("one"), "evidence_required": "yes"}]]
        for items in invalid:
            with self.subTest(items=items), self.assertRaises(ChatError):
                self.ledger.plans.save("owner", self.run, "Replace", items, 1)
        self.assertEqual(self.ledger.plans.get("owner", self.run)["goal"], "Prepare a sourced brief")
        with self.assertRaises(ChatError): self.update("read", True, "running")
        with self.assertRaises(ChatError): self.update("read", 1, [])

    def test_restart_blocks_active_step_and_does_not_execute_or_promote_it(self):
        self.save()
        self.update("read", 1, "running")
        restarted = WorkLedger(self.store)
        result = restarted.plans.get("owner", self.run)
        self.assertEqual(result["items"][0]["status"], "blocked")
        self.assertEqual(result["revision"], 3)
        self.assertFalse(result["verified_complete"])
        self.assertEqual(result["evidence"], [])

    def test_project_change_excludes_old_plan_from_current_context(self):
        self.save()
        self.store.save_project("owner", "Other", "")
        self.store.db.execute("UPDATE chats SET project='Other' WHERE id=?", (self.chat,))
        with self.assertRaisesRegex(ChatError, "moved projects"):
            self.ledger.plans.get("owner", self.run)
        self.assertNotIn("Prepare a sourced brief", self.ledger.context("owner", self.chat))

    def test_secrets_are_redacted_in_plan_storage(self):
        secret = "sk-proj-abcdefghijklmnopqrstuvwx"
        plan = self.ledger.plans.save("owner", self.run, "Check " + secret, self.items, 0)
        self.assertNotIn(secret, str(plan))
        self.update("read", 1, "blocked", observation="access_token=private-token-value")
        self.assertNotIn("private-token-value", str(self.ledger.plans.get("owner", self.run)))


class RelatedMemoryReviewTests(unittest.TestCase):
    @staticmethod
    def row(ident, text, scope="", state="active", expires=None, updated=100):
        return {"id": ident, "memory_key": "key " + ident, "content": text, "scope_project": scope,
                "state": state, "expires_at": expires, "updated": updated, "revision": 1}

    def test_differently_named_duplicate_memories_are_review_suggestions_only(self):
        rows = [self.row("a", "I build applications using an Intel MacBook"),
                self.row("b", "I build applications using an Intel MacBook")]
        before = copy.deepcopy(rows)
        result = reconciliation_groups(rows, 100)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["kind"], "related_wording")
        self.assertEqual(result[0]["method"], "exact wording")
        self.assertEqual(rows, before)
        self.assertEqual({row["id"] for row in result[0]["records"]}, {"a", "b"})

    def test_similar_context_cannot_cross_project_expiration_or_rejected_state(self):
        text = "I build applications using an Intel MacBook"
        rows = [self.row("a", text), self.row("b", text, "Secret Project"),
                self.row("c", text, state="rejected"), self.row("d", text, expires=50)]
        self.assertEqual(reconciliation_groups(rows, 100, semantic=True, embedder=lambda _: [1, 0]), [])

    def test_native_similarity_can_surface_paraphrases_without_shared_tokens(self):
        rows = [self.row("a", "I develop on an Intel MacBook"), self.row("b", "My workstation runs macOS")]
        self.assertEqual(reconciliation_groups(rows, 100), [])
        result = reconciliation_groups(rows, 100, semantic=True, embedder=lambda _: [1, 0])
        self.assertEqual(result[0]["method"], "on-device similarity")
        self.assertIn("does not establish equivalence", result[0]["reason"])

    def test_memory_pair_embedding_is_linear_and_bounded(self):
        calls = []
        def embed(text):
            calls.append(text)
            return [1, 0]
        result = related_pairs(["candidate " + str(index) for index in range(300)], enabled=True, embedder=embed)
        self.assertEqual(len(calls), 80)
        self.assertEqual(result["examined"], 80)
        self.assertEqual(len(result["pairs"]), 100)
        self.assertTrue(result["truncated"])

    def test_native_errors_fall_back_without_exposing_details(self):
        def embed(_): raise RuntimeError("secret provider token")
        result = related_pairs(["first", "second"], enabled=True, embedder=embed)
        self.assertEqual(result["pairs"], [])
        self.assertEqual(result["mode"], "keyword")
        self.assertNotIn("secret provider token", str(result))

    def test_memory_store_keeps_owner_scoping_for_related_review(self):
        store = WorkspaceStore(":memory:")
        self.addCleanup(store.db.close)
        text = "I develop applications using an Intel MacBook"
        store.memory_save("owner", "build computer", text)
        store.memory_save("owner", "working environment", text)
        store.memory_save("other", "private workstation", text)
        before = store.memory_list("owner")
        self.assertEqual(len(store.memory_review_groups("owner")), 1)
        self.assertEqual(store.memory_review_groups("other"), [])
        self.assertEqual(store.memory_list("owner"), before)


if __name__ == "__main__":
    unittest.main()
