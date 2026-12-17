"""Native user-facing controls for opt-in work, documents, media and scheduling."""
import asyncio
import base64
import json
import os
import threading
import time
from pathlib import Path

from attachments import prepare_file, metadata
from chat import ChatError
from execution import CodexAgent, ExecutionError
from native_voice import VoiceSession, VoiceError
from wake_example import MAX_EXAMPLES
from runtime_log import event
from browser_tools import BrowserSession
from mcp_client import Extensions
from media import Images, IMAGE_MODEL
from native_secrets import secret_prompt
from schedules import Schedules, background_installed, install_background, uninstall_background
from work_engine import WorkLedger
from realtime_voice_capabilities import RealtimeVoiceCapabilitiesMixin


class CapabilitiesMixin(RealtimeVoiceCapabilitiesMixin):
    def _init_capabilities(self, directory):
        self.directory = Path(directory)
        self.ledger = WorkLedger(self.store)
        self.temporary_ledger = WorkLedger(self.temporary)
        self.schedules = Schedules(self.store)
        self.schedules.recover()
        self.execution = CodexAgent(directory)
        self._init_code_projects()
        self._init_analytics()
        self.images = Images(self.store, self.connections.backend)
        self._init_realtime_voice()
        self._init_information_capabilities()
        self._init_media_workflows()
        self._init_recording_analysis()
        self._init_remote_work()
        self.extensions = Extensions(self.store, self.connections.backend)
        self.browser = None
        self._voice_context = None
        self._voice_generation = 0
        self._voice = VoiceSession()
        self._voice_state = self._voice.status()
        self._review_context = {}
        self._last_schedule_check = 0
        self._sync_session = None
        self._file_review = None
        self._capability_cache = {}
        self._init_extension_artifacts()
        self._init_artifact_workspace()
        self._init_production()
        self._init_desktop_capabilities()
        self._init_experience()
        self._init_workspace_hub()
        self._init_space()
        self._plugin_review = None
        self._last_voice_measurements = None

    def _reset_capabilities(self):
        if not hasattr(self, "execution"):
            return
        self._oauth_cancel.set()
        self._reset_media_workflows()
        self._reset_recording_analysis()
        if getattr(self, "_memory_profiles", None) is not None:
            self._memory_profiles.pending.clear()
        self._reset_remote_work()
        self._close_interactive_preview()
        self._work_resume_materials = {}
        self._clear_site_releases()
        self.end_voice()
        self._end_realtime_voice()
        self.execution.revoke()
        self.code_projects.close()
        self._close_analytics()
        if self.browser:
            self.browser.close()
        self.browser = None
        self._review_context.clear()
        self._sync_session = None
        self._file_review = None
        self._capability_cache.clear()
        self._reset_production()
        self._reset_artifact_workspace()
        self._reset_desktop_capabilities()
        self._reset_experience()
        self._plugin_review = None
        self._last_voice_measurements = None

    def _cached_capability(self, key, read, seconds=10):
        """Keep polling from reopening Keychain or decrypting sync snapshots."""
        now = time.monotonic()
        cached = self._capability_cache.get(key)
        if cached and now-cached[0] < seconds:
            return cached[1]
        value = read()
        self._capability_cache[key] = (now, value)
        return value

    def _ledger_for(self, store):
        if getattr(store,"is_private",False) is True:
            return store.private_ledger
        return self.temporary_ledger if store is self.temporary else self.ledger

    def _capability_state(self, chat_id=None):
        state = {"execution": self.execution.status(), "browser": bool(self.browser),
                 "browser_available": BrowserSession.available(), "voice": self._voice_snapshot(),
                 "images": False, "image_model": IMAGE_MODEL, "extensions": [],
                 "background": background_installed(), "documents": [], "generated_images": [],
                 "recall": None, "schedules": [], "sync": None}
        state["code_projects"] = self._code_projects_state()
        state["analytics"] = self._analytics_state()
        state.update(self._memory_work_state())
        state.update(self._extension_artifact_state())
        state.update(self._production_state())
        state.update(self._media_workflow_state())
        state.update(self._recording_analysis_state())
        state.update(self._remote_work_state())
        state["interactive_preview"]=self._interactive_preview_state()
        state.update(self._desktop_capability_state())
        state.update(self._experience_state())
        state.update(self._intelligence_state())
        state.update(self._realtime_voice_state())
        state.update(self._space_state())
        state["responsibilities"] = self._responsibility_summary()
        if not self.owner:
            state.update(self._workspace_hub_state(state))
            return state
        try:
            state["images"] = self._cached_capability(("images", self.owner), lambda: self.images.connected(self.owner))
            state["extensions"] = self.extensions.list(self.owner)
        except Exception:
            state["integration_error"] = "An optional integration needs Keychain access. Reconnect it in Capabilities."
        preferences = self.store.settings(self.owner)
        state["recall"] = self._cached_capability(("recall", self.owner, preferences["recall"], preferences["semantic_recall"], preferences.get("indexed_recall",False)), lambda: self.store.recall_status(self.owner), 30)
        state["schedules"] = self.schedules.list(self.owner)
        if self._sync_session:
            try:
                state["sync"] = self._cached_capability(("sync", self.owner), self._sync_session.status, 30)
            except Exception:
                state["sync"] = {"error": "The selected sync folder is unavailable. Reconnect it or try Sync again.", "available_projects": []}
        if chat_id:
            try:
                selected = self._chat_store(self.owner, chat_id)
                state["documents"] = selected.draft_list(self.owner, chat_id)
                if selected is self.store:
                    state["generated_images"] = self.images.list(self.owner, chat_id)
            except ChatError:
                pass
        state.update(self._workspace_hub_state(state))
        return state

    def _pick(self, kind, **kwargs):
        import webview
        enum = getattr(webview, "FileDialog", None)
        mode = getattr(enum, kind) if enum else getattr(webview, kind+"_DIALOG")
        owner=self.owner
        with self._native_review_lock:
            if self.owner!=owner:
                raise ChatError("The account changed before file selection.")
            selected = self._window.create_file_dialog(mode, **kwargs)
            if self.owner!=owner:
                raise ChatError("The account changed during file selection.")
        if not selected:
            return None
        return Path(selected if isinstance(selected, str) else selected[0])

    def enable_execution(self):
        def action():
            owner = self._require()
            folder = self._pick("FOLDER")
            if not folder:
                return False
            self.code_projects.check_overlap(owner, folder)
            result=self.execution.enable(owner, folder,
                lambda message: self._confirm_native("Enable local work?", message))
            if result and getattr(self,"_queued_build",None):
                self._stop_build()
            return result
        return self._action(action)

    def disable_execution(self):
        def action():
            self._stop_build()
            return self.execution.revoke()
        return self._action(action)

    def enable_browser(self, allow_local=False):
        def action():
            owner = self._require()
            if not isinstance(allow_local, bool):
                raise ChatError("Invalid browser settings.")
            if not BrowserSession.available():
                raise ChatError("Install the browser component using scripts/setup_browser.sh first.")
            if not self._confirm_native("Enable browser for this session?",
                    "APRIL will open a separate visible browser. You can sign in there yourself. Selected pages and screenshots can be sent to your model. Every click and typed entry requires review. " +
                    ("Localhost preview ports are also enabled. " if allow_local else "")+
                    "The browser closes when you disconnect or close APRIL."):
                return False
            if self.browser:
                self.browser.close()
            self.browser = BrowserSession(owner, self._confirm_native, allow_local)
            return True
        return self._action(action)

    def disable_browser(self):
        def action():
            if self.browser:
                self.browser.close()
            self.browser = None
        return self._action(action)

    def resume_browser_handoff(self, handoff_id):
        def action():
            owner=self._require()
            session=self.browser
            if not session or session.owner!=owner:
                raise ChatError("Enable Browser for this account before resuming.")
            result=asyncio.run(session.resume_handoff(owner,handoff_id))
            if self.owner!=owner or self.browser is not session:
                raise ChatError("The browser session changed. Review its current state again.")
            return result
        return self._action(action)

    def connect_images(self):
        def action():
            owner = self._require()
            key = secret_prompt("Connect image generation", "Optional: enter a dedicated OpenAI API key for image generation/editing. This uses separate API billing. ChatGPT text sign-in remains unchanged and never falls back to this key.")
            if not key:
                return False
            self.images.connect(owner, key.strip())
            self._capability_cache.clear()
            return True
        return self._action(action)

    def disconnect_images(self):
        def action():
            self.images.disconnect(self._require())
            self._capability_cache.clear()
            return True
        return self._action(action)

    def view_image(self, ident):
        def action():
            row = self.images.image(self._require(), ident)
            return {"id": row["id"], "prompt": row["prompt"], "data_url": "data:"+row["mime"]+";base64,"+base64.b64encode(row["data"]).decode("ascii")}
        return self._action(action)

    def save_image(self, ident):
        def action():
            row = self.images.image(self._require(), ident)
            suffix = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}[row["mime"]]
            path = self._pick("SAVE", save_filename="april-image"+suffix)
            if path is None:
                return False
            if path.suffix.lower() != suffix:
                path = path.with_name(path.name+suffix)
            return self._save_bytes(path, row["data"])
        return self._action(action)

    def connect_extension(self, name, endpoint, needs_token=False):
        def action():
            owner = self._require()
            from mcp_client import endpoint_url
            endpoint_url(endpoint)
            if not self._confirm_native("Connect extension?", name+"\n"+endpoint+"\nAPRIL will discover this service's tools. Select it explicitly for a turn; every tool invocation requires native review. Service instructions are untrusted."):
                return False
            token = secret_prompt("Extension access token", "Enter this service's token. It will be sent only to the exact endpoint you selected.") if needs_token else None
            if needs_token and not token:
                return False
            return asyncio.run(self.extensions.add(owner, name, endpoint, token))
        return self._action(action)

    def disconnect_extension(self, ident):
        return self._action(lambda: self.extensions.remove(self._require(), ident))

    def save_document(self, chat_id, title, body, document_id=None, expected_revision=None):
        return self._action(lambda: self._chat_store(self._require(), chat_id).draft_save(
            self.owner, chat_id, title, body, document_id, expected_revision))

    def get_document(self, chat_id, document_id):
        return self._action(lambda: self._chat_store(self._require(), chat_id).draft_get(self.owner, document_id))

    def document_history(self, chat_id, document_id):
        return self._action(lambda: self._chat_store(self._require(), chat_id).draft_history(self.owner, document_id))

    def restore_document(self, chat_id, document_id, revision, expected_revision):
        return self._action(lambda: self._chat_store(self._require(), chat_id).draft_restore(self.owner, document_id, revision, expected_revision))

    def revise_document(self, chat_id, document_id, selection, instruction, model, options):
        with self.guard:
            try:
                owner = self._require()
                selected = self._chat_store(owner, chat_id)
                doc = selected.draft_get(owner, document_id)
                if not isinstance(selection, str) or len(selection) > 40000 or selection and selection not in doc["body"]:
                    raise ChatError("Select text from the current saved document.")
                if not isinstance(instruction, str) or not 1 <= len(instruction.strip()) <= 8000:
                    raise ChatError("Describe the document change.")
                prompt = ("Revise this saved document. Preserve the rest of the content. Return the complete revised document as an april-draft block for owner review. "
                          "Do not claim the saved revision changed automatically.\nTitle: "+doc["title"]+
                          "\nRevision: "+str(doc["revision"])+"\nRequested change: "+instruction+
                          "\nSelected passage: "+(selection or "Entire document")+"\n\nDocument source:\n"+doc["body"])
                return self._start(chat_id, prompt, model, options)
            except Exception as exc:
                from app import safe_error
                return {"error": safe_error(exc)}

    def link_project_file(self, project, file_id, enabled=True):
        return self._action(lambda: self.store.project_file_link(self._require(), project, file_id, enabled))

    def project_files(self, project):
        return self._action(lambda: self.store.project_files(self._require(), project))

    def set_project_retrieval(self, project, enabled):
        def action():
            owner = self._require()
            if enabled and not self._confirm_native("Use project files automatically?", "Relevant passages from linked project files will be selected locally and sent with your submitted turns in this project. You can turn this off at any time."):
                return False
            self.store.set_project_retrieval(owner, project, enabled)
            return True
        return self._action(action)

    def reindex_library(self, file_id):
        return self._action(lambda: self.store.library_reindex(self._require(), file_id))

    def review_file_edit(self, spec):
        def action():
            owner = self._require()
            from document_edits import prepare_file_edit
            path = self._pick("OPEN", allow_multiple=False)
            if path is None:
                return False
            prepared = prepare_file_edit(prepare_file(path), spec)
            self._file_review = {"owner": owner, **prepared}
            return {"preview": prepared["preview"], "source_name": prepared["source_name"], "format": prepared["spec"]["format"]}
        return self._action(action)

    def save_file_edit(self):
        def action():
            owner = self._require()
            review = self._file_review
            self._file_review = None
            if not review or review["owner"] != owner:
                raise ChatError("Review the file changes again.")
            if not self._confirm_native("Save reviewed edited copy?", json.dumps(review["preview"], ensure_ascii=False, indent=2)[:24000]):
                return False
            name = Path(review["source_name"]).stem+"-edited."+review["spec"]["format"]
            path = self._pick("SAVE", save_filename=name)
            if path is None:
                return False
            return self._save_bytes(path, review["data"])
        return self._action(action)

    def _save_bytes(self, path, data):
        from artifacts import write_selected
        exists = path.exists()
        if exists and not self._confirm_native("Replace file?", "Replace "+path.name+"?"):
            return False
        write_selected(path, data, exists)
        return True

    def work_details(self, chat_id):
        with self.guard:
            try:
                owner=self._require()
                return {"value":self._ledger_for(self._chat_store(owner,chat_id)).detail(owner,chat_id)}
            except ChatError as exc:
                return {"error":str(exc)}

    def steer_work(self, text):
        if not self.owner or not self.execution.status()["running"]:
            return {"error":"Local work is not running."}
        if not isinstance(text,str) or not 1<=len(text.strip())<=8000:
            return {"error":"Enter a short steering instruction."}
        owner=self.owner
        def steer():
            try:asyncio.run(self.execution.steer(owner,text))
            except Exception:self.error="The local work instruction was not accepted. Retry when the current step finishes."
        threading.Thread(target=steer,daemon=True).start()
        return {"value":True}

    def export_project(self, project):
        def action():
            from project_sync import bundle_export
            owner=self._require()
            password=secret_prompt("Encrypt project export","Choose a strong passphrase of at least twelve characters. Share it separately from the exported file. Account tokens, execution permissions and temporary chats are excluded.")
            if not password:return False
            data=bundle_export(self.store,owner,project,password)
            path=self._pick("SAVE",save_filename="april-project.aprilbundle")
            if path is None:return False
            return self._save_bytes(path,data)
        return self._action(action)

    def import_project(self, as_shared=False):
        def action():
            from project_sync import bundle_import
            owner=self._require()
            if not isinstance(as_shared,bool):raise ChatError("Invalid import type.")
            path=self._pick("OPEN",allow_multiple=False)
            if path is None:return False
            if path.is_symlink() or path.stat().st_size>100*1024*1024:raise ChatError("Choose a bounded APRIL project bundle.")
            password=secret_prompt("Open encrypted project","Enter the project passphrase. Imports preserve divergent local conversations as separate copies.")
            if not password:return False
            if as_shared and not self._confirm_native("Import shared project?","This creates an independent copy. The sender's instructions and automatic file retrieval remain disabled until you review and enable them."):
                return False
            return bundle_import(self.store,owner,path.read_bytes(),password,as_shared=as_shared)
        return self._action(action)

    def connect_sync(self):
        def action():
            from project_sync import SyncFolder
            owner=self._require()
            folder=self._pick("FOLDER")
            if folder is None:return False
            if not self._confirm_native("Use encrypted project sync folder?","Choose a folder already synced by iCloud Drive or another service to your other Mac. APRIL publishes encrypted snapshots when you click Sync or explicitly enable automatic sync. Conflicts are retained as separate copies; deletions are not propagated. This is not a public share link or live collaborative editor."):
                return False
            password=secret_prompt("Project sync passphrase","Use the same strong passphrase (at least twelve characters) on your Macs. It stays in memory for this app session and is never placed in a model prompt.")
            if not password:return False
            self._auto_sync=None
            self._sync_generation+=1
            self._sync_session=SyncFolder(self.store,owner,folder,password)
            self._capability_cache.clear()
            return self._sync_session.status()
        return self._action(action)

    def sync_project(self, project):
        def action():
            self._require()
            if not self._sync_session:raise ChatError("Connect a sync folder first.")
            result=self._sync_session.run(project)
            self._capability_cache.clear()
            return result
        return self._action(action)

    def list_sync_projects(self):
        def action():
            self._require()
            if not self._sync_session:raise ChatError("Connect a sync folder first.")
            return self._sync_session.available_projects()
        return self._action(action)

    def disconnect_sync(self):
        def action():
            self._auto_sync=None
            self._sync_generation+=1
            self._sync_session=None
            self._capability_cache.clear()
            return True
        return self._action(action)

    def accept_work(self, work_id):
        def action():
            owner = self._require()
            row = self.store.work_get(owner, work_id)
            if row["status"] not in {"awaiting_review", "blocked", "awaiting_approval"}:
                raise ChatError("This work item is not awaiting review.")
            if not self._confirm_native("Mark work complete?", "Confirm that you reviewed the result and the requested outcome was achieved. This does not execute pending proposals."):
                return False
            self.store.work_finish(owner, work_id, "complete")
            return True
        return self._action(action)

    def create_schedule(self, title, prompt, model, connector, web, when, interval_seconds=0, limit=0, match=""):
        def action():
            owner = self._require()
            from connections import selected_providers
            if model not in {m["slug"] for m in self.models}:
                raise ChatError("Choose an available model.")
            providers = selected_providers(connector, self.connection_state)
            from schedules import validate_schedule, check_watch
            match_text = check_watch(interval_seconds, limit, match)
            value=validate_schedule(owner,title,prompt,model,providers,web,when,interval_seconds)
            repeat="Once" if not value["interval_seconds"] else "Every "+str(value["interval_seconds"])+" seconds"
            if limit:
                if not providers:
                    raise ChatError("Choose a connected app so this watch can check structured read evidence.")
                repeat += " up to "+str(limit)+" runs. Stop on "+("literal match: "+match_text if match_text else "changed evidence after baseline")
            if not self._confirm_native("Schedule read-only work?", value["title"]+"\n"+value["prompt"]+
                    "\nModel: "+value["model"]+"\nApps: "+(", ".join(value["providers"]) or "none")+
                    "\nFirst run: "+value["when"]+"\nRepeat: "+repeat+"\nWeb search: "+("on" if value["web"] else "off")+
                    "\nThis uses ChatGPT plan allowance at the scheduled time. It may read the selected apps, but cannot execute code, use browser/extensions/images or perform external writes. "
                    "Background runs need the optional macOS agent, a signed-in session, and an awake connected Mac."):
                return False
            return self.schedules.add(owner,value["title"],value["prompt"],value["model"],value["providers"],value["web"],value["when"],value["interval_seconds"],limit=limit,match=match_text)
        return self._action(action)

    def change_schedule(self, ident, enabled=None, delete=False):
        return self._action(lambda: self.schedules.update(self._require(), ident, enabled, delete))

    def enable_background(self):
        def action():
            self._require()
            if not self._confirm_native("Enable scheduled work while APRIL is closed?", "Install APRIL's per-user macOS background agent. It checks your explicitly enabled schedules once per minute. Your Mac must be awake, online and able to unlock Keychain. It performs read-only model work and can consume your plan allowance. Disable it here at any time."):
                return False
            return install_background(Path(__file__).with_name("app.py"))
        return self._action(action)

    def disable_background(self):
        return self._action(uninstall_background)

    def start_voice(self, chat_id, model, options, locale="en-US", mode="turn", wake=False, endpointing="fixed", engine="apple"):
        def validate():
            owner = self._require()
            store = self._chat_store(owner, chat_id)
            if (getattr(self, "_private_view_chat", None) or getattr(self, "_private_closed", False)
                    or getattr(store, "is_private", False) is True):
                raise ChatError("Open a regular chat before starting voice.")
            from generation import generation_options
            checked = generation_options(options)
            if engine not in ("apple", "local"):
                raise ChatError("Choose an on-device voice engine.")
            if engine == "local":
                from local_voice import available
                if not available():
                    raise ChatError("Rebuild APRIL to install the local voice models, or choose Mac speech.")
                # Voice never inherits credit-backed image tools, project routing,
                # remote extensions, automation or automatic continuations.
                checked = {"effort": checked.get("effort", "auto"), "mode": "chat"}
            from connections import selected_providers
            providers = selected_providers(checked.get("connector", ""), self.connection_state)
            if model not in {m["slug"] for m in self.models}:
                raise ChatError("Choose an available model.")
            if self._voice_context or self._realtime_active() or getattr(self,"_dictation_active",lambda:False)():
                raise ChatError("Stop the current voice session before starting another.")
            try:
                playing=self._speaker.speaking()
            except Exception:
                raise ChatError("Native playback status could not be checked. Stop read-aloud before starting voice.") from None
            if playing:
                raise ChatError("Stop or finish the current read-aloud before starting voice.")
            if mode not in ("turn","interrupt") or type(wake) is not bool:
                raise ChatError("Choose turn-based voice or spoken interruption and an explicit wake preference.")
            if endpointing not in ("fixed","fast","adaptive","manual"):
                raise ChatError("Choose fixed, fast, adaptive or manual voice turn endings.")
            return owner, store, self._voice_generation, checked, providers

        def prepare():
            session = validate()
            detail = "Speech recognition stays on your Mac. "
            detail += ("Review the transcript and choose Send speech to submit it to your selected model and apps. " if endpointing=="manual" else "After you stop speaking, the transcript is submitted to your selected model and apps. ")
            detail += ("Replies use the system voice. In regular saved chats, time, arithmetic, agenda and "
                       "reminder lists are answered aloud on this Mac. Say ‘end voice’ to stop. ")
            detail += ("Spoken interruption keeps the microphone open during replies. Input and native speech share an echo-cancelled audio engine; unsupported devices fail without enabling this mode. Speak to cancel the active reply and submit your new request after silence. " if mode=="interrupt" else "The microphone pauses while APRIL replies; Interrupt lets you speak again. ")
            detail += ("Start a request with Hey April, or say it alone and ask within five seconds. Wake listening runs only in this session. " if wake else "")
            detail += {"fixed":"Turn endings use your saved pause. ","fast":"Fast endings use a pause of at most 0.8 seconds and may cut off a slower phrase. ","adaptive":"Adaptive endings may extend your pause to four seconds based on local transcript cadence. This is a heuristic. ","manual":"Choose Send speech to submit each turn. Recognition stops after 50 seconds or Apple's final result and holds your text for review. "}[endpointing]
            if endpointing=="manual" and mode=="interrupt":
                detail += "The shared microphone remains active while text is held in spoken-interruption mode; End voice stops it. "
            detail += "End voice stops this session and its active reply. Unsupported on-device languages never fall back to cloud transcription."
            if engine == "local":
                detail = ("English and Malayalam recognition and spoken replies run on this Mac. "
                          "Local commands stay here. Other requests use text on your signed-in ChatGPT plan, "
                          "with no connected tools or paid API fallback. "
                          + ("Say Hey April first. " if wake else "")
                          + ("Ask now skips the greeting for one question. " if wake and mode == "turn" else "")
                          + ("Spoken interruption keeps the microphone open during replies. " if mode == "interrupt"
                             else "The microphone stays open and input is discarded during replies. ")
                          + ("Review each turn before sending. " if endpointing == "manual" else "A pause submits your request. ")
                          + "End voice stops listening.")
            return session, detail

        # Native review may stay open for minutes. Keep the state bridge
        # readable and invalidate the review on End, sign-out or scope change.
        prepared = self._action(prepare)
        if "error" in prepared:
            return prepared
        session, detail = prepared["value"]
        try:
            approved = self._confirm_native("Start on-device voice conversation?", detail)
        except Exception:
            return {"error": "Could not confirm microphone access. Start voice again."}
        if not approved:
            return {"value": False}

        def action():
            if validate() != session:
                raise ChatError("The voice session changed. Start voice again.")
            owner, _, _, checked, _ = session
            audio = None
            if mode == "interrupt":
                from native_duplex import DuplexAudio
                audio = DuplexAudio()
            self._voice_generation += 1
            self._voice_context = {"owner": owner, "chat_id": chat_id, "model": model,
                "options": {**checked, "speak": True}, "locale": locale, "generation": self._voice_generation,
                "mode":mode,"wake":wake,"audio":audio,"monitor":False,"endpointing":endpointing,"measurements":[],
                "engine":engine}
            self._last_voice_measurements = None
            try:
                if audio is not None:
                    self._speaker.set_output(audio)
                self._arm_voice(self._voice_context)
            except Exception:
                self.end_voice()
                raise
            return True
        return self._action(action)

    def end_voice(self):
        with self.guard:
            context = self._voice_context
            if context:
                context.pop("wake_sample", None)
                context.pop("wake_phrase", None)
                context.pop("wake_examples", None)
                context.pop("wake_candidate", None)
                from voice_metrics import summarize_turns
                self._last_voice_measurements = (context["owner"],summarize_turns(context.get("measurements",[])))
            self._voice_generation += 1
            self._voice_context = None
            if hasattr(self, "_voice"):
                self._voice.stop()
                self._voice_state = self._voice.status()
        if context and context.get("chat_id"):
            self._stop_voice_work(context["chat_id"])
        if hasattr(self, "_speaker"):
            try:
                self._speaker.stop()
            except Exception:
                pass
        if context and context.get("audio"):
            context["audio"].close()
            self._speaker.set_output(None)
        return {"value": True}

    def _stop_voice_work(self, chat_id):
        if callable(getattr(self,"_chat_busy",None)):
            return self.stop(chat_id=chat_id)
        return self.stop()

    def _voice_chat_busy(self, chat_id):
        method=getattr(self,"_chat_busy",None)
        return method(chat_id) if callable(method) and chat_id else self.busy

    def interrupt_voice(self):
        with self.guard:
            if not self._voice_context:
                return {"error": "Start a voice session first."}
            local = self._voice_context.get("engine") == "local"
            context = self._voice_context if local else dict(self._voice_context)
            context["wake_gate"] = None
            context.pop("wake_notice_until", None)
            context.pop("wake_check", None)
            context.pop("wake_testing", None)
            context.pop("wake_report", None)
            context.pop("wake_sample", None)
            context.pop("wake_candidate", None)
            context.pop("example_status", None)
            self._voice_generation += 1
            context["generation"] = self._voice_generation
            self._voice_context = context
            if local and getattr(self._voice._adapter, "request", None) is not None:
                self._voice.suspend_local()
                context["binding"]["generation"] = self._voice_generation
            else:
                self._voice.stop()
                context.pop("binding", None)
            self._voice_state = self._voice.status()
        self.stop_speech()
        self._stop_voice_work(context.get("chat_id"))
        threading.Thread(target=self._resume_voice, args=(context["generation"],), daemon=True).start()
        return {"value": True}

    def _voice_matches(self, generation, voice=None):
        context = self._voice_context
        return bool(context and context["generation"] == generation and context["owner"] == self.owner
                    and (voice is None or self._voice is voice))

    def _arm_voice(self, context, monitor=False, *, ask_once=False, playback=False, acknowledged=False):
        """Bind callbacks to this session and utterance, including late native events."""
        generation = context["generation"]
        if not self._voice_matches(generation):
            return
        from native_duplex import LocalGate, VoiceTextGate, WakeCheck
        local = context.get("engine") == "local"
        checking = context.get("wake_check") == "recording"
        echo = context["audio"].echo if context.get("audio") else None
        context["monitor"] = monitor
        if local:
            gate = LocalGate(echo=echo, wake=context.get("wake", False), checking=checking,
                             pending=ask_once or acknowledged, examples=context.get("wake_examples", ()))
            context["wake_gate"] = gate
            context.pop("wake_notice_until", None)
            if context.get("binding"):
                self._voice.rearm_local(gate, playback=playback, acknowledged=acknowledged)
                return
        else:
            previous = context.get("wake_gate")
            pending = previous.pending_until if previous and previous.pending else 0.
            gate = WakeCheck() if checking else VoiceTextGate(
                echo=echo, wake=context.get("wake", False), phrase=context.get("wake_phrase", ""),
                pending_until=pending)
            context["wake_gate"] = gate
        self._voice.stop()
        binding={"generation":generation}
        context["binding"]=binding
        kwargs=self._voice_session_kwargs()
        kwargs["endpointing"]=context.get("endpointing","fixed")
        if checking:
            kwargs.update(initial_timeout=8, endpointing="fixed")
        elif monitor or context.get("wake"):
            kwargs["initial_timeout"]=60
        if local:
            from local_voice import LocalRequest
            from native_voice import _AppleSpeech
            def create_request(result, fail):
                return LocalRequest(gate, kwargs["silence_seconds"], kwargs["endpointing"],
                                    result, fail, lambda: self._voice_spoken_interrupt(context, binding, voice),
                                    language="ml" if context["locale"] == "ml-IN" else "")
            kwargs["session_guard"] = self.guard
            kwargs["adapter"] = _AppleSpeech(shared_audio=context.get("audio"), wake=gate.wake,
                                             local_factory=create_request)
        elif context.get("audio"):
            from native_voice import _AppleSpeech
            kwargs["adapter"]=_AppleSpeech(shared_audio=context["audio"], wake=gate.wake)
        if not local:
            if gate.wake:
                kwargs["wake_gate"] = gate
            else:
                kwargs["text_filter"] = gate.filter
        voice = VoiceSession(
            on_update=lambda status: self._voice_update(status, binding["generation"], voice),
            on_final=None if checking else lambda text: self._voice_final(text, binding["generation"], voice),
            on_error=lambda message: self._voice_error(message, binding["generation"], voice),
            on_speech=lambda:self._voice_spoken_interrupt(context,binding,voice),
            on_empty=lambda:self._voice_empty(binding["generation"],voice),
            **kwargs)
        self._voice = voice
        self._voice_state = voice.status()
        locale = context["locale"]
        voice.start(locale if not local or locale in ("en-GB", "en-IN", "en-US") else "en-US")

    def _voice_update(self, status, generation=None, voice=None):
        with self.guard:
            if generation is not None and not self._voice_matches(generation, voice):
                return
            context=self._voice_context or {}
            from voice_metrics import collect_turn
            collect_turn(context,status)
            if status.get("text") or getattr(context.get("wake_gate"), "pending", False):
                context.pop("wake_notice_until", None)
            audio=context.get("audio")
            self._voice_state = {**status,"mode":context.get("mode","turn"),"wake":context.get("wake",False),
                "monitoring_reply":context.get("monitor",False),"chat_id":context.get("chat_id"),
                "speech":getattr(self._speaker,"voice_status",lambda:{})(),
                **({"health":audio.health()} if audio else {})}

    def _voice_snapshot(self, *, include_sample=True):
        context = self._voice_context
        value = {**self._voice_state, "active": bool(context)}
        if context and context.get("engine") == "local":
            value["local_auto"] = True
            value["malayalam_only"] = context["locale"] == "ml-IN"
            value["example_count"] = len(context.get("wake_examples", ()))
            value["example_limit"] = MAX_EXAMPLES
            request = getattr(getattr(self._voice, "_adapter", None), "request", None)
            value["decoding"] = bool(getattr(request, "decoding", False))
            listener = getattr(request, "listener", None)
            if listener is not None:
                value["listener_state"] = listener.state
                value["detector"] = listener.detector.name if listener.detector else "off"
                value["wake_counts"] = dict(listener.counters)
        if context and context.get("wake_check") and context["owner"] == self.owner:
            value["wake_check"] = context["wake_check"]
            value["wake_testing"] = bool(context.get("wake_testing"))
            value["example_ready"] = context.get("wake_candidate") is not None
            if context.get("example_status"):
                value["example_status"] = context["example_status"]
            if include_sample and context["wake_check"] == "review":
                value["wake_sample"] = context.get("wake_sample", "")
                if context.get("wake_report"):
                    value["wake_report"] = context["wake_report"]
        if context and (context.get("wake_phrase") or context.get("wake_examples")) and context["owner"] == self.owner:
            value["wake_tuned"] = True
        if context and (context.get("wake") or value.get("local_auto")) and value.get("state") == "listening":
            gate = context.get("wake_gate")
            value["wake_pending"] = bool(gate and gate.pending)
            if not value["wake_pending"] and not value.get("text") and time.monotonic() < context.get("wake_notice_until", 0):
                value["wake_notice"] = context["wake_notice"]
                if include_sample and context["owner"] == self.owner and context.get("wake_report"):
                    value["wake_report"] = context["wake_report"]
            health = getattr(self._voice, "input_health", lambda: None)()
            if health is not None:
                value["health"] = health
        return value

    def voice_health(self):
        with self.guard:
            if not self.owner:return {"error":"Continue with ChatGPT first."}
            context=self._voice_context or {}
            audio=context.get("audio")
            from voice_metrics import summarize_turns
            saved=getattr(self,"_last_voice_measurements",None)
            measurements=summarize_turns(context.get("measurements",[])) if context else saved[1] if saved and saved[0]==self.owner else summarize_turns([])
            return {"value":{**self._voice_snapshot(include_sample=False),
                "measurements":measurements,
                "speech":getattr(self._speaker,"voice_status",lambda:{})(),
                **({"health":audio.health()} if audio else {})}}

    def setup_voice_wake(self, action, utterance_id):
        """Only the owner can start a fresh test or approve its exact result."""
        def apply():
            from voice_wake import split_wake
            owner = self._require()
            context = self._voice_context
            status = self._voice_state
            if (not context or context["owner"] != owner or context["mode"] != "turn"
                    or not context.get("wake") or not utterance_id or status.get("utterance_id") != utterance_id):
                raise ChatError("Start a turn-based wake session and try again.")
            stage = context.get("wake_check")
            local = context.get("engine") == "local"
            if action in ("ask", "test") and not local:
                raise ChatError("Choose local conversation recognition first.")
            if action == "test" and not context.get("wake_examples"):
                raise ChatError("Teach a greeting before testing it.")
            if stage == "review":
                allowed = ("test", "cancel") if context.get("wake_testing") else ("check", "use", "cancel")
                if action not in allowed:
                    raise ChatError("Review the microphone check first.")
            elif stage == "recording":
                if action != "cancel":
                    raise ChatError("Wait for the microphone check to finish.")
            elif (action not in ("check", "clear", "ask", "test") or status["state"] != "listening"
                  or status["text"] or context["wake_gate"].pending):
                raise ChatError("Wait until APRIL is listening for the wake phrase.")

            if action == "use" and context.get("engine") == "local":
                if context.get("wake_candidate") is None:
                    raise ChatError("Say just the greeting and try again.")
                examples = context.get("wake_examples", ()) + (context["wake_candidate"],)
                context["wake_examples"] = examples[-MAX_EXAMPLES:]
                event("Voice wake example enabled for this session")
            elif action == "use":
                sample = context.get("wake_sample")
                if not sample:
                    raise ChatError("Say just the greeting and try again.")
                if split_wake(sample) is None:
                    context["wake_phrase"] = sample
                else:
                    context.pop("wake_phrase", None)
            elif action == "clear":
                context.pop("wake_phrase", None)
                context.pop("wake_examples", None)
            context.pop("wake_candidate", None)
            context.pop("example_status", None)
            context.pop("wake_sample", None)
            context.pop("wake_notice_until", None)
            context.pop("wake_check", None)
            context.pop("wake_testing", None)
            context.pop("wake_report", None)
            if action in ("check", "test"):
                context["wake_check"] = "recording"
                context["wake_testing"] = action == "test"
            context["wake_gate"] = None
            try:
                self._arm_voice(context, ask_once=action == "ask")
            except Exception:
                self.end_voice()
                raise
            return True
        return self._action(apply)

    def _review_wake_check(self, context):
        gate = context["wake_gate"]
        if context.get("engine") == "local":
            if not context.get("wake_testing"):
                context["wake_candidate"] = getattr(gate, "example", None)
            context["wake_report"] = getattr(gate, "example_report", None)
            context["example_status"] = getattr(gate, "example_status", "unclear")
            gate.example = None
        context["wake_sample"], gate.sample = gate.sample, ""
        context["wake_check"] = "review"
        self._voice_state = {**self._voice_state, "state": "wake_review", "text": ""}

    def _voice_spoken_interrupt(self, context, binding, voice):
        with self.guard:
            if not self._voice_matches(binding["generation"],voice) or context is not self._voice_context:
                return
            if context.get("mode")!="interrupt" or not context.get("monitor"):
                return
            # Keep the recognizer and the first words of the interruption.
            # Invalidate the old model/speech generation before cancelling it.
            self._voice_generation+=1
            context["generation"]=self._voice_generation
            binding["generation"]=self._voice_generation
            context["monitor"]=False
            chat_id=context["chat_id"]
        self._stop_voice_work(chat_id)

    @staticmethod
    def _wake_miss(context, voice):
        gate = context.get("wake_gate")
        if not gate or not gate.wake or gate.pending or context.get("monitor"):
            return
        if gate.missed:
            context["wake_notice"] = "unmatched"
            event("Voice speech recognised without wake phrase", once=True)
        elif voice.status().get("wake_signal") and not gate.bare_wake:
            context["wake_notice"] = "no_words"
            event("Voice microphone signal without speech result", once=True)
        else:
            return
        context["wake_report"] = getattr(gate, "example_report", None)
        context["wake_notice_until"] = time.monotonic() + 12

    def _voice_empty(self, generation, voice):
        with self.guard:
            if not self._voice_matches(generation,voice):return
            context=self._voice_context
            if not (context.get("monitor") or context.get("wake") or context.get("engine") == "local"):return
            if context.get("wake_check"):
                self._review_wake_check(context)
                return
            gate = context.get("wake_gate")
            local = context.get("engine") == "local"
            if not local:
                self._wake_miss(context, voice)
            if (gate and gate.bare_wake and gate.pending and
                    (local or context.get("mode") == "turn" and context.get("endpointing") != "manual")
                    and not self._voice_chat_busy(context["chat_id"])):
                self._voice_state = {**self._voice_state, "state": "speaking", "wake_reply": True}
                threading.Thread(target=self._speak_local, args=(generation, voice, "Yes?"), daemon=True).start()
                return
            # Apple recognition tasks are bounded. Rotate an empty wake/echo
            # utterance without uploading it, changing permissions or replaying.
            self._arm_voice(context,monitor=context.get("monitor",False))

    def _voice_error(self, message, generation=None, voice=None):
        with self.guard:
            if generation is not None and not self._voice_matches(generation, voice):
                return
            context=self._voice_context
            if (context and (context.get("monitor") or context.get("wake"))
                    and message.startswith("No speech was detected")):
                if context.get("wake_check"):
                    self._review_wake_check(context)
                    return
                self._wake_miss(context, self._voice)
                self._arm_voice(context,monitor=context.get("monitor",False))
                return
            if context:
                context.pop("wake_sample", None)
                context.pop("wake_phrase", None)
                context.pop("wake_examples", None)
                context.pop("wake_candidate", None)
                from voice_metrics import summarize_turns
                self._last_voice_measurements=(context["owner"],summarize_turns(context.get("measurements",[])))
                event("Voice input stopped after an error")
            self._voice_generation += 1
            self._voice_context = None
            self._voice.stop()
            self._voice_state = self._voice.status()
            self._voice_state["error"] = message
            self.error = message
        if context and context.get("chat_id"):
            self._stop_voice_work(context["chat_id"])
        if context and context.get("audio"):
            context["audio"].close()
            self._speaker.set_output(None)

    def _voice_final(self, text, generation=None, voice=None):
        with self.guard:
            context = self._voice_context
            if not context or context["owner"] != self.owner or generation is not None and not self._voice_matches(generation, voice):
                return
            if self._voice_chat_busy(context["chat_id"]):
                threading.Thread(target=self._submit_interrupted_voice,args=(text,context["generation"],voice),daemon=True).start()
                return
            self._submit_voice_text(text,context,voice)

    def _submit_voice_text(self, text, context, voice):
        from project_intelligence_capabilities import local_kind
        phrase = text.strip().rstrip("?.!")
        if phrase.casefold() in ("end voice", "stop listening", "end voice session", "go to sleep", "നിർത്തൂ", "ശബ്ദം നിർത്തുക"):
            self.end_voice()
            return
        local_ml = {"സമയം എത്രയായി": "time", "ഇപ്പോൾ സമയം എത്രയായി": "time", "സമയം എത്ര": "time",
                    "ഇപ്പോൾ സമയം എത്ര": "time", "ഇന്നത്തെ തീയതി": "date", "ഇന്ന് ഏത് ദിവസമാണ്": "date"}
        kind = local_ml.get(phrase) or local_kind(phrase)
        if kind == "memory":
            self._voice_error("Use the text composer to manage saved memories.", context["generation"], voice)
            return
        if kind in ("agenda", "time", "date", "reminders", "math"):
            if not self._voice_matches(context["generation"], voice):
                return
            try:
                if self._chat_store(context["owner"], context["chat_id"]) is not self.store:
                    raise ChatError("Local voice commands require a regular saved chat.")
                answer = self._local_result(context["owner"], phrase, kind)
                if phrase in local_ml:
                    answer = ("ഇപ്പോൾ സമയം " if kind == "time" else "ഇന്നത്തെ തീയതി ") + answer
            except Exception:
                self._voice_error("Could not answer locally. Try a regular saved chat.", context["generation"], voice)
                return
            context["wake_gate"] = None
            generation = context["generation"]
            event("Voice answering locally")
            self._voice_state = {**self._voice_state, "state": "speaking", "text": "", "local_reply": True}
            threading.Thread(target=self._speak_local, args=(generation, voice, answer), daemon=True).start()
            return
        # A spoken question must not consume attachments staged for a typed turn.
        isolated = {"_turn_materials": ((), None)} if context.get("engine") == "local" else {}
        if context.get("engine") == "local":
            context["playback_before"] = getattr(self._speaker, "playback_count", 0)
        result = self._start(context["chat_id"], text, context["model"], context["options"], **isolated)
        if result.get("error"):
            self._voice_error(result["error"])
        elif self._voice_matches(context["generation"],voice):
            context["wake_gate"]=None
            if context.get("mode")=="interrupt":
                self._arm_voice(context,monitor=True)

    def _speak_local(self, generation, voice, answer):
        def current():
            return self._voice_matches(generation, voice)
        try:
            if not current():
                return
            if not self._speaker.speak(answer[:2400], can_start=current):
                raise VoiceError("No local speech output.")
            event("Voice local playback started")
            with self.guard:
                if not current():
                    return
                if self._voice_context.get("engine") == "local":
                    voice._adapter.request.playback_started()
                if self._voice_context.get("mode") == "interrupt" and not self._voice_state.get("wake_reply"):
                    self._arm_voice(self._voice_context, monitor=True)
            self._resume_voice(generation)
        except Exception:
            self._voice_error("Local voice playback failed. Start voice again.", generation)

    def _submit_interrupted_voice(self, text, generation, voice):
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            with self.guard:
                if not self._voice_matches(generation,voice):return
                context=self._voice_context
                if not self._voice_chat_busy(context["chat_id"]):
                    self._submit_voice_text(text,context,voice)
                    return
            time.sleep(.1)
        self._voice_error("The interrupted reply did not stop in time. Your new speech was not submitted; start voice again.",generation,voice)

    def _resume_voice(self, generation):
        deadline = time.monotonic()+180
        while time.monotonic() < deadline:
            with self.guard:
                context = self._voice_context
                if not context or context["generation"] != generation or context["owner"] != self.owner:
                    return
                ready = not self._voice_chat_busy(context.get("chat_id"))
            if ready:
                try:
                    failure=getattr(self._speaker,"failure","")
                    if isinstance(failure,str) and failure:
                        self._voice_error(failure,generation)
                        return
                    speaking = self._speaker.speaking()
                except Exception:
                    self._voice_error("Native playback status could not be verified. Voice stopped to avoid recording its own reply; start it again.",generation)
                    return
                if not speaking:
                    with self.guard:
                        current = self._voice_context
                        if not current or current["generation"] != generation or current["owner"] != self.owner:
                            return
                        if not self._voice_chat_busy(current.get("chat_id")):
                            try:
                                if current.get("mode")=="interrupt" and self._voice.status().get("state") in ("authorizing","listening","finalizing"):
                                    current["monitor"]=False
                                    self._voice_update(self._voice.status(),generation,self._voice)
                                    return
                                if current.get("engine") == "local":
                                    before = current.pop("playback_before", None)
                                    if before is not None and getattr(self._speaker, "playback_count", 0) != before:
                                        self._voice._adapter.request.playback_started()
                                    self._arm_voice(current, playback=True,
                                                    acknowledged=bool(self._voice_state.get("wake_reply")))
                                else:
                                    self._arm_voice(current)
                            except Exception as exc:
                                self._voice_error(str(exc) if isinstance(exc, VoiceError) else "Voice could not resume. Start it again.")
                            return
            time.sleep(.03 if context.get("engine") == "local" else .15)
        with self.guard:
            if self._voice_context and self._voice_context["generation"] == generation:
                self._voice_error("Voice paused after waiting for the response or playback. Start Voice again when you are ready.")

    def close_capabilities(self):
        self._project_keys.clear()
        with self.guard:
            self._stop_reviews()
            self._stop_table()
            self._team_copy=self._team_board=None
            self._end_pair()
            self._activity=None
            self._stop_studio()
            self._discard_capture()
            self._stop_build()
            self._checkins={}
            self._follow_permissions={}
        self._close_private_chats()
        self._reset_recording_analysis()
        if getattr(self, "_memory_profiles", None) is not None:
            self._memory_profiles.pending.clear()
        self._end_realtime_voice()
        self._clear_site_releases()
        self._oauth_cancel.set()
        self._reset_experience()
        self._close_interactive_preview()
        self._reset_remote_work()
        self._reset_production()
        self._reset_artifact_workspace()
        self._reset_desktop_capabilities()
        self.end_voice()
        self.execution.revoke()
        self.code_projects.close()
        self._close_analytics()
        if self.browser:
            self.browser.close()
        self.stop()
        return True
