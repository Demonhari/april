"""Native-only setup and explicit-session controls for optional cloud audio."""
import sys
import threading

from chat import ChatError
from native_secrets import secret_prompt
from realtime_voice import RealtimeKeys, RealtimeSession, MODEL, VOICES


class RealtimeVoiceCapabilitiesMixin:
    def _init_realtime_voice(self):
        self._realtime_keys = RealtimeKeys(self.connections.backend)
        self._realtime_voice = None
        self._realtime_control = threading.RLock()
        self._realtime_generation = 0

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
            session = getattr(self, "_realtime_voice", None)
            if session and session.owner == self.owner:
                value.update(session.status())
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

    def start_realtime_voice(self, voice="marin", minutes=15):
        def action():
            owner = self._require()
            with self._realtime_control:
                generation = self._realtime_generation
            if sys.platform != "darwin":
                raise ChatError("Real-time microphone audio requires the macOS app.")
            if voice not in VOICES or type(minutes) is not int or minutes not in (5, 15, 30):
                raise ChatError("Choose a supported voice and session time limit.")
            if self._realtime_active() or self._voice_context:
                raise ChatError("End the current voice conversation before starting another.")
            if self._speaker.speaking() or any("speech" in task.resources for task in self.tasks.active()):
                raise ChatError("Stop read-aloud or the current spoken task before starting real-time voice.")
            token = self._realtime_keys.read(owner)
            if not token:
                raise ChatError("Connect a dedicated real-time audio API key first.")
            if not self._confirm_native("Start separately billed real-time audio?",
                "Your microphone audio will be sent directly to OpenAI's " + MODEL + " for up to " + str(minutes) +
                " minutes. API billing is separate from your ChatGPT plan. APRIL uses the voice “" + voice +
                "” with native echo cancellation and spoken interruption. Mute pauses microphone transmission; "
                "End closes the session. APRIL does not save its audio or captions. This is a separate conversation "
                "without your chat history, files, memory or connected tools. Use on-device voice for selected app tasks."):
                return False
            if self.owner != owner or self._realtime_keys.read(owner) != token:
                raise ChatError("The account or audio connection changed during review. Start again.")
            from native_realtime_audio import NativeRealtimeAudio
            with self._realtime_control:
                if generation != self._realtime_generation:
                    raise ChatError("Real-time audio start was cancelled. Choose Start again when ready.")
                self._realtime_voice = RealtimeSession(token, owner, NativeRealtimeAudio(), voice=voice, minutes=minutes)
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

    def _end_realtime_voice(self):
        with self._realtime_control:
            self._realtime_generation += 1
            session = self._realtime_voice
            self._realtime_voice = None
            if session:
                session.stop()

    def end_realtime_voice(self):
        self._end_realtime_voice()
        return {"value": True}
