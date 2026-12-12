"""Saved goals, exact-source evidence and credential-free pinned checkout."""
import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from chat import ChatError
from coding_lifecycle import CodingLifecycle, goal_prompt
from coding_lifecycle_capabilities import CodingLifecycleMixin
from git_workspace import capture_source
from repository_bootstrap import clone_plan, program, PROGRAM
from tests import test_coding_workflow as foundation


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    setUp = foundation.CodingWorkflowTests.setUp
    tearDown = foundation.CodingWorkflowTests.tearDown
    git = foundation.CodingWorkflowTests.git
    handle = foundation.CodingWorkflowTests.handle
    command = foundation.CodingWorkflowTests.command
    prepare = foundation.CodingWorkflowTests.prepare

    async def test_saved_goal_survives_reopen_and_only_matches_exact_source_and_ci(self):
        lifecycle = CodingLifecycle(self.store)
        goal = lifecycle.save("owner", self.workspace, self.chat, "Fix the API", "Run compatibility tests", "owner/repo", "main")
        self.assertIn("compatibility tests", goal_prompt(goal))
        self.assertEqual(CodingLifecycle(self.store).get("owner", self.workspace), goal)
        (self.folder / "app.py").write_text("implemented\n")
        runtime = {"enabled": True, "workspace": str(self.folder)}
        source = capture_source(self.workspace, "owner")
        status = lifecycle.status("owner", self.workspace, self.workflow, source, runtime)
        self.assertEqual(status["verification"]["commands"], [])
        ticket = self.workflow.begin("owner", self.folder, self.chat)
        self.command(ticket)
        self.workflow.finish(ticket, {"status": "completed"})
        status = lifecycle.status("owner", self.workspace, self.workflow, source, runtime)
        self.assertEqual(status["verification"]["successful_commands"], 1)
        review = await self.prepare()
        published = await self.workflow.publish("owner", self.workspace, self.workflow.take("owner", review["id"]), "token", self.transport)
        receipt = self.workflow.publication("owner", published["id"])
        checks = {"publication_id": receipt["id"], "commit": receipt["commit"], "checked_at": 123, "ci_state": "failed", "checks": [{"name": "tests", "state": "failure"}]}
        with self.assertRaisesRegex(ChatError, "does not match"):
            lifecycle.record_ci("owner", receipt, {**checks, "commit": "0" * 40})
        lifecycle.record_ci("owner", receipt, checks)
        status = lifecycle.status("owner", self.workspace, self.workflow, source, runtime)
        self.assertEqual(status["publication"]["commit"], receipt["commit"])
        self.assertEqual(status["ci"]["ci_state"], "failed")
        lifecycle.save("owner", self.workspace, self.chat, "Same source, new target", "Run compatibility tests", "owner/another", "main")
        status = lifecycle.status("owner", self.workspace, self.workflow, source, runtime)
        self.assertIsNone(status["publication"])
        self.assertIsNone(status["ci"])
        (self.folder / "app.py").write_text("later unverified source\n")
        status = lifecycle.status("owner", self.workspace, self.workflow, capture_source(self.workspace, "owner"), runtime)
        self.assertEqual(status["verification"]["commands"], [])
        self.assertIsNone(status["publication"])
        self.assertIsNone(status["ci"])

    def test_goal_requires_owned_chat_folder_and_bounded_verification(self):
        lifecycle = CodingLifecycle(self.store)
        with self.assertRaises(ChatError):
            lifecycle.save("other", self.workspace, self.chat, "Goal", "Tests")
        for goal, verification, repo, branch in [("", "Tests", "", "main"), ("Goal", "", "", "main"),
                ("Goal", "Tests", "owner/repo", "--injected"), ("Goal", "Tests", "https://github.com/owner/repo?token=x", "main")]:
            with self.subTest(goal=goal, verification=verification, branch=branch):
                with self.assertRaises(ChatError):
                    lifecycle.save("owner", self.workspace, self.chat, goal, verification, repo, branch)
        self.assertIsNone(lifecycle.get("owner", self.workspace))

    def test_saved_goal_remains_available_when_git_snapshot_is_unavailable(self):
        lifecycle = CodingLifecycle(self.store)
        lifecycle.save("owner", self.workspace, self.chat, "Local goal", "Inspect command output")
        class Host(CodingLifecycleMixin):
            def _require(self): return "owner"
            def _action(self, fn): return fn()
        host = Host(); host.store = self.store; host.code_workspace = self.workspace
        host.execution = SimpleNamespace(status=lambda: {"enabled": True, "workspace": str(self.folder)})
        with patch("coding_lifecycle_capabilities.capture_source", side_effect=ChatError("No Git repository")):
            status = host.code_goal_status()
        self.assertEqual(status["goal"]["goal"], "Local goal")
        self.assertEqual(status["source"]["error"], "No Git repository")
        self.assertIsNone(status["publication"])
        self.assertEqual(status["verification"]["commands"], [])


class CheckoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.parent = Path(self.temp.name)
        self.plan = clone_plan("owner/project", "main", "a" * 40, self.parent)

    def tearDown(self):
        self.temp.cleanup()

    def scope(self):
        values = {"__name__": "offline_checkout", "PLAN": self.plan}
        exec(compile(PROGRAM, "exported_checkout", "exec"), values)
        return values

    def test_optional_checkout_review_checks_manifest_hash_before_separate_confirmation(self):
        import hashlib
        script = program(self.plan, dependencies=True)
        scope = {"__name__": "test"}
        exec(compile(script, "exported_checkout", "exec"), scope)
        raw = b"example==1.0\n"
        commands = []
        def run(cmd, **kwargs):
            commands.append(cmd)
            self.assertFalse(kwargs["shell"])
            if "checkout" in cmd:
                (kwargs["cwd"] / "requirements.txt").write_bytes(raw)
            if cmd[-1].endswith(":requirements.txt"):
                blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
                return SimpleNamespace(stdout=blob.encode())
            return SimpleNamespace(stdout=b"a"*40)
        with patch("shutil.which", return_value="/usr/bin/git"), patch("subprocess.run", side_effect=run), \
                patch("builtins.input", side_effect=["CHECK OUT","NO"]) as prompt, contextlib.redirect_stdout(io.StringIO()):
            scope["main"]()
        self.assertEqual(prompt.call_count, 2)
        self.assertIn("SET UP", prompt.call_args.args[0])
        self.assertTrue(all(cmd[0] == "/usr/bin/git" for cmd in commands))
        self.assertNotIn("SET UP", program(self.plan).decode())

    def test_cancel_is_read_only_and_existing_destinations_are_rejected(self):
        self.assertIn("a" * 40, program(self.plan).decode())
        scope = self.scope()
        with patch("builtins.input", return_value="CANCEL"), patch("shutil.which", return_value="/usr/bin/git"), patch("subprocess.run") as run, contextlib.redirect_stdout(io.StringIO()):
            scope["main"]()
        run.assert_not_called()
        self.assertFalse((self.parent / "project").exists())
        (self.parent / "project").mkdir()
        with self.assertRaisesRegex(ChatError, "already exists"):
            clone_plan("owner/project", "main", "a" * 40, self.parent)

    def test_checkout_pins_commit_scrubs_tokens_and_never_invokes_shell_or_hooks(self):
        scope = self.scope()
        calls = []
        def run(command, **kwargs):
            calls.append((command, kwargs))
            return SimpleNamespace(stdout=("a" * 40 + "\n").encode(), returncode=0)
        with patch.dict(os.environ, {"GITHUB_TOKEN": "never-export", "OPENAI_API_KEY": "never-export", "GIT_CONFIG_COUNT": "999", "GIT_ASKPASS": "/untrusted"}), \
                patch("builtins.input", return_value="CHECK OUT"), patch("shutil.which", return_value="/usr/bin/git"), patch("subprocess.run", run), contextlib.redirect_stdout(io.StringIO()):
            scope["main"]()
        self.assertEqual(len(calls), 6)
        fetch = next(c for c, _ in calls if "fetch" in c)
        self.assertEqual(fetch[-1], self.plan["head"])
        self.assertIn("--no-recurse-submodules", fetch)
        for command, options in calls:
            self.assertFalse(options["shell"])
            self.assertEqual(options["cwd"], self.parent / "project")
            self.assertIn("core.hooksPath=" + os.devnull, command)
            for secret in ("GITHUB_TOKEN", "OPENAI_API_KEY", "GIT_CONFIG_COUNT", "GIT_ASKPASS"):
                self.assertNotIn(secret, options["env"])
        self.assertFalse(any("install" in c for c, _ in calls))

    def test_unexpected_commit_stops_before_checkout(self):
        scope = self.scope()
        calls = []
        def run(command, **kwargs):
            calls.append(command)
            return SimpleNamespace(stdout=("b" * 40).encode(), returncode=0)
        with patch("builtins.input", return_value="CHECK OUT"), patch("shutil.which", return_value="/usr/bin/git"), patch("subprocess.run", run), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "did not match"):
                scope["main"]()
        self.assertFalse(any("checkout" in call for call in calls))

    @unittest.skipUnless(shutil.which("git"), "Git is unavailable")
    def test_real_offline_checkout_retains_selected_commit_after_source_branch_moves(self):
        source = self.parent / "source"; source.mkdir()
        executable = shutil.which("git")
        run_process = subprocess.run
        def git(*args):
            return run_process([executable, *args], cwd=source, capture_output=True, check=True).stdout
        git("init", "-b", "main")
        (source / "app.py").write_text("reviewed source\n")
        git("add", "app.py")
        git("-c", "user.name=Offline Test", "-c", "user.email=test@example.invalid", "commit", "-m", "Reviewed source")
        head = git("rev-parse", "HEAD").decode().strip()
        (source / "app.py").write_text("newer unreviewed source\n")
        git("add", "app.py")
        git("-c", "user.name=Offline Test", "-c", "user.email=test@example.invalid", "commit", "-m", "Later source")
        self.plan["head"] = head
        scope = self.scope()
        def offline_transport(command, **kwargs):
            if "fetch" in command:
                index = command.index("fetch")
                command = command[:index] + ["-c", "protocol.file.allow=always"] + command[index:]
                command[command.index("origin")] = str(source)
            kwargs["stderr"] = subprocess.PIPE
            if kwargs.get("stdout") is None: kwargs["stdout"] = subprocess.PIPE
            return run_process(command, **kwargs)
        with patch("builtins.input", return_value="CHECK OUT"), patch("subprocess.run", offline_transport), contextlib.redirect_stdout(io.StringIO()):
            scope["main"]()
        self.assertEqual((self.parent / "project" / "app.py").read_text(), "reviewed source\n")
        actual = run_process([executable, "rev-parse", "HEAD"], cwd=self.parent / "project", capture_output=True, check=True).stdout.decode().strip()
        self.assertEqual(actual, head)

    def test_parent_replacement_and_symlink_abort(self):
        scope = self.scope()
        self.plan["parent_identity"][1] += 1
        with self.assertRaisesRegex(RuntimeError, "changed"):
            scope["checked_parent"]()
        self.plan["parent_identity"][1] -= 1
        target = self.parent / "target"; target.mkdir()
        alias = self.parent / "alias"; alias.symlink_to(target, target_is_directory=True)
        self.plan["parent"] = str(alias)
        with self.assertRaisesRegex(RuntimeError, "symbolic link"):
            scope["checked_parent"]()
