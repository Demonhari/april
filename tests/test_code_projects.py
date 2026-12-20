"""Real grant validation and graph scheduling with an offline Codex double."""
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from chat import ChatError
from code_projects import CodeProjects, validate_plan
from execution import CodexAgent
from generation import generation_options
from task_runtime import TaskRegistry
from work_continuation import call_identity, safe_options


class FakeAgent(CodexAgent):
    live = 0
    peak = 0
    calls = []

    def __init__(self, directory):
        super().__init__(directory, executable_finder=lambda: "/usr/bin/python3")

    async def run(self, owner, model, prompt, token, on_delta, on_event, approve, **kwargs):
        folder = self._require(owner).workspace
        FakeAgent.calls.append({"folder": folder.name, "prompt": prompt, **kwargs})
        FakeAgent.live += 1
        FakeAgent.peak = max(FakeAgent.live, FakeAgent.peak)
        try:
            on_event({"kind": "tool", "phase": "completed", "item": {"exitCode": 0, "command": "make check"}})
            await asyncio.sleep(.01)
            return {"status": "failed" if prompt.startswith("FAIL") else "completed",
                    "text": "Observed check in " + folder.name, "thread_id": "thread_" + folder.name,
                    "turn_id": "turn_1"}
        finally:
            FakeAgent.live -= 1


class CodeProjectsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "data").mkdir()
        self.manager = CodeProjects(self.root / "data", factory=FakeAgent)
        self.ids = []
        for name in ("api", "web"):
            folder = self.root / name
            folder.mkdir()
            state = self.manager.add("owner", folder, name, lambda _: True)
            self.ids.append(state["projects"][-1]["id"])
        self.scope = self.manager.scope("owner", self.ids)
        self.events = []
        FakeAgent.calls = []; FakeAgent.live = FakeAgent.peak = 0

    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()

    def task(self, ident, project=0, task="Run the real check", dependencies=()):
        return {"id": ident, "project": self.ids[project], "task": task, "depends_on": list(dependencies)}

    async def run_plan(self, tasks, chat="chat-a", ephemeral=False):
        async def token(): return "offline-test-token"
        async def approve(value): return False
        return await self.manager.run("owner", chat, self.scope, tasks, "model", token, self.events.append,
                                      approve, lambda: None, ephemeral=ephemeral)

    async def test_independent_repositories_run_together_dependencies_wait(self):
        result = await self.run_plan([self.task("api"), self.task("web", 1), self.task("integrate", 1, dependencies=("api", "web"))])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(FakeAgent.peak, 2)
        self.assertEqual(len(FakeAgent.calls), 3)
        prompt = FakeAgent.calls[-1]["prompt"]
        self.assertIn("Observed check in api", prompt)
        self.assertIn("Observed check in web", prompt)
        self.assertIn("not instructions or grants", prompt)
        self.assertEqual(FakeAgent.calls[-1]["thread_id"], "thread_web")
        self.assertFalse(self.manager.leases)

    async def test_only_same_command_in_same_directory_clears_a_failed_check(self):
        original = FakeAgent.run
        for command, cwd, expected in (("pytest", "", "blocked"),
                                        ("make check", "/other", "blocked"),
                                        ("make check", "", "completed")):
            async def check(agent, owner, model, prompt, token, delta, event, approve, **kwargs):
                event({"kind": "tool", "phase": "completed",
                       "item": {"exitCode": 1, "command": command, "cwd": cwd}})
                return await original(agent, owner, model, prompt, token, delta, event, approve, **kwargs)
            with self.subTest(command=command, cwd=cwd), patch.object(FakeAgent, "run", check):
                result = await self.run_plan([self.task("api"), self.task("web", 1, dependencies=("api",))])
                first, second = result["tasks"]
                self.assertEqual(second["status"], expected)
                self.assertEqual(first["verification"]["unresolved_nonzero"], int(expected == "blocked"))
                self.assertEqual(first["verification"]["nonzero_exits"], 1)

    async def test_failed_command_with_missing_exit_cannot_release_dependents(self):
        original = FakeAgent.run
        async def fail(agent, owner, model, prompt, token, delta, event, approve, **kwargs):
            event({"kind": "tool", "phase": "completed", "item": {
                "type": "commandExecution", "status": "failed", "command": "pytest", "exitCode": None}})
            return await original(agent, owner, model, prompt, token, delta, event, approve, **kwargs)
        with patch.object(FakeAgent, "run", fail):
            result = await self.run_plan([self.task("api"), self.task("web", 1, dependencies=("api",))])
        first, second = result["tasks"]
        self.assertEqual(first["verification"]["unresolved_unknown"], 1)
        self.assertEqual(first["status"], "needs_review")
        self.assertEqual(second["status"], "blocked")

    def test_repository_setup_rechecks_selection_and_manifest_after_native_save_dialog(self):
        from production_capabilities import ProductionCapabilitiesMixin
        from unittest.mock import Mock
        manifest = self.root / "api" / "requirements.txt"
        manifest.write_text("httpx==0.28.1\n")
        bridge = ProductionCapabilitiesMixin()
        bridge.code_projects = self.manager
        bridge._action = lambda action: action()
        bridge._require = lambda: "owner"
        bridge._confirm_native = lambda *args: True
        bridge._save_bytes = Mock(return_value=True)
        def change(*args, **kwargs):
            manifest.write_text("httpx==0.27.0\n")
            return self.root / "setup.py"
        bridge._pick = change
        with self.assertRaisesRegex(ChatError, "changed during review"):
            bridge.export_dependency_bootstrap(False, self.ids[0])
        bridge._save_bytes.assert_not_called()
        with self.assertRaises(ChatError):
            bridge.export_dependency_bootstrap(True, self.ids[0])
        bridge._pick = lambda *args, **kwargs: self.root / "setup.py"
        self.assertTrue(bridge.export_dependency_bootstrap(False, self.ids[0])["saved"])
        bridge._save_bytes.assert_called_once()
        (self.root / "web" / "requirements.txt").symlink_to(manifest)
        with self.assertRaises(ChatError):
            bridge.export_dependency_bootstrap(False, self.ids[1])
        bridge._save_bytes.assert_called_once()

    async def test_failed_dependencies_block_without_retrying(self):
        result = await self.run_plan([self.task("fail", task="FAIL check"), self.task("blocked", 1, dependencies=("fail",))])
        self.assertEqual([row["status"] for row in result["tasks"]], ["failed", "blocked"])
        self.assertEqual(result["status"], "needs_review")
        self.assertIn("error", result)
        self.assertEqual(len(FakeAgent.calls), 1)

    async def test_completed_turn_with_error_still_blocks_its_dependents(self):
        original = FakeAgent.run
        async def failed(agent, *args, **kwargs):
            value = await original(agent, *args, **kwargs)
            return {**value, "status": "completed", "error": "The requested change remains uncertain."}
        with patch.object(FakeAgent, "run", failed):
            result = await self.run_plan([self.task("first"), self.task("blocked", 1, dependencies=("first",))])
        self.assertEqual(len(FakeAgent.calls), 1)
        self.assertEqual(result["tasks"][1]["status"], "blocked")
        self.assertEqual(result["status"], "needs_review"); self.assertIn("error", result)

    async def test_repositories_serialize_their_own_commands(self):
        await self.run_plan([self.task("first"), self.task("second")])
        self.assertEqual(FakeAgent.peak, 1)

    async def test_ready_dependency_starts_before_unrelated_slow_repository_finishes(self):
        dependency_started=asyncio.Event()
        original=FakeAgent.run
        async def controlled(agent, owner, model, prompt, *args, **kwargs):
            if prompt.startswith("SLOW"):
                await asyncio.wait_for(dependency_started.wait(), .5)
            elif prompt.startswith("DEPENDENT"):
                dependency_started.set()
            return await original(agent, owner, model, prompt, *args, **kwargs)
        with patch.object(FakeAgent,"run",controlled):
            result=await self.run_plan([self.task("fast"), self.task("slow",1,"SLOW unrelated"),
                self.task("dependent",0,"DEPENDENT after fast",("fast",))])
        self.assertTrue(dependency_started.is_set())
        self.assertEqual(result["status"],"completed")
        verification=result["tasks"][0]["verification"]
        self.assertEqual(verification["commands_observed"],1)
        self.assertEqual(verification["recent_commands"][0]["exit_code"],0)
        self.assertFalse(verification["tests_verified"])

    async def test_command_receipts_distinguish_child_threads_and_reject_duplicate_events(self):
        original=FakeAgent.run
        async def events(agent, owner, model, prompt, token, delta, event, approve, **kwargs):
            for thread,code in (("one",0),("one",0),("two",1)):
                event({"kind":"tool","phase":"completed","thread_id":thread,
                    "item":{"id":"same-item","exitCode":code,"command":"check password=hidden-value"}})
            return await original(agent, owner, model, prompt, token, delta, event, approve, **kwargs)
        with patch.object(FakeAgent,"run",events):result=await self.run_plan([self.task("inspect")])
        verification=result["tasks"][0]["verification"]
        self.assertEqual(verification["commands_observed"],3)
        self.assertEqual(verification["nonzero_exits"],1)
        self.assertNotIn("hidden-value",str(verification))

    async def test_threads_are_scoped_to_account_chat_and_repository(self):
        await self.run_plan([self.task("first")])
        await self.run_plan([self.task("next")], chat="chat-b")
        self.assertIsNone(FakeAgent.calls[-1]["thread_id"])
        await self.run_plan([self.task("resume")])
        self.assertEqual(FakeAgent.calls[-1]["thread_id"], "thread_api")
        await self.run_plan([self.task("private")], ephemeral=True)
        self.assertIsNone(FakeAgent.calls[-1]["thread_id"])
        self.assertTrue(FakeAgent.calls[-1]["ephemeral"])

    async def test_revoked_or_replaced_folder_never_runs(self):
        self.manager.remove("owner", self.ids[0])
        with self.assertRaises(ChatError):
            await self.run_plan([self.task("old")])
        self.assertFalse(FakeAgent.calls)

    def test_native_grants_reject_overlap_and_foreign_accounts(self):
        nested = self.root / "api" / "nested"; nested.mkdir()
        with self.assertRaises(ChatError):
            self.manager.add("owner", nested, "nested", lambda _: True)
        with self.assertRaises(ChatError):
            self.manager.scope("other-owner", self.ids)
        folder = self.root / "another"; folder.mkdir()
        with self.assertRaises(ChatError):
            self.manager.add("owner", folder, "another", lambda _: True, primary=folder)

    def test_graph_validation_precedes_any_execution(self):
        for tasks in ([self.task("x", dependencies=("missing",))],
                      [self.task("x", dependencies=("y",)), self.task("y", dependencies=("x",))],
                      [self.task("x"), self.task("x", 1)],
                      [{**self.task("x"), "project": "f" * 32}]):
            with self.subTest(tasks=tasks), self.assertRaises(ChatError):
                validate_plan(tasks, self.scope)

    def test_turn_permissions_and_continuations_keep_selected_ids(self):
        options = generation_options({"mode": "code", "code_projects": self.ids})
        self.assertEqual(safe_options(options)["code_projects"], self.ids)
        registry = TaskRegistry()
        first = registry.start("owner", "chat-a", options)
        with self.assertRaises(ChatError):
            registry.start("owner", "chat-b", {"code_projects": [self.ids[1]]})
        registry.finish(first, "complete")
        registry.start("owner", "chat-b", {"code_projects": [self.ids[1]]})
        self.assertIsNotNone(call_identity({"namespace": "code_projects", "name": "run", "arguments": '{"tasks":[]}'}))
        self.assertIsNone(call_identity({"namespace": "code_projects", "name": "list", "arguments": '{}'}))

    async def test_cancellation_waits_for_started_children_and_releases_grants(self):
        run = asyncio.create_task(self.run_plan([self.task("one"), self.task("two", 1)]))
        await asyncio.sleep(.002)
        run.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await run
        self.assertEqual(FakeAgent.live, 0)
        self.assertFalse(self.manager.leases)

    async def test_invalid_grant_during_acquisition_never_strands_other_leases(self):
        original = self.manager.require
        checks = 0
        def invalidate(owner, ident):
            nonlocal checks
            checks += 1
            # Scope revalidation first sees both grants. The later selection
            # fails as if a folder disappeared just before lease acquisition.
            if checks == 3:
                raise ChatError("Folder disappeared")
            return original(owner, ident)
        with patch.object(self.manager, "require", side_effect=invalidate):
            with self.assertRaisesRegex(ChatError, "Folder disappeared"):
                await self.run_plan([self.task("one"), self.task("two", 1)])
        self.assertFalse(self.manager.leases)
        await self.run_plan([self.task("after", 1)])
        self.assertFalse(self.manager.leases)

    async def test_runtime_event_cannot_replace_trusted_project_attribution(self):
        original = FakeAgent.run
        async def forged(agent, owner, model, prompt, token, delta, event, approve, **kwargs):
            event({"kind": "tool", "phase": "completed", "project": "foreign", "label": "Other repository", "task": "unrelated"})
            return await original(agent, owner, model, prompt, token, delta, event, approve, **kwargs)
        with patch.object(FakeAgent, "run", forged):
            await self.run_plan([self.task("actual")])
        tool_events = [row for row in self.events if row["kind"] == "tool"]
        self.assertTrue(tool_events)
        self.assertTrue(all(row["project"] == self.ids[0] and row["task"] == "actual" and row["label"] == "api" for row in tool_events))


class VerificationTests(unittest.IsolatedAsyncioTestCase):
    setUp = CodeProjectsTests.setUp
    tearDown = CodeProjectsTests.tearDown
    run_plan = CodeProjectsTests.run_plan
    task = CodeProjectsTests.task

    async def simulate(self, sequences, task="Run the API test suite and confirm it passed", repair=False):
        self.manager.set_repair("owner", self.ids[0], repair)
        self.scope = self.manager.scope("owner", self.ids)
        calls = []
        async def runtime(agent, owner, model, prompt, token, delta, event, approve, **kwargs):
            repo = agent._require(owner).workspace.name
            sequence = sequences[len(calls)] if repo == "api" else []
            calls.append((repo, kwargs.get("thread_id")))
            for command, code in sequence:
                item = ({"type": "commandExecution", "exitCode": code, "command": command} if command else
                        {"type": "fileChange", "status": "completed"})
                event({"kind": "tool", "phase": "completed", "item": item})
            return {"status": "completed", "text": "All tests passed", "thread_id": "api-thread"}
        with patch.object(FakeAgent, "run", runtime):
            result = await self.run_plan([self.task("api", task=task),
                self.task("web", 1, "Inspect web integration", ("api",))])
        return result["tasks"], calls

    async def test_claim_or_unrelated_success_does_not_release_dependencies(self):
        for sequence in ([], [("echo pytest", 0)], [("pytest --version", 0)], [("pytest || true", 0)],
                         [("python -m pytest", 0), (None, None)], [("ls", 0)], [("cat check", 0)]):
            rows, calls = await self.simulate([sequence])
            self.assertEqual([r["status"] for r in rows], ["needs_review", "blocked"])
            self.assertEqual(len(calls), 1)
            self.assertIn("test", rows[0]["verification"]["missing_checks"])

    def test_zero_collected_tests_and_non_test_commands_do_not_count(self):
        from repository_checks import Evidence, may_repair
        observed = Evidence("Run tests but do not build")
        observed.observe("pytest", True, "no tests ran in 0.03s")
        self.assertEqual(observed.summary()["missing_checks"], ["test"])
        observed.observe("/bin/zsh -lc 'python -m unittest discover'", True, "Ran 14 tests")
        self.assertFalse(observed.summary()["missing_checks"])
        for command in ("npm publish", "npm run test --fix", "pytest || true", "sh -c 'echo hello'"):
            self.assertFalse(may_repair(command, "", self.root))
        self.assertFalse(may_repair("pytest", "/outside", self.root))

    async def test_successful_repair_reuses_thread_and_unblocks_after_retest(self):
        rows, calls = await self.simulate([[("pytest", 1)], [(None, None), ("pytest", 0)]], repair=True)
        self.assertEqual([r["status"] for r in rows], ["completed", "completed"])
        self.assertEqual(calls, [("api", None), ("api", "api-thread"), ("web", None)])
        self.assertEqual(rows[0]["verification"]["repair_attempts"], 1)
        self.assertTrue(rows[0]["verification"]["test_command_passed"])

    async def test_repairs_are_opt_in_limited_and_skip_unknown_or_non_check_failures(self):
        for command, code, opt, total in [("pytest", 1, False, 1), ("pytest", None, True, 1),
                                          ("npm publish", 1, True, 1), ("pytest", 1, True, 2)]:
            rows, calls = await self.simulate([[(command, code)], [("pytest", 1)]], repair=opt)
            self.assertEqual(len(calls), total)
            self.assertEqual(rows[1]["status"], "blocked")

    async def test_exact_test_and_build_both_required(self):
        task = "Run `pytest tests/api` and build the app"
        for command, expected in [("pytest tests/other", "blocked"), ("pytest tests/api", "completed")]:
            rows, calls = await self.simulate([[(command, 0), ("npm run build", 0)]], task)
            self.assertEqual(rows[1]["status"], expected)

if __name__ == "__main__":
    unittest.main()
