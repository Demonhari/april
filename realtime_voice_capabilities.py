"""Native-only setup and explicit-session controls for optional cloud audio."""
import asyncio
import copy
import hashlib
import json
import sys
import threading
import time
import uuid

from chat import ChatError
from native_secrets import secret_prompt
from realtime_voice import RealtimeKeys, RealtimeSession, MODEL, VOICES, TURN_STYLES
from realtime_context import (checked_scope, context_snapshot, connected_read_tools,
                              chat_revision, save_transcript, completed_user_caption,
                              TRANSCRIPTION_MODEL, FinishedRealtimeTranscript, MAX_SESSION_READS)


class RealtimeVoiceCapabilitiesMixin:
    def _init_realtime_voice(self):
        self._realtime_keys = RealtimeKeys(self.connections.backend)
        self._realtime_voice = None
        self._realtime_control = threading.RLock()
        self._realtime_generation = 0
        self._realtime_finished = None
        self._realtime_transcript_review = None
        self._realtime_task = None
        self._realtime_task_history = {}

    def _realtime_active(self):
        session = getattr(self, "_realtime_voice", None)
        return bool(session and session.status()["active"])

    def _realtime_voice_state(self):
        value = {"available": sys.platform == "darwin", "connected": False,
                 "active": False, "model": MODEL, "voices": list(VOICES), "state": "idle"}
        if self.owner:
            try:
                value["connected"] = self._cached_capability(("realtime_voice", self.owner),
                    lambda: self._realtime_keys.connected(self.owner))
            except Exception:
                value["error"] = "Reconnect the real-time audio key in Voice."
            finished = getattr(self, "_realtime_finished", None)
            if finished and time.monotonic() - finished["created"] > 900:
                finished["session"].discard_transcript()
                self._realtime_finished = self._realtime_transcript_review = None
                finished = None
            session = getattr(self, "_realtime_voice", None) or (finished["session"] if finished else None)
            if session and getattr(session, "ended_at", None) is not None and time.monotonic() - session.ended_at > 900:
                session.discard_transcript()
                self._realtime_voice = self._realtime_transcript_review = None
                session = None
            if session and session.owner == self.owner:
                value.update(session.status())
                if value.get("active") and value.get("chat_id"):
                    value["visual_candidates"] = [{"index": index, "name": row["name"], "size": row["size"],
                        "kind": "video frame" if row.get("video_frame") else "image"}
                        for index, row in enumerate(getattr(self, "pending_files", [])) if row.get("part", {}).get("type") == "input_image"]
        value["task"] = self._realtime_task_view()
        value["tasks"] = [self._render_realtime_task(row) for row in self._realtime_task_rows()]
        return {"realtime_voice": value}

    def connect_realtime_voice(self):
        def action():
            owner = self._require()
            if self._realtime_active():
                raise ChatError("End real-time voice before changing its connection.")
            with self._native_review_lock:
                token = secret_prompt("Connect optional real-time audio",
                    "Enter a dedicated OpenAI API key. Real-time audio has separate API billing and sends "
                    "microphone audio to OpenAI only during a session you explicitly start. This key is "
                    "stored in your account's Mac Keychain; ChatGPT sign-in is not used for this service.")
                if self.owner != owner:
                    raise ChatError("The account changed during real-time voice setup.")
                if token is None:
                    return False
                self._realtime_keys.connect(owner, token)
            self._capability_cache.pop(("realtime_voice", owner), None)
            return True
        return self._action(action)

    def disconnect_realtime_voice(self):
        owner = self.owner
        self.end_realtime_voice()
        with self.guard:
            try:
                if not owner or self.owner != owner:
                    raise ChatError("The account changed. Review the current audio connection before disconnecting it.")
                # A newer Start may have won the app lock while this request
                # waited. Disconnect ends it before removing its credential.
                self._end_realtime_voice()
                self._realtime_keys.disconnect(owner)
                self._capability_cache.pop(("realtime_voice", owner), None)
                return {"value": True}
            except ChatError as exc:
                return {"error": str(exc)}
            except Exception:
                return {"error": "Audio stopped, but the Keychain connection could not be removed. Try disconnecting again."}

    def start_realtime_voice(self, voice="marin", minutes=15, chat_id=None, scope=None, turn_style="balanced", engine="realtime"):
        def action():
            owner = self._require()
            with self._realtime_control:
                generation = self._realtime_generation
            if sys.platform != "darwin":
                raise ChatError("Real-time microphone audio requires the macOS app.")
            from live_voice import LIVE_MODEL, LIVE_VOICES, LiveVoiceSession
            linked_live = engine == "live_linked"
            live = engine in ("live", "live_linked")
            if engine not in ("live","realtime","live_linked") or (live and turn_style != "balanced") or (engine == "live" and (scope is not None or chat_id is not None)):
                raise ChatError("GPT-Live is an independent audio session. Select Realtime for app context or manual turns.")
            if voice not in (LIVE_VOICES if live else VOICES) or type(minutes) is not int or minutes not in (5, 15, 30) or turn_style not in TURN_STYLES:
                raise ChatError("Choose a supported voice, turn style and session time limit.")
            selected_scope = checked_scope(scope)
            linked = scope is not None
            if linked_live and (not linked or selected_scope["connector"]):
                raise ChatError("Link GPT-Live to a saved chat. Choose apps separately when reviewing a spoken task.")
            snapshot = {"events": [], "history_messages": 0, "history_omitted": 0,
                        "context_characters": 0, "memory_included": False}
            providers, identities, tools, mapping = (), {}, [], {}
            if linked:
                if not isinstance(chat_id, str) or not chat_id or self._chat_store(owner, chat_id) is not self.store:
                    raise ChatError("Select an ordinary saved conversation for shared voice context, captions or visual questions.")
                snapshot = context_snapshot(self.store, owner, chat_id, selected_scope)
                from connections import selected_providers
                providers = selected_providers(selected_scope["connector"], self.connection_state)
                for provider in providers:
                    record = self.connections.get(owner, provider)
                    if not record:
                        raise ChatError("Reconnect the selected voice app.")
                    identities[provider] = self._realtime_connection_identity(record)
                tools, mapping = connected_read_tools(providers)
                if selected_scope["read_policy"] == "session" and not tools:
                    raise ChatError("Connect and select a read-only app before granting session access.")
            if self._realtime_active() or self._voice_context or getattr(self,"_dictation_active",lambda:False)():
                raise ChatError("End the current voice conversation before starting another.")
            if self._speaker.speaking() or any("speech" in task.resources for task in self.tasks.active()):
                raise ChatError("Stop read-aloud or the current spoken task before starting real-time voice.")
            token = self._realtime_keys.read(owner)
            if not token:
                raise ChatError("Connect a dedicated real-time audio API key first.")
            disclosure = ("Your microphone audio will be sent directly to OpenAI's " + (LIVE_MODEL if live else MODEL) + " for up to " + str(minutes) +
                " minutes. API billing is separate from your ChatGPT plan. APRIL uses the voice “" + voice +
                "” with native echo cancellation. Mute pauses microphone transmission and clears unsent input; "
                "End closes the session. APRIL never saves raw audio. ")
            disclosure += ("GPT-Live uses reviewed context. App access is only available in separately reviewed spoken tasks. "
                           if linked_live else "GPT-Live manages continuous conversation. No delegated work. ") if live else {"balanced": "Turn style: Balanced. A 550 ms pause ends your turn; speech can interrupt a reply. ",
                "patient": "Turn style: Patient. Semantic end-of-turn detection with low eagerness allows longer pauses; it may respond more slowly. Speech can interrupt a reply. ",
                "manual": "Turn style: Send each turn. Audio is transmitted while listening, up to 60 seconds per turn. Choose Send spoken turn to request a reply; automatic interruption is off. Input is paused while a reply is requested. "}[turn_style]
            if linked:
                chat_title = self.store._require(owner, chat_id)["title"]
                disclosure += ("Linked conversation: " + chat_title + " (" + chat_id + "). You selected " + str(snapshot["history_messages"]) + " completed messages from this chat (" +
                    str(snapshot["history_omitted"]) + " older/over-budget messages omitted), " +
                    ("a bounded approved-memory snapshot" if snapshot["memory_included"] else "no memory") + ", and read-only apps: " +
                    (", ".join(providers) or "none") + ". " +
                    ("You authorize up to " + str(MAX_SESSION_READS) + " bounded reads during this session without another review. "
                     "Each result is sent to the audio model. This grant ends when audio ends, the account changes or a selected app is disconnected. "
                     "Allowed reads: " + ", ".join(sorted(mapping)) + ". "
                     if selected_scope["read_policy"] == "session" else
                     "Each concrete app read requires its own native review and may send its result to the audio model. ") +
                    "Existing chat attachments and other conversations are not shared. Selected app reads may return bounded document excerpts. "
                    "No browser, desktop, local code or external write access is included. "
                    "Images/screens/video frames require a separate explicit submission. ")
                disclosure += (("GPT-Live captions are approximate. " if linked_live else "Live captions use separately billed " + TRANSCRIPTION_MODEL + " transcription. ") +
                    "Captions remain in memory until you review and save them in this conversation. Unsaved captions expire. "
                    if selected_scope["transcript"] else "Live conversation captions will not be retained. ")
                disclosure += "Starting replaces any earlier unsaved voice transcript."
            else:
                disclosure += "APRIL does not save its captions. This is a separate conversation without your chat history, files, memory or connected tools. Use on-device voice for selected app tasks."
            if not self._confirm_native("Start separately billed real-time audio?", disclosure):
                return False
            if self.owner != owner or self._realtime_keys.read(owner) != token:
                raise ChatError("The account or audio connection changed during review. Start again.")
            if linked:
                current_snapshot = context_snapshot(self.store, owner, chat_id, selected_scope)
                if current_snapshot != snapshot:
                    raise ChatError("The selected conversation or memory changed during review. Start again.")
                for provider, identity in identities.items():
                    if self._realtime_connection_identity(self.connections.get(owner, provider)) != identity:
                        raise ChatError("A selected app connection changed during review. Start again.")
            from native_realtime_audio import NativeRealtimeAudio
            with self._realtime_control:
                if generation != self._realtime_generation:
                    raise ChatError("Real-time audio start was cancelled. Choose Start again when ready.")
                if self._realtime_voice and hasattr(self._realtime_voice, "discard_transcript"):
                    self._realtime_voice.discard_transcript()
                if self._realtime_finished:
                    self._realtime_finished["session"].discard_transcript()
                self._realtime_finished = self._realtime_transcript_review = None
                if linked:
                    from realtime_conversation import ContextRealtimeSession
                    def current():
                        return self.owner == owner and self._realtime_generation == generation and self._realtime_voice is session
                    async def read(spec, args, require_current):
                        require_current()
                        provider = spec["provider"]
                        def check():
                            require_current()
                            if not current() or self._realtime_connection_identity(self.connections.get(owner, provider)) != identities.get(provider):
                                raise ChatError("This voice app connection changed or was revoked.")
                        check()
                        detail = json.dumps({"provider": provider, "read": spec["name"], "arguments": args}, ensure_ascii=False, indent=2)
                        approved = selected_scope["read_policy"] == "session"
                        if not approved:
                            approved = await asyncio.to_thread(self._confirm_native, "Read selected app for real-time voice?",
                                "The following exact read sends its bounded result to the separately billed audio model. No external writes are allowed.\n" + detail)
                        check()
                        if not approved:
                            return {"error": "The owner declined this read. No app request was performed."}
                        from connections import dispatch_many
                        async def token_for(requested):
                            if requested != provider:
                                raise ChatError("This voice read cannot change providers.")
                            check()
                            value = await asyncio.to_thread(self.connections.token, owner, provider)
                            check()
                            return value
                        result = await dispatch_many({"namespace": "connected_" + provider,
                            "name": spec["name"], "arguments": json.dumps(args, ensure_ascii=False)}, providers, token_for)
                        check()
                        return result
                    from linked_live import LinkedLiveSession
                    audio_session = LinkedLiveSession if linked_live else ContextRealtimeSession
                    session = audio_session(token, owner, NativeRealtimeAudio(), voice=voice, minutes=minutes, turn_style=turn_style,
                        context_events=snapshot["events"], context_summary={**{key: value for key, value in snapshot.items() if key not in ("events", "revision")},
                            "read_policy": selected_scope["read_policy"], "read_limit": MAX_SESSION_READS},
                        transcript=selected_scope["transcript"], tools=tools, tool_mapping=mapping,
                        tool_handler=read if tools else None, chat_id=chat_id, scope_current=current)
                    self._realtime_voice = session
                else:
                    if live:
                        self._realtime_voice = LiveVoiceSession(token, owner, NativeRealtimeAudio(), voice=voice, minutes=minutes)
                    else:
                        self._realtime_voice = RealtimeSession(token, owner, NativeRealtimeAudio(), voice=voice, minutes=minutes, turn_style=turn_style)
                self._realtime_voice.start()
            return True
        return self._action(action)

    def mute_realtime_voice(self, muted):
        try:
            with self._realtime_control:
                owner = self._require()
                session = self._realtime_voice
                if not session or session.owner != owner or self.owner != owner:
                    raise ChatError("Start a real-time voice session first.")
                # Never wait behind unrelated work holding the application lock.
                return {"value": session.mute(muted)}
        except ChatError as exc:
            return {"error": str(exc)}

    def submit_realtime_turn(self):
        try:
            with self._realtime_control:
                owner = self._require()
                session = self._realtime_voice
                if not session or session.owner != owner or self.owner != owner:
                    raise ChatError("Start a real-time voice session first.")
                return {"value": session.submit_turn()}
        except ChatError as exc:
            return {"error": str(exc)}

    @staticmethod
    def _realtime_connection_identity(record):
        if not isinstance(record, dict):
            return None
        return record.get("connection_id") or hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()

    def _end_realtime_voice(self, *, clear_task=True):
        with self._realtime_control:
            self._realtime_generation += 1
            session = self._realtime_voice
            self._realtime_voice = None
            if session:
                session.stop()
                if hasattr(session, "discard_transcript"):
                    session.discard_transcript()
            if self._realtime_finished:
                self._realtime_finished["session"].discard_transcript()
            self._realtime_transcript_review = None
            self._realtime_finished = None
            if clear_task:
                self._realtime_task = None
                self._realtime_task_history = {}

    def end_realtime_voice(self):
        with self._realtime_control:
            session = self._realtime_voice
            transcript = None
            if session and getattr(session, "transcript_enabled", False) and session.owner == self.owner:
                session.stop()
                transcript = FinishedRealtimeTranscript(session)
            self._end_realtime_voice(clear_task=False)
            if transcript:
                self._realtime_finished = {"session": transcript, "created": time.monotonic()}
        return {"value": True}

    def _reviewable_realtime_session(self):
        owner = self._require()
        finished = self._realtime_finished
        session = self._realtime_voice or (finished["session"] if finished and time.monotonic() - finished["created"] <= 900 else None)
        if session and getattr(session, "ended_at", None) is not None and time.monotonic() - session.ended_at > 900:
            session.discard_transcript()
            session = None
        if not session or session.owner != owner or not getattr(session, "transcript_enabled", False) or session.transcript_saved:
            raise ChatError("No unsaved voice transcript is available for this account.")
        if session.status()["active"]:
            raise ChatError("End real-time audio before reviewing its transcript.")
        if getattr(session, "ended_at", None) is None:
            raise ChatError("Wait for audio cleanup to finish before reviewing its transcript.")
        self.store._require(owner, session.chat_id)
        return owner, session

    def _create_realtime_review(self):
        with self._realtime_control:
            owner, session = self._reviewable_realtime_session()
            rows = copy.deepcopy(session.status()["transcript"])
            review = {"id": uuid.uuid4().hex, "owner": owner, "chat_id": session.chat_id, "session": session,
                      "title": self.store._require(owner, session.chat_id)["title"],
                      "rows": rows, "revision": chat_revision(self.store, owner, session.chat_id), "created": time.monotonic()}
            self._realtime_transcript_review = review
        return {"id": review["id"], "chat_id": session.chat_id, "rows": rows,
                "note": "Review recognition errors before using these captions. Interrupted assistant captions stay incomplete. No audio is saved."}

    def review_realtime_transcript(self):
        return self._action(self._create_realtime_review)

    def review_realtime_task(self, chat_id):
        """An explicit handoff ends audio before exposing a sealed task review."""
        def action():
            owner = self._require()
            session = self._realtime_voice
            if session and session.status()["active"]:
                if (session.owner != owner or getattr(session, "chat_id", None) != chat_id
                        or not getattr(session, "transcript_enabled", False)
                        or self._chat_store(owner, chat_id) is not self.store):
                    raise ChatError("Use the linked saved conversation with captions enabled to hand off speech.")
                if not any(row.get("role") == "user" and row.get("status") == "complete" and row.get("text", "").strip()
                           for row in session.status().get("transcript", [])):
                    raise ChatError("Wait for a completed user caption before handing off speech.")
                self.end_realtime_voice()
            owner, session = self._reviewable_realtime_session()
            if session.chat_id != chat_id:
                raise ChatError("Return to the saved conversation that owns these captions.")
            return self._create_realtime_review()
        return self._action(action, allow_during_work=True)

    def review_live_realtime_task(self, chat_id):
        """Seal completed captions for a separate task without ending audio."""
        def action():
            owner = self._require()
            with self._realtime_control:
                session = self._realtime_voice
                if (not session or session.owner != owner or getattr(session, "chat_id", None) != chat_id
                        or not session.status()["active"] or not getattr(session, "transcript_enabled", False)
                        or self._chat_store(owner, chat_id) is not self.store):
                    raise ChatError("Use an active linked saved conversation with captions enabled.")
                rows = [copy.deepcopy(row) for row in session.status().get("transcript", [])
                        if row.get("status") == "complete" and row.get("role") == "user"]
                if not any(row.get("role") == "user" and row.get("text", "").strip() for row in rows):
                    raise ChatError("Wait for a completed user caption before reviewing a task.")
                review = {"id": uuid.uuid4().hex, "owner": owner, "chat_id": chat_id, "session": session,
                    "title": self.store._require(owner, chat_id)["title"], "rows": rows,
                    "revision": chat_revision(self.store, owner, chat_id), "created": time.monotonic(),
                    "live": True, "generation": self._realtime_generation}
                self._realtime_transcript_review = review
                return {"id": review["id"], "chat_id": chat_id, "rows": rows, "audio_active": True,
                    "note": "Audio stays open. Review one completed spoken request and choose the task's tools. Its result is shared with audio only when you explicitly review that transfer."}
        return self._action(action, allow_during_work=True)

    def _checked_realtime_task_review(self, review_id, chat_id, separate=False):
        review = self._realtime_transcript_review
        if review and review.get("live"):
            owner, session = self._require(), self._realtime_voice
            if (not session or session.owner != owner or not session.status()["active"]
                    or review.get("generation") != self._realtime_generation):
                raise ChatError("The audio session changed. Review the spoken request again.")
            # Completed captions can be corrected by the service. A review of
            # older wording cannot silently authorize the changed transcript.
            current = {(row.get("id"), row.get("role")): row for row in session.status().get("transcript", [])}
            if any(current.get((row.get("id"), row.get("role"))) != row for row in review["rows"]):
                raise ChatError("The reviewed captions changed. Review the spoken request again.")
        else:
            owner, session = self._reviewable_realtime_session()
        if (not review or review["id"] != review_id or review["owner"] != owner
                or review["session"] is not session or session.chat_id != chat_id
                or time.monotonic() - review["created"] > 900
                or (not separate and chat_revision(self.store, owner, chat_id) != review["revision"])):
            raise ChatError("Review captions again in their original saved conversation.")
        # A separate live task uses only the reviewed caption, not source-chat
        # history. Streaming work in that chat cannot invalidate the caption,
        # but deletion or a change of account/session still must fail closed.
        if separate:
            if not review.get("live"):
                raise ChatError("Separate simultaneous tasks require active linked audio.")
            self.store._require(owner, chat_id)
        return owner, review

    def prepare_realtime_task(self, review_id, index, chat_id, text=None):
        """Stage one reviewed completed user caption; never submit or grant tools."""
        def action():
            _, review = self._checked_realtime_task_review(review_id, chat_id)
            original = completed_user_caption(review["rows"], index)
            if text is not None and (not isinstance(text, str) or not 1 <= len(text.strip()) <= 8000):
                raise ChatError("Review a task of 1 to 8,000 characters.")
            return {"chat_id": chat_id, "draft": original if text is None else text.strip(), "sent": False, "grants_changed": False}
        return self._action(action)

    def steer_realtime_task(self, review_id, index, chat_id, text, task_id):
        """Send an explicitly chosen caption to a specific running saved turn."""
        def action():
            owner, review = self._checked_realtime_task_review(review_id, chat_id, True)
            original = completed_user_caption(review["rows"], index)
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 8000 or "\0" in text:
                raise ChatError("Choose a completed request and review its text.")
            def target():
                running = next((task for task in self.tasks.active(owner) if task.id == task_id), None)
                if (not running or not running.saved_chat or running.cancelled or not running.accepting_input
                        or self._chat_store(owner, running.chat_id) is not self.store):
                    raise ChatError("Select a running saved chat that still accepts follow-ups.")
                if self.pending_files or self.pending_workspace:
                    raise ChatError("Remove pending materials before sending a text correction.")
                return running, self.store._require(owner, running.chat_id)["title"]
            task, title = target()
            if not self._confirm_native("Steer this running task?",
                    "Only the reviewed text will enter this existing task. Its tools and approvals "
                    "stay unchanged. A running local coding turn may also receive the correction.\n" +
                    json.dumps({"task":title,"id":task.id,"recognized":original,"send":text.strip()},
                               ensure_ascii=False,indent=2)):
                return False
            with self._realtime_control:
                user, current = self._checked_realtime_task_review(review_id, chat_id, True)
                if user != owner or current is not review or target() != (task, title):
                    raise ChatError("Audio or destination changed. Review again.")
                self._realtime_transcript_review = None
                result = self.send_followup(task.chat_id, text.strip())
                if result.get("error"):
                    raise ChatError(result["error"])
                return result["value"]
        return self._action(action, allow_during_work=True)

    def run_realtime_task(self, review_id, index, chat_id, text, model, options=None, separate=False):
        """Dispatch a reviewed caption to the linked chat or a separate saved chat."""
        def action():
            if type(separate) is not bool:
                raise ChatError("Choose whether to use a separate saved conversation.")
            owner, review = self._checked_realtime_task_review(review_id, chat_id, separate)
            original = completed_user_caption(review["rows"], index)
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 8000:
                raise ChatError("Review a task of 1 to 8,000 characters.")
            text_value = text.strip()
            if self._chat_store(owner, chat_id) is not self.store or (not separate and self._chat_busy(chat_id)):
                raise ChatError("Wait for work in the original conversation or choose a separate saved conversation.")
            if len(self.tasks.active()) >= self.tasks.maximum:
                raise ChatError("Four tasks are already running. Wait for a result or stop one task.")
            selected_model = next((row for row in self.models if row["slug"] == model), None)
            if selected_model is None:
                raise ChatError("Choose an available model.")
            from generation import generation_options
            checked = generation_options(copy.deepcopy(options), model=selected_model)
            if review.get("live") and checked.get("speak"):
                raise ChatError("Turn off the task's local spoken reply while real-time audio stays open. You can discuss its result in this audio session after review.")
            # Snapshot the ordinary composer's selected materials and settings.
            # The audio session's app reads are deliberately absent here.
            files = copy.deepcopy(getattr(self, "pending_files", []))
            workspace = copy.deepcopy(getattr(self, "pending_workspace", None))
            if separate and (checked.get("analytics") or any(row.get("artifact_review_chat_id") for row in files)):
                raise ChatError("Chat-bound analytics and artifact review attachments need their original conversation. Clear those selections or use the original conversation.")
            from task_runtime import resources_for
            if any(resources_for(checked) & task.resources for task in self.tasks.active()):
                raise ChatError("Another task owns one of the selected exclusive resources. Choose other tools or wait.")
            options_snapshot = copy.deepcopy(checked)
            detail = json.dumps({"conversation": review["title"], "destination": "new saved conversation" if separate else "original saved conversation", "model": model,
                "recognized_request": original, "reviewed_request": text_value,
                "turn_settings": checked, "attachments": [row.get("name", "Selected attachment") for row in files],
                "workspace_snapshot": bool(workspace)}, ensure_ascii=False, indent=2)
            if not self._confirm_native("Run reviewed spoken request?",
                ("Audio stays open while this separate task works. " if review.get("live") else "Audio has ended. ") +
                "This starts one ordinary task using the model, settings and materials listed below. "
                "It uses only your current turn selections; audio-session app access is not carried over. "
                "Existing native approvals still apply to external changes. " +
                ("Create a new saved conversation, without copying the linked chat history or project; normal account defaults still apply. The result remains in that separate chat. " if separate else "The result returns to this conversation. ") +
                "\n" + detail):
                return False
            # End/disconnect can cancel a native review without waiting for the
            # foreground lock. Seal the recheck and actual dispatch together.
            with self._realtime_control:
                current_owner, current_review = self._checked_realtime_task_review(review_id, chat_id, separate)
                if (current_owner != owner or current_review is not review or (not separate and self._chat_busy(chat_id))
                        or files != getattr(self, "pending_files", []) or workspace != getattr(self, "pending_workspace", None)
                        or checked != options_snapshot):
                    raise ChatError("The conversation or selected task materials changed during review. Review again.")
                # Consume before dispatch. A failed or uncertain start cannot replay
                # this approval; a fresh review is required for another attempt.
                self._realtime_transcript_review = None
                destination = self.store.create(owner) if separate else chat_id
                response = self._start(destination, text_value, model, checked)
                if not isinstance(response, dict) or response.get("error") or not response.get("value"):
                    error = response.get("error", "The spoken task was not started. Review captions again.") if isinstance(response, dict) else "The spoken task was not started. Review captions again."
                    raise ChatError(("A separate saved conversation was created; inspect it before trying again. " if separate else "") + error)
                tasks = self.tasks.active(owner, destination)
                if not tasks:
                    raise ChatError("The task started, but its running receipt is unavailable. Check the conversation before trying again.")
                message = next((row for row in reversed(self.store.messages(owner, destination)) if row["role"] == "assistant"), None)
                prior_rows = self._realtime_task_rows()
                self._realtime_task = {"id": uuid.uuid4().hex, "owner": owner, "chat_id": destination,
                    "source_chat_id": chat_id, "task_id": tasks[0].id, "message_id": message["id"] if message else None,
                    "run_id": None, "status": "running", "error": "", "created": time.monotonic(), "finished": None}
                # Keep every active worker; bound other recent views, including
                # missing workers whose completion was never recorded.
                active_ids = {task.id for task in self.tasks.active(owner)}
                retained = [row for row in prior_rows if row["task_id"] in active_ids]
                retained.extend([row for row in prior_rows if row["task_id"] not in active_ids][:max(0, 11 - len(retained))])
                self._realtime_task_history = {row["id"]: row for row in retained}
                return {**self._realtime_task_view(), "started": True, "audio_active": self._realtime_active(), "grants_changed": False}
        return self._action(action, allow_during_work=True)

    def _finish_realtime_task(self, owner, chat_id, task_id, message_id, status, error, run_id, continued=False):
        """Called by the ordinary worker after save and continuation decisions."""
        if self.owner != owner:
            return
        row = next((item for item in self._realtime_task_rows()
                    if item["owner"] == owner and item["chat_id"] == chat_id and item["task_id"] == task_id), None)
        if row is None:
            return
        row.update(message_id=message_id, run_id=run_id)
        if continued:
            tasks = self.tasks.active(owner, chat_id)
            if tasks:
                row.update(task_id=tasks[0].id, status="running", error="")
                return
            status, error = "failed", "The authorized continuation could not be tracked. Review the conversation."
        row.update(status="failed" if error else status, error=error, finished=time.monotonic())

    def _realtime_task_rows(self):
        """Account-scoped, bounded views of exact workers, not inferred completions."""
        latest = getattr(self, "_realtime_task", None)
        history = getattr(self, "_realtime_task_history", {})
        rows = []
        seen = set()
        for row in [latest, *history.values()]:
            if not row or row["id"] in seen:
                continue
            seen.add(row["id"])
            if row["owner"] != self.owner or (row["finished"] is not None and time.monotonic() - row["finished"] > 900):
                continue
            try:
                self.store._require(self.owner, row["chat_id"])
                self.store._require(self.owner, row.get("source_chat_id", row["chat_id"]))
            except Exception:
                continue
            rows.append(row)
        self._realtime_task = rows[0] if rows else None
        self._realtime_task_history = {row["id"]: row for row in rows[1:]}
        return rows

    def _realtime_task_view(self, task_id=None):
        rows = self._realtime_task_rows()
        row = (rows[0] if rows else None) if task_id is None else next((item for item in rows if item["id"] == task_id), None)
        return self._render_realtime_task(row) if row else None

    def _render_realtime_task(self, row):
        active = next((item for item in self.tasks.active(self.owner, row["chat_id"]) if item.id == row["task_id"]), None)
        status = row["status"]
        # Never infer completion from an absent worker or from a newer task in
        # the same chat. Only the exact worker's completion callback can seal it.
        if status == "running" and active is None:
            status = "unavailable"
        return {"id": row["id"], "chat_id": row["chat_id"], "source_chat_id": row.get("source_chat_id", row["chat_id"]), "status": status,
                "message_id": row["message_id"], "run_id": row["run_id"],
                "activity": active.activity if active else "", "stopping": bool(active and active.cancelled),
                "error": row["error"], "result_available": row["finished"] is not None and row["message_id"] is not None}

    def realtime_task_result(self, task_id, chat_id):
        def action():
            owner = self._require()
            value = self._realtime_task_view(task_id)
            if not value or value["chat_id"] != chat_id:
                raise ChatError("Return to the conversation that owns this spoken task.")
            if not value["result_available"]:
                raise ChatError("This task has not returned a saved result yet.")
            message = next((item for item in self.store.messages(owner, chat_id) if item["id"] == value["message_id"] and item["role"] == "assistant"), None)
            if not message:
                raise ChatError("The saved task result is no longer available. Review the conversation.")
            text = message["body"]
            return {**value, "text": text[:24000], "truncated": len(text) > 24000,
                    "complete": message["status"] == "complete" and value["status"] not in ("failed", "stopped", "paused")}
        return self._action(action, allow_during_work=True)

    def share_realtime_task(self, task_id, chat_id, kind="status"):
        """Explicitly transfer the exact task status/result to linked audio."""
        def action():
            owner = self._require()
            session = self._realtime_voice
            if (not session or session.owner != owner or getattr(session, "chat_id", None) != chat_id
                    or not session.status()["active"]):
                raise ChatError("Use real-time audio linked to this task's saved conversation.")
            if kind not in ("status", "result"):
                raise ChatError("Choose task status or its saved result.")
            def snapshot():
                value = self._realtime_task_view(task_id)
                if not value or value["source_chat_id"] != chat_id:
                    raise ChatError("The spoken task changed. Review the current task.")
                payload = {"task_id": task_id, "kind": kind, "status": value["status"],
                    "activity": value["activity"][:1000], "error": value["error"][:1000]}
                if kind == "result":
                    if not value["result_available"]:
                        raise ChatError("Wait for a saved task result before sharing it.")
                    message = next((item for item in self.store.messages(owner, value["chat_id"])
                        if item["id"] == value["message_id"] and item["role"] == "assistant"), None)
                    if not message:
                        raise ChatError("This saved result is no longer available.")
                    body = message["body"]
                    payload.update(message_id=message["id"], text=body[:10000], truncated=len(body) > 10000,
                        complete=message["status"] == "complete" and value["status"] not in ("failed", "stopped", "paused"),
                        source_sha256=hashlib.sha256(body.encode()).hexdigest())
                return payload
            payload = snapshot()
            detail = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2)
            if not self._confirm_native("Discuss task " + kind + " in real-time audio?",
                "Send only the exact task information below to your active, separately billed audio conversation. "
                "It is untrusted task evidence and grants no tools. Partial results remain partial. "
                "No other files, conversations or task results are included.\n\n" + detail):
                return False
            with self._realtime_control:
                if self.owner != owner or self._realtime_voice is not session or snapshot() != payload:
                    raise ChatError("The task or audio session changed during review. Review again.")
                return session.submit_task_context(payload)
        return self._action(action, allow_during_work=True)

    def save_realtime_transcript(self, review_id):
        def action():
            owner, session = self._reviewable_realtime_session()
            review = self._realtime_transcript_review
            if not review or review["id"] != review_id or review["owner"] != owner or review["session"] is not session or time.monotonic() - review["created"] > 900:
                raise ChatError("Review this voice transcript again before saving.")
            captions = "\n\n".join(row["role"] + " (" + row["status"] + "): " + row["text"] for row in review["rows"] if row["text"])
            if not captions:
                raise ChatError("No speech captions are available to save.")
            text = "Conversation: " + review["title"] + " (" + session.chat_id + ")\n\n" + captions
            if not self._confirm_native("Save reviewed voice captions in this conversation?", text):
                return False
            if self.owner != owner or self._realtime_transcript_review is not review:
                raise ChatError("The account or transcript review changed. Review it again.")
            result = save_transcript(self.store, owner, session.chat_id, review["rows"], review["revision"])
            session.transcript_saved = True
            self._realtime_transcript_review = None
            return result
        return self._action(action)

    def submit_realtime_visual(self, chat_id, question, indices):
        def action():
            owner = self._require()
            session = self._realtime_voice
            if not session or session.owner != owner or getattr(session, "chat_id", None) != chat_id or not session.status()["active"]:
                raise ChatError("Start real-time audio linked to this saved conversation before submitting visual input.")
            if not isinstance(indices, list) or not 1 <= len(indices) <= 4 or any(type(index) is not int or not 0 <= index < len(self.pending_files) for index in indices) or len(set(indices)) != len(indices):
                raise ChatError("Select one to four queued images or reviewed video frames.")
            if not isinstance(question, str) or not 1 <= len(question.strip()) <= 4000:
                raise ChatError("Add a visual question of 1–4,000 characters.")
            from image_editing import image_bytes
            from media import visual_feedback
            selected = [self.pending_files[index] for index in sorted(indices)]
            parts = [{"type": "input_image", "image_url": visual_feedback(image_bytes(row))} for row in selected]
            # Native-owned video manifests preserve actual timestamps when the
            # caller selected reviewed video frames; arbitrary files stay out.
            from video_review import visual_timeline
            timeline = visual_timeline(selected)
            if timeline:
                parts.insert(0, {"type": "input_text", "text": timeline})
            fingerprint = hashlib.sha256(json.dumps([self.pending_files[index] for index in sorted(indices)], sort_keys=True).encode()).hexdigest()
            if not self._confirm_native("Send selected visuals to real-time audio?",
                "Send " + str(len(selected)) + " selected image(s) to the active separately billed audio session: " +
                ", ".join(row["name"] for row in selected) + ". Only these still images and a supplied video timestamp manifest are sent. "
                "There is no continuous screen/camera access or video audio. Question: " + str(question)[:4000]):
                return False
            if self.owner != owner or session is not self._realtime_voice or any(index >= len(self.pending_files) for index in indices) or hashlib.sha256(json.dumps([self.pending_files[index] for index in sorted(indices)], sort_keys=True).encode()).hexdigest() != fingerprint:
                raise ChatError("The selected visual input or voice session changed. Review it again.")
            return session.submit_visual(parts, question)
        return self._action(action, allow_during_work=True)
