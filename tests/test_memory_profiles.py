"""Profile synthesis is bounded, evidence-backed, and never self-approving."""
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from background import run_job
from chat import ChatError
from memory_profiles import MemoryProfiles, profile_context, validate_profile
from schedules import ScheduleError, Schedules
from work_engine import WorkLedger
from workspace import WorkspaceStore


class MemoryProfileTests(unittest.TestCase):
    def setUp(self):
        self.store = WorkspaceStore(":memory:")
        self.addCleanup(self.store.db.close)
        self.schedules = Schedules(self.store)
        self.profiles = MemoryProfiles(self.store)
        self.first = self.store.memory_save("owner", "working device", "I build on a MacBook.", "fact")
        self.second = self.store.memory_save("owner", "response style", "I prefer concise answers.", "preference")
        self.when = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()

    def revisions(self):
        rows = {row["id"]: row for row in self.store.memory_list("owner")}
        return [{"id": ident, "revision": rows[ident]["revision"]} for ident in (self.first, self.second)]

    def value(self):
        return {"version": 1, "statements": [
            {"section": "work", "text": "Builds on a MacBook.", "sources": [{"id": self.first, "quote": "build on a MacBook"}]},
            {"section": "preferences", "text": "Prefers concise answers.", "sources": [{"id": self.second, "quote": "prefer concise answers"}]}]}

    def draft(self, value=None, status="complete"):
        draft = self.profiles.begin("owner", self.revisions(), "model")
        mid, _, _ = self.store.begin_turn("owner", draft["chat_id"], draft["prompt"])
        self.store.save("owner", draft["chat_id"], mid, "```april-profile\n" + json.dumps(value or self.value()) + "\n```", status)
        return draft

    def approve(self, draft=None):
        draft = draft or self.draft()
        review = self.profiles.prepare_review("owner", draft["id"])
        return self.profiles.approve("owner", review["review_id"], lambda *_: True, lambda: "owner")

    def test_actual_completed_response_native_review_and_originals_preserved(self):
        draft = self.draft()
        self.assertEqual(self.profiles.state("owner")["profiles"], [])
        self.assertEqual(profile_context(self.store, "owner", [self.first, self.second], "")["text"], "")
        review = self.profiles.prepare_review("owner", draft["id"])
        self.assertIn("not whether", review["note"])
        seen = []
        def confirm(title, body):
            seen.append(body)
            self.assertIn("Builds on a MacBook.", body)
            self.assertIn("prefer concise answers", body)
            return True
        result = self.profiles.approve("owner", review["review_id"], confirm, lambda: "owner")
        self.assertTrue(result["approved"])
        self.assertEqual(len(seen), 1)
        self.assertEqual([row["revision"] for row in self.store.memory_list("owner")], [1, 1])
        self.assertTrue(all(row["state"] == "active" for row in self.store.memory_list("owner")))
        self.assertIn("Builds on a MacBook", profile_context(self.store, "owner", [self.first], "")["text"])
        self.assertNotIn("concise", profile_context(self.store, "owner", [self.first], "")["text"])
        self.assertEqual(profile_context(self.store, "other", [self.first, self.second], "")["text"], "")
        with self.assertRaises(ChatError):
            self.profiles.approve("owner", review["review_id"], confirm, lambda: "owner")

    def test_quote_presence_does_not_autovalidate_meaning_and_unselected_quotes_fail(self):
        source = self.profiles.sources("owner", self.revisions())["sources"]
        unsupported = self.value()
        unsupported["statements"][0]["sources"][0]["quote"] = "not in selected content"
        with self.assertRaisesRegex(ChatError, "exact quotes"):
            validate_profile(unsupported, source)
        unsupported = self.value()
        unsupported["statements"][0]["sources"][0]["id"] = "another-account"
        with self.assertRaises(ChatError):
            validate_profile(unsupported, source)
        unsupported = self.value()
        unsupported["statements"][0]["text"] = "A false paraphrase still requires the owner's judgment."
        draft = self.draft(unsupported)
        review = self.profiles.prepare_review("owner", draft["id"])
        self.assertIn("Review each sentence", review["note"])
        self.assertEqual(self.profiles.state("owner")["profiles"], [])

    def test_sources_changed_before_or_during_native_dialog_fail_closed(self):
        review = self.profiles.prepare_review("owner", self.draft()["id"])
        def confirm(*_):
            self.store.memory_save("owner", "response style", "I now prefer detail.", "preference", self.second, 1)
            return True
        with self.assertRaisesRegex(ChatError, "changed"):
            self.profiles.approve("owner", review["review_id"], confirm, lambda: "owner")
        self.assertEqual(self.profiles.state("owner")["profiles"], [])
        value = self.value()
        value["statements"] = value["statements"][:1]
        review = self.profiles.prepare_review("owner", self.draft(value)["id"])
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE memories SET source_quote='rewritten source' WHERE id=?", (self.first,))
        with self.assertRaisesRegex(ChatError, "original source changed"):
            self.profiles.approve("owner", review["review_id"], lambda *_: self.fail("No stale native dialog"), lambda: "owner")

    def test_response_and_original_request_changes_invalidate_review(self):
        draft = self.draft()
        review = self.profiles.prepare_review("owner", draft["id"])
        response = self.store.messages("owner", draft["chat_id"])[-1]
        def confirm(*_):
            self.store.save("owner", draft["chat_id"], response["id"], json.dumps(self.value()), "complete")
            return True
        with self.assertRaisesRegex(ChatError, "response changed"):
            self.profiles.approve("owner", review["review_id"], confirm, lambda: "owner")
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE messages SET body='different request' WHERE chat_id=? AND role='user'", (draft["chat_id"],))
        with self.assertRaisesRegex(ChatError, "original request changed"):
            self.profiles.prepare_review("owner", draft["id"])

    def test_partial_declined_expired_and_other_account_are_never_approved(self):
        draft = self.draft(status="stopped")
        with self.assertRaisesRegex(ChatError, "completed"):
            self.profiles.prepare_review("owner", draft["id"])
        review = self.profiles.prepare_review("owner", self.draft()["id"])
        with self.assertRaises(ChatError):
            self.profiles.approve("other", review["review_id"], lambda *_: True, lambda: "other")
        self.assertFalse(self.profiles.approve("owner", review["review_id"], lambda *_: False, lambda: "owner")["approved"])
        with self.assertRaises(ChatError):
            self.profiles.approve("owner", review["review_id"], lambda *_: True, lambda: "owner")
        review = self.profiles.prepare_review("owner", self.draft()["id"])
        with patch("memory_profiles.time.time", return_value=review["expires_at"]):
            with self.assertRaisesRegex(ChatError, "expired"):
                self.profiles.approve("owner", review["review_id"], lambda *_: True, lambda: "owner")
        review = self.profiles.prepare_review("owner", self.draft()["id"])
        owner = ["owner"]
        def switch(*_):
            owner[0] = "other"
            return True
        with self.assertRaisesRegex(ChatError, "account changed"):
            self.profiles.approve("owner", review["review_id"], switch, lambda: owner[0])
        self.assertEqual(self.profiles.state("owner")["profiles"], [])

    def test_profile_revision_and_source_expiry_invalidate_context(self):
        self.approve()
        review = self.profiles.prepare_review("owner", self.draft()["id"])
        self.profiles.disable("owner", "", 1)
        with self.assertRaisesRegex(ChatError, "approved profile changed"):
            self.profiles.approve("owner", review["review_id"], lambda *_: True, lambda: "owner")
        self.assertEqual(profile_context(self.store, "owner", [self.first], "")["text"], "")
        self.approve()
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE memories SET expires_at=? WHERE id=?", (time.time() - 1, self.first))
        self.assertEqual(profile_context(self.store, "owner", [self.first, self.second], "")["text"], "")
        self.assertFalse(self.profiles.state("owner")["profiles"][0]["current"])

    def test_context_has_no_schema_side_effects_and_follows_memory_budget(self):
        self.approve()
        before = self.store.db.total_changes
        self.store.db.execute("BEGIN")
        profile = profile_context(self.store, "owner", [self.first, self.second], "", limit=200)
        self.assertLessEqual(len(profile["text"]), 200)
        self.assertTrue(self.store.db.in_transaction)
        self.assertEqual(self.store.db.total_changes, before)
        self.store.db.rollback()
        details = self.store.memory_context_details("owner", "MacBook concise answers")
        self.assertLessEqual(details["characters"], details["character_limit"])
        self.assertIn("profile", details)

    def test_project_scope_and_all_statement_references_are_required(self):
        self.store.save_project("owner", "APRIL", "")
        for ident in (self.first, self.second):
            with self.store.lock, self.store.db:
                self.store.db.execute("UPDATE memories SET scope_project='APRIL' WHERE id=?", (ident,))
        value = self.value()
        value["statements"][0]["sources"].append(value["statements"][1]["sources"][0])
        value["statements"] = value["statements"][:1]
        draft = self.draft(value)
        self.assertEqual(self.store._require("owner", draft["chat_id"])["project"], "APRIL")
        self.approve(draft)
        self.assertEqual(profile_context(self.store, "owner", [self.first, self.second], "Elsewhere")["text"], "")
        self.assertEqual(profile_context(self.store, "owner", [self.first], "APRIL")["text"], "")
        self.assertIn("MacBook", profile_context(self.store, "owner", [self.first, self.second], "APRIL")["text"])

    def schedule(self):
        return self.profiles.schedule("owner", self.revisions(), "model", self.when, 3600, lambda *_: True, lambda: "owner")["schedule_id"]

    def test_schedule_is_atomic_and_later_runs_only_same_approved_source_ids(self):
        self.store.db.execute("CREATE TRIGGER reject_profile_schedule BEFORE INSERT ON memory_profile_schedules BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.schedule()
        self.assertEqual(self.schedules.list("owner"), [])
        self.store.db.execute("DROP TRIGGER reject_profile_schedule")
        ident = self.schedule()
        before = self.profiles.scheduled_context("owner", ident)
        self.store.memory_save("owner", "working device", "I build on another MacBook.", "fact", self.first, 1)
        after = self.profiles.scheduled_context("owner", ident)
        self.assertNotEqual(before["scope_digest"], after["scope_digest"])
        self.assertEqual([row["id"] for row in before["sources"]["sources"]], [row["id"] for row in after["sources"]["sources"]])
        with self.assertRaises(ScheduleError):
            self.profiles.scheduled_context("owner", ident, before["scope_digest"])
        self.assertIsNone(self.profiles.scheduled_context("other", ident))

    def bridge(self):
        return SimpleNamespace(owner="owner", guard=threading.RLock(), store=self.store, ledger=WorkLedger(self.store), schedules=self.schedules,
            account=SimpleNamespace(access_token=AsyncMock(return_value="offline-token")), connections=SimpleNamespace(token=Mock()),
            busy=True, cancel=False, loop=None, task=None, activity="", error="")

    def job(self, ident):
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE schedules SET next_due=0 WHERE id=?", (ident,))
        return self.schedules.claim("owner")

    def test_background_refresh_uses_plain_stream_and_creates_reviewable_draft(self):
        bridge, ident = self.bridge(), self.schedule()
        async def respond(account, model, prompt, delta, **kwargs):
            self.assertEqual(kwargs["options"], {"web": False})
            self.assertNotIn("execute", kwargs)
            self.assertIn("Selected approved records", str(prompt))
            await account.access_token()
            delta(json.dumps(self.value()))
        with patch("background.stream", respond), patch("background.chat_with_tools") as tools, patch("background.notify_finished"):
            run_job(bridge, self.job(ident))
        tools.assert_not_called()
        bridge.connections.token.assert_not_called()
        self.assertEqual(bridge.error, "")
        state = self.profiles.state("owner")
        self.assertEqual(state["profiles"], [])
        self.assertEqual(state["drafts"][0]["state"], "ready")
        self.assertEqual(state["drafts"][0]["schedule_id"], ident)
        self.assertFalse(bridge.busy)

    def test_background_changed_sources_and_forged_tools_pause_without_approval(self):
        bridge, ident = self.bridge(), self.schedule()
        async def respond(account, model, prompt, delta, **kwargs):
            self.store.memory_save("owner", "working device", "Changed while running", "fact", self.first, 1)
            delta(json.dumps(self.value()))
        with patch("background.stream", respond), patch("background.notify_finished"):
            run_job(bridge, self.job(ident))
        saved = next(row for row in self.schedules.list("owner") if row["id"] == ident)
        self.assertEqual((saved["state"], saved["enabled"]), ("failed", 0))
        self.assertNotEqual(self.store.messages("owner", saved["chat_id"])[-1]["status"], "complete")
        self.assertEqual(self.profiles.state("owner")["profiles"], [])
        ident = self.schedule()
        job = self.job(ident)
        job["providers"] = ["gmail"]
        with patch("background.stream") as stream, patch("background.chat_with_tools") as tools, patch("background.notify_finished"):
            run_job(bridge, job)
        stream.assert_not_called()
        tools.assert_not_called()
        self.assertIn("only selected approved memories", bridge.error)


if __name__ == "__main__":
    unittest.main()
