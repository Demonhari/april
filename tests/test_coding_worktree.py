"""Run exported local setup offline against real Git, including hostile filters."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from chat import ChatError
from code_workspace import CodingWorkspace
from coding_worktree import program, validate_plan, worktree_plan
from workspace import WorkspaceStore


@unittest.skipUnless(shutil.which("git"), "Git is unavailable")
class CodingWorktreeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.folder = self.root / "project"; self.folder.mkdir()
        self.parent = self.root / "isolated"; self.parent.mkdir()
        self.data = self.root / "data"; self.data.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Offline Test")
        (self.folder / "app.py").write_text("print('committed source')\n")
        (self.folder / "asset.bin").write_bytes(b"\0safe binary\xff")
        (self.folder / "run.sh").write_text("#!/bin/sh\nexit 0\n"); (self.folder / "run.sh").chmod(0o755)
        (self.folder / ".gitattributes").write_text("*.py filter=hostile\n")
        self.git("add", "app.py", "asset.bin", "run.sh", ".gitattributes"); self.git("commit", "-m", "Base")
        self.head = self.git("rev-parse", "HEAD").decode().strip()
        self.store = WorkspaceStore(":memory:")
        self.workspace = CodingWorkspace(self.store, self.data)
        self.workspace.enable("owner", self.folder, lambda _: True)

    def tearDown(self):
        self.store.db.close(); self.temp.cleanup()

    def git(self, *args, cwd=None):
        return subprocess.run([shutil.which("git"), *args], cwd=cwd or self.folder, capture_output=True, check=True).stdout

    def run_program(self, plan, answer="CREATE WORKTREE\n"):
        path = self.root / "worktree-setup.py"; path.write_bytes(program(plan))
        return subprocess.run([sys.executable, str(path)], input=answer, text=True, capture_output=True, timeout=30)

    def test_native_worktrees_and_reviewed_file_transfer(self):
        from coding_agent_capabilities import CodingAgentCapabilitiesMixin
        from code_projects import CodeProjects
        from types import SimpleNamespace
        class Local:
            def __init__(self,directory): pass
            def enable(self,owner,folder,confirm):
                self.workspace=folder
                assert confirm("Grant")
            def status(self): return dict(running=False,workspace=str(self.workspace))
            def _require(self,owner): return self
            def revoke(self): pass
        b=CodingAgentCapabilitiesMixin()
        b.code_projects=CodeProjects(self.data,factory=Local)
        b.execution=SimpleNamespace(status=lambda:{})
        b._action=lambda f:f()
        b.code_workspace=self.workspace
        b.store=self.store
        b._pick=lambda *_:self.parent
        b._require=lambda:"owner"
        b._confirm_native=lambda *_:False
        self.assertFalse(b.create_worktrees("parallel",2))
        self.assertFalse(list(self.parent.iterdir()))
        b._confirm_native=lambda *_:True
        self.assertEqual(len(b.create_worktrees("parallel",2)),2)
        items=b.code_projects.view("owner")["projects"]
        self.assertEqual(len(items),2)
        for item in items:
            self.assertEqual(self.git("rev-parse","HEAD",cwd=item["folder"]).decode().strip(),self.head)
        source=Path(items[0]["folder"])/"app.py"
        source.write_text("updated")
        b._confirm_native=lambda *_:False
        self.assertFalse(b.transfer_worktree_file(items[0]["id"],"app.py","back"))
        self.assertNotEqual((self.folder/"app.py").read_text(),"updated")
        b._confirm_native=lambda *_:True
        result=b.transfer_worktree_file(items[0]["id"],"app.py","back")
        self.assertTrue(result["checkpoint"])
        self.assertEqual((self.folder/"app.py").read_text(),"updated")
        self.assertNotEqual((Path(items[1]["folder"])/"app.py").read_text(),"updated")

    def test_actual_worktree_copies_exact_raw_commit_without_filters_hooks_or_dirty_changes(self):
        sentinel = self.root / "filter-ran"
        self.git("config", "filter.hostile.smudge", "touch " + str(sentinel))
        self.git("config", "filter.hostile.process", "touch " + str(sentinel))
        self.git("config", "filter.hostile.required", "true")
        hook = self.folder / ".git" / "hooks" / "post-checkout"
        hook.write_text("#!/bin/sh\ntouch '" + str(sentinel) + "'\n"); hook.chmod(0o755)
        (self.folder / "app.py").write_text("uncommitted remains here\n")
        plan = worktree_plan(self.workspace, "owner", self.parent, "april-fix")
        self.assertFalse((self.parent / "april-fix").exists())
        self.assertGreater(plan["uncommitted_changes"], 0)
        result = self.run_program(plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        target = self.parent / "april-fix"
        self.assertEqual((target / "app.py").read_text(), "print('committed source')\n")
        self.assertEqual((target / "asset.bin").read_bytes(), b"\0safe binary\xff")
        self.assertTrue((target / "run.sh").stat().st_mode & 0o111)
        self.assertEqual((self.folder / "app.py").read_text(), "uncommitted remains here\n")
        self.assertFalse(sentinel.exists())
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=target).decode().strip(), self.head)
        self.assertIn(str(target).encode(), self.git("worktree", "list", "--porcelain"))
        self.assertIn("one local coding task", result.stdout)
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD").decode().strip(), "main")

    def test_stale_head_and_destination_replacement_stop_before_creation(self):
        plan = worktree_plan(self.workspace, "owner", self.parent, "april-fix")
        self.git("commit", "--allow-empty", "-m", "Concurrent commit")
        result = self.run_program(plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HEAD changed", result.stderr)
        self.assertFalse((self.parent / "april-fix").exists())
        plan = worktree_plan(self.workspace, "owner", self.parent, "april-fix")
        self.parent.rename(self.root / "old-parent"); self.parent.mkdir()
        result = self.run_program(plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("replaced", result.stderr)
        self.assertFalse((self.parent / "april-fix").exists())

    def test_cancel_and_existing_destination_never_mutate(self):
        plan = worktree_plan(self.workspace, "owner", self.parent, "april-fix")
        self.assertEqual(self.run_program(plan, "cancel\n").returncode, 0)
        self.assertFalse((self.parent / "april-fix").exists())
        target = self.parent / "april-fix"; target.mkdir(); (target / "keep.txt").write_text("keep")
        self.assertNotEqual(self.run_program(plan).returncode, 0)
        self.assertEqual((target / "keep.txt").read_text(), "keep")
        with self.assertRaisesRegex(ChatError, "already exists"):
            worktree_plan(self.workspace, "owner", self.parent, "april-fix")

    def test_protected_paths_symlinks_and_unsafe_destinations_are_rejected(self):
        (self.folder / "unsafe").symlink_to(self.root / "outside")
        self.git("add", "unsafe"); self.git("commit", "-m", "Symlink")
        with self.assertRaises(ChatError):
            worktree_plan(self.workspace, "owner", self.parent, "april-fix")
        for name in ("../escape", "--option", "x/y", "x\\y", "", "a\nb"):
            with self.assertRaises(ChatError):
                worktree_plan(self.workspace, "owner", self.parent, name)
        with self.assertRaisesRegex(ChatError, "outside"):
            worktree_plan(self.workspace, "owner", self.folder, "nested")

    def test_review_validation_checks_source_and_parent_identity(self):
        plan = worktree_plan(self.workspace, "owner", self.parent, "april-fix")
        validate_plan(self.workspace, "owner", plan)
        (self.folder / "app.py").write_text("edited after native review\n")
        with self.assertRaisesRegex(ChatError, "changed"):
            validate_plan(self.workspace, "owner", plan)
        with self.assertRaises(ChatError):
            validate_plan(self.workspace, "other", plan)

    def test_worktree_metadata_symlink_is_rejected_before_any_outside_write(self):
        outside = self.root / "outside-metadata"; outside.mkdir()
        metadata = self.folder / ".git" / "worktrees"
        metadata.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ChatError):
            worktree_plan(self.workspace, "owner", self.parent, "april-fix")
        metadata.unlink()
        plan = worktree_plan(self.workspace, "owner", self.parent, "april-fix")
        metadata.symlink_to(outside, target_is_directory=True)
        result = self.run_program(plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertFalse((self.parent / "april-fix").exists())
        self.assertIn("metadata changed", result.stderr)

    def test_existing_worktree_metadata_parent_is_pinned(self):
        metadata = self.folder / ".git" / "worktrees"; metadata.mkdir()
        plan = worktree_plan(self.workspace, "owner", self.parent, "april-fix")
        self.assertIsNotNone(plan["worktrees_identity"])
        metadata.rename(self.folder / ".git" / "previous-worktrees"); metadata.mkdir()
        result = self.run_program(plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(metadata.iterdir()), [])
        self.assertFalse((self.parent / "april-fix").exists())

    def test_common_directory_indirection_is_rejected_before_git_mutation(self):
        plan = worktree_plan(self.workspace, "owner", self.parent, "april-fix")
        common = self.folder / ".git" / "commondir"
        outside = self.root / "other-git"; shutil.copytree(self.folder / ".git", outside)
        common.write_text(str(outside))
        with self.assertRaisesRegex(ChatError, "indirection"):
            worktree_plan(self.workspace, "owner", self.parent, "april-fix")
        result = self.run_program(plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("indirection", result.stderr)
        self.assertFalse((self.parent / "april-fix").exists())
        self.assertFalse((outside / "worktrees").exists())


if __name__ == "__main__":
    unittest.main()
