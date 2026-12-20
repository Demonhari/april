"""Native repository grants and model dispatch for coordinated local coding."""
import asyncio
import json

from chat import ChatError
from code_projects import CodeProjects


class CodeProjectsCapabilitiesMixin:
    def _init_code_projects(self):
        self.code_projects = CodeProjects(self.directory)

    def _code_projects_state(self):
        return self.code_projects.view(self.owner) if self.owner else {"projects": [], "maximum": 3}

    def add_code_project(self, label=""):
        def action():
            owner = self._require()
            folder = self._pick("FOLDER")
            if not folder:
                return False
            primary = self.execution.status().get("workspace")
            def confirm(message):
                accepted = self._confirm_native("Enable this repository?", message)
                if self._require() != owner:
                    raise ChatError("The account changed. Select the repository again.")
                return accepted
            return self.code_projects.add(owner, folder, label, confirm, primary)
        return self._action(action)

    def remove_code_project(self, ident):
        return self._action(lambda: self.code_projects.remove(self._require(), ident))

    def configure_repository_repair(self, ident, enabled):
        return self._action(lambda: self.code_projects.set_repair(self._require(), ident, enabled))

    def code_projects_readiness(self, ident):
        def action():
            owner = self._require()
            return asyncio.run(self.code_projects.require(owner, ident).agent.readiness(owner))
        return self._action(action)

    async def _dispatch_code_projects(self, owner, chat_id, model, options, name, args, ledger, run_id, activity, require_current, ephemeral):
        scope = options.get("_code_projects", {})
        if not scope:
            raise ChatError("No repositories were selected for this turn.")
        self.code_projects.revalidate(owner, scope)
        if name == "list" and not args:
            return {"projects": [{"id": ident, "label": row["label"], "folder": row["workspace"]} for ident, row in scope.items()]}
        if name != "run" or set(args) != {"tasks"}:
            raise ChatError("Unsupported repository coordination operation.")

        def event(value):
            require_current()
            kind = value.get("kind", "")
            if kind in {"tool", "plan", "diff", "agent", "repository_task", "input_needed"}:
                item = value.get("item") if isinstance(value.get("item"), dict) else {}
                failed = value.get("status") in {"failed", "interrupted", "blocked", "needs_review"} or item.get("status") in {"failed", "declined"} or item.get("exitCode") not in (None, 0)
                ledger.step(owner, run_id, str(value.get("label", "Repository"))[:80] + " · " + str(value.get("task", kind)), value,
                    status="failed" if failed else "running" if value.get("phase") in ("started", "repair") else "complete", kind="code_projects")
            activity("Repositories · " + str(value.get("label", ""))[:80] + " · " + str(value.get("task", kind))[:80])

        async def approve(value):
            review = json.dumps(value, ensure_ascii=False, indent=2)
            if len(review) > 24000:
                return False
            require_current()
            approved = await asyncio.to_thread(self._confirm_native, "Review repository action", review)
            require_current()
            return approved

        async def token():
            require_current()
            result = await self.account.access_token()
            require_current()
            return result

        effort = options.get("_effective_effort", options.get("effort"))
        return await self.code_projects.run(owner, chat_id, scope, args["tasks"], model, token, event, approve, require_current,
            effort=None if effort in (None, "auto") else effort, ephemeral=ephemeral)
