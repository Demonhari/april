"""Explicit-session Apple Speech input. Audio stays on the Mac.

Apple's requiresOnDeviceRecognition flag is only effective when the recognizer
also reports supportsOnDeviceRecognition. Both are checked; unavailable locales
fail without a network fallback. The controller is adapter-testable off macOS.
"""
from __future__ import annotations

import re
import math
from pathlib import Path
import sys
import threading
import time
import uuid

from continuous_dictation import MAX_SECONDS as DICTATION_SECONDS, RollingRecognition
from runtime_log import event
from voice_wake import match_approved_phrase, wake_transcription


class VoiceError(Exception):
    pass


class VoiceSession:
    """Recognize one utterance, finalizing after silence or Apple's final result.

    start must be called only after the owner opts into the current voice session.
    on_update receives {state, text, locale}; on_final receives a final transcript.
    Explicit stop, errors and stale permission callbacks never submit a transcript.
    The host owns conversational re-arming after its reply and read-aloud finish.
    """
    def __init__(self, on_update=None, on_final=None, on_error=None, *, adapter=None,
                 silence_seconds=1.6, initial_timeout=12, max_seconds=50,
                 finalize_seconds=1.5, clock=time.monotonic, text_filter=None, wake_gate=None,
                 on_speech=None, on_empty=None, endpointing="fixed", continuous=False, session_guard=None):
        self._adapter = adapter
        self._local = getattr(adapter, "local_endpoint", False) is True
        self._on_update = on_update
        self._on_final = on_final
        self._on_error = on_error
        self._wake_gate = wake_gate
        self._text_filter = wake_gate.filter if wake_gate is not None else text_filter
        self._on_speech, self._on_empty = on_speech, on_empty
        self._filtered_at = None
        self._signal_at = None
        self._silence = float(silence_seconds)
        self._initial_timeout = float(initial_timeout)
        self._max_seconds = float(max_seconds)
        self._finalize = float(finalize_seconds)
        if endpointing not in ("fixed", "fast", "adaptive", "manual"):
            raise VoiceError("Choose fixed, fast, adaptive or manual voice turn endings.")
        self._endpointing = endpointing
        if any(not math.isfinite(value) for value in (self._silence, self._initial_timeout, self._max_seconds, self._finalize)) or not (
                .4 <= self._silence <= 4 and 5 <= self._initial_timeout <= 60 and 10 <= self._max_seconds <= 55 and .25 <= self._finalize <= 3):
            raise VoiceError("Choose bounded voice timing settings: silence 0.4–4 seconds, initial wait 5–60 seconds, utterance 10–55 seconds.")
        if type(continuous) is not bool or (continuous and endpointing != "manual"):
            raise VoiceError("Continuous dictation requires manual review.")
        self._continuous = continuous
        if continuous:
            self._max_seconds = DICTATION_SECONDS
            self._finalize = 3.0
        self._clock = clock
        self._lock = threading.RLock()
        self._session_guard = session_guard or threading.RLock()
        self._state = "idle"
        self._text = ""
        self._locale = "en-US"
        self._generation = 0
        self._started = self._last_speech = self._ending = 0
        self._wake = threading.Event()
        self._first_transcript = self._completed_at = None
        self._captured_at = self._review_started_at = None
        self._ending = None
        self._intervals = []
        self._updates = 0
        self._utterance_id = None
        self._endpoint_reason = self._completion_reason = None

    def _silence_threshold(self):
        if self._endpointing == "fast":
            return min(self._silence, .8)
        if self._endpointing == "adaptive" and self._intervals:
            # Transcript cadence is a local heuristic, not audio VAD. It only
            # extends the owner's pause for slower partial-result updates.
            ordered = sorted(self._intervals)
            return min(4., max(self._silence, ordered[len(ordered) // 2] * 1.5))
        return self._silence

    def status(self):
        with self._lock:
            return {"available": sys.platform == "darwin" or self._adapter is not None,
                "state": self._state, "text": self._text, "locale": self._locale,
                "on_device":True,"silence_seconds":self._silence,
                "utterance_id":self._utterance_id,"endpointing":self._endpointing,
                "active_silence_seconds":round(self._silence_threshold(),2),
                "endpoint_reason":self._endpoint_reason,"completion_reason":self._completion_reason,
                **({"wake_signal": True} if self._signal_at is not None else {}),
                "transcript_updates":self._updates,
                "utterance_ms":round(max(0,self._captured_at-self._started)*1000) if self._captured_at is not None else None,
                "review_wait_ms":round(max(0,self._completed_at-self._review_started_at)*1000) if self._completed_at is not None and self._review_started_at is not None else None,
                "first_transcript_ms":round((self._first_transcript-self._started)*1000) if self._first_transcript is not None else None,
                "finalization_ms":round(max(0,self._captured_at-self._ending)*1000) if self._captured_at is not None and self._ending is not None else None}

    def _notify(self):
        if self._on_update:
            self._on_update(self.status())

    def input_health(self):
        """Read counters from the running input tap without opening a device."""
        read = getattr(self._adapter, "input_health", None)
        health = read() if read else None
        if health is None:
            return None
        with self._lock:
            age = health["last_audio_ms"]
            stalled = age > 3000 if age is not None else self._clock() - self._started > 3
            return {**health, "stalled": stalled, "speech_detected": self._filtered_at is not None}

    def start(self, locale="en-US"):
        if not isinstance(locale, str) or not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3}", locale):
            raise VoiceError("Choose a supported speech language.")
        if self._adapter is None:
            if sys.platform != "darwin":
                raise VoiceError("On-device voice is available in the macOS app.")
            self._adapter = _AppleSpeech(continuous=self._continuous, wake=self._wake_gate is not None)
        with self._lock:
            if self._state != "idle":
                raise VoiceError("Voice is already listening. Stop it before starting again.")
            self._generation += 1
            generation = self._generation
            self._state = "authorizing"
            self._text = ""
            self._locale = locale
            self._started = self._last_speech = self._clock()
            self._ending = None
            self._first_transcript = self._completed_at = None
            self._captured_at = self._review_started_at = None
            self._intervals = []
            self._updates = 0
            self._filtered_at = None
            self._signal_at = None
            self._utterance_id = uuid.uuid4().hex
            self._endpoint_reason = self._completion_reason = None
            self._wake.clear()
        self._notify()
        try:
            self._adapter.start(locale,
                self._result_callback(generation),
                self._input_error if self._local else lambda message: self._error(generation, message),
                lambda: self._ready(generation))
        except Exception as exc:
            message = str(exc) if isinstance(exc, VoiceError) else "Could not start on-device speech recognition."
            self._error(generation, message)
            raise VoiceError(message) from None
        threading.Thread(target=self._watch, args=(generation,), daemon=True,
            name="april-voice-endpoint").start()
        return self.status()

    def _result_callback(self, generation):
        def receive(text, final):
            if self._local:
                # Serialize generation validation through final delivery with
                # Interrupt, End voice and the owner's setup actions.
                with self._session_guard:
                    self._result(generation, text, final)
            else:
                self._result(generation, text, final)
        return receive

    def _input_error(self, message):
        # Native errors belong to the whole graph, even between commands.
        with self._session_guard:
            if self._on_error:
                self._on_error(message)
            else:
                self.stop()

    def rearm_local(self, gate, **options):
        """Rotate only the command callback. Keep the input graph and worker."""
        with self._lock:
            if not self._local or self._adapter.request is None:
                raise VoiceError("The local microphone is unavailable. Start voice again.")
            self._generation += 1
            generation = self._generation
            self._state, self._text = "listening", ""
            self._utterance_id = uuid.uuid4().hex
            self._started = self._last_speech = self._clock()
            self._first_transcript = self._completed_at = self._ending = None
            self._captured_at = self._review_started_at = None
            self._endpoint_reason = self._completion_reason = None
            self._updates = 0
            self._adapter.request.arm(gate, self._result_callback(generation), **options)
        self._notify()

    def suspend_local(self):
        with self._lock:
            self._generation += 1
            self._state, self._text = "idle", ""
            self._adapter.request.suspend()

    def _ready(self, generation):
        with self._lock:
            if generation != self._generation or self._state != "authorizing":
                return
            self._state = "listening"
            self._started = self._last_speech = self._clock()
        if self._wake_gate is not None or self._local:
            event("Voice wake listener ready", once=True)
        self._notify()

    def _result(self, generation, text, final):
        if not isinstance(text, str) or len(text) > 100_000:
            self._error(generation, "The voice transcript exceeded the supported length.")
            return
        with self._lock:
            if generation != self._generation or self._state == "idle":
                return
        if self._text_filter is not None:
            words_present = bool(text.strip())
            try:
                if final and getattr(self._wake_gate, "phrase", ""):
                    text = match_approved_phrase(text, self._wake_gate.phrase)
                text = self._text_filter(text)
            except Exception:
                self._error(generation, "The voice input guard stopped this session. Start voice again.")
                return
            if not isinstance(text,str) or len(text)>100000:
                self._error(generation, "The voice input guard returned invalid text.")
                return
            if not text.strip():
                if self._wake_gate is not None:
                    with self._lock:
                        if generation != self._generation or self._state == "idle":
                            return
                        # A revised greeting can retract an earlier guess.
                        # Never send that stale partial as a user request.
                        if not self._wake_gate.awake:
                            self._text = ""
                        if words_present:
                            self._filtered_at = self._clock()
                    self._notify()
                if final:
                    self._complete(generation)
                return
        with self._lock:
            if generation != self._generation or self._state == "idle":
                return
            changed = text.strip() != self._text
            first = bool(text.strip()) and self._first_transcript is None
            if first:
                self._first_transcript = self._clock()
            self._text = text.strip()
            if changed:
                if not first:
                    interval = self._clock() - self._last_speech
                    if .1 <= interval <= 4:
                        self._intervals = (self._intervals + [interval])[-8:]
                self._updates += 1
                self._last_speech = self._clock()
        if first and self._on_speech:
            try:
                self._on_speech()
            except Exception:
                self._error(generation,"Spoken interruption could not safely stop the previous reply. Voice has ended.")
                return
        self._notify()
        if final:
            self._complete(generation)

    def _complete(self, generation, reason="recognizer_final", *, empty_only=False):
        with self._lock:
            if generation != self._generation or self._state == "idle":
                return
            text = self._text
            if empty_only and text:
                return
            # A late partial can turn an empty wake into a command between
            # the timing check and completion. Decide under the same lock
            # that closes the generation, including on finalization timeout.
            review = getattr(getattr(self._adapter, "request", None), "review", False) is True
            hold = bool(text) and (self._endpointing == "manual" or review) and self._endpoint_reason != "manual"
            if hold:
                if review:
                    self._endpoint_reason = "language_review"
                self._captured_at = self._review_started_at = self._clock()
                self._state = "holding"
            else:
                self._completed_at = self._clock()
                if self._captured_at is None:
                    self._captured_at = self._completed_at
                self._completion_reason = reason if text else "empty"
                self._state = "idle"
            self._generation += 1
            self._wake.set()
        if not self._local:
            self._adapter.stop()
        self._notify()
        if hold:
            return
        if text and self._on_final:
            self._on_final(text)
        elif not text and self._on_empty:
            self._on_empty()

    def _error(self, generation, message):
        with self._lock:
            if generation != self._generation or self._state == "idle":
                return
        self.stop()
        if self._on_error:
            self._on_error(message)

    def _tick(self, generation):
        """One endpointing step, exposed privately for deterministic tests."""
        with self._lock:
            if generation != self._generation or self._state == "idle":
                return False
            now, state, text = self._clock(), self._state, self._text
            if self._local and state != "authorizing":
                # The session worker owns the sample clock and input watchdog.
                return False
            # Some on-device recognition tasks only return words on endAudio.
            # Ask for a final result after a sustained signal and a real pause.
            # Signal alone must never arm a command or trigger a reply.
            audio_end = None
            if self._wake_gate is not None and state == "listening" and not text:
                health = self.input_health()
                quiet_ms = health.get("last_signal_ms") if health else None
                if quiet_ms is not None and not health["stalled"]:
                    if self._signal_at is None:
                        event("Voice microphone signal detected", once=True)
                        self._signal_at = now
                    if self._filtered_at is None and health["last_audio_ms"] is not None and health["last_audio_ms"] < 500:
                        if quiet_ms >= 1000 * max(1.25, self._silence_threshold()):
                            audio_end = "audio_pause"
                        elif now - self._signal_at >= 12:
                            # A constant noise floor may prevent a quiet gap.
                            audio_end = "audio_without_words"
            if state == "authorizing":
                action = "permission_timeout" if now - self._started > 90 else None
            elif state == "holding":
                return False
            elif state == "finalizing":
                timeout = min(self._finalize,.75) if self._endpointing == "fast" else self._finalize
                action = "complete" if now - self._ending >= timeout else None
            elif (not text and self._wake_gate is not None
                  and self._wake_gate.pending_until and not self._wake_gate.pending):
                action = "rotate"
            elif audio_end or (not text and self._filtered_at is not None
                               and now - self._filtered_at >= min(1.5, self._silence_threshold())):
                # Apple accumulates partials until the request ends. Give a
                # greeting (or unrelated speech) its own boundary so it cannot
                # mask the next wake phrase for the full 60-second wait.
                self._state = "finalizing"
                self._ending = now
                self._endpoint_reason = audio_end or "pause"
                action = "finish_audio"
            elif not text and now - self._started >= self._initial_timeout:
                action = "no_speech"
            elif text and (self._endpointing != "manual" and now - self._last_speech >= self._silence_threshold() or now - self._started >= self._max_seconds):
                self._state = "finalizing"
                self._ending = now
                self._endpoint_reason = "duration_limit" if now-self._started >= self._max_seconds else "pause"
                action = "finish_audio"
            else:
                action = None
        if action == "finish_audio":
            self._adapter.finish()
            self._notify()
        elif action == "rotate":
            # A command may have arrived after the timing check.
            self._complete(generation, empty_only=True)
            return not self._wake.is_set()
        elif action == "complete":
            self._complete(generation,"finalization_timeout")
        elif action == "no_speech":
            self._error(generation, "No speech was detected. Check your microphone and try again.")
        elif action == "permission_timeout":
            self._error(generation, "Voice permission was not completed. Enable Microphone and Speech Recognition for APRIL in System Settings.")
        return action not in ("complete", "no_speech", "permission_timeout")

    def _watch(self, generation):
        while not self._wake.wait(.1):
            if not self._tick(generation):
                break

    def stop(self):
        with self._lock:
            if hasattr(self._wake_gate, "phrase"):
                self._wake_gate.phrase = ""
                if hasattr(self._wake_gate, "sample"):
                    self._wake_gate.sample = ""
            if self._state != "idle":
                self._completion_reason = "cancelled"
            self._generation += 1
            self._state = "idle"
            self._text = ""
            self._wake.set()
        if self._adapter is not None:
            self._adapter.stop()
        self._notify()
        return self.status()

    def finish_utterance(self):
        """Explicit push-to-talk release; unlike stop, submits the final text."""
        with self._lock:
            if self._state not in ("listening", "holding") or not self._text:
                raise VoiceError("Speak first, then choose Send speech.")
            held = self._state == "holding"
            generation = self._generation
            self._state = "finalizing"
            if not held:
                self._ending = self._clock()
            self._endpoint_reason = "manual"
        if held:
            self._complete(generation,"manual_send")
            return self.status()
        self._adapter.finish()
        self._notify()
        return self.status()

    close = stop


def on_device_locales():
    """Discover installed recognizers without starting a microphone or network."""
    if sys.platform != "darwin":
        return []
    try:
        from Speech import SFSpeechRecognizer
        result = []
        for locale in sorted(SFSpeechRecognizer.supportedLocales(), key=lambda item: str(item.localeIdentifier()))[:160]:
            recognizer = SFSpeechRecognizer.alloc().initWithLocale_(locale)
            if recognizer is not None and recognizer.supportsOnDeviceRecognition():
                result.append({"locale": str(locale.localeIdentifier()).replace("_", "-"),
                    "available": bool(recognizer.isAvailable())})
        return result
    except Exception:
        return []


def transcribe_audio_file(path, locale="en-US", *, timeout=180):
    """Transcribe an explicitly native-picked, short local clip on this Mac only."""
    if sys.platform != "darwin":
        raise VoiceError("On-device audio transcription is available in the macOS app.")
    path = Path(path)
    if (path.is_symlink() or not path.is_file() or path.stat().st_size > 50 * 1024 * 1024
            or path.suffix.lower() not in {".wav", ".aiff", ".aif", ".m4a", ".mp3", ".caf"}):
        raise VoiceError("Choose a regular WAV, AIFF, M4A, MP3 or CAF file of at most 50 MB.")
    if not isinstance(locale, str) or not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3}", locale):
        raise VoiceError("Choose a supported transcription language.")
    from Foundation import NSURL, NSLocale
    from Speech import SFSpeechRecognizer, SFSpeechURLRecognitionRequest, SFSpeechRecognizerAuthorizationStatusAuthorized
    from AVFoundation import AVURLAsset
    from CoreMedia import CMTimeGetSeconds
    from PyObjCTools import AppHelper
    ready, result, objects, active = threading.Event(), {}, {}, [True]

    def fail(message):
        if active[0]:
            result["error"] = message
            ready.set()

    def begin(status):
        if not active[0]:
            return
        if status != SFSpeechRecognizerAuthorizationStatusAuthorized:
            fail("Enable Speech Recognition for APRIL in System Settings before transcribing audio.")
            return
        try:
            url = NSURL.fileURLWithPath_(str(path))
            asset = AVURLAsset.URLAssetWithURL_options_(url, {})
            duration = float(CMTimeGetSeconds(asset.duration()))
            if not math.isfinite(duration) or not 0 < duration <= 300:
                raise VoiceError("On-device audio transcription accepts clips up to five minutes. Trim the clip first.")
            recognizer = SFSpeechRecognizer.alloc().initWithLocale_(NSLocale.localeWithLocaleIdentifier_(locale))
            if recognizer is None or not recognizer.supportsOnDeviceRecognition() or not recognizer.isAvailable():
                raise VoiceError("On-device recognition is unavailable for this language. Install its dictation language in System Settings.")
            request = SFSpeechURLRecognitionRequest.alloc().initWithURL_(url)
            request.setRequiresOnDeviceRecognition_(True)
            request.setShouldReportPartialResults_(False)

            def recognized(value, error):
                if not active[0]:
                    return
                if value is not None and value.isFinal():
                    text = str(value.bestTranscription().formattedString())
                    if len(text) > 100000:
                        fail("The audio transcript exceeded the supported length.")
                    else:
                        result.update(text=text, locale=locale, name=path.name, seconds=round(duration, 1), on_device=True)
                        ready.set()
                elif error is not None:
                    fail("The on-device recognizer could not transcribe this clip. Try a shorter clip or another installed language.")
            objects["recognizer"], objects["request"] = recognizer, request
            objects["task"] = recognizer.recognitionTaskWithRequest_resultHandler_(request, recognized)
        except Exception as exc:
            fail(str(exc) if isinstance(exc, VoiceError) else "The selected audio clip could not be opened for on-device transcription.")

    def authorize():
        if not active[0]:
            return
        if SFSpeechRecognizer.authorizationStatus() == SFSpeechRecognizerAuthorizationStatusAuthorized:
            begin(SFSpeechRecognizerAuthorizationStatusAuthorized)
        else:
            SFSpeechRecognizer.requestAuthorization_(lambda status: AppHelper.callAfter(begin, status))
    AppHelper.callAfter(authorize)
    completed = ready.wait(min(180, max(1, timeout)))
    active[0] = False
    def cleanup():
        if objects.get("task") is not None:
            objects["task"].cancel()
        objects.clear()
    AppHelper.callAfter(cleanup)
    if not completed:
        raise VoiceError("Audio transcription timed out. Try a shorter clip; no cloud fallback was used.")
    if "error" in result:
        raise VoiceError(result["error"])
    return result


class _AppleSpeech:
    """AVAudioEngine and Speech objects are created/cleaned on the AppKit thread."""
    local_factory = None
    voice_processing = False

    def __init__(self, *, shared_audio=None, continuous=False, wake=False, local_factory=None):
        try:
            Speech = None
            if not local_factory:
                import Speech
            import AVFoundation
            from Foundation import NSLocale, NSNotificationCenter, NSOperationQueue
            from PyObjCTools import AppHelper
        except ImportError:
            raise VoiceError("Rebuild APRIL with the Apple Speech and AVFoundation dependencies to use voice.") from None
        self.speech, self.audio = Speech, AVFoundation
        self.locale_class, self.center, self.queue = NSLocale, NSNotificationCenter, NSOperationQueue
        self.dispatch = AppHelper.callAfter
        self._later = AppHelper.callLater if continuous else None
        self.engine = self.request = self.task = self.recognizer = self.observer = None
        self.tap_installed = False
        self.audio_ended = False
        self._generation = 0
        self._active = False
        self.shared_audio = shared_audio
        self.local_factory = local_factory
        self.local_endpoint = local_factory is not None
        self.wake = wake
        self._last_buffer = None
        self._last_signal = self._signal_start = None
        self._format = None
        self._finishing = False

    def _input_id(self):
        """Compare the system input locally. Never expose the identifier."""
        try:
            device = self.audio.AVCaptureDevice.defaultDeviceWithMediaType_(self.audio.AVMediaTypeAudio)
            return device.uniqueID() if device is not None else None
        except Exception:
            return None

    def input_health(self):
        audio_format = self._format
        if not (self.wake or self.local_factory) or self.shared_audio is not None or audio_format is None or not self._active:
            return None
        last = self._last_buffer
        signal = getattr(self, "_last_signal", None)
        now = time.monotonic()
        return {"sample_rate": audio_format[0], "channels": audio_format[1],
                "voice_processing": self.voice_processing,
                "last_audio_ms": round(max(0, now - last[0]) * 1000) if last else None,
                "last_signal_ms": round(max(0, now - signal) * 1000) if signal is not None else None,
                "input_level": last[1] if last else None}

    def _observe_input(self, buffer):
        # Sample only a few frames for a coarse meter. Never retain a buffer
        # or let unsupported PCM access interrupt speech recognition.
        level = None
        try:
            count = int(buffer.frameLength())
            channel = buffer.floatChannelData()[0]
            peak = max(abs(float(channel[i])) for i in range(0, count, max(1, count // 32)))
            if math.isfinite(peak):
                level = round(min(1., peak), 4)
        except Exception:
            pass
        # The UI polls more slowly than audio arrives. Let peaks decay
        # between polls so a short word is visible even after a pause.
        now = time.monotonic()
        # Use the raw level before meter smoothing. Ignore isolated clicks
        # and retain only timing, never samples or recognised speech.
        if level is not None and level >= .008:
            if getattr(self, "_signal_start", None) is None:
                self._signal_start = now
            if now - self._signal_start >= .06:
                self._last_signal = now
        else:
            self._signal_start = None
        previous = self._last_buffer
        if level is not None and previous and previous[1] is not None:
            level = max(level, previous[1] * math.exp(-(now - previous[0]) / .5))
        self._last_buffer = (now, level)

    def start(self, locale, on_result, on_error, on_ready):
        self._generation += 1
        generation = self._generation
        self._active = True
        self._finishing = False
        self._last_buffer = self._format = None
        self._last_signal = self._signal_start = None
        recoveries = 0

        def valid():
            return self._active and generation == self._generation

        def fail(message):
            if valid():
                self._active = False
                self._cleanup()
                on_error(message)

        def begin(expected_input=None):
            if not valid():
                return
            try:
                if not self.local_factory:
                    recognizer = self.speech.SFSpeechRecognizer.alloc().initWithLocale_(
                        self.locale_class.localeWithLocaleIdentifier_(locale))
                    supported = recognizer is not None and recognizer.supportsOnDeviceRecognition()
                    if not supported:
                        raise VoiceError("On-device speech is unavailable for this language on this Mac. Enable its dictation language in System Settings or choose another language.")
                    if supported and not recognizer.isAvailable():
                        raise VoiceError("Apple's on-device speech recognizer is currently unavailable. Try again shortly.")
                    self.recognizer = recognizer
                def make_request():
                    request = self.speech.SFSpeechAudioBufferRecognitionRequest.alloc().init()
                    request.setRequiresOnDeviceRecognition_(True)
                    request.setShouldReportPartialResults_(True)
                    if self.wake and hasattr(request, "setContextualStrings_"):
                        request.setContextualStrings_(["Hey April", "Hi April", "Hello April", "OK April", "April"])
                    return request

                if self.local_factory:
                    request = self.request = self.local_factory(
                        lambda text, final: on_result(text, final) if current() else None,
                        lambda message: self.dispatch(fail_current, message))
                else:
                    request = self.request = make_request()
                self.audio_ended = False
                if self.shared_audio is None:
                    input_id = self._input_id()
                    if expected_input is not None and (input_id != expected_input or self._finishing):
                        raise VoiceError("The microphone changed. Check Sound → Input and start voice again.")
                    self.engine = self.audio.AVAudioEngine.alloc().init()
                    node = self.engine.inputNode()
                    if self.local_factory:
                        # The default graph has VPIO off. Only DuplexAudio
                        # enables it for spoken interruption.
                        self.voice_processing = False
                        if input_id and self._input_id() != input_id:
                            raise VoiceError("The microphone changed. Select the input in Sound and try again.")
                    audio_format = node.outputFormatForBus_(0)
                    if audio_format.sampleRate() <= 0 or audio_format.channelCount() <= 0:
                        raise VoiceError("No usable microphone is connected. Check your audio input in System Settings.")
                    self._format = (float(audio_format.sampleRate()), int(audio_format.channelCount()))

                saw_words = False
                checking_input = False

                def current():
                    return valid() and self.request is request

                def fail_current(message):
                    if current():
                        fail(message)

                def result_handler(result, error):
                    nonlocal saw_words
                    if not current():
                        return
                    if result is not None:
                        text = str(result.bestTranscription().formattedString())
                        saw_words = saw_words or bool(text.strip())
                        final = bool(result.isFinal())
                        if final and self.wake:
                            text = wake_transcription(result, text)
                        on_result(text, final)
                    if error is not None and current():
                        # Never echo NSError.userInfo, audio or transcript into logs.
                        if self.wake and self.audio_ended and self.shared_audio is None:
                            try:
                                no_speech = error.domain() == "kAFAssistantErrorDomain" and error.code() == 1110
                            except Exception:
                                no_speech = False
                            if no_speech:
                                self.dispatch(fail_current, "No speech was detected after the pause.")
                                return
                        self.dispatch(fail_current, "On-device speech was interrupted. Check your microphone and try again.")

                if self.local_factory:
                    self.task = request
                    request.start()
                elif self._later is not None:
                    request = self.request = self.task = RollingRecognition(
                        recognizer, request, make_request, on_result, fail, valid, self.dispatch, self._later)
                    if not valid():
                        request.cancel()
                        return
                else:
                    self.task = recognizer.recognitionTaskWithRequest_resultHandler_(request, result_handler)

                def receive(buffer, _when):
                    if current() and not checking_input and not self.audio_ended:
                        try:
                            if self.local_factory:
                                request.appendAudioPCMBuffer_(buffer, _when)
                            else:
                                request.appendAudioPCMBuffer_(buffer)
                            if self.shared_audio is None and (self.wake or self.local_factory):
                                self._observe_input(buffer)
                        except Exception:
                            self.dispatch(fail_current, "The microphone stream was interrupted. Start voice again.")

                if self.shared_audio is not None:
                    self.shared_audio.start(receive,fail,request)
                else:
                    def check_input():
                        nonlocal checking_input, recoveries
                        if not current() or self._finishing or self.audio_ended:
                            return
                        if not input_id or self._input_id() != input_id:
                            event("Voice microphone changed or unavailable")
                            fail("The microphone changed or could not be verified. Check Sound → Input and start voice again.")
                            return
                        try:
                            fmt = node.outputFormatForBus_(0)
                            same_format = (float(fmt.sampleRate()), int(fmt.channelCount())) == self._format
                            if same_format and self.engine.isRunning():
                                checking_input = False
                                event("Voice microphone unchanged", once=True)
                                return
                            if recoveries >= 2:
                                raise VoiceError("The audio input keeps resetting. Select a stable microphone in Sound → Input and try again.")
                            recoveries += 1
                            if not same_format:
                                # Never splice unlike formats, lose a draft or
                                # carry part of a command into a new request.
                                if self.local_factory:
                                    if fmt.sampleRate() <= 0 or fmt.channelCount() <= 0:
                                        raise VoiceError("The microphone changed. Check Sound → Input and start voice again.")
                                    # Same device, new format. Both sides of the
                                    # change are converted to the same 16 kHz clock.
                                    self.engine.stop()
                                    node.removeTapOnBus_(0)
                                    self.tap_installed = False
                                    node.installTapOnBus_bufferSize_format_block_(0, 1024, fmt, receive)
                                    self.tap_installed = True
                                    self._format = (float(fmt.sampleRate()), int(fmt.channelCount()))
                                    event("Voice microphone format refreshed")
                                elif saw_words or self._later is not None:
                                    raise VoiceError("The microphone format changed during speech. Check Sound → Input and try again.")
                            if not same_format and not self.local_factory:
                                self._cleanup()
                                if valid() and not self._finishing:
                                    self._last_buffer = self._last_signal = self._signal_start = None
                                    begin(input_id)
                                return
                            # A configuration change can stop I/O without
                            # changing the mic or its format. Keep the tap
                            # and outstanding on-device recognition request.
                            self.engine.prepare()
                            if not current() or self._finishing:
                                return
                            result = self.engine.startAndReturnError_(None)
                            if not (result[0] if isinstance(result, tuple) else result) or self._input_id() != input_id:
                                raise VoiceError("Could not resume the same microphone. Check Sound → Input and try again.")
                            checking_input = False
                            event("Voice microphone resumed")
                        except Exception as exc:
                            event("Voice microphone recovery stopped")
                            fail(str(exc) if isinstance(exc, VoiceError) else "Could not resume audio. Check Sound → Input and try again.")

                    def configuration_changed(_note):
                        nonlocal checking_input
                        if not current() or checking_input or self._finishing or self.audio_ended:
                            return
                        checking_input = True
                        # Never tear down AVAudioEngine on its notification
                        # stack. Coalesce notices until the main queue runs.
                        self.dispatch(check_input)

                    node.installTapOnBus_bufferSize_format_block_(0, 1024, audio_format, receive)
                    self.tap_installed = True
                    self.engine.prepare()
                    if not current() or self._finishing:
                        return
                    started = self.engine.startAndReturnError_(None)
                    success = started[0] if isinstance(started, tuple) else started
                    if not success:
                        raise VoiceError("APRIL could not start the microphone. Check its permission and audio input.")
                    if expected_input is not None:
                        if self._input_id() != expected_input:
                            raise VoiceError("The microphone changed. Check Sound → Input and start voice again.")
                        event("Voice microphone format refreshed")
                    self.observer = self.center.defaultCenter().addObserverForName_object_queue_usingBlock_(
                        self.audio.AVAudioEngineConfigurationChangeNotification, self.engine,
                        self.queue.mainQueue(), configuration_changed)
                if expected_input is None:
                    on_ready()
            except Exception as exc:
                fail(str(exc) if isinstance(exc, VoiceError) else "Could not start on-device speech. Check microphone and speech permissions.")

        def microphone_authorized(allowed):
            if not valid():
                return
            if allowed:
                begin()
            else:
                fail("Microphone permission is required. Enable APRIL in System Settings > Privacy & Security > Microphone.")

        def speech_authorized(status):
            if not valid():
                return
            if not self.local_factory and status != self.speech.SFSpeechRecognizerAuthorizationStatusAuthorized:
                fail("Speech Recognition permission is required. Enable APRIL in System Settings > Privacy & Security > Speech Recognition.")
                return
            capture = self.audio.AVCaptureDevice
            status = capture.authorizationStatusForMediaType_(self.audio.AVMediaTypeAudio)
            if status == self.audio.AVAuthorizationStatusNotDetermined:
                capture.requestAccessForMediaType_completionHandler_(self.audio.AVMediaTypeAudio,
                    lambda allowed: self.dispatch(microphone_authorized, bool(allowed)))
            else:
                microphone_authorized(status == self.audio.AVAuthorizationStatusAuthorized)

        def authorize():
            if not valid():
                return
            if self.local_factory:
                speech_authorized(None)
                return
            status = self.speech.SFSpeechRecognizer.authorizationStatus()
            if status == self.speech.SFSpeechRecognizerAuthorizationStatusNotDetermined:
                self.speech.SFSpeechRecognizer.requestAuthorization_(
                    lambda value: self.dispatch(speech_authorized, value))
            else:
                speech_authorized(status)
        self.dispatch(authorize)

    def _stop_audio(self, request):
        if self.shared_audio is not None:
            self.shared_audio.detach_input(request)
        if self.engine is not None:
            try:
                self.engine.stop()
                if self.local_factory and self.engine.isRunning():
                    self.engine.stop()
                    if self.engine.isRunning():
                        event("Voice microphone shutdown could not be verified")
            except Exception:
                if self.local_factory:
                    event("Voice microphone shutdown could not be verified")
            if self.tap_installed:
                self.tap_installed = False
                try:
                    self.engine.inputNode().removeTapOnBus_(0)
                except Exception:
                    pass
        if request is not None and not self.audio_ended:
            self.audio_ended = True
            try:
                request.endAudio()
            except Exception:
                pass

    def finish(self):
        self._finishing = True
        generation = self._generation
        def finish_audio():
            if generation != self._generation or not self._active:
                return
            self._stop_audio(self.request)
            if self.task is not None:
                try:
                    self.task.finish()
                except Exception:
                    # VoiceSession's finalization deadline still completes and
                    # cancels this task even if the audio device disappeared.
                    pass
        self.dispatch(finish_audio)

    def _cleanup(self):
        # Invalidate callbacks before endAudio or cancel can deliver a
        # synchronous result for an engine being replaced.
        request, self.request = self.request, None
        if self.observer is not None:
            try:
                self.center.defaultCenter().removeObserver_(self.observer)
            except Exception:
                pass
            self.observer = None
        try:
            self._stop_audio(request)
        finally:
            if self.task is not None:
                try:
                    self.task.cancel()
                except Exception:
                    pass
            self.engine = self.request = self.task = self.recognizer = None

    def stop(self):
        # Invalidate callbacks immediately, even if the main queue is occupied.
        self._active = False
        self._generation += 1
        if self.local_factory and self.request is not None:
            self.request.cancel()
        if self.local_factory and threading.current_thread() is threading.main_thread():
            self._cleanup()
        else:
            self.dispatch(self._cleanup)
