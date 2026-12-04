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
import storage_vault

VERSION = "2.0.0"


class ProductionCapabilitiesMixin:
    def _init_production(self):
        self.code_workspace = CodingWorkspace(self.store, self.directory)
        self._auto_sync = None
        self._sync_generation = 0
        self._last_update = None
        self._runtime_checkpoints = {}

    def _reset_production(self):
        if hasattr(self, "code_workspace"):
            self.code_workspace.disable()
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
        return {"version": VERSION, "coding": coding, "vault": storage_vault.status(self.store),
                "auto_sync": {k:v for k,v in self._auto_sync.items() if k!="owner"} if self._auto_sync else None,
                "update": self._last_update}

    def enable_code_workspace(self):
        def action():
            owner = self._require()
            folder = self._pick("FOLDER")
            return self.code_workspace.enable(owner, folder, lambda message:
                self._window.create_confirmation_dialog("Open coding workspace", message)) if folder else False
        return self._action(action)

    def disable_code_workspace(self):
        return self._action(lambda: self.code_workspace.disable())

    def code_files(self):
        return self._action(lambda: self.code_workspace.tree(self._require()))

    def code_read(self, path):
        return self._action(lambda: self.code_workspace.read(self._require(), path))

    def code_save(self, path, body, expected_sha256):
        return self._action(lambda: self.code_workspace.save(self._require(), path, body, expected_sha256))

    def code_git(self):
        return self._action(lambda: self.code_workspace.git(self._require()))

    def code_checkpoints(self):
        return self._action(lambda: self.code_workspace.list_checkpoints(self._require()))

    def code_remove_checkpoint(self, ident):
        def action():
            owner = self._require()
            if not self._window.create_confirmation_dialog("Remove text checkpoint?", "This removes only the selected rollback copy. Workspace files stay unchanged."):
                return False
            return self.code_workspace.remove_checkpoint(owner, ident)
        return self._action(action)

    def code_rollback(self, ident):
        return self._action(lambda: self.code_workspace.rollback(self._require(), ident,
            lambda message: self._window.create_confirmation_dialog("Review workspace rollback", message)))

    def run_code_task(self, chat_id, task, model):
        with self.guard:
            if self.busy:
                return {"error": "Wait for the current work to finish."}
            try:
                owner = self._require()
                folder = self.code_workspace._require(owner)
                grant = self.execution._require(owner)
                if folder != grant.workspace:
                    raise ChatError("Enable Local work for this same coding workspace first.")
                if not isinstance(task, str) or not 1 <= len(task.strip()) <= 8000:
                    raise ChatError("Describe a command, test, build or analysis task under 8,000 characters.")
                if not self._window.create_confirmation_dialog("Run in the coding sandbox?",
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
            if not self._window.create_confirmation_dialog("Encrypt local history?",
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
            return {"april_version": VERSION, "system": platform.system(), "system_version": platform.mac_ver()[0] or platform.release(),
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
                    return {"available": False, "current": VERSION, "note": "No packaged release is published yet. Source updates are available on GitHub.",
                            "url": "https://github.com/Demonhari/april"}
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

    def configure_auto_sync(self, projects, interval=300):
        def action():
            owner = self._require()
            if not isinstance(projects, list) or len(projects) > 10 or any(not isinstance(p, str) for p in projects):
                raise ChatError("Select up to ten projects for automatic sync.")
            if not projects:
                self._auto_sync = None
                self._sync_generation += 1
                return True
            if type(interval) is not int or not 300 <= interval <= 86400:
                raise ChatError("Choose a sync interval between five minutes and one day.")
            if not self._sync_session:
                raise ChatError("Connect an encrypted sync folder first.")
            names = {p["name"] for p in self.store.projects(owner)}
            if set(projects) - names:
                raise ChatError("Select projects belonging to this account.")
            if not self._window.create_confirmation_dialog("Enable automatic encrypted sync?",
                "While APRIL is open and idle, synchronize these projects every "+str(interval//60)+" minutes:\n\n"+
                "\n".join(projects)+"\n\nThis uses the selected sync folder and this session's passphrase. "
                "Incoming changes are merged using the existing conflict-copy rules. Deletions are not propagated. Sign-out or disconnect stops automatic sync."):
                return False
            self._sync_generation += 1
            self._auto_sync = {"owner": owner, "projects": list(dict.fromkeys(projects)), "interval": interval,
                "next_run": time.time()+interval, "last_run": None, "last_error": ""}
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
                for project in projects:
                    with self.guard:
                        if generation != self._sync_generation or session is not self._sync_session:
                            return
                    session.run(project)
            except Exception:
                error = "Automatic sync paused. Check the connected folder and use Sync now to review the result."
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
