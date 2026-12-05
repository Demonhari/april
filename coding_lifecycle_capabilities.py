"""Native controls that join setup, a saved coding goal and real evidence."""
import asyncio

from chat import ChatError
from coding_lifecycle import CodingLifecycle, goal_prompt, repository_target
from git_changes import GitClient
from git_workspace import capture_source
import repository_bootstrap


class CodingLifecycleMixin:
    def save_code_acceptance(self, checks):
        def action():
            from coding_acceptance import AcceptanceChecks
            owner = self._require()
            goal = self._coding_lifecycle_store().get(owner, self.code_workspace)
            if not goal:
                raise ChatError("Save a project goal before adding its acceptance checks.")
            return AcceptanceChecks(self.store).save(owner, self.code_workspace, goal["chat_id"], checks)
        return self._action(action)

    def observe_code_acceptance(self, check_id, passed, note):
        def action():
            from coding_acceptance import AcceptanceChecks
            owner = self._require()
            source = capture_source(self.code_workspace, owner)
            def confirm(check, expected, result, observation):
                approved = self._confirm_native("Record your acceptance observation?", check["label"] +
                    "\nResult: " + ("Passed" if result else "Failed") + "\n" + observation +
                    "\n\nSource: " + expected["digest"] +
                    "\nThis records your observation for these source bytes. It does not run a test or prove an automated result.")
                if not approved:
                    return False
                if self._require() != owner or capture_source(self.code_workspace, owner)["digest"] != expected["digest"]:
                    raise ChatError("The account or source changed. Check the current source before recording the observation.")
                return True
            return AcceptanceChecks(self.store).observe(owner, self.code_workspace, source, check_id, passed, note, confirm)
        return self._action(action)

    def _coding_lifecycle_store(self):
        value = getattr(self, "_coding_lifecycle", None)
        if value is None or value.store is not self.store:
            value = self._coding_lifecycle = CodingLifecycle(self.store)
        return value

    def save_code_goal(self, chat_id, goal, verification, repository="", branch="main"):
        def action():
            owner = self._require()
            if self._chat_store(owner, chat_id) is self.temporary:
                raise ChatError("Use a saved conversation for a resumable coding goal.")
            return self._coding_lifecycle_store().save(owner, self.code_workspace, chat_id, goal, verification, repository, branch)
        return self._action(action)

    def code_goal_status(self):
        def action():
            owner = self._require()
            folder = self.code_workspace._require(owner)
            lifecycle = self._coding_lifecycle_store()
            runtime = self.execution.status()
            try:
                source = capture_source(self.code_workspace, owner)
            except (ChatError, OSError, ValueError) as exc:
                same = runtime.get("workspace") == str(folder)
                return {"goal": lifecycle.get(owner, self.code_workspace), "source": {"error": str(exc)},
                    "changed_files": None, "verification": {"successful_commands": 0, "failed_commands": 0, "commands": []},
                    "runtime": {"enabled": bool(runtime.get("enabled") and same), "running": bool(runtime.get("running") and same)},
                    "publication": None, "ci": None, "older_publications": 0,
                    "next_step": "The saved goal can run after environment setup. Select an inspectable Git repository root to bind source and publication evidence.",
                    "note": "No source snapshot or matching verification could be established. Review actual command output in Activity; no publication or CI is claimed."}
            return lifecycle.status(owner, self.code_workspace, self.code_workflow, source, runtime)
        return self._action(action)

    def run_code_goal(self, model):
        with self.guard:
            try:
                owner = self._require()
                goal = self._coding_lifecycle_store().get(owner, self.code_workspace)
                if not goal:
                    raise ChatError("Save a project goal and verification requirement first.")
                from coding_acceptance import AcceptanceChecks
                checks = AcceptanceChecks(self.store).definitions(owner, self.code_workspace)
                prompt = goal_prompt(goal)
                if checks:
                    import json
                    prompt += ("\n\nOwner-defined acceptance checks (exact command text and working directory must match runtime receipts; "
                        "manual checks require an owner observation, never claim to have performed them):\n" + json.dumps(checks, ensure_ascii=False))
                return self.run_code_task(goal["chat_id"], prompt, model)
            except (ChatError, RuntimeError) as exc:
                return {"error": str(exc)}

    def export_repository_bootstrap(self, repository, branch="main"):
        def action():
            owner = self._require()
            repository_name, branch_name = repository_target(repository, branch)
            if not self.connection_state.get("github"):
                raise ChatError("Connect GitHub to pin the selected repository before exporting checkout setup.")
            token = self.connections.token(owner, "github")
            async def pin():
                async with GitClient(repository_name, token) as client:
                    return await client.head(branch_name)
            head = asyncio.run(pin())
            parent = self._pick("FOLDER")
            if parent is None:
                return False
            plan = repository_bootstrap.clone_plan(repository_name, branch_name, head, parent)
            if not self._confirm_native("Export exact repository checkout?", repository_name + "\nBranch: " + branch_name + "\nCommit: " + head +
                    "\nDestination: " + plan["parent"] + "/" + plan["name"] +
                    "\n\nThe standalone program creates a new folder after you review it in Terminal. No APRIL credentials are exported. Git may request private-repository authorization directly. Existing files, submodules and package setup are left alone."):
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Export a fresh checkout program.")
            current = repository_bootstrap.clone_plan(repository_name, branch_name, head, parent)
            if current["parent_identity"] != plan["parent_identity"]:
                raise ChatError("The destination changed. Export a fresh checkout program.")
            path = self._pick("SAVE", save_filename="april-checkout-" + plan["name"][:60] + ".py")
            if path is None or not self._save_bytes(path, repository_bootstrap.program(plan)):
                return False
            return {"saved": True, "name": path.name, "repository": repository_name, "head": head,
                "destination": plan["parent"] + "/" + plan["name"],
                "next_step": "Run this program with Python 3.11+ in Terminal, then choose the new folder in Coding workspace. It pins the reviewed commit and never executes project code."}
        return self._action(action)
