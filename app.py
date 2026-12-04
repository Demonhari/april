"""APRIL desktop shell. No server except a temporary OAuth callback."""
import asyncio
import fcntl
import hmac
import os
import subprocess
import tempfile
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from april_common.credentials import CredentialKey, CredentialStoreError, MacOSKeychain
from services.tri_triag.chatgpt_signin import ChatGPTAccount, ChatGPTConnectionError
from chat import ChatError, Store, discover, render, chat_with_tools, external_url
from clipboard import copy_text
from workspace import WorkspaceStore
from artifacts import validate, file_bytes, suggested_name, write_selected, ArtifactError
from local_tools import calculate, ToolError
from speech import Speaker
from connections import Connections, ConnectionError, PROVIDERS, GOOGLE_SCOPES, native_token_prompt, dispatch_many, selected_providers
from git_changes import prepare_change, apply_change, ReviewQueue, ChangeError
from reviewed_actions import validate_action, execute_action, ActionQueue, ActionError, action_label
from workspace_files import snapshot_folder, snapshot_metadata, dispatch_workspace, workspace_call, WorkspaceError
from attachments import prepare_file, metadata, attachment_size, MAX_FILES, MAX_REQUEST_BYTES, AttachmentError, message_text

USAGE_URL = "https://chatgpt.com/#settings/usage"

class LocalCallback(HTTPServer):
    def get_request(self):
        conn, address = super().get_request()
        conn.settimeout(3)
        return conn, address

def sign_in(account):
    result = {}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query, keep_blank_values=True)
            state = query.get("state", [""])[0]
            pending = account.pending
            valid = (self.headers.get("Host") == "127.0.0.1:" + str(self.server.server_port)
                     and parsed.path == "/auth/callback" and not parsed.scheme
                     and pending is not None and hmac.compare_digest(state, pending.state)
                     and all(len(query.get(key, [])) <= 1 for key in ("state", "code", "client_id", "error")))
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            if valid:
                result.update({key: query.get(key, [None])[0]
                               for key in ("state", "code", "client_id", "error")})
            self.wfile.write(b"Authorization received. Return to APRIL." if valid
                             else b"Invalid authorization callback.")

    with LocalCallback(("127.0.0.1", 0), Handler) as server:
        server.timeout = 0.5
        try:
            url = account.begin(port=server.server_port, returning=account.read() is not None)
            if not webbrowser.open(url):
                raise ChatError("Could not open the browser.")
            deadline = time.monotonic() + 300
            while not result and time.monotonic() < deadline:
                server.handle_request()
            if not result:
                raise ChatError("Sign-in timed out. Please try again.")
            return asyncio.run(account.finish(state=result["state"], code=result["code"],
                returned_client_id=result["client_id"], error=result["error"]))
        finally:
            account.pending = None

def safe_error(exc):
    if isinstance(exc, (ChatError, ChatGPTConnectionError, CredentialStoreError, AttachmentError, ArtifactError, ToolError, ConnectionError, ChangeError, ActionError, WorkspaceError)):
        return str(exc)
    return "APRIL could not complete this action. Please retry."

class Bridge:
    """Only explicitly named chat operations are exposed to the local UI."""
    def __init__(self, directory):
        self.store = WorkspaceStore(directory / "chats.sqlite3")
        self.temporary = WorkspaceStore(":memory:")
        self.pending_files = []
        self._window = None
        self._speaker=Speaker()
        self.connections=Connections()
        self.reviews=ReviewQueue()
        self.action_reviews=ActionQueue()
        self.pending_workspace=None
        self.write_state={name:False for name in PROVIDERS}
        self.connection_state={name:False for name in PROVIDERS}
        self.keys = MacOSKeychain()
        self.account = ChatGPTAccount(directory / "auth", credential_store=self.keys)
        self.guard = threading.RLock()
        self.owner = None
        self.email = None
        self.models = []
        self.busy = False
        self.error = ""
        self.activity = ""
        self.loop = None
        self.task = None
        self.cancel = False
        self._identity()

    def _identity(self):
        self.pending_files = []
        self.reviews.clear()
        self.action_reviews.clear()
        self.pending_workspace=None
        self.write_state={name:False for name in PROVIDERS}
        if hasattr(self,"temporary"):
            self.temporary.db.close()
            self.temporary = WorkspaceStore(":memory:")
        self.owner = self.email = None
        self.connection_state={name:False for name in PROVIDERS}
        self.models = []
        try:
            record = self.account.read()
            if record and self.account.status().get("plan_usage_enabled"):
                subject = record.get("subject")
                if not isinstance(subject, str) or not subject:
                    raise ChatError("Invalid account identity. Sign in again.")
                self.owner = subject
                self.email = record.get("email") or "ChatGPT account"
                try:
                    self.connection_state=self.connections.status(subject)
                    self.write_state=self.connections.write_status(subject)
                except ConnectionError:self.error="Connected-app Keychain is unavailable."
        except Exception as exc:
            self.error = safe_error(exc)

    def _action(self, function):
        with self.guard:
            if self.busy:
                return {"error": "Wait for the current action to finish."}
            try:
                self.error = ""
                value = function()
                return {"value": value}
            except Exception as exc:
                self.error = safe_error(exc)
                return {"error": self.error}

    def _require(self):
        if not self.owner:
            raise ChatError("Continue with ChatGPT first.")
        return self.owner

    def _refresh(self):
        self.models = []
        self.models = asyncio.run(discover(self.account))

    def connect(self):
        # Mark busy but release the lock while browser authorization is pending.
        with self.guard:
            if self.busy:
                return {"error": "Another action is running."}
            self.busy = True
            self.error = ""
        try:
            sign_in(self.account)
            with self.guard:
                self._identity()
            self._refresh()
            return {"value": True}
        except Exception as exc:
            with self.guard:
                self.error = safe_error(exc)
            return {"error": self.error}
        finally:
            with self.guard:
                self.busy = False

    def refresh_models(self):
        def action():
            self._require()
            self._refresh()
        return self._action(action)

    def disconnect(self):
        def action():
            self.stop_speech()
            self.keys.delete(CredentialKey.CHATGPT_OAUTH)
            self.account.invalidate_model_cache()
            self._identity()
        return self._action(action)

    def copy_text(self, text):
        return copy_text(text)

    def export_file(self,spec):
        def action():
            self._require()
            import webview
            spec_checked=validate(spec)
            data=file_bytes(spec_checked)
            enum=getattr(webview,"FileDialog",None)
            mode=enum.SAVE if enum else webview.SAVE_DIALOG
            selected=self._window.create_file_dialog(mode,save_filename=suggested_name(spec_checked))
            if not selected:
                return False
            path=Path(selected if isinstance(selected,str) else selected[0])
            suffix="."+spec_checked["format"]
            if path.suffix.lower()!=suffix:
                path=path.with_name(path.name+suffix)
            overwrite=path.exists()
            if overwrite and not self._window.create_confirmation_dialog("Replace file?", "Replace "+path.name+"?"):
                return False
            write_selected(path,data,overwrite)
            return True
        return self._action(action)

    def calculate(self,expression):
        try:
            return {"value":calculate(expression)}
        except ToolError as exc:
            return {"error":str(exc)}

    def speak_text(self,text):
        try:
            if self._speaker.speak(text):
                return {"value":True}
        except Exception:
            pass
        return {"error":"Read aloud is unavailable."}

    def stop_speech(self):
        try:
            return {"value":self._speaker.stop()}
        except Exception:
            return {"error":"Could not stop speech."}

    def connect_app(self,provider,allow_write=False):
        def action():
            owner=self._require()
            if provider not in PROVIDERS or type(allow_write) is not bool:
                raise ConnectionError("Unknown connected app or permission mode.")
            if not self._window.create_confirmation_dialog("Connect "+PROVIDERS[provider] +"?",
                    ("APRIL requests read access and separately reviewed write actions. Each write requires its own approval. " if allow_write else "APRIL requests read-only data. ")+
                    "Only when you select this app for a message can its retrieved content be sent to the selected ChatGPT model. Responses may remain in local chat history."):
                return False
            if provider in GOOGLE_SCOPES:
                import webview
                enum=getattr(webview,"FileDialog",None)
                mode=enum.OPEN if enum else webview.OPEN_DIALOG
                selected=self._window.create_file_dialog(mode,file_types=("Google OAuth client (*.json)",))
                if not selected:return False
                self.connections.connect_google(owner,provider,selected[0] if not isinstance(selected,str) else selected,allow_write)
            else:
                token=native_token_prompt(provider)
                if not token:return False
                self.connections.connect_token(owner,provider,token,allow_write)
            self.action_reviews.clear()
            self.reviews.clear()
            self.connection_state=self.connections.status(owner)
            self.write_state=self.connections.write_status(owner)
            return True
        return self._action(action)

    def disconnect_app(self,provider):
        def action():
            self.connections.remove(self._require(),provider)
            if provider=="github":self.reviews.clear()
            self.action_reviews.clear()
            self.connection_state=self.connections.status(self.owner)
            self.write_state=self.connections.write_status(self.owner)
            return True
        return self._action(action)

    def prepare_external_action(self,spec):
        def action():
            owner=self._require()
            checked=validate_action(spec)
            if not self.write_state.get(checked["provider"]):
                raise ActionError("Enable reviewed actions in Connected apps first.")
            return self.action_reviews.add(owner,checked)
        return self._action(action)

    def approve_external_action(self,ident):
        def action():
            owner=self._require()
            spec=self.action_reviews.take(owner,ident)
            provider=spec["provider"]
            if not self.write_state.get(provider):
                raise ActionError("Reviewed actions are not enabled for this app.")
            if not self._window.create_confirmation_dialog("Execute reviewed action?",
                    action_label(spec)+" via "+PROVIDERS[provider]+". This sends the reviewed payload to the provider. No automatic retries."):
                return False
            return asyncio.run(execute_action(spec,self.connections.token(owner,provider)))
        return self._action(action)

    def prepare_git_change(self,spec):
        def action():
            owner=self._require()
            if not self.connection_state.get("github"):
                raise ChangeError("Connect GitHub with a fine-grained token first.")
            token=self.connections.token(owner,"github")
            proposal=asyncio.run(prepare_change(spec,token))
            return self.reviews.add(owner,proposal)
        return self._action(action)

    def approve_git_change(self,proposal_id):
        def action():
            owner=self._require()
            if not self.connection_state.get("github"):
                raise ChangeError("Connect GitHub first.")
            proposal=self.reviews.take(owner,proposal_id)
            if not self._window.create_confirmation_dialog("Publish reviewed branch?",
                "Publish "+proposal["new_branch"]+" in "+proposal["repository"]+
                " from "+proposal["base_sha"][:12]+"? This creates a commit on a new branch; it does not merge or run tests."):
                return False
            token=self.connections.token(owner,"github")
            return asyncio.run(apply_change(proposal,token))
        return self._action(action)

    def add_reminder(self,title,when,repeat_days=0):
        def action():
            owner=self._require()
            if not self._window.create_confirmation_dialog("Add local reminder?",
                "APRIL will show this reminder while it is open. It does not run scheduled tasks in the background."):
                return False
            return self.store.add_reminder(owner,title,when,repeat_days)
        return self._action(action)

    def finish_reminder(self,reminder_id,delete=False):
        return self._action(lambda:self.store.finish_reminder(self._require(),reminder_id,delete))

    def manage_usage(self):
        webbrowser.open(USAGE_URL)

    def open_link(self, url):
        url = external_url(url)
        if not url:
            return {"error": "Only valid HTTPS links can be opened."}
        return {"value": bool(webbrowser.open(url))}

    def _chat_store(self,owner,chat_id):
        try:
            self.temporary._require(owner,chat_id)
            return self.temporary
        except ChatError:
            self.store._require(owner,chat_id)
            return self.store

    def state(self, chat_id=None, query=""):
        with self.guard:
            messages=[]
            chats=self.store.list(self.owner,query) if self.owner else []
            temporary=False
            valid=False
            if self.owner and chat_id:
                try:
                    selected=self._chat_store(self.owner,chat_id)
                    temporary=selected is self.temporary
                    messages=selected.display_messages(self.owner,chat_id)
                    valid=True
                    for row in messages:
                        if row["role"]=="assistant" and row["body"]:
                            row["html"]=render(row["body"])
                except ChatError:
                    pass
            return {"connected":bool(self.owner),"email":self.email,"models":self.models,
                    "chats":chats,"messages":messages,"busy":self.busy,"error":self.error,
                    "activity":self.activity,"current_valid":valid,"temporary":temporary,
                    "pending_files":metadata(self.pending_files),
                    "projects":self.store.projects(self.owner) if self.owner else [],
                    "settings":self.store.settings(self.owner) if self.owner else None,
                    "connections":dict(self.connection_state),
                    "write_connections":dict(self.write_state),
                    "pending_workspace":snapshot_metadata(self.pending_workspace),
                    "reminders":self.store.reminders(self.owner) if self.owner else [],
                    "library":self.store.library_list(self.owner) if self.owner else [],
                    "work_items":self.store.work_list(self.owner) if self.owner else []}

    def new_chat(self, temporary=False, project=""):
        def action():
            owner=self._require()
            if not isinstance(temporary,bool):
                raise ChatError("Invalid chat type.")
            return (self.temporary if temporary else self.store).create(owner,"" if temporary else project)
        return self._action(action)

    def rename_chat(self, chat_id, title):
        return self._action(lambda:self._chat_store(self._require(),chat_id).rename(self.owner,chat_id,title))

    def delete_chat(self, chat_id):
        return self._action(lambda:self._chat_store(self._require(),chat_id).delete(self.owner,chat_id))

    def archive_chat(self,chat_id,archived):
        return self._action(lambda:self.store.archive(self._require(),chat_id,archived))

    def fork_chat(self,chat_id,message_id):
        return self._action(lambda:self._chat_store(self._require(),chat_id).fork(self.owner,chat_id,message_id))

    def save_project(self,name,instructions):
        return self._action(lambda:self.store.save_project(self._require(),name,instructions))

    def move_chat(self,chat_id,name):
        return self._action(lambda:self.store.set_project(self._require(),chat_id,name))

    def save_preferences(self,settings):
        return self._action(lambda:self.store.save_settings(self._require(),settings))

    def choose_files(self):
        def action():
            self._require()
            import webview
            enum=getattr(webview,"FileDialog",None)
            mode=enum.OPEN if enum else webview.OPEN_DIALOG
            selected=self._window.create_file_dialog(mode,allow_multiple=True)
            if not selected:
                return metadata(self.pending_files)
            if len(selected)+len(self.pending_files)>MAX_FILES:
                raise AttachmentError("Choose at most five files per message.")
            files=[prepare_file(path) for path in selected]
            combined=self.pending_files+files
            if attachment_size(combined)>MAX_REQUEST_BYTES:
                raise AttachmentError("Combined attachment request is too large.")
            self.pending_files=combined
            return metadata(combined)
        return self._action(action)

    def choose_workspace(self):
        def action():
            self._require()
            if not self._window.create_confirmation_dialog("Select a read-only local workspace?",
                    "APRIL captures a bounded in-memory text snapshot. Hidden paths, common credential names and symlinks are excluded, but other secrets may remain. Choose only a folder safe to share with the selected model. The snapshot is used for the next submitted turn only; no files are written."):
                return False
            import webview
            enum=getattr(webview,"FileDialog",None)
            mode=enum.FOLDER if enum else webview.FOLDER_DIALOG
            selected=self._window.create_file_dialog(mode,allow_multiple=False)
            if not selected:return False
            self.pending_workspace=snapshot_folder(selected if isinstance(selected,str) else selected[0])
            return snapshot_metadata(self.pending_workspace)
        return self._action(action)

    def clear_workspace(self):
        def action():
            self._require()
            self.pending_workspace=None
            return True
        return self._action(action)

    def capture_screen(self):
        def action():
            self._require()
            if sys.platform!="darwin":raise ChatError("Screen capture requires macOS.")
            if len(self.pending_files)>=MAX_FILES:raise AttachmentError("Remove an attachment first.")
            if not self._window.create_confirmation_dialog("Capture a selected screen region?",
                "Use the native macOS selection tool. The image is attached locally and sent only if you submit a message. Cancel the selection with Esc."):
                return False
            with tempfile.TemporaryDirectory(prefix="april-capture-") as folder:
                path=Path(folder)/"capture.png"
                try:
                    subprocess.run(["/usr/sbin/screencapture","-i","-x",str(path)],check=False,
                        timeout=90,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                except (OSError,subprocess.TimeoutExpired):
                    raise ChatError("Screen capture unavailable or timed out.") from None
                if not path.is_file():return False
                combined=self.pending_files+[prepare_file(path)]
                if attachment_size(combined)>MAX_REQUEST_BYTES:raise AttachmentError("Combined attachment request is too large.")
                self.pending_files=combined
                return metadata(combined)
        return self._action(action)

    def add_work_item(self,title,prompt,mode):
        return self._action(lambda:self.store.work_add(self._require(),title,prompt,mode))

    def remove_work_item(self,ident):
        def action():
            owner=self._require()
            self.store.work_get(owner,ident)
            if not self._window.create_confirmation_dialog("Remove task?","The associated chat is kept."):
                return False
            self.store.work_remove(owner,ident)
            return True
        return self._action(action)

    def run_work_item(self,ident,model,options):
        with self.guard:
            if self.busy:return {"error":"Another action is running."}
            try:
                owner=self._require()
                row=self.store.work_get(owner,ident)
                if row["status"]=="running":raise ChatError("Task is already running.")
                if self.pending_files:raise ChatError("Send or remove pending attachments before starting a work item.")
                if model not in {m["slug"] for m in self.models}:raise ChatError("Choose an available model.")
                if not isinstance(options,dict):raise ChatError("Invalid generation settings.")
                options={**options,"mode":row["mode"]}
                selected_providers(options.get("connector",""),self.connection_state)
                if not self._window.create_confirmation_dialog("Run task?",
                    row["title"]+" will use your selected model and apps. It runs only while APRIL is open."):
                    return {"value":False}
                resuming=row["status"] in ("stopped","failed") and bool(row["chat_id"])
                chat_id=row["chat_id"] if resuming else self.store.create(owner)
                text=row["prompt"] if not resuming else "Resume the following task using verified previous context only. Do not claim interrupted actions completed.\n\n"+row["prompt"]
                self.store.work_begin(owner,ident,chat_id)
                result=self._start(chat_id,text,model,options,work_id=ident)
                if result.get("error"):
                    self.store.work_finish(owner,ident,"failed")
                    return result
                return {"value":chat_id}
            except Exception as exc:
                return {"error":safe_error(exc)}

    def import_library(self):
        def action():
            owner=self._require()
            import webview
            enum=getattr(webview,"FileDialog",None)
            mode=enum.OPEN if enum else webview.OPEN_DIALOG
            selected=self._window.create_file_dialog(mode,allow_multiple=True)
            if not selected:return False
            if isinstance(selected,str):selected=[selected]
            if len(selected)>MAX_FILES:raise AttachmentError("Import at most five files at a time.")
            self.store.library_add(owner,[prepare_file(path) for path in selected])
            return True
        return self._action(action)

    def search_library(self,query):
        return self._action(lambda:self.store.library_search(self._require(),query))

    def attach_library(self,file_id):
        def action():
            owner=self._require()
            combined=self.pending_files+[self.store.library_file(owner,file_id)]
            if len(combined)>MAX_FILES or attachment_size(combined)>MAX_REQUEST_BYTES:
                raise AttachmentError("Combined attachment request is too large.")
            self.pending_files=combined
            return metadata(combined)
        return self._action(action)

    def delete_library(self,file_id):
        def action():
            owner=self._require()
            row=self.store.library_file(owner,file_id)
            if not self._window.create_confirmation_dialog("Remove library copy?",row["name"]+" will be removed from the local library, not from your Mac or previous chats."):
                return False
            self.store.library_delete(owner,file_id)
            return True
        return self._action(action)

    def remember_message(self,chat_id,message_id):
        def action():
            owner=self._require()
            if self._chat_store(owner,chat_id) is self.temporary:
                raise ChatError("Temporary chat messages cannot be saved to memory.")
            row=next((r for r in self.store.messages(owner,chat_id) if r["id"]==message_id and r["role"]=="user" and r["status"]=="complete"),None)
            if not row or not row["body"].strip() or len(row["body"])>1200:
                raise ChatError("Choose a completed user message of at most 1,200 characters.")
            if not self._window.create_confirmation_dialog("Remember this across chats?",row["body"]+"\n\nAdded to your local account memory notes and sent with future non-temporary chats."):
                return False
            prefs=self.store.settings(owner)
            prefs["memory"]=(prefs["memory"]+"\n"+row["body"].strip()).strip()
            self.store.save_settings(owner,prefs)
            return True
        return self._action(action)

    def remove_file(self,index):
        def action():
            self._require()
            if type(index) is not int or not 0<=index<len(self.pending_files):
                raise ChatError("Attachment not found.")
            self.pending_files.pop(index)
        return self._action(action)

    def send(self, chat_id, text, model, options=None):
        return self._start(chat_id,text,model,options)

    def retry(self, chat_id, model, options=None):
        return self._start(chat_id,None,model,options)

    def edit_message(self,chat_id,message_id,text,model,options=None):
        with self.guard:
            if self.busy:
                return {"error":"Wait for the current response."}
            try:
                owner=self._require()
                if model not in {m["slug"] for m in self.models}:
                    raise ChatError("Choose an available model.")
                branch=self._chat_store(owner,chat_id).fork(owner,chat_id,message_id,text)
                result=self._start(branch,None,model,options,continue_user=True)
                if result.get("error"):
                    return {**result,"branch":branch}
                return {"value":branch}
            except Exception as exc:
                return {"error":safe_error(exc)}

    def _start(self,chat_id,text,model,options=None,continue_user=False,work_id=None):
        with self.guard:
            if self.busy:
                return {"error":"A response is already running."}
            try:
                self.error=""
                owner=self._require()
                if model not in {m["slug"] for m in self.models}:
                    raise ChatError("Choose an available model.")
                options=options or {}
                if (not isinstance(options,dict) or set(options)-{"web","effort","connector","mode","speak"} or
                        not isinstance(options.get("web",False),bool) or
                        options.get("effort","auto") not in ("auto","low","medium","high","xhigh")
                        or options.get("mode","chat") not in ("chat","work","code","research")
                        or not isinstance(options.get("speak",False),bool)):
                    raise ChatError("Invalid generation settings.")
                options=dict(options)
                options["providers"]=selected_providers(options.get("connector",""),self.connection_state)
                options["write_providers"]=tuple(p for p in options["providers"] if self.write_state.get(p))
                if text is not None and self.pending_workspace:
                    options["workspace_snapshot"]=self.pending_workspace
                if options.get("mode")=="research":options["web"]=True
                selected=self._chat_store(owner,chat_id)
                mid,prompt,dropped=selected.begin_turn(owner,chat_id,text,
                    self.pending_files if text is not None else [],continue_user)
                if text is not None:
                    self.pending_files=[]
                    self.pending_workspace=None
                options["context_trimmed"]=dropped
                if work_id is not None:options["work_id"]=work_id
                if selected is self.store:
                    options["personalization"]=selected.personalization(owner,chat_id,message_text(prompt[-1]) if prompt else "")
                self.busy,self.cancel=True,False
                self.activity="Thinking…"
                threading.Thread(target=self._worker,args=(selected,owner,chat_id,mid,model,prompt,options),daemon=True).start()
                return {"value":True}
            except Exception as exc:
                self.busy=False
                self.error=safe_error(exc)
                return {"error":self.error}

    def _worker(self, selected, owner, chat_id, mid, model, prompt, options):
        pieces = []
        status = "failed"
        error = ""
        async def work():
            with self.guard:
                self.loop = asyncio.get_running_loop()
                self.task = asyncio.current_task()
                if self.cancel:
                    raise asyncio.CancelledError()
            def delta(value):
                pieces.append(value)
                selected.save(owner, chat_id, mid, "".join(pieces), "streaming")
            def activity(value):
                with self.guard:
                    self.activity = value
            providers=options.get("providers",())
            async def token_supplier(provider):
                return await asyncio.to_thread(self.connections.token,owner,provider)
            async def execute(call):
                if workspace_call(call):
                    return dispatch_workspace(options.get("workspace_snapshot"),call)
                return await dispatch_many(call,providers,token_supplier)
            await chat_with_tools(self.account, model, prompt, delta, execute=execute,
                                  on_activity=activity, options=options)
        try:
            asyncio.run(work())
            status = "complete"
            if options.get("speak"):
                try:self._speaker.speak("".join(pieces)[:12000])
                except Exception:pass
        except asyncio.CancelledError:
            status = "stopped"
        except Exception as exc:
            error = safe_error(exc)
        finally:
            with self.guard:
                try:
                    selected.save(owner, chat_id, mid, "".join(pieces), status)
                except Exception as exc:
                    status="failed"
                    error = safe_error(exc)
                if options.get("work_id"):
                    try:self.store.work_finish(owner,options["work_id"],status)
                    except Exception as exc:error=safe_error(exc)
                self.loop = self.task = None
                self.activity = ""
                self.busy = False
                self.error = error

    def stop(self):
        with self.guard:
            self.cancel = True
            if self.loop is not None and self.task is not None:
                try:
                    self.loop.call_soon_threadsafe(self.task.cancel)
                except RuntimeError:
                    pass
            return {"value": True}

def main():
    if sys.platform != "darwin":
        raise SystemExit("APRIL requires macOS.")
    import webview
    os.umask(0o077)
    directory = Path.home() / "Library" / "Application Support" / "APRIL Chat"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    # One app instance per new profile; no interference with the legacy app.
    with (directory / "instance.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("APRIL Chat is already running.")
        bridge = Bridge(directory)
        html = (Path(__file__).resolve().parent / "april.html").read_text(encoding="utf-8")
        window = webview.create_window("APRIL", html=html, js_api=bridge,
                                       width=1100, height=760, min_size=(720, 480), text_select=True)
        bridge._window=window
        window.events.closing += lambda: bridge.stop() and True
        webview.start(gui="cocoa", debug=False, http_server=False)

if __name__ == "__main__":
    main()
