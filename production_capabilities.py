"""Owner-facing coding workspace, encryption, diagnostics and session sync."""
import asyncio
from importlib.metadata import PackageNotFoundError, version
import json
import platform
import re
import threading
import time

import httpx

from chat import ChatError, render
from code_workspace import CodingWorkspace
from coding_workflow import CodingWorkflow
from git_workspace import capture_source
from git_changes import ChangeError
import storage_vault
import setup_bootstrap
from build_identity import identity as build_identity, compare_source
from environment_readiness import inspect_environment
from publication_checks import publication_checks

VERSION = "2.8.0"


class ProductionCapabilitiesMixin:
    def _init_production(self):
        self.code_workspace = CodingWorkspace(self.store, self.directory)
        self.code_workflow = CodingWorkflow(self.store, self.directory)
        self._auto_sync = None
        self._sync_generation = 0
        self._last_update = None
        self._runtime_checkpoints = {}

    def _reset_production(self):
        if hasattr(self, "code_workspace"):
            self.code_workspace.disable()
        if hasattr(self,"code_workflow"):
            self.code_workflow.clear()
        self._auto_sync = None
        self._sync_generation = getattr(self, "_sync_generation", 0) + 1
        for workspace in getattr(self, "_runtime_checkpoints", {}).values():
            workspace.disable()
        self._runtime_checkpoints = {}

    def _production_state(self):
        try:
            coding = self.code_workspace.status(self.owner)
        except ChatError as exc:
            coding = {"enabled": False, "error": str(exc)}
        return {"version": VERSION, "build_identity": build_identity(), "coding": coding, "vault": storage_vault.status(self.store),
                "auto_sync": {k:v for k,v in self._auto_sync.items() if k!="owner"} if self._auto_sync else None,
                "update": self._last_update}

    def enable_code_workspace(self):
        def action():
            owner = self._require()
            folder = self._pick("FOLDER")
            result=self.code_workspace.enable(owner, folder, lambda message:
                self._confirm_native("Open coding workspace", message)) if folder else False
            if result and getattr(self,"_queued_build",None):
                self._stop_build()
            return result
        return self._action(action)

    def disable_code_workspace(self):
        def action():
            self._stop_build()
            self.code_workflow.pending.clear()
            return self.code_workspace.disable()
        return self._action(action)

    def code_files(self):
        return self._action(lambda: self.code_workspace.tree(self._require()))

    def code_read(self, path):
        return self._action(lambda: self.code_workspace.read(self._require(), path))

    def code_save(self, path, body, expected_sha256):
        return self._action(lambda: self.code_workspace.save(self._require(), path, body, expected_sha256))

    def code_git(self):
        return self._action(lambda: self.code_workspace.git(self._require()))

    def commit_staged(self, author, email, message):
        from local_commit import commit_staged
        def action():
            owner = self._require()
            def confirm(title, detail):
                return self._confirm_native(title, detail) and self.owner == owner
            return commit_staged(self.code_workspace, owner, author, email, message, confirm)
        return self._action(action)

    def code_hunks(self, path, unstage):
        from git_staging import list_hunks
        return self._action(lambda: list_hunks(self.code_workspace, self._require(), path, unstage))

    def change_code_index(self, path, unstage, digest, selection):
        from git_staging import change_index
        def action():
            owner = self._require()
            def review(title, detail):
                return self._confirm_native(title, detail) and self.owner == owner
            return change_index(self.code_workspace, owner, path, unstage, digest, selection, review)
        return self._action(action)

    def enable_code_execution(self):
        """Use the already selected folder, with the runtime's native grant review."""
        def action():
            owner = self._require()
            folder = self.code_workspace._require(owner)
            self.code_projects.check_overlap(owner, folder)
            return self.execution.enable(owner, folder, lambda message:
                self._confirm_native("Enable local work for this project?", message))
        return self._action(action)

    def export_runtime_bootstrap(self):
        def action():
            self._require()
            plan = setup_bootstrap.runtime_plan()
            if not self._confirm_native("Save runtime setup program?", setup_bootstrap.summary(plan)):
                return False
            path = self._pick("SAVE", save_filename="april-install-codex.py")
            if path is None or not self._save_bytes(path, setup_bootstrap.program(plan)):
                return False
            return {"saved": True, "name": path.name,
                    "next_step": "Run the saved program with Python 3.11+ in Terminal. Review its displayed command and type SET UP to install. Then return here and enable Local work."}
        return self._action(action)

    def export_dependency_bootstrap(self, allow_scripts=False, project_id=None):
        def action():
            owner = self._require()
            scope = None
            if project_id is not None:
                if allow_scripts is not False:
                    raise ChatError("Per-repository setup requires install scripts to remain disabled.")
                scope = self.code_projects.scope(owner, [project_id])

            def prepare():
                if self._require() != owner:
                    raise ChatError("The signed-in account changed. Review setup again.")
                if scope is None:
                    return setup_bootstrap.dependency_plan(self.code_workspace, owner, allow_scripts)
                with self.code_projects.lock:
                    self.code_projects.revalidate(owner, scope)
                    if project_id in self.code_projects.leases:
                        raise ChatError("Wait for this repository task to finish.")
                    project = self.code_projects.require(owner, project_id)
                    return setup_bootstrap.repository_dependency_plan(project.agent._require(owner))

            plan = prepare()
            if not self._confirm_native("Save dependency setup program?", setup_bootstrap.summary(plan)):
                return False
            # Rebuild after approval; a changed manifest invalidates this review.
            def recheck():
                current = prepare()
                if any(current[key] != plan[key] for key in ("workspace", "identity", "manifests", "recipes")):
                    raise ChatError("The project changed during review. Prepare setup again.")
            recheck()
            path = self._pick("SAVE", save_filename="april-setup-dependencies.py")
            if path is None:
                return False
            recheck()
            if not self._save_bytes(path, setup_bootstrap.program(plan)):
                return False
            return {"saved": True, "name": path.name, "manifest_hashes": plan["manifests"],
                    "next_step": "Run the saved program with Python 3.11+ in Terminal. It checks the reviewed manifests and asks before downloading. Return here to check readiness and run a project test."}
        return self._action(action)

    def code_readiness(self):
        def action():
            owner=self._require()
            folder=self.code_workspace._require(owner)
            runtime=asyncio.run(self.execution.readiness(owner))
            manifests=[]
            for name in ("package.json","package-lock.json","pnpm-lock.yaml","yarn.lock","bun.lock","bun.lockb","requirements.txt","pyproject.toml","uv.lock","poetry.lock","Cargo.toml","Cargo.lock","go.mod","go.sum","Dockerfile","compose.yaml","docker-compose.yml"):
                try:self.code_workspace.read(owner,name)
                except ChatError:continue
                manifests.append(name)
            suggestions=[]
            if "package.json" in manifests:
                command="npm ci" if "package-lock.json" in manifests else "pnpm install --frozen-lockfile" if "pnpm-lock.yaml" in manifests else "yarn install --immutable" if "yarn.lock" in manifests else "npm install"
                suggestions.append({"name":"JavaScript dependencies","command":command,
                    "present":(folder/"node_modules").is_dir() and not (folder/"node_modules").is_symlink(),
                    "note":"Run the reviewed project install in your own terminal before coding. Package scripts can execute; APRIL does not run this command or claim dependency completeness."})
            if "requirements.txt" in manifests:
                suggestions.append({"name":"Python environment","command":"python3 -m venv .venv\n.venv/bin/python -m pip install -r requirements.txt",
                    "present":(folder/".venv").is_dir() and not (folder/".venv").is_symlink(),
                    "note":"Use the project's required Python version. This is setup guidance for your terminal; installed dependency versions still need verification."})
            elif "uv.lock" in manifests:
                suggestions.append({"name":"Locked Python dependencies","command":"uv sync --frozen","present":None,
                    "note":"Run outside APRIL with your installed uv; the sandbox does not download packages."})
            source=None
            try:
                captured=capture_source(self.code_workspace,owner)
                source={"head":captured["head"],"source_digest":captured["digest"],"file_count":captured["file_count"],
                    "changed_files":len(captured["changes"]),"excluded":captured["excluded"],"scope_note":captured["scope_note"]}
            except (ChatError,ValueError,OSError) as exc:source={"error":str(exc)}
            return {"runtime":runtime,"same_workspace":runtime.get("workspace")==str(folder),
                "manifests":manifests,"setup":suggestions,"source":source,"environment":inspect_environment(manifests),
                "github_connected":bool(self.connection_state.get("github")),"github_reviewed_writes":bool(self.write_state.get("github")),
                "note":"The protocol probe performs no inference or installation. Local tests run only when requested; remote publication requires a separate exact-diff review."}
        return self._action(action)

    def prepare_code_publish(self,repository,branch,message,chat_id=None,staged_only=False,direct=False):
        def action():
            owner=self._require()
            self.code_workspace._require(owner)
            if not self.connection_state.get("github") or not self.write_state.get("github"):
                raise ChangeError("Connect GitHub and enable reviewed actions before preparing publication.")
            if not chat_id or self._chat_store(owner,chat_id) is self.temporary:
                raise ChangeError("Open a saved conversation for publication receipts.")
            return asyncio.run(self.code_workflow.prepare(owner,self.code_workspace,repository,branch,message,
                self.connections.token(owner,"github"),chat_id,staged_only=staged_only,direct=direct))
        return self._action(action)

    def approve_code_publish(self,ident):
        def action():
            owner=self._require()
            if not self.connection_state.get("github") or not self.write_state.get("github"):
                raise ChangeError("GitHub reviewed actions are no longer enabled.")
            row=self.code_workflow.take(owner,ident)
            prepared=row["prepared"]
            proof=row["evidence"]
            summary=(("Staged changes only\n" if row["staged_only"] else "Saved workspace changes\n")+prepared["repository"]+"\n"+prepared["new_branch"]+"\nBase: "+prepared["base_sha"]+
                "\nSource digest: "+row["source_digest"]+"\nFiles: "+str(len(prepared["files"]))+
                "\nMatching successful command receipts: "+str(proof["successful_commands"])+
                "\nMatching failed command receipts: "+str(proof["failed_commands"])+
                "\nCommit message · "+prepared["message"]+"\n\n")
            title="Publish reviewed workspace changes?"
            if row.get("direct"):
                title="Update "+prepared["repository"]+" / "+prepared["branch"]+" directly?"
                summary+="Commit the reviewed changes directly to this branch? This can trigger deployment. No pull request will be created."
            else:
                summary+="Publish the exact diff to a new review branch? Inspect command details before approving."
            if not self._confirm_native(title,summary):return False
            if owner!=self.owner or not self.write_state.get("github"):
                raise ChangeError("Account or GitHub approval changed.")
            receipt=self.ledger.receipt(owner,row["chat_id"],"github","publish_workspace","pending",
                {"repository":prepared["repository"],"branch":prepared["new_branch"],"source_digest":row["source_digest"]},
                {"note":"Approved exact workspace diff; awaiting GitHub."},ident)
            try:
                result=asyncio.run(self.code_workflow.publish(owner,self.code_workspace,row,self.connections.token(owner,"github")))
            except Exception:
                self.ledger.receipt_update(owner,receipt,"uncertain",{"note":"Check GitHub for the reviewed branch before retrying. A publication or its local receipt may have completed."})
                raise
            self.ledger.receipt_update(owner,receipt,"succeeded",result)
            return result
        return self._action(action)

    def code_publish_followup(self,publish_id,model,chat_id=None):
        with self.guard:
            if self._exclusive_busy():return {"error":"Wait for the current setup action to finish."}
            try:
                owner=self._require()
                if not self.connection_state.get("github"):raise ChangeError("Reconnect GitHub to check the publication.")
                receipt=self.code_workflow.publication(owner,publish_id)
                target=chat_id or receipt["chat_id"]
                if self._chat_store(owner,target) is self.temporary:raise ChangeError("Use a saved conversation for this review.")
                if receipt.get("operation")=="update_reviewed_branch":raise ChangeError("Use Check reported CI for this direct publication.")
                prompt=("Check this exact published workspace change on GitHub and report actual CI/check status. "
                    "Prepare a pull request proposal against the verified base if the change is ready. Do not merge or deploy without a separately requested and reviewed action. "
                    "Do not treat local command receipts as proof that CI passed.\n\nRepository: "+receipt["repository"]+
                    "\nReview branch: "+receipt["branch"]+"\nPublished commit: "+receipt["commit"]+
                    "\nBase branch: "+receipt["base_branch"]+
                    "\nPublished tree: "+receipt["tree"]+"\nSource digest: "+receipt["source_digest"]+
                    "\nLocal evidence: "+json.dumps(receipt["verification"],ensure_ascii=False)[:50000])
                return self._start(target,prompt,model,{"mode":"code","connector":"github"})
            except (ChatError,RuntimeError) as exc:return {"error":str(exc)}

    def code_publications(self):
        return self._action(lambda: self.code_workflow.publications(self._require()), allow_during_work=True)

    def code_publication_checks(self, publication_id):
        def action():
            owner = self._require()
            receipt = self.code_workflow.publication(owner, publication_id)
            record = self.connections.get(owner, "github")
            if not record:
                raise ChatError("Reconnect GitHub to check this publication.")
            identity = record.get("connection_id")
            token = self.connections.token(owner, "github")
            result = asyncio.run(publication_checks(receipt, token))
            if self.owner != owner or (self.connections.get(owner, "github") or {}).get("connection_id") != identity:
                raise ChatError("The GitHub account changed. Check the current connection again.")
            self._coding_lifecycle_store().record_ci(owner, receipt, result)
            return result
        return self._action(action, allow_during_work=True)

    def _code_verification_begin(self,owner,chat_id,task=None):
        try:
            if self._chat_store(owner,chat_id) is self.temporary or not hasattr(self.execution,"_require"):return None
            return self.code_workflow.begin(owner,self.execution._require(owner).workspace,chat_id)
        except (ChatError,RuntimeError,OSError):return None

    def _code_verification_event(self,ticket,event):
        if ticket:self.code_workflow.event(ticket,event)

    def _code_verification_finish(self,ticket,result=None):
        if ticket:return self.code_workflow.finish(ticket,result)

    def code_checkpoints(self):
        return self._action(lambda: self.code_workspace.list_checkpoints(self._require()))

    def code_remove_checkpoint(self, ident):
        def action():
            owner = self._require()
            if not self._confirm_native("Remove text checkpoint?", "This removes only the selected rollback copy. Workspace files stay unchanged."):
                return False
            return self.code_workspace.remove_checkpoint(owner, ident)
        return self._action(action)

    def code_rollback(self, ident):
        return self._action(lambda: self.code_workspace.rollback(self._require(), ident,
            lambda message: self._confirm_native("Review workspace rollback", message)))

    def run_code_task(self, chat_id, task, model):
        with self.guard:
            if self._exclusive_busy():
                return {"error": "Wait for the current setup action to finish."}
            try:
                owner = self._require()
                folder = self.code_workspace._require(owner)
                grant = self.execution._require(owner)
                if folder != grant.workspace:
                    raise ChatError("Enable Local work for this same coding workspace first.")
                if not isinstance(task, str) or not 1 <= len(task.strip()) <= 8000:
                    raise ChatError("Describe a command, test, build or analysis task under 8,000 characters.")
                if not self._confirm_native("Run in the coding sandbox?",
                        str(folder)+"\n\n"+task+"\n\nThe selected Codex runtime can edit files and run commands inside its restricted workspace. Network access and sandbox escalation remain disabled."):
                    return {"value": False}
                return self._start(chat_id, "Use the enabled execution runtime to perform this owner-requested workspace task. "
                    "Report actual command output, changed files and verification failures. Do not infer test success.\n\n"+task,
                    model, {"mode": "code", "execute": True})
            except (ChatError, RuntimeError) as exc:
                return {"error": str(exc)}

    def _code_checkpoint(self, owner, label):
        # Tests and older protocol adapters may expose only the public runtime
        # surface; actual runtime grants provide the validated workspace.
        if not hasattr(self.execution, "_require"):
            return None
        grant = self.execution._require(owner)
        # The explicit execution grant already covers this folder. Keep its
        # rollback handle separate from the editor's independently chosen
        # folder so a run cannot discard unsaved editor contents by switching it.
        workspace = CodingWorkspace(self.store, self.directory)
        workspace.enable(owner, grant.workspace, lambda message: True)
        checkpoint = workspace.checkpoint(owner, label)
        with self.guard:
            self._runtime_checkpoints[checkpoint["id"]] = workspace
        return checkpoint

    def _seal_code_checkpoint(self, owner, ident):
        with self.guard:
            workspace = self._runtime_checkpoints.pop(ident, None)
        if workspace is None:
            raise ChatError("This run's checkpoint access ended. Review the saved checkpoint before restoring it.")
        try:
            return workspace.seal(owner, ident)
        finally:
            workspace.disable()

    def preview_document(self, title, body):
        def action():
            self._require()
            if not isinstance(title, str) or len(title) > 180 or not isinstance(body, str) or len(body) > 300000:
                raise ChatError("Document preview exceeds the supported size.")
            return {"title": title, "html": render(body)}
        return self._action(action)

    def enable_history_encryption(self):
        def action():
            self._require()
            if storage_vault.status(self.store)["encrypted"]:
                return storage_vault.status(self.store)
            if not self._confirm_native("Encrypt local history?",
                "Replace APRIL's local SQLite history with authenticated AES-256-GCM encrypted snapshots. "
                "The key stays in macOS Keychain. An encrypted recovery snapshot is kept. "
                "This covers chats, library copies, documents, memory and work records; exported files and browser state use their own storage. "
                "Keep a passphrase-protected project export for recovery on another Mac. Losing the Keychain key makes this history unreadable. "
                "The database stays in memory while APRIL is open (up to 256 MiB)."):
                return False
            return storage_vault.enable(self.store, self.directory / "chats.sqlite3")
        return self._action(action)

    def diagnostics(self):
        def action():
            self._require()
            packages = {}
            for name in ("httpx", "pywebview", "playwright", "cryptography", "pyobjc-core", "pypdf"):
                try:
                    packages[name] = version(name)
                except PackageNotFoundError:
                    packages[name] = "not installed"
            return {"april_version": VERSION, "build_identity": build_identity(), "system": platform.system(), "system_version": platform.mac_ver()[0] or platform.release(),
                "architecture": platform.machine(), "python": platform.python_version(), "packages": packages,
                "history_encrypted": storage_vault.status(self.store)["encrypted"],
                "local_work_available": bool(self.execution.status().get("available")),
                "connected_app_count": sum(bool(value) for value in self.connection_state.values()),
                "model_count": len(self.models), "busy": bool(self.busy),
                "privacy": "Contains no chats, email addresses, tokens, prompts, paths or provider responses."}
        return self._action(action)

    def export_diagnostics(self):
        result = self.diagnostics()
        if result.get("error"):
            return result
        def action():
            self._require()
            path = self._pick("SAVE", save_filename="april-diagnostics.json")
            return self._save_bytes(path, json.dumps(result["value"], indent=2).encode()) if path else False
        return self._action(action)

    def check_for_updates(self):
        def action():
            self._require()
            async def fetch():
                async with httpx.AsyncClient(timeout=20, trust_env=False, follow_redirects=False) as client:
                    response = await client.get("https://api.github.com/repos/Demonhari/april/releases/latest",
                        headers={"Accept": "application/vnd.github+json", "User-Agent": "APRIL/"+VERSION})
                    if response.status_code == 404:
                        head = await client.get("https://api.github.com/repos/Demonhari/april/branches/main",
                            headers={"Accept":"application/vnd.github+json", "User-Agent":"APRIL/"+VERSION})
                        remote = None
                        if head.status_code == 200 and len(head.content) <= 1_000_000:
                            try:
                                remote = head.json().get("commit", {}).get("sha")
                            except (ValueError, AttributeError, TypeError):
                                pass
                        local = build_identity()
                        comparison = compare_source(local, remote)
                        return {"available": False, "current": VERSION, "build_identity":local,
                                "source_differs":comparison["source_differs"],
                                "note": "No packaged release is published. " + comparison["note"],
                                "url": "https://github.com/Demonhari/april/tree/main"}
                if response.status_code != 200 or len(response.content) > 1_000_000:
                    raise ChatError("The update check is unavailable. Your installation was not changed.")
                data = response.json()
                tag = data.get("tag_name", "")
                if not isinstance(tag, str) or not re.fullmatch(r"v?\d+\.\d+\.\d+", tag) or data.get("prerelease") or data.get("draft"):
                    raise ChatError("The latest release has an unsupported version. Review releases on GitHub.")
                newer = tuple(map(int, tag.lstrip("v").split("."))) > tuple(map(int, VERSION.split(".")))
                return {"available": newer, "current": VERSION, "latest": tag,
                        "url": "https://github.com/Demonhari/april/releases/tag/"+tag,
                        "note": "Review the release and install its signed build." if newer else "This version is current."}
            self._last_update = asyncio.run(fetch())
            return self._last_update
        return self._action(action)

    def configure_auto_sync(self, projects, interval=300, account=False):
        def action():
            owner = self._require()
            if not isinstance(projects, list) or len(projects) > 10 or any(not isinstance(p, str) for p in projects):
                raise ChatError("Select up to ten projects for automatic sync.")
            if type(account) is not bool or (account and projects):
                raise ChatError("Choose selected projects or this account.")
            if not projects and not account:
                self._auto_sync = None
                self._sync_generation += 1
                return True
            if type(interval) is not int or not 60 <= interval <= 86400:
                raise ChatError("Choose a sync interval between one minute and one day.")
            if not self._sync_session:
                raise ChatError("Connect an encrypted sync folder first.")
            from cloud_sync import WorkerSync
            if isinstance(self._sync_session,WorkerSync):
                raise ChatError("Use Sync account with worker or reconnect a local sync folder.")
            names = {p["name"] for p in self.store.projects(owner)}
            if set(projects) - names:
                raise ChatError("Select projects belonging to this account.")
            if not self._confirm_native("Enable automatic encrypted sync?",
                "While APRIL is open and idle, synchronize these projects every "+str(interval)+" seconds:\n\n"+
                ("All current and future projects and all ordinary saved chats including archived conversations. Excludes private and temporary chats, global memories, settings and credentials." if account else "\n".join(projects))+"\n\nThis uses the selected sync folder and this session's passphrase. "
                "Incoming changes are merged using the existing conflict-copy rules. Deletions are not propagated. Sign-out or disconnect stops automatic sync."):
                return False
            self._sync_generation += 1
            self._auto_sync = {"owner": owner, "projects": list(dict.fromkeys(projects)), "interval": interval,
                "account":account,"next_run": time.time()+(0 if account else interval), "last_run": None, "last_error": ""}
            return True
        return self._action(action)

    def _tick_auto_sync(self):
        with self.guard:
            config = self._auto_sync
            if not config or config["owner"] != self.owner or not self._sync_session:
                self._auto_sync = None
                return
            if self.busy or self._voice_context or config.get("paused") or time.time() < config["next_run"]:
                return
            self.busy = True
            self.activity = "Synchronizing encrypted projects…"
            generation, session = self._sync_generation, self._sync_session
            projects = list(config["projects"])
        def run():
            error = ""
            try:
                if config.get("account"):
                    def current():
                        with self.guard:
                            return (generation==self._sync_generation and session is self._sync_session
                                    and config["owner"]==self.owner and self._auto_sync is config)
                    session.run_account(current)
                for project in projects:
                    with self.guard:
                        if generation != self._sync_generation or session is not self._sync_session:
                            return
                    session.run(project)
            except Exception:
                error = "Automatic sync paused. Check the connection, passphrase and available space before restarting."
            finally:
                with self.guard:
                    if self._auto_sync is config:
                        config["last_run"] = time.time()
                        config["last_error"] = error
                        config["next_run"] = time.time()+config["interval"]
                        config["paused"] = bool(error)
                    self._capability_cache.clear()
                    self.busy = False
                    self.activity = ""
                    if error:
                        self.error = error
        try:
            threading.Thread(target=run, daemon=True, name="april-encrypted-sync").start()
        except Exception:
            with self.guard:
                self.busy = False
                self.activity = ""
                self._auto_sync = None
                self.error = "Automatic sync could not start. Enable it again when ready."

    def sync_worker(self,interval,profiles=False,restore=False):
        def action():
            from cloud_sync import WorkerSync
            from native_secrets import secret_prompt
            owner=self._require()
            if type(profiles) is not bool or type(restore) is not bool or type(interval) is not int or not 60<=interval<=86400:
                raise ChatError("Choose an account sync interval.")
            if restore:
                session=self._sync_session
                if not isinstance(session,WorkerSync) or session.owner!=owner or not session.profiles:
                    raise ChatError("Connect worker sync with profile backup first.")
                return session.restore(lambda: self.owner==owner and self._sync_session is session,self._confirm_native)
            config=self.remote_work.config(owner)
            if not self._confirm_native("Use encrypted sync on this worker?",
                config["endpoint"]+"\nEvery "+str(interval)+" seconds while APRIL is open and idle. This replaces folder sync for this session. "
                "Includes ordinary chats, archived chats, projects and their files. Private and temporary chats, credentials and grants stay local. "
                "The worker sees encrypted snapshots, sizes and device identifiers. Conflicts become copies. Deletions do not propagate."+
                ("\nAlso back up global active memories, instructions, notes, theme and response preferences. Restore with separate review." if profiles else "")):
                return False
            password=secret_prompt("Worker sync passphrase","Use the same 12+ character passphrase on each Mac. The worker never receives it.")
            if not password or self.owner!=owner:
                return False
            self.remote_work._assert_connection(owner,config)
            session=WorkerSync(self.remote_work,owner,self.store,password,profiles)
            self._sync_session=session
            self._sync_generation+=1
            self._capability_cache.clear()
            self._auto_sync={"owner":owner,"projects":[],"interval":interval,"account":True,"worker":True,
                "next_run":time.time(),"last_run":None,"last_error":""}
            return True
        return self._action(action)
