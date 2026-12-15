"""Native authentication, revocable UI access and private-store integration."""
from functools import wraps
from types import MethodType
import inspect
import threading

from chat import ChatError
from native_secrets import secret_prompt
from private_chats import PrivateChatError, PrivateChats, private_chat_id


# New capabilities are denied by default while a private conversation is open.
# Keeping this allowlist deliberately small prevents a future shared-store tool
# from accidentally persisting private source material in its ordinary receipts.
_NAVIGATION = frozenset({
    "state", "report_ui_status", "new_chat", "new_private_chat", "unlock_private_chats", "lock_private_chats",
    "private_chat_activity", "connect", "cancel_sign_in", "reopen_sign_in", "disconnect", "refresh_models", "stop", "stop_speech",
    "end_voice", "end_realtime_voice", "cancel_dictation", "close_interactive_preview",
})
_PRIVATE_OPERATIONS = frozenset({
    "move_conversation", "rename_chat", "delete_chat", "fork_chat", "edit_message", "send", "retry",
    "send_followup", "task_followups", "discard_followup", "task_progress", "work_details",
    "choose_files", "remove_file", "clear_workspace", "copy_text", "calculate", "open_link",
    "save_document", "get_document", "document_history", "restore_document", "revise_document",
    "export_file",
})
_UNSUPPORTED_OPTIONS = (
    "execute", "browser", "desktop", "images", "speak", "connector", "extensions", "skills",
    "datasets", "code_projects", "analytics", "assistant", "study", "auto_continue",
    "workspace_snapshot",
)


class PrivateChatsMixin:
    def _init_private_chats(self, directory):
        self._private_chats = PrivateChats(directory)
        self._private_view_chat = None
        self._private_lock_note = ""
        self._private_timer = None
        self._private_closed = False
        self._private_observers = None
        try:
            from native_private_lock import PrivateLockObservers
            self._private_observers = PrivateLockObservers(self._request_private_lock)
        except Exception:
            # The UI discloses unavailable native notifications; the native
            # passphrase and independently checked idle lease remain required.
            self._private_lock_note = "Native session notifications are unavailable; use Lock now when leaving APRIL."

    @staticmethod
    def _private_chat_id(chat_id):
        return private_chat_id(chat_id)

    @staticmethod
    def _is_private_store(store):
        return getattr(store, "is_private", False) is True

    def _private_store_current(self, store, owner):
        manager = getattr(self, "_private_chats", None)
        return manager is not None and self.owner == owner and manager.current(store, owner)

    def _private_store(self, owner, chat_id=None):
        manager = getattr(self, "_private_chats", None)
        if manager is None or owner != self.owner:
            raise PrivateChatError("Private chats are locked. Unlock them for this account first.")
        if manager.expired():
            self._lock_private_chats("inactivity")
        return manager.require(owner, chat_id)

    def _private_turn_options(self, store, options, *, work_id=None, resume_run_id=None):
        if not self._is_private_store(store):
            return
        if not self._private_store_current(store, self.owner):
            raise PrivateChatError("Private chats are locked. Unlock them before sending.")
        if work_id is not None or resume_run_id is not None or any(options.get(key) for key in _UNSUPPORTED_OPTIONS):
            raise PrivateChatError("Private chats support conversation, selected attachments and web research. Shared tools, memory, assistants, voice and scheduled work are unavailable here.")
        if options.get("mode", "chat") not in {"chat", "research"}:
            raise PrivateChatError("Choose Chat or Research for a private conversation.")
        # Even a future internal caller cannot carry remembered context or
        # reviewed write selections into the private provider request.
        options.pop("personalization", None)
        options["providers"] = ()
        options["write_providers"] = ()
        options["_private_chat"] = True
        self._private_chats.touch(self.owner)

    @staticmethod
    def _private_tool_allowed(call, options):
        if not options.get("_private_chat"):
            return True
        if not isinstance(call, dict):
            return False
        raw = str(call.get("name", ""))
        name = raw.split(".")[-1]
        namespace = call.get("namespace") or (raw.split(".")[0] if "." in raw else "")
        local_names = {"calculate", "summarize_numbers", "compare_numbers", "analyze_csv", "grouped_csv", "linear_trend"}
        if namespace in {"", "april"} and name in local_names:
            return True
        if namespace == "github":
            from github_read import GITHUB_READ_NAMES
            return name in GITHUB_READ_NAMES and not options.get("providers")
        if namespace in {"work", "research_evidence"}:
            return options.get("mode") == "research"
        if namespace == "research":
            return name == "delegate" and options.get("parallel") is True
        if namespace == "live_info":
            return options.get("web") is True and name in {
                "search_locations", "weather", "hourly_weather", "convert_currency", "search_images"}
        return False

    def _schedule_private_expiry(self):
        if self._private_closed or self._private_timer is not None:
            return
        def expire():
            with self.guard:
                self._private_timer = None
                if self._private_closed:
                    return
                if self._private_chats.expired():
                    self._lock_private_chats("inactivity")
                elif self._private_chats.store is not None:
                    self._schedule_private_expiry()
        self._private_timer = threading.Timer(10, expire)
        self._private_timer.daemon = True
        self._private_timer.start()

    def _authenticate_private_chats(self):
        owner = self._require()
        manager = self._private_chats
        if manager.current(manager.store, owner):
            manager.touch(owner)
            return manager.store
        if manager.store is not None:
            self._lock_private_chats("session expired")
        creating = not manager.configured(owner)
        with self._native_review_lock:
            if self.owner != owner:
                raise PrivateChatError("The account changed. Open private chats again.")
            password = secret_prompt("Create private chats" if creating else "Unlock private chats",
                ("Choose a passphrase of at least 12 characters. APRIL cannot recover it. Existing chats stay unchanged unless you explicitly move one into the vault. "
                 "Private chats lock after five minutes of inactivity and when APRIL or your Mac session becomes inactive. Model requests still go to the selected provider."
                 if creating else "Enter this account's private-chat passphrase. It stays in the native application and is never sent to the model or web page."),
                button="Create" if creating else "Unlock")
            if password is None:
                return None
            if creating:
                confirmation = secret_prompt("Confirm private-chat passphrase",
                    "Enter the same passphrase again. Keep it somewhere safe; APRIL has no recovery key.", button="Create")
                if confirmation is None:
                    password = None
                    return None
                if password != confirmation:
                    password = confirmation = None
                    raise PrivateChatError("The private-chat passphrases did not match. Nothing was created.")
                confirmation = None
            if self.owner != owner:
                password = None
                raise PrivateChatError("The account changed during authentication. Nothing was unlocked.")
            try:
                store = manager.unlock(owner, password, create=creating)
            finally:
                password = None
            if self.owner != owner:
                manager.lock()
                raise PrivateChatError("The account changed during authentication. Private chats are locked.")
        self._private_lock_note = ("" if getattr(self._private_observers, "available", False) else
            "Native app-switch and screen-lock notifications are unavailable here. Private chats still lock after five minutes of inactivity; use Lock now when leaving APRIL.")
        self._schedule_private_expiry()
        return store

    def new_private_chat(self):
        def action():
            store = self._authenticate_private_chats()
            if store is None:
                return False
            self._clear_private_materials()
            ident = store.create(self._require())
            self._private_view_chat = ident
            return ident
        return self._action(action, allow_during_work=True)

    def move_conversation(self, chat_id, operation):
        """Every privacy boundary crossing needs a new native review."""
        from conversation_moves import move, review

        def action():
            owner = self._require()
            if not isinstance(chat_id, str):
                raise ChatError("Open a conversation first.")
            source = self._chat_store(owner, chat_id)
            expected = ("save" if source is self.temporary else
                        "lock" if source is self.store else "restore")
            if operation != expected or (expected == "restore" and self._private_view_chat != chat_id):
                raise ChatError("Open the conversation and review its current privacy setting.")
            if self.pending_files or self.pending_workspace or self._voice_context or self._realtime_active():
                raise ChatError("Remove pending attachments and folders and end voice before moving a chat.")
            if getattr(self, "_pair", None) is not None:
                raise ChatError("Stop the paired device session before moving a chat.")
            title, notice, digest = review(source, owner, chat_id, operation)
            if not self._confirm_native(title, notice):
                return False
            if self.owner != owner:
                raise ChatError("The account changed. Review the move again.")
            target = self._authenticate_private_chats() if expected == "lock" else self.store
            if target is None:
                return False
            vault = target if expected == "lock" else source if expected == "restore" else None

            def current():
                return (owner == self.owner and not self.busy and
                        (vault is None or vault.private_valid()))

            if not current() or self._chat_store(owner, chat_id) is not source:
                raise ChatError("The session changed. Open the conversation again.")
            destination = move(source, target, owner, chat_id, digest, current)
            self._clear_private_materials()
            if expected == "lock":
                self._lock_private_chats("conversation moved to the vault")
                return {"locked": True}
            return {"chat": destination}

        return self._action(action)

    def unlock_private_chats(self):
        def action():
            store = self._authenticate_private_chats()
            return bool(store)
        return self._action(action, allow_during_work=True)

    def private_chat_activity(self):
        # Polling does not keep the vault open. The UI calls this only for
        # trusted interaction events, at most once every fifteen seconds.
        with self.guard:
            manager = getattr(self, "_private_chats", None)
            if manager is None or not self.owner:
                return {"value": False}
            if manager.expired():
                self._lock_private_chats("inactivity")
                return {"value": False}
            return {"value": manager.touch(self.owner)}

    def lock_private_chats(self):
        manager = getattr(self, "_private_chats", None)
        if manager is not None:
            manager.invalidate()
        with self.guard:
            try:
                self._lock_private_chats("locked by you")
                return {"value": True}
            except Exception:
                return {"error": "Private chats were locked, but the last encrypted save could not be confirmed. Preserve the vault and reopen APRIL before retrying."}

    def _request_private_lock(self, reason="inactive"):
        # An ordinary app switch (including a Keychain dialog) only locks
        # private chats. Sleep, screen lock and user switches also drop API keys.
        if reason != "application inactive":
            self._project_keys.clear()
        manager = getattr(self, "_private_chats", None)
        if manager is not None:
            manager.invalidate()
        self._lock_private_chats(reason)

    def _clear_private_materials(self):
        self.pending_files = []
        self.pending_workspace = None
        if hasattr(self, "_message_render_cache"):
            self._message_render_cache.clear()
        self._work_resume_materials = {}
        self._csv_workbooks = {}
        self._artifact_layout_review = None
        self._file_review = None
        self._review_context = {}
        self._private_view_chat = None

    def _lock_private_chats(self, reason="locked"):
        manager = getattr(self, "_private_chats", None)
        if manager is None:
            return False
        with self.guard:
            store = manager.store
            if store is None:
                return False
            for task in self.tasks.active():
                if private_chat_id(task.chat_id):
                    task.cancelled = True
                    task.accepting_input = False
                    task.activity = "Private conversation locked"
                    if task.loop is not None and task.task is not None:
                        try:
                            task.loop.call_soon_threadsafe(task.task.cancel)
                        except RuntimeError:
                            pass
            try:
                return manager.lock()
            finally:
                timer, self._private_timer = self._private_timer, None
                if timer is not None:
                    timer.cancel()
                if self._private_view_chat:
                    self._clear_private_materials()
                elif hasattr(self, "_message_render_cache"):
                    self._message_render_cache.clear()
                queues = getattr(self, "_task_followup_queues", {})
                queues.pop(store, None)
                self._private_lock_note = "Private chats locked · " + reason
                if private_chat_id(getattr(self, "_error_chat_id", None)):
                    self.error = ""
                    self._error_chat_id = None
                # Existing render/review caches are memory-only but still must
                # not service a stale request after the encrypted DB closes.
                try:
                    from artifact_quality import clear_owner
                    clear_owner(self.owner)
                except (ImportError, AttributeError):
                    pass
                # A native session event can occur between polling intervals.
                # This is fixed packaged code, with no content or credential
                # interpolation, and it only clears the application UI.
                window = getattr(self, "_window", None)
                evaluate = getattr(window, "run_js", None) or getattr(window, "evaluate_js", None)
                if callable(evaluate):
                    try:
                        evaluate("if (window.aprilPrivateLocked) window.aprilPrivateLocked();")
                    except Exception:
                        pass  # The next state poll also drops every private row.

    def _private_state(self, state, chat_id=None, query=""):
        manager = getattr(self, "_private_chats", None)
        if manager is None:
            state.update(private_chat=False, private_chats=[], privacy={"unlocked": False, "configured": False})
            return state
        with self.guard:
            if manager.expired():
                self._lock_private_chats("inactivity")
            status = manager.status(self.owner)
            status["native_relock"] = bool(getattr(self._private_observers, "available", False))
            status["native_relock_note"] = ("" if status["native_relock"] else
                "Native app-switch and screen-lock notifications are unavailable here. Use Lock now when leaving APRIL; five-minute inactivity locking remains active.")
            status["lock_note"] = self._private_lock_note
            selected_private = private_chat_id(chat_id)
            if self._private_view_chat and not selected_private:
                self._clear_private_materials()
                state["pending_files"], state["pending_workspace"] = [], None
            elif selected_private and self._private_view_chat != chat_id:
                self._clear_private_materials()
                state["pending_files"], state["pending_workspace"] = [], None
            private = bool(selected_private and status["unlocked"] and state.get("current_valid"))
            self._private_view_chat = chat_id if private else None
            state["private_chat"] = private
            state["privacy"] = status
            state["private_chats"] = manager.require(self.owner).list(self.owner, query) if status["unlocked"] else []
            if selected_private and not private:
                state.update(messages=[], queued_followups=[], current_valid=False, temporary=False,
                             busy=False, activity="", error="", pending_files=[], pending_workspace=None)
                state["capabilities"] = {**state.get("capabilities", {}), "documents": [], "generated_images": []}
            if not status["unlocked"]:
                state["running_tasks"] = [row for row in state.get("running_tasks", []) if not private_chat_id(row.get("chat_id"))]
            if private:
                # The normal capability registry is account-global. Only local
                # documents from this selected encrypted store remain relevant.
                caps = state.get("capabilities", {})
                state["capabilities"] = {**caps, "execution": {"enabled": False, "available": False},
                    "browser": False, "desktop": {"enabled": False, "available": False}, "images": False,
                    "extensions": [], "skills": [], "assistants": [], "study_decks": [], "datasets": [],
                    "default_assistant": {"selection": None, "revision": 0}, "recall": None,
                    "memory": {"auto": False, "active": 0, "suggested": 0}, "generated_images": [],
                    "voice": {"active": False, "available": False}, "realtime_voice": {"active": False},
                    "recording_analysis": {"connected": False, "available": False}}
            return state

    def _private_ui_operation(self, name, operation):
        signature = inspect.signature(operation)
        @wraps(operation)
        def guarded(__april_receiver, *args, **kwargs):
            manager = getattr(self, "_private_chats", None)
            if manager is None or name in _NAVIGATION:
                return operation(*args, **kwargs)
            try:
                bound = signature.bind(*args, **kwargs)
                chat_id = bound.arguments.get("chat_id")
                private = private_chat_id(chat_id) or private_chat_id(getattr(self, "_private_view_chat", None))
                if not private:
                    return operation(*args, **kwargs)
                with self.guard:
                    if chat_id is not None and not private_chat_id(chat_id):
                        raise PrivateChatError("Open the regular conversation before using a shared destination. Private content cannot be sent across stores.")
                    store = self._private_store(self._require(), chat_id if private_chat_id(chat_id) else None)
                    if name not in _PRIVATE_OPERATIONS:
                        raise PrivateChatError("This shared capability is unavailable in private chats. Open a regular chat to use it.")
                    generation = manager.generation
                    result = operation(*args, **kwargs)
                    if manager.generation != generation or not self._private_store_current(store, self.owner):
                        raise PrivateChatError("Private chats locked during this operation. Unlock them again to continue.")
                    return result
            except (PrivateChatError, ChatError) as exc:
                return {"error": str(exc)}
        # pywebview discovers bound methods and inspects getfullargspec(), not
        # just inspect.signature(). A plain @wraps closure disappears from its
        # native API registry. Preserve both the bound method and named args.
        receiver = inspect.Parameter("__april_receiver", inspect.Parameter.POSITIONAL_ONLY)
        guarded.__signature__ = signature.replace(parameters=[receiver, *signature.parameters.values()])
        return MethodType(guarded, self)

    def _close_private_chats(self):
        if not hasattr(self, "_private_chats"):
            return
        self._private_closed = True
        try:
            self._lock_private_chats("APRIL closed")
        finally:
            if self._private_observers is not None:
                self._private_observers.close()
