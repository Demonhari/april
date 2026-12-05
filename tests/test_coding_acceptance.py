"""Acceptance coverage requires exact source/command evidence or owner review."""
import asyncio
import unittest
from unittest.mock import patch

from chat import ChatError
from git_changes import ChangeError
from coding_acceptance import AcceptanceChecks
from coding_lifecycle import CodingLifecycle
from git_workspace import capture_source
from tests import test_coding_workflow as foundation


class AcceptanceTests(unittest.TestCase):
    setUp = foundation.CodingWorkflowTests.setUp
    tearDown = foundation.CodingWorkflowTests.tearDown
    git = foundation.CodingWorkflowTests.git
    handle = foundation.CodingWorkflowTests.handle
    command = foundation.CodingWorkflowTests.command

    def checks(self):
        return [{"id": "tests", "label": "Unit tests pass", "kind": "command", "command": "python -m unittest discover", "directory": "."},
                {"id": "behavior", "label": "The launch screen opens", "kind": "manual"}]

    def test_exact_command_and_source_are_required_and_changed_source_resets(self):
        acceptance = AcceptanceChecks(self.store)
        acceptance.save("owner", self.workspace, self.chat, self.checks())
        source = capture_source(self.workspace, "owner")
        proof = self.workflow.evidence("owner", self.workspace, source)
        self.assertEqual(proof["acceptance"]["pending"], 2)
        ident = self.workflow.begin("owner", self.folder, self.chat)
        self.command(ident)
        self.workflow.finish(ident, {"status": "completed"})
        proof = self.workflow.evidence("owner", self.workspace, source)
        self.assertEqual(proof["acceptance"]["passed"], 1)
        self.assertEqual(proof["acceptance"]["pending"], 1)
        (self.folder / "app.py").write_text("print('changed')\n")
        changed = self.workflow.evidence("owner", self.workspace, capture_source(self.workspace, "owner"))
        self.assertEqual(changed["acceptance"]["pending"], 2)

    def test_newer_failure_overrides_old_pass_on_same_source(self):
        acceptance = AcceptanceChecks(self.store)
        acceptance.save("owner", self.workspace, self.chat, self.checks()[:1])
        for code in (0, 1):
            ident = self.workflow.begin("owner", self.folder, self.chat)
            self.command(ident, code=code)
            self.workflow.finish(ident, {"status": "completed"})
        status = self.workflow.evidence("owner", self.workspace, capture_source(self.workspace, "owner"))["acceptance"]
        self.assertEqual(status["status"], "failed")
        self.assertEqual(status["checks"][0]["evidence"]["exit_code"], 1)

    def test_incomplete_capture_needs_a_newer_complete_matching_command(self):
        acceptance = AcceptanceChecks(self.store)
        acceptance.save("owner", self.workspace, self.chat, self.checks()[:1])
        source = capture_source(self.workspace, "owner")
        ticket = self.workflow.begin("owner", self.folder, self.chat)
        self.command(ticket)
        self.workflow.running[ticket]["limited"] = True
        self.workflow.finish(ticket, {"status": "completed"})
        self.assertEqual(self.workflow.evidence("owner", self.workspace, source)["acceptance"]["status"], "pending")
        ticket = self.workflow.begin("owner", self.folder, self.chat)
        self.command(ticket)
        self.workflow.finish(ticket, {"status": "completed"})
        self.assertEqual(self.workflow.evidence("owner", self.workspace, source)["acceptance"]["status"], "passed")

    def test_wrong_command_cwd_incomplete_receipt_or_model_claim_cannot_pass(self):
        acceptance = AcceptanceChecks(self.store)
        acceptance.save("owner", self.workspace, self.chat, self.checks()[:1])
        source = capture_source(self.workspace, "owner")
        real = {"command": "python -m unittest discover", "cwd": str(self.folder), "matches_final_source": True,
                "source_before": source["digest"], "source_after": source["digest"], "status": "completed", "exit_code": 0}
        for change in ({"command": "echo tests passed"}, {"cwd": str(self.root)}, {"matches_final_source": False},
                       {"status": "interrupted"}, {"source_before": "0" * 64}, {"exit_code": "0"}):
            proof = acceptance.status("owner", self.workspace, source, {"commands": [{**real, **change}]})
            self.assertEqual(proof["status"], "pending")
        self.assertEqual(acceptance.status("owner", self.workspace, source, {"commands": [real]})["status"], "passed")

    def test_manual_observation_requires_confirmation_and_expires_on_definition_change(self):
        acceptance = AcceptanceChecks(self.store)
        acceptance.save("owner", self.workspace, self.chat, self.checks())
        source = capture_source(self.workspace, "owner")
        self.assertFalse(acceptance.observe("owner", self.workspace, source, "behavior", True, "Opened it", lambda *_: False))
        self.assertTrue(acceptance.observe("owner", self.workspace, source, "behavior", True, "Opened on Intel Mac", lambda *_: True))
        status = acceptance.status("owner", self.workspace, source, {})
        self.assertEqual(status["passed"], 1)
        self.assertEqual(status["checks"][1]["basis"], "Owner observation")
        updated = self.checks(); updated[1]["label"] = "Opens and signs in on Intel Mac"
        acceptance.save("owner", self.workspace, self.chat, updated)
        self.assertEqual(acceptance.status("owner", self.workspace, source, {})["passed"], 0)
        with self.assertRaises(ChatError):
            acceptance.observe("owner", self.workspace, source, "tests", True, "I think it passed", lambda *_: True)
        with self.assertRaises(ChatError):
            acceptance.definitions("another", self.workspace)

    def test_invalid_checks_and_changed_definition_during_review_are_rejected(self):
        acceptance = AcceptanceChecks(self.store)
        for row in ({"label": "Bad directory", "kind": "command", "command": "test", "directory": "../other"},
                    {"label": "No command", "kind": "command"}, {"label": "Unknown", "kind": "shell"}):
            with self.assertRaises(ChatError):
                acceptance.save("owner", self.workspace, self.chat, [row])
        acceptance.save("owner", self.workspace, self.chat, self.checks())
        def change(*_):
            changed = self.checks(); changed[1]["label"] = "Revised requirement"
            acceptance.save("owner", self.workspace, self.chat, changed)
            return True
        with self.assertRaisesRegex(ChatError, "changed"):
            acceptance.observe("owner", self.workspace, capture_source(self.workspace, "owner"), "behavior", True, "Observed", change)

    def test_required_checks_block_publication_and_new_failure_invalidates_review(self):
        acceptance = AcceptanceChecks(self.store)
        acceptance.save("owner", self.workspace, self.chat, self.checks()[1:])
        (self.folder / "app.py").write_text("print('ready')\n")
        source = capture_source(self.workspace, "owner")
        async def prepare():
            return await self.workflow.prepare("owner", self.workspace, "owner/repo", "main", "Ready", "token", self.chat, self.transport)
        with self.assertRaisesRegex(ChangeError, "acceptance"):
            asyncio.run(prepare())
        acceptance.observe("owner", self.workspace, source, "behavior", True, "Checked", lambda *_: True)
        prepared = asyncio.run(prepare())
        review = self.workflow.take("owner", prepared["id"])
        acceptance.observe("owner", self.workspace, source, "behavior", False, "Found a failure", lambda *_: True)
        with self.assertRaisesRegex(ChangeError, "outcomes changed"):
            asyncio.run(self.workflow.publish("owner", self.workspace, review, "token", self.transport))
        self.assertEqual(self.published, [])

    def test_lifecycle_next_step_does_not_promote_partial_acceptance_to_complete(self):
        lifecycle = CodingLifecycle(self.store)
        lifecycle.save("owner", self.workspace, self.chat, "Fix launch", "Run tests and inspect UI")
        AcceptanceChecks(self.store).save("owner", self.workspace, self.chat, self.checks())
        result = lifecycle.status("owner", self.workspace, self.workflow, capture_source(self.workspace, "owner"), {"enabled": True, "workspace": str(self.folder)})
        self.assertEqual(result["acceptance"]["status"], "pending")
        self.assertIn("acceptance", result["next_step"])
