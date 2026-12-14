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

    def create_worktrees(self,name,count):
        def action():
            from pathlib import Path
            from worktree_runtime import create
            from execution import ExecutionError
            owner=self._require()
            if type(count) is not int or not 1<=count<=3 or not isinstance(name,str):
                raise ChatError("Choose one to three worktrees.")
            primary=self.code_workspace
            primary._require(owner)
            parent=self._pick("FOLDER")
            if not parent or owner!=self._require():
                return False
            names=[name] if count==1 else [name+"-"+str(i+1) for i in range(count)]
            plans=[coding_worktree.worktree_plan(primary,owner,parent,label) for label in names]
            base=plans[0]
            for label in names:
                folder=Path(parent)/label
                if folder.is_relative_to(primary.data_directory):
                    raise ChatError("Keep worktrees outside APRIL data.")
                self.code_projects.check_overlap(owner,folder,self.execution.status().get("workspace"))
            if not self._confirm_native("Create detached worktrees?",
                f"{base['source']}\nCommit {base['head']}\n{len(base['files'])} committed files per folder.\n"
                +"\n".join(str(Path(parent)/label) for label in names)
                +"\nRegisters local worktrees in Git metadata. No hooks, project code or uncommitted edits. Review each optional runtime separately."):
                return False
            results=[]
            for label in names:
                if owner!=self._require():
                    raise ChatError("Account changed. Check the destination for completed worktrees.")
                # The first creation may have initialized .git/worktrees.
                plan=coding_worktree.worktree_plan(primary,owner,parent,label)
                if any(plan[k]!=base[k] for k in ("head","source_digest","source_identity","git_identity","parent_identity","files")):
                    raise ChatError("The worktree inputs changed. Inspect any folders already created.")
                coding_worktree.validate_plan(primary,owner,plan)
                try:
                    destination=create(plan,interactive=False)
                except Exception:
                    raise ChatError("Git stopped creating "+label+". Inspect the selected folder before trying again.") from None
                def confirm(message):
                    return self._confirm_native("Connect for repository tasks?",message) and self._require()==owner
                try:
                    self.code_projects.add(owner,destination,label,confirm,self.execution.status().get("workspace"))
                    results.append(label+" connected")
                except (ChatError,ExecutionError,OSError):
                    results.append(label+" created without runtime")
            return results
        return self._action(action)

    def transfer_worktree_file(self,ident,path,direction):
        def action():
            import difflib
            from code_workspace import CodingWorkspace
            owner=self._require()
            if direction not in ("back","out") or not isinstance(ident,str) or not isinstance(path,str):
                raise ChatError("Choose the source and destination.")
            primary=self.code_workspace
            def connection():
                project=self.code_projects.require(owner,ident)
                if ident in self.code_projects.leases or project.agent.status()["running"] or self.execution.status().get("running"):
                    raise ChatError("Wait for the repository tasks to finish.")
                return project.agent._require(owner).workspace
            other=CodingWorkspace(self.store,primary.data_directory)
            other.enable(owner,connection(),lambda _:True)
            source,dest=(other,primary) if direction=="back" else (primary,other)
            before=dest.read(owner,path)
            after=source.read(owner,path)
            if before["sha256"]==after["sha256"]:
                raise ChatError("Both files are identical.")
            diff="".join(difflib.unified_diff(before["body"].splitlines(True),after["body"].splitlines(True),
                       fromfile=str(dest.folder/path),tofile=str(source.folder/path)))
            if len(diff)>12000:
                raise ChatError("Review this larger change in the text editor.")
            identity=primary.identity
            if not self._confirm_native("Replace this text file?",f"Copy from {source.folder} to {dest.folder}\n{path}\nA local checkpoint is saved first.\n\n"+diff):
                return False
            if (self._require()!=owner or str(connection())!=str(other.folder) or primary.identity!=identity or
                    source.read(owner,path)!=after):
                raise ChatError("The selected source changed. Review it again.")
            saved=dest.save(owner,path,after["body"],before["sha256"])
            return {"path":path,"checkpoint":saved["checkpoint"]}
        return self._action(action)

    def worktree_changes(self, ident, direction, selection=None):
        def action():
            from code_workspace import CodingWorkspace
            import worktree_changes
            owner = self._require()
            if direction not in ("back", "out") or not isinstance(ident, str):
                raise ChatError("Select the connection and direction.")
            primary = self.code_workspace
            root = primary._require(owner)
            initial = primary.identity
            project = self.code_projects.require(owner, ident)
            folder = project.agent._require(owner).workspace
            other = CodingWorkspace(self.store, primary.data_directory)
            other.enable(owner, folder, lambda _: True)

            def check():
                if (self._require() != owner or self.code_workspace is not primary or
                        primary._require(owner) != root or primary.identity != initial or
                        self.code_projects.require(owner, ident) is not project or
                        project.agent._require(owner).workspace != other._require(owner) or
                        ident in self.code_projects.leases or project.agent.status()["running"]
                        or self.execution.status().get("running")):
                    raise ChatError("Workspace changed or busy. Refresh after all tasks finish.")
            check()
            source, target = (other, primary) if direction == "back" else (primary, other)
            if selection is None:
                return worktree_changes.compare(source, target, owner)
            return worktree_changes.transfer(source, target, owner, selection,
                lambda diff: self._confirm_native("Apply the selected worktree changes?", diff), check)
        return self._action(action)

    def export_git_handoff(self, chat_id, staged=False):
        def action():
            from native_secrets import secret_prompt
            import git_handoff
            owner, workspace = self._require(), self.code_workspace
            if self._chat_store(owner, chat_id) is not self.store:
                raise ChatError("Select an ordinary saved conversation.")
            password = secret_prompt("Encrypt coding handoff", "Choose a passphrase of at least 12 characters.")
            if not password:
                return False
            data = git_handoff.export(self.store, workspace, owner, chat_id, password, staged,
                lambda info: self._confirm_native("Save encrypted chat and code?", info))
            if not data:
                return False
            path = self._pick("SAVE", save_filename="coding.aprilhandoff")
            if not path or self._require() != owner:
                return False
            return self._save_bytes(path, data)
        return self._action(action)

    def import_git_handoff(self):
        def action():
            from native_secrets import secret_prompt
            import git_handoff
            import os
            import stat
            owner, workspace = self._require(), self.code_workspace
            workspace._require(owner)
            identity = workspace.identity

            def check():
                if (self._require() != owner or self.code_workspace is not workspace
                        or workspace.identity != identity or self.execution.status().get("running")):
                    raise ChatError("The workspace changed or is busy.")
                workspace._require(owner)

            check()
            path = self._pick("OPEN", allow_multiple=False)
            if not path:
                return False
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ChatError("Choose an ordinary handoff file.")
                data = stream.read(48 * 1024 * 1024 + 100)
            password = secret_prompt("Open coding handoff", "Enter the passphrase you used to export this conversation.")
            if not password:
                return False
            check()
            return git_handoff.restore(self.store, workspace, owner, data, password,
                lambda info: self._confirm_native("Import conversation and apply changes?", info), check)
        return self._action(action)
