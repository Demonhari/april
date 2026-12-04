import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from chat import ChatError
from memory import memory_candidates, compact_messages
from schedules import Schedules, ScheduleError
from work_engine import WorkLedger
from workspace import WorkspaceStore


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)
        self.chat = self.store.create("alice")

    def turn(self, text):
        mid, _, _ = self.store.begin_turn("alice", self.chat, text)
        self.store.save("alice", self.chat, mid, "An answer.", "complete")
        return self.store.messages("alice", self.chat)[-2]["id"]

    def enable(self):
        self.store.save_settings("alice", {**self.store.settings("alice"), "auto_memory": True})

    def test_opt_in_extracts_user_suggestions_with_provenance_but_never_uses_until_review(self):
        self.turn("I prefer concise answers.")
        self.assertEqual(self.store.memory_list("alice"), [])
        self.enable()
        source = self.turn("I prefer detailed answers.")
        row = self.store.memory_list("alice")[0]
        self.assertEqual((row["state"], row["source_message"], row["source_chat"]), ("suggested", source, self.chat))
        self.assertNotIn("detailed answers", self.store.personalization("alice", self.chat, "style"))
        self.store.memory_review("alice", row["id"], "approve", row["revision"])
        self.assertIn("detailed answers", self.store.personalization("alice", self.chat, "style"))
        self.assertEqual(self.store.memory_list("bob"), [])
        with self.assertRaises(ChatError):
            self.store.memory_review("bob", row["id"], "delete", 2)

    def test_conflicts_need_explicit_resolution_and_stale_revisions_fail(self):
        first = self.store.memory_save("alice", "response style", "Concise answers", "preference")
        self.enable()
        self.turn("I prefer detailed answers.")
        suggestion = next(r for r in self.store.memory_list("alice") if r["state"] == "suggested")
        self.assertEqual(suggestion["conflicts"][0]["id"], first)
        with self.assertRaisesRegex(ChatError, "conflict"):
            self.store.memory_review("alice", suggestion["id"], "approve", 1)
        self.assertEqual(self.store.memory_list("alice", "active")[0]["id"], first)
        self.store.memory_review("alice", suggestion["id"], "approve", 1, True)
        self.assertEqual(self.store.memory_list("alice", "active")[0]["id"], suggestion["id"])
        self.assertEqual(self.store.memory_list("alice", "superseded")[0]["id"], first)
        with self.assertRaisesRegex(ChatError, "changed"):
            self.store.memory_review("alice", suggestion["id"], "delete", 1)

    def test_duplicate_and_rejected_suggestions_are_not_reintroduced(self):
        self.enable()
        self.turn("I prefer concise answers.")
        row = self.store.memory_list("alice")[0]
        self.store.memory_review("alice", row["id"], "reject", 1)
        self.turn("I prefer concise answers.")
        self.assertEqual(len(self.store.memory_list("alice")), 1)
        ident = self.store.memory_save("alice", "units", "Metric", "preference")
        self.assertEqual(self.store.memory_save("alice", "units", "Metric", "preference"), ident)

    def test_extractor_ignores_secrets_code_quotes_and_third_party_claims(self):
        text = ('I prefer concise answers.\nI use Python.\nMy name is Hari.\n'
                'I prefer my password: abc123.\n> I prefer long answers.\n'
                'Alice says I prefer Windows.\n```\nI prefer tokens.\n```\n'
                'I use medication every day.\nI prefer email me@example.com.')
        candidates = memory_candidates(text)
        self.assertEqual(len(candidates), 3)
        self.assertTrue(all("password" not in r["content"] and "Alice" not in r["content"] for r in candidates))
        self.enable()
        mid, _, _ = self.store.begin_turn("alice", self.chat, "Hello")
        self.store.save("alice", self.chat, mid, "I prefer concise answers.", "complete")
        with self.assertRaises(ChatError):
            self.store.memory_extract("alice", self.chat, mid)

    def test_source_chat_deletion_keeps_approved_owner_memory_and_clears_reference(self):
        self.enable()
        self.turn("Call me Hari")
        row = self.store.memory_list("alice")[0]
        self.store.memory_review("alice", row["id"], "approve", 1)
        self.store.delete("alice", self.chat)
        memory = self.store.memory_list("alice")[0]
        self.assertIsNone(memory["source_chat"])
        self.assertIsNone(memory["source_message"])
        self.assertEqual(memory["source_quote"], "Call me Hari")
        self.store.memory_review("alice", memory["id"], "delete", memory["revision"])
        self.assertEqual(self.store.memory_list("alice"), [])

    def test_compaction_is_durable_attributed_and_excludes_incomplete_claims(self):
        self.turn("Our goal is to build APRIL for Intel Macs.")
        mid, _, _ = self.store.begin_turn("alice", self.chat, "Use native speech only.")
        self.store.save("alice", self.chat, mid, "UNVERIFIED INCOMPLETE RESULT", "failed")
        with patch("workspace.CONTEXT_CHARS", 30):
            _, prompt, dropped = self.store.begin_turn("alice", self.chat, "What is the next step?")
        self.assertTrue(dropped)
        self.assertIn("Intel Macs", prompt[0]["content"])
        self.assertIn("message", prompt[0]["content"])
        self.assertNotIn("UNVERIFIED INCOMPLETE", prompt[0]["content"])
        summary = self.store.conversation_summary("alice", self.chat)
        self.assertEqual(summary["method"], "extractive")
        self.assertTrue(summary["source_ids"])
        with self.assertRaises(ChatError):
            self.store.conversation_summary("bob", self.chat)

    def test_compaction_labels_assistant_claims_and_is_bounded(self):
        rows = [{"id": n, "role": "assistant" if n % 2 else "user", "status": "complete",
                 "body": "We decided this. " * 100} for n in range(1, 50)]
        summary = compact_messages(rows, 1800)
        self.assertLessEqual(len(summary["text"]), 1800)
        self.assertEqual(summary["source_ids"], sorted(summary["source_ids"]))
        source = compact_messages([rows[0]])
        self.assertIn("Assistant claim (unverified)", source["text"])


class DependencyTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)
        self.first = self.store.work_add("a", "Read sources", "Read", "research")
        self.second = self.store.work_add("a", "Implement", "Implement", "code", [self.first])
        self.third = self.store.work_add("a", "Verify", "Verify", "work", [self.second])

    def complete(self, ident):
        self.store.work_begin("a", ident, self.store.create("a"))
        self.store.work_finish("a", ident, "complete")

    def test_topological_readiness_requires_reviewed_completion(self):
        plan = self.store.work_plan("a")
        self.assertEqual([r["id"] for r in plan["tasks"]], [self.first, self.second, self.third])
        self.assertEqual(plan["ready"], [self.first])
        with self.assertRaisesRegex(ChatError, "prerequisite"):
            self.store.work_begin("a", self.second, self.store.create("a"))
        self.store.work_begin("a", self.first, self.store.create("a"))
        self.store.work_finish("a", self.first, "awaiting_review")
        self.assertEqual(self.store.work_plan("a")["ready"], [])
        self.store.work_finish("a", self.first, "complete")
        self.assertEqual(self.store.work_plan("a")["ready"], [self.second])

    def test_cycle_self_cross_account_and_delete_are_rejected_atomically(self):
        with self.assertRaisesRegex(ChatError, "cycle"):
            self.store.work_set_dependencies("a", self.first, [self.third])
        self.assertEqual(self.store.work_plan("a")["ready"], [self.first])
        with self.assertRaises(ChatError):
            self.store.work_set_dependencies("a", self.first, [self.first])
        other = self.store.work_add("b", "Private", "Do", "work")
        with self.assertRaises(ChatError):
            self.store.work_set_dependencies("a", self.first, [other])
        with self.assertRaisesRegex(ChatError, "depends"):
            self.store.work_remove("a", self.first)
        self.store.work_set_dependencies("a", self.second, [])
        self.store.work_remove("a", self.first)
        self.assertEqual(self.store.work_plan("b")["ready"], [other])

    def test_failed_dependency_add_does_not_leave_a_partial_task(self):
        before = len(self.store.work_list("a"))
        with self.assertRaises(ChatError):
            self.store.work_add("a", "Invalid", "Do", "work", ["missing"])
        self.assertEqual(len(self.store.work_list("a")), before)

    def test_resume_plan_separates_uncertain_and_successful_provider_actions(self):
        chat = self.store.create("a")
        ledger = WorkLedger(self.store)
        run = ledger.begin("a", chat)
        ledger.checkpoint("a", run, {"summary": "Reviewed code", "next_step": "Run tests", "sources": ["README"], "steps": []})
        ledger.receipt("a", chat, "github", "create_pr", "succeeded", {}, {"number": 4})
        ledger.receipt("a", chat, "gmail", "send", "uncertain", {}, {"note": "Timeout"})
        ledger.finish("a", run, "stopped")
        plan = ledger.resume_plan("a", chat)
        self.assertEqual(plan["next_step"], "Run tests")
        self.assertEqual(plan["completed_actions"][0]["provider"], "github")
        self.assertEqual(plan["needs_provider_check"][0]["provider"], "gmail")
        self.assertTrue(plan["can_resume"])


class MonitorTests(unittest.TestCase):
    NOW = 1_700_000_000

    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)
        self.schedules = Schedules(self.store)
        self.clock = patch("schedules.time.time", return_value=self.NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        when = datetime.fromtimestamp(self.NOW, timezone.utc).isoformat()
        self.ident = self.schedules.add("a", "CI monitor", "Check CI", "model", [], False, when, 300)
        self.schedules.configure_monitor("a", self.ident, "change")
        self.chat = self.store.create("a")

    def observe(self, result, arguments="{}"):
        job = self.schedules.claim("a", self.NOW)
        self.assertIsNotNone(job)
        observations = [] if result is None else [{"tool": "github.read_repository", "arguments": arguments, "result": result}]
        value = self.schedules.observe("a", self.ident, observations, self.chat)
        self.schedules.finish("a", self.ident, self.chat, now=self.NOW)
        self.NOW += 300
        return value

    def test_baseline_change_dedup_and_missing_evidence(self):
        self.assertEqual(self.observe({"status": "queued"})["state"], "baseline")
        self.assertFalse(self.observe({"status": "queued"})["notify"])
        self.assertTrue(self.observe({"status": "success"})["notify"])
        self.assertFalse(self.observe(None)["notify"])
        self.assertFalse(self.observe({"status": "success"})["notify"])
        self.assertEqual(len(self.schedules.monitor_events("a")), 5)
        self.assertEqual(self.schedules.monitor_events("b"), [])
        with self.assertRaises(ScheduleError):
            self.schedules.configure_monitor("b", self.ident, "always")

    def test_redaction_and_fetch_metadata_do_not_trigger_a_change(self):
        self.observe({"status": "success", "access_token": "first-secret", "fetched_at": 1})
        value = self.observe({"status": "success", "access_token": "second-secret", "fetched_at": 2})
        self.assertFalse(value["notify"])
        records = json.dumps(self.schedules.monitor_events("a"))
        self.assertNotIn("first-secret", records)
        self.assertNotIn("second-secret", records)

    def test_literal_match_triggers_only_on_result_transition_never_arguments(self):
        self.schedules.configure_monitor("a", self.ident, "match", "failed")
        self.assertFalse(self.observe({"status": "success"}, '{"query":"failed"}')["notify"])
        self.assertTrue(self.observe({"status": "failed"})["notify"])
        self.assertFalse(self.observe({"status": "failed"})["notify"])
        self.assertFalse(self.observe({"status": "success"})["notify"])
        self.assertTrue(self.observe({"status": "failed"})["notify"])

    def test_failed_observations_preserve_baseline_and_schedule_delete_cascades(self):
        self.observe({"status": "queued"})
        self.assertEqual(self.observe({"error": "Unavailable"})["state"], "no_evidence")
        self.assertFalse(self.observe({"status": "queued"})["notify"])
        self.schedules.update("a", self.ident, delete=True)
        self.assertEqual(self.schedules.monitor_events("a"), [])

    def test_configure_rejects_empty_match_running_change_and_invalid_mode(self):
        for mode, text in (("match", ""), ("code", "something"), ("change", "x"*301)):
            with self.assertRaises(ScheduleError):
                self.schedules.configure_monitor("a", self.ident, mode, text)
        self.schedules.claim("a", self.NOW)
        with self.assertRaises(ScheduleError):
            self.schedules.configure_monitor("a", self.ident, "always")


if __name__ == "__main__":
    unittest.main()
