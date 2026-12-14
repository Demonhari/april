"""Exercise portable chat and branch handoff offline using isolated checkouts."""
import shutil
import unittest

from chat import ChatError
import git_handoff
from tests import test_coding_worktree as trees
import worktree_changes


@unittest.skipUnless(shutil.which("git"), "Git unavailable")
class Handoff(unittest.TestCase):
    setUp = trees.CodingWorktreeTests.setUp
    tearDown = trees.CodingWorktreeTests.tearDown
    git = trees.CodingWorktreeTests.git
    password = "temporary test secret"

    def copy(self):
        other = self.parent / "copy"
        self.git("worktree", "add", "-b", "feature", str(other), self.head)
        source = trees.CodingWorkspace(self.store, self.data)
        source.enable("owner", other, lambda _: True)
        return source

    def test_review_diverged_branches_keeps_independent_destination(self):
        source = self.copy()
        (source.folder / "app.py").write_text("feature\n")
        (source.folder / "new.py").write_text("feature file\n")
        self.git("add", "app.py", "new.py", cwd=source.folder)
        self.git("commit", "-m", "feature", cwd=source.folder)
        (self.folder / "app.py").write_text("primary\n")
        (self.folder / "local.py").write_text("primary file\n")
        self.git("add", "app.py", "local.py")
        self.git("commit", "-m", "primary")
        plan = worktree_changes.compare(source, self.workspace, "owner")
        self.assertEqual(plan["base"], self.head)
        self.assertEqual(plan["source_branch"], "feature")
        self.assertEqual([(r["path"], r["conflict"]) for r in plan["changes"]],
                         [("app.py", True), ("new.py", False)])
        selected = dict(source=plan["source"], destination=plan["destination"], paths=["new.py"])
        worktree_changes.transfer(source, self.workspace, "owner", selected,
                                  lambda text: "feature @" in text and "main @" in text, lambda: None)
        self.assertEqual((self.folder / "new.py").read_text(), "feature file\n")
        self.assertEqual((self.folder / "app.py").read_text(), "primary\n")
        self.assertEqual(self.git("rev-parse", "HEAD").decode().strip(), plan["target_head"])

    def test_chat_index_and_restore_guards(self):
        source = self.copy()
        chat = self.store.create("owner")
        for i in range(9):
            ident, _ = self.store.start("owner", chat, str(i))
            self.store.save("owner", chat, ident, "answer", "stopped" if i == 8 else "complete")
        (source.folder / "app.py").write_text("index\n")
        self.git("add", "app.py", cwd=source.folder)
        (source.folder / "app.py").write_text("later\n")
        data = git_handoff.export(self.store, source, "owner", chat, self.password, True, lambda _: True)

        def restore(owner="owner", approve=lambda _: True, payload=data):
            return git_handoff.restore(self.store, self.workspace, owner, payload, self.password, approve, lambda: None)
        with self.assertRaises(ChatError):
            restore("other")
        with self.assertRaises(ChatError):
            restore(payload=data[:-1] + bytes([data[-1] ^ 1]))
        self.assertFalse(restore(approve=lambda _: False))
        self.assertEqual(len(self.store.list("owner")), 1)
        result = restore(approve=lambda diff: "+index" in diff)
        self.assertEqual((self.folder / "app.py").read_text(), "index\n")
        self.assertNotEqual(result["chat_id"], chat)
        rows = self.store.messages("owner", result["chat_id"])
        self.assertEqual(len(rows), 18)
        self.assertEqual(rows[-1]["status"], "stopped")
        (self.folder / "app.py").write_text("locally edited")
        with self.assertRaises(ChatError):
            restore()
        self.assertEqual(len(self.store.list("owner")), 2)
