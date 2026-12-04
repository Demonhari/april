"""Offline workspace edits, rollback conflicts, path boundaries and Git safety."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from chat import ChatError
from code_workspace import CodingWorkspace
from workspace import WorkspaceStore


class CodingWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / "project"; self.folder.mkdir()
        self.data = self.root / "april-data"; self.data.mkdir()
        self.store = WorkspaceStore(":memory:")
        self.editor = CodingWorkspace(self.store, self.data)
        self.editor.enable("owner", self.folder, lambda _: True)
        (self.folder / "main.py").write_text("print('before')\n")

    def tearDown(self):
        self.store.db.close(); self.temp.cleanup()

    def test_save_checkpoint_rollback_preserves_new_files(self):
        before = self.editor.read("owner", "main.py")
        saved = self.editor.save("owner", "main.py", "print('after')\n", before["sha256"])
        (self.folder / "new.py").write_text("keep me\n")
        preview = self.editor.rollback_preview("owner", saved["checkpoint"])
        self.assertIn("print('before')", preview["diff"])
        self.assertIn("print('after')", preview["diff"])
        result = self.editor.rollback("owner", saved["checkpoint"], lambda _: True)
        self.assertEqual(result["restored"], 1)
        self.assertEqual((self.folder / "main.py").read_text(), before["body"])
        self.assertEqual((self.folder / "new.py").read_text(), "keep me\n")
        self.assertEqual(len(self.editor.list_checkpoints("owner")), 2)

    def test_stale_save_and_changed_after_approval_are_rejected(self):
        before = self.editor.read("owner", "main.py")
        (self.folder / "main.py").write_text("other edit\n")
        with self.assertRaisesRegex(ChatError, "changed"):
            self.editor.save("owner", "main.py", "overwrite", before["sha256"])
        current = self.editor.read("owner", "main.py")
        saved = self.editor.save("owner", "main.py", "edited\n", current["sha256"])
        def approve(_):
            (self.folder / "main.py").write_text("concurrent edit\n")
            return True
        with self.assertRaisesRegex(ChatError, "changed again"):
            self.editor.rollback("owner", saved["checkpoint"], approve)
        self.assertEqual((self.folder / "main.py").read_text(), "concurrent edit\n")

    def test_owner_scope_and_private_paths(self):
        for name in (".env", "credentials.json", "access-token.txt", "auth.json", "id_rsa", "key.pem"):
            (self.folder / name).write_text("PRIVATE")
            with self.assertRaises(ChatError):
                self.editor.read("owner", name)
        for name in (".ssh", ".aws"):
            directory = self.folder / name; directory.mkdir()
            (directory / "data").write_text("PRIVATE")
        files = self.editor.tree("owner")["files"]
        self.assertEqual([row["path"] for row in files], ["main.py"])
        for path in ("../outside", "/etc/passwd", "a/../main.py", "main.py/", ".ssh/data"):
            with self.assertRaises(ChatError):
                self.editor.read("owner", path)
        with self.assertRaises(ChatError):
            self.editor.read("different-account", "main.py")

    def test_symlink_parents_and_leaves_never_read_or_overwrite_targets(self):
        external = self.root / "outside"; external.mkdir()
        (external / "secret.txt").write_text("do not touch")
        (self.folder / "linked").symlink_to(external, target_is_directory=True)
        (self.folder / "linked.txt").symlink_to(external / "secret.txt")
        for path in ("linked/secret.txt", "linked.txt"):
            with self.assertRaises(ChatError):
                self.editor.read("owner", path)
            with self.assertRaises(ChatError):
                self.editor._write("owner", path, "oops", None)
        self.assertEqual((external / "secret.txt").read_text(), "do not touch")

    def test_parent_swap_after_open_does_not_follow_new_link(self):
        sub = self.folder / "src"; sub.mkdir(); (sub / "a.txt").write_text("before")
        external = self.root / "external"; external.mkdir(); (external / "a.txt").write_text("private")
        before = self.editor.read("owner", "src/a.txt")
        real_open = os.open
        switched = False
        def open_with_swap(path, flags, *args, **kwargs):
            nonlocal switched
            fd = real_open(path, flags, *args, **kwargs)
            if path == "src" and flags & os.O_DIRECTORY and not switched:
                switched = True
                sub.rename(self.folder / "previous-src")
                sub.symlink_to(external, target_is_directory=True)
            return fd
        with patch("code_workspace.os.open", side_effect=open_with_swap):
            self.editor._write("owner", "src/a.txt", "safe", before["sha256"])
        self.assertEqual((external / "a.txt").read_text(), "private")
        self.assertEqual((self.folder / "previous-src/a.txt").read_text(), "safe")

    def test_root_replacement_revokes_grant(self):
        moved = self.root / "moved"; self.folder.rename(moved); self.folder.mkdir()
        (self.folder / "main.py").write_text("new folder")
        with self.assertRaisesRegex(ChatError, "changed"):
            self.editor.read("owner", "main.py")
        self.assertFalse(self.editor.status("owner")["enabled"])

    def test_deleted_file_restore_and_explicit_checkpoint_removal(self):
        checkpoint = self.editor.checkpoint("owner")
        (self.folder / "main.py").unlink()
        self.editor.seal("owner", checkpoint["id"])
        self.assertEqual(self.editor.rollback("owner", checkpoint["id"], lambda _: True)["restored"], 1)
        self.editor.remove_checkpoint("owner", checkpoint["id"])
        self.assertNotIn(checkpoint["id"], [row["id"] for row in self.editor.list_checkpoints("owner")])

    @unittest.skipUnless(shutil.which("git"), "Git is unavailable")
    def test_partial_clone_is_refused_without_lazy_fetch(self):
        subprocess.run([shutil.which("git"), "init"], cwd=self.folder, capture_output=True, check=True)
        subprocess.run([shutil.which("git"), "config", "remote.origin.promisor", "true"], cwd=self.folder, check=True)
        result = self.editor.git("owner")
        self.assertFalse(result["repository"])
        self.assertIn("partial clone", result["note"])

    @unittest.skipUnless(shutil.which("git"), "Git is unavailable")
    def test_git_diff_never_executes_repository_clean_filters(self):
        def git(*args):
            return subprocess.run([shutil.which("git"), *args], cwd=self.folder, capture_output=True, check=True)
        git("init"); git("config", "user.email", "test@example.invalid"); git("config", "user.name", "APRIL Test")
        git("add", "main.py"); git("commit", "-m", "Initial")
        (self.folder / "main.py").write_text("print('staged')\n")
        git("add", "main.py")
        (self.folder / "main.py").write_text("print('working')\n")
        (self.folder / ".gitattributes").write_text("*.py filter=unsafe\n")
        # The command is deliberately hostile test data, never run by APRIL.
        git("config", "filter.unsafe.clean", "touch FILTER_RAN; cat")
        (self.folder / "credentials.txt").write_text("PRIVATE")
        result = self.editor.git("owner")
        self.assertTrue(result["repository"])
        self.assertIn("MM main.py", result["status"])
        self.assertIn("print('working')", result["diff"])
        self.assertIn("print('before')", result["staged_diff"])
        self.assertNotIn("credentials", result["status"])
        self.assertFalse((self.folder / "FILTER_RAN").exists())
        self.assertFalse(result["limited"])


if __name__ == "__main__":
    unittest.main()
