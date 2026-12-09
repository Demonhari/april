"""Native-scoped code retrieval, failure repair and worktree handoff controls."""
from chat import ChatError
from coding_intelligence import failure_analysis, repair_prompt, source_search
from coding_repairs import RepairHistory
from git_workspace import capture_source
import coding_worktree


class CodingAgentCapabilitiesMixin:
    def search_code_sources(self, query, semantic=False):
        return self._action(lambda: source_search(self.code_workspace, self._require(), query, semantic))

    def _code_failure_analysis(self, owner):
        source = capture_source(self.code_workspace, owner)
        proof = self.code_workflow.evidence(owner, self.code_workspace, source)
        if capture_source(self.code_workspace, owner)["digest"] != source["digest"]:
            raise ChatError("The source changed while reading command evidence. Refresh it.")
        return RepairHistory(self.store).annotate(owner, self.code_workspace, failure_analysis(proof))

    def code_failure_analysis(self):
        return self._action(lambda: self._code_failure_analysis(self._require()))

    def prepare_code_repair(self, failure_id, source_digest):
        return self._action(lambda: repair_prompt(self._code_failure_analysis(self._require()), failure_id, source_digest))

    def run_code_repair(self, chat_id, failure_id, source_digest, model):
        with self.guard:
            if self.busy or self._exclusive_busy():
                return {"error": "Wait for the current action to finish before starting a repair."}
            attempt = history = None
            try:
                owner = self._require()
                folder = self.code_workspace._require(owner)
                identity = self.code_workspace.identity
                grant = self.execution._require(owner)
                if folder != grant.workspace:
                    raise ChatError("Enable Local work for this same coding workspace first.")
                selected = self._chat_store(owner, chat_id)
                selected._require(owner, chat_id)
                if selected is not self.store:
                    raise ChatError("Choose a saved conversation for a repair with source-bound attempt history. Ordinary temporary Local work remains available separately.")
                if model not in {row["slug"] for row in self.models}:
                    raise ChatError("Choose an available model.")
                prepared = repair_prompt(self._code_failure_analysis(owner), failure_id, source_digest)
                if not self._confirm_native("Investigate and repair this recorded failure?", str(folder) + "\n\n" + prepared["prompt"] +
                        "\n\n" + prepared["note"] +
                        "\nThis uses the enabled restricted coding runtime and your plan allowance. It can edit local project files. Network and sandbox escalation remain disabled. Publishing needs a separate review."):
                    return {"value": False}
                if (self._require() != owner or self.code_workspace._require(owner) != folder or self.code_workspace.identity != identity
                        or self.execution._require(owner) is not grant):
                    raise ChatError("The account, workspace or runtime grant changed. Review the repair again.")
                current = repair_prompt(self._code_failure_analysis(owner), failure_id, source_digest)
                if current != prepared:
                    raise ChatError("The failure evidence changed. Review the repair again.")
                history = RepairHistory(self.store)
                attempt = history.consume(owner, self.code_workspace, chat_id, prepared)
                result = self._start(chat_id, prepared["prompt"], model, {"mode": "code", "execute": True}, _turn_materials=([], None))
                history.record_start(owner, attempt, isinstance(result, dict) and result.get("value") is True)
                return result
            except Exception as exc:
                if history is not None and attempt is not None:
                    try:
                        history.record_start(owner, attempt, False)
                    except Exception:
                        # A requested record stays consumed if its outcome
                        # cannot be updated; never turn that into a replay.
                        pass
                from app import safe_error
                return {"error": safe_error(exc)}

    def export_coding_worktree(self, name):
        def action():
            owner = self._require()
            self.code_workspace._require(owner)
            parent = self._pick("FOLDER")
            if parent is None:
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Choose the destination again.")
            plan = coding_worktree.worktree_plan(self.code_workspace, owner, parent, name)
            if not self._confirm_native("Export isolated worktree setup?", "Source: " + plan["source"] +
                    "\nDetached commit: " + plan["head"] + "\nDestination: " + plan["parent"] + "/" + plan["name"] +
                    "\nFiles: " + str(len(plan["files"])) + "\nUncommitted source changes excluded: " + str(plan["uncommitted_changes"]) +
                    "\n\nRun the standalone program in Terminal to register the new Git worktree and copy raw committed files after another review. It does not run project code, checkout filters, hooks, network operations or dependency installation. Existing files are never overwritten. APRIL retains one active local coding task."):
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Export a fresh setup.")
            coding_worktree.validate_plan(self.code_workspace, owner, plan)
            path = self._pick("SAVE", save_filename="april-worktree-" + plan["name"][:60] + ".py")
            if path is None:
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Export a fresh setup.")
            coding_worktree.validate_plan(self.code_workspace, owner, plan)
            if not self._save_bytes(path, coding_worktree.program(plan)):
                return False
            return {"saved": True, "name": path.name, "head": plan["head"],
                "destination": plan["parent"] + "/" + plan["name"], "created": False,
                "next_step": "Review and run this Python 3.11+ program in Terminal. After it succeeds, choose the new folder in Coding workspace and separately enable Local work. The new worktree starts at the reviewed commit; uncommitted changes stay in the original folder."}
        return self._action(action)
