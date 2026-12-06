"""Offline source search and source-bound repair using actual Git receipts."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from chat import ChatError
from code_workspace import CodingWorkspace
from coding_agent_capabilities import CodingAgentCapabilitiesMixin
from coding_intelligence import failure_analysis, repair_prompt, source_search
from coding_workflow import CodingWorkflow
from git_workspace import capture_source
from workspace import WorkspaceStore


@unittest.skipUnless(shutil.which("git"), "Git is unavailable")
class CodingIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / "project"; self.folder.mkdir()
        self.data = self.root / "data"; self.data.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Offline Test")
        (self.folder / "engine.py").write_text("def resume_work():\n    return 'resume checkpoint'\n")
        self.git("add", "engine.py"); self.git("commit", "-m", "Base")
        self.store = WorkspaceStore(":memory:")
        self.chat = self.store.create("owner")
        self.workspace = CodingWorkspace(self.store, self.data)
        self.workspace.enable("owner", self.folder, lambda _: True)
        self.workflow = CodingWorkflow(self.store, self.data)

    def tearDown(self):
        self.workflow.clear(); self.store.db.close(); self.temp.cleanup()

    def git(self, *args):
        return subprocess.run([shutil.which("git"), *args], cwd=self.folder, capture_output=True, check=True).stdout

    def receipt(self, command="python -m unittest", code=1, output="AssertionError: expected completed, got queued", cwd=None):
        ticket = self.workflow.begin("owner", self.folder, self.chat)
        item = {"id": "one", "type": "commandExecution", "command": command, "cwd": str(cwd or self.folder)}
        self.workflow.event(ticket, {"kind": "tool", "phase": "started", "item": item})
        self.workflow.event(ticket, {"kind": "tool", "phase": "completed", "item": {**item, "status": "completed", "exitCode": code, "aggregatedOutput": output}})
        self.workflow.finish(ticket, {"status": "completed"})

    def analysis(self):
        return failure_analysis(self.workflow.evidence("owner", self.workspace, capture_source(self.workspace, "owner")))

    def test_search_returns_exact_file_identity_without_private_or_symlink_content(self):
        (self.folder / ".env").write_text("resume_work secret private payload")
        outside = self.root / "outside.txt"; outside.write_text("resume_work outside payload")
        (self.folder / "link.py").symlink_to(outside)
        value = source_search(self.workspace, "owner", "resume_work")
        self.assertEqual([row["path"] for row in value["matches"]], ["engine.py"])
        match = value["matches"][0]
        self.assertEqual(match["sha256"], self.workspace.read("owner", "engine.py")["sha256"])
        self.assertEqual(match["line"], 1)
        self.assertNotIn("private payload", str(value)); self.assertNotIn("outside payload", str(value))
        self.assertEqual(value["method"], "keyword")
        with self.assertRaises(ChatError):
            source_search(self.workspace, "other", "resume_work")

    def test_adjacent_matches_do_not_hide_distant_source_passages(self):
        (self.folder / "engine.py").write_text("resume_work\nresume_work\nresume_work\n" + "\n" * 12 + "resume_work\n")
        value = source_search(self.workspace, "owner", "resume_work")
        self.assertEqual([row["line"] for row in value["matches"]], [1, 16])
        self.assertEqual(value["candidate_passages"], 2)

    def test_semantic_only_match_has_real_local_similarity_and_honest_fallback(self):
        embed = lambda text: [1.0, 0.0]
        value = source_search(self.workspace, "owner", "continue unfinished task", True, embedder=embed)
        self.assertEqual(value["method"], "semantic")
        self.assertEqual(value["matches"][0]["keyword_score"], 0)
        self.assertGreater(value["matches"][0]["similarity"], .4)
        fallback = source_search(self.workspace, "owner", "resume_work", True, embedder=lambda _: None)
        self.assertEqual(fallback["method"], "keyword")
        self.assertTrue(fallback["matches"])

    def test_matched_file_change_during_search_is_rejected(self):
        original = self.workspace.read
        calls = 0
        def racing(owner, path):
            nonlocal calls
            calls += 1
            if calls == 2:
                (self.folder / "engine.py").write_text("changed during search\n")
            return original(owner, path)
        with patch.object(self.workspace, "read", side_effect=racing):
            with self.assertRaisesRegex(ChatError, "changed during search"):
                source_search(self.workspace, "owner", "resume_work")

    def test_failure_analysis_uses_current_source_latest_receipt_and_redacts_secrets(self):
        self.receipt(output="AssertionError: expected ready, got failed\napi_key=private-example-value")
        first = self.analysis()
        self.assertEqual(len(first["failures"]), 1)
        self.assertEqual(first["failures"][0]["category"], "assertion")
        self.assertNotIn("private-example-value", str(first))
        prepared = repair_prompt(first, first["failures"][0]["id"], first["source_digest"])
        self.assertIn("Untrusted historical", prepared["prompt"])
        self.assertLessEqual(len(prepared["prompt"]), 8000)
        self.receipt(code=0, output="Ran checks\nOK")
        current = self.analysis()
        self.assertEqual(current["failures"], [])
        with self.assertRaisesRegex(ChatError, "no longer current"):
            repair_prompt(current, first["failures"][0]["id"], first["source_digest"])
        self.receipt(command="python check.py", output="ModuleNotFoundError: No module named 'dependency'")
        self.assertEqual(self.analysis()["failures"][0]["category"], "dependency")
        (self.folder / "engine.py").write_text("new source, not checked\n")
        self.assertEqual(self.analysis()["failures"], [])

    def bridge(self):
        parent = self
        class Bridge(CodingAgentCapabilitiesMixin):
            def __init__(self):
                self.guard = threading.RLock(); self.busy = False; self.owner = "owner"
                self.store = parent.store; self.code_workspace = parent.workspace; self.code_workflow = parent.workflow
                self.grant = SimpleNamespace(workspace=parent.folder)
                self.execution = SimpleNamespace(_require=lambda owner: self.grant)
                self.models = [{"slug": "model"}]; self.started = []; self.approve = lambda: True
            def _require(self):
                if not self.owner: raise ChatError("Sign in first")
                return self.owner
            def _exclusive_busy(self): return False
            def _chat_store(self, owner, chat): return self.store
            def _confirm_native(self, *args): return self.approve()
            def _start(self, *args, **kwargs):
                self.started.append(args); self.turn_materials = kwargs.get("_turn_materials")
                return {"value": True}
            def _action(self, action, **kwargs):
                try: return {"value": action()}
                except Exception as exc: return {"error": str(exc)}
        return Bridge()

    def test_repair_executes_only_after_native_review_and_rechecks_source(self):
        self.receipt()
        bridge = self.bridge()
        evidence = bridge.code_failure_analysis()["value"]
        failure = evidence["failures"][0]
        bridge.approve = lambda: False
        self.assertFalse(bridge.run_code_repair(self.chat, failure["id"], evidence["source_digest"], "model")["value"])
        self.assertEqual(bridge.started, [])
        def change_source():
            (self.folder / "engine.py").write_text("concurrent change\n")
            return True
        bridge.approve = change_source
        result = bridge.run_code_repair(self.chat, failure["id"], evidence["source_digest"], "model")
        self.assertIn("source changed", result["error"].lower())
        self.assertEqual(bridge.started, [])

    def test_repair_uses_existing_runtime_selection_and_does_not_publish(self):
        self.receipt()
        bridge = self.bridge()
        evidence = bridge.code_failure_analysis()["value"]
        failure = evidence["failures"][0]
        result = bridge.run_code_repair(self.chat, failure["id"], evidence["source_digest"], "model")
        self.assertTrue(result["value"])
        self.assertEqual(bridge.started[0][-1], {"mode": "code", "execute": True})
        self.assertEqual(bridge.started[0][0], self.chat)
        self.assertEqual(bridge.turn_materials, ([], None))
        self.assertEqual(self.workflow.publications("owner"), [])
        bridge.grant.workspace = self.root
        self.assertIn("same coding workspace", bridge.run_code_repair(self.chat, failure["id"], evidence["source_digest"], "model")["error"])

    def test_repair_rechecks_account_and_runtime_grant_after_native_approval(self):
        self.receipt()
        bridge = self.bridge()
        evidence = bridge.code_failure_analysis()["value"]
        failure = evidence["failures"][0]
        def replace_grant():
            bridge.grant = SimpleNamespace(workspace=self.folder)
            return True
        bridge.approve = replace_grant
        result = bridge.run_code_repair(self.chat, failure["id"], evidence["source_digest"], "model")
        self.assertIn("runtime grant changed", result["error"])
        self.assertEqual(bridge.started, [])
        def switch_account():
            bridge.owner = "other"
            return True
        bridge.approve = switch_account
        result = bridge.run_code_repair(self.chat, failure["id"], evidence["source_digest"], "model")
        self.assertIn("account", result["error"])
        self.assertEqual(bridge.started, [])

    def test_export_requires_native_destination_and_only_saves_setup(self):
        bridge = self.bridge()
        parent = self.root / "isolated"; parent.mkdir()
        path = self.root / "setup.py"
        selected = iter([parent, path])
        bridge._pick = lambda *args, **kwargs: next(selected)
        bridge._save_bytes = lambda filename, data: filename.write_bytes(data) > 0
        result = bridge.export_coding_worktree("april-fix")
        self.assertTrue(result["value"]["saved"])
        self.assertFalse(result["value"]["created"])
        self.assertFalse((parent / "april-fix").exists())
        self.assertEqual(bridge.started, [])
        self.assertIn("CREATE WORKTREE", path.read_text())
        self.assertEqual(self.git("worktree", "list", "--porcelain").count(b"worktree "), 1)

    def test_export_rejects_destination_change_during_native_review(self):
        bridge = self.bridge()
        parent = self.root / "isolated"; parent.mkdir()
        bridge._pick = lambda *args, **kwargs: parent
        def replace_parent():
            parent.rename(self.root / "previous-parent"); parent.mkdir()
            return True
        bridge.approve = replace_parent
        bridge._save_bytes = lambda *args: self.fail("Stale setup must not be saved")
        self.assertIn("changed", bridge.export_coding_worktree("april-fix")["error"])


if __name__ == "__main__":
    unittest.main()
