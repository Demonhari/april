"""User-triggered local macOS read-aloud; microphone input lives in native_voice."""
import threading
import sys
import re
from collections import deque
from speech_language import detect_reply_language, select_installed_voice


class SpeechChunks:
    """Incremental prose sentences; fenced code never becomes spoken output."""
    def __init__(self, limit=12000):
        self.buffer = ""
        self.in_code = False
        self.fence = "```"
        self.remaining = limit

    def feed(self, text, final=False):
        if not isinstance(text, str):
            return []
        self.buffer += text[:500000]
        output = []
        while self.buffer and self.remaining > 0:
            if self.in_code:
                end = self.buffer.find(self.fence)
                if end < 0:
                    self.buffer = self.buffer[-2:] if not final else ""
                    break
                self.buffer = self.buffer[end+3:]
                self.in_code = False
                continue
            matches=[(self.buffer.find(marker),marker) for marker in ("```","~~~") if marker in self.buffer]
            fence,marker=min(matches) if matches else (-1,"```")
            boundary = re.search(r"[.!?。！？](?:[\"'\)\]]*)(?:\s+|$)|\n\s*\n", self.buffer)
            if fence == 0:
                self.buffer = self.buffer[3:]
                self.in_code = True
                self.fence = marker
                continue
            if fence > 0 and (boundary is None or fence < boundary.end()):
                end = fence
            elif boundary:
                end = boundary.end()
            elif len(self.buffer) > 600:
                end = self.buffer.rfind(" ", 250, 550)
                end = end if end > 0 else 500
            elif final:
                end = len(self.buffer)
            else:
                break
            # A streamed citation/link can contain punctuation before its
            # closing parenthesis. Wait for the bounded link, not its URL or
            # half a citation title, before sending a spoken chunk.
            prefix=self.buffer[:end]
            link=prefix.rfind("](")
            if link>=0 and ")" not in prefix[link+2:]:
                close=self.buffer.find(")",link+2)
                if close>=0:
                    end=close+1
                elif not final and len(self.buffer)<4096:
                    break
            part, self.buffer = self.buffer[:end], self.buffer[end:]
            part = re.sub(r"\ue200[^\ue201]*\ue201", "", part)
            part = re.sub(r"\[\d{1,3}\]\(<?https?://[^)]+\)", "", part)
            part = re.sub(r"\[([^\]]+)\]\(<?https?://[^)]+\)", r"\1", part)
            part = re.sub(r"\[[^\]]*\]\([^)]*$", "", part)
            part = re.sub(r"(?<!\w)\[(?:\^?[0-9]{1,3})(?:[,; -]+[0-9]{1,3})*\]", "", part)
            part = re.sub(r"https?://\S+", "", part)
            part = re.sub(r"`[^`\n]*`", "", part)
            part = re.sub(r"(?m)^\s*(?:#{1,6}|[-*+]|\d+[.)])\s+", "", part)
            part = re.sub(r"[*_`]+", "", part)
            part = " ".join(part.split())[:self.remaining]
            if part:
                output.append(part)
                self.remaining -= len(part)
        if final or self.remaining <= 0:
            self.buffer = ""
        return output


class SpeechStream:
    """One ordered, cancellable native-speech queue for one model response."""
    def __init__(self, speaker, can_start=None):
        self.speaker, self.can_start = speaker, can_start
        self.chunks = SpeechChunks()
        self.condition = threading.Condition()
        self.queue = deque()
        self.finished = self.cancelled = self.done = False
        self.error = ""
        self.thread = threading.Thread(target=self._run, daemon=True, name="april-streamed-speech")
        self.thread.start()

    @property
    def active(self):
        with self.condition:
            return not self.cancelled and not self.done

    def feed(self, text):
        with self.condition:
            if self.cancelled or self.finished:
                return False
            self.queue.extend(self.chunks.feed(text))
            self.condition.notify_all()
            return True

    def finish(self):
        with self.condition:
            if not self.cancelled and not self.finished:
                self.queue.extend(self.chunks.feed("", final=True))
            self.finished = True
            self.condition.notify_all()

    def cancel(self):
        with self.condition:
            self.cancelled = True
            self.queue.clear()
            self.chunks.buffer = ""
            self.condition.notify_all()

    def _authorized(self):
        with self.condition:
            if self.cancelled:
                return False
        try:
            return self.can_start is None or self.can_start() is True
        except Exception:
            return False

    def _run(self):
        try:
            while True:
                with self.condition:
                    self.condition.wait_for(lambda: self.queue or self.finished or self.cancelled)
                    if self.cancelled or self.finished and not self.queue:
                        return
                    text = self.queue.popleft()
                if not self._authorized():
                    return
                if not self.speaker._say(text, self._authorized):
                    self.error = "Native speech could not start. Check the selected system voice."
                    return
                while self.speaker._native_speaking():
                    with self.condition:
                        if self.cancelled:
                            return
                        self.condition.wait(.1)
                    if not self._authorized():
                        return
        except Exception:
            self.error = "Native speech stopped unexpectedly. Start voice again when ready."
        finally:
            with self.condition:
                self.done = True
                self.queue.clear()

class _MacVoice:
    """Use AVFoundation for enhanced voices and per-utterance pitch."""
    def __init__(self, audio):
        self.audio = audio
        self.synth = audio.AVSpeechSynthesizer.alloc().init()

    def play(self, text, voice, settings):
        utterance = self.audio.AVSpeechUtterance.speechUtteranceWithString_(text)
        if voice:
            selected = self.audio.AVSpeechSynthesisVoice.voiceWithIdentifier_(voice)
            if selected is None:
                return False
            utterance.setVoice_(selected)
        utterance.setPitchMultiplier_(settings.get("pitch", 1.))
        utterance.setRate_(min(1., max(.15, settings.get("rate", 175) / 350)))
        utterance.setVolume_(settings.get("volume", 1.))
        self.synth.speakUtterance_(utterance)
        return True

    def isSpeaking(self):
        return self.synth.isSpeaking()

    def stopSpeaking(self):
        self.synth.stopSpeakingAtBoundary_(self.audio.AVSpeechBoundaryImmediate)


class Speaker:
    def __init__(self):
        self._synth=None
        self.playback_count = 0
        self._lock=threading.RLock()
        self._generation=0
        self._settings=None
        self._reset_synth=False
        self._stream=None
        self._output=None
        self._pending_say=None
        self._reply_language=""
        self._language_method=""
        self._voice_selection={}

    def set_output(self, output=None):
        """Route spoken replies through the opted-in shared native audio engine."""
        self.stop()
        with self._lock:
            self._output=output

    def reset_preferences(self):
        with self._lock:
            self._settings=None
            self._reset_synth=True
            self._reply_language=""
            self._language_method=""
            self._voice_selection={}

    @staticmethod
    def voices():
        if sys.platform != "darwin":
            return []
        from AppKit import NSSpeechSynthesizer, NSVoiceName, NSVoiceLocaleIdentifier
        result=[]
        try:
            from AVFoundation import AVSpeechSynthesisVoice
            for voice in AVSpeechSynthesisVoice.speechVoices():
                result.append({"id":str(voice.identifier()), "name":str(voice.name()),
                               "locale":str(voice.language()), "quality":int(voice.quality()),
                               "female":getattr(voice, "gender", lambda: 0)()==2, "modern":True})
        except (ImportError, AttributeError):
            pass
        modern = {row["id"] for row in result}
        default=getattr(NSSpeechSynthesizer,"defaultVoice",lambda:None)()
        for ident in NSSpeechSynthesizer.availableVoices()[:250]:
            if str(ident) in modern:
                continue
            attributes=NSSpeechSynthesizer.attributesForVoice_(ident)
            result.append({"id":str(ident),"name":str(attributes.get(NSVoiceName,ident)),
                "locale":str(attributes.get(NSVoiceLocaleIdentifier,"")),"default":ident==default})
        return result

    def configure(self,voice="",rate=175,volume=1.0,pitch=1.0):
        if type(pitch) not in (int,float) or not .7 <= pitch <= 1.4:
            raise ValueError("Choose a pitch between 0.7 and 1.4.")
        if (not isinstance(voice,str) or len(voice)>250 or isinstance(rate,bool) or not isinstance(rate,(float,int))
                or not 80<=rate<=400 or isinstance(volume,bool) or not isinstance(volume,(float,int)) or not 0<=volume<=1):
            raise ValueError("Choose a voice rate of 80–400 words per minute and a volume from 0 to 1.")
        if voice and voice not in {item["id"] for item in self.voices()}:
            raise ValueError("Choose an installed macOS voice.")
        with self._lock:
            self._settings={"voice":voice,"rate":float(rate),"volume":float(volume),"pitch":float(pitch)}
            self._reply_language=""
            self._language_method=""
            self._voice_selection={}
        return dict(self._settings)

    def _run(self,func):
        from PyObjCTools import AppHelper
        if threading.current_thread() is threading.main_thread():
            return func()
        result=[False]
        done=threading.Event()
        def work():
            try:result[0]=bool(func())
            finally:done.set()
        AppHelper.callAfter(work)
        return done.wait(5) and result[0]

    def begin_stream(self,can_start=None):
        self.stop()
        stream = SpeechStream(self, can_start)
        with self._lock:
            self._stream = stream
        return stream

    def speak(self,text,can_start=None):
        if not isinstance(text,str) or len(text)>100000:
            return False
        text=" ".join(SpeechChunks(limit=100000).feed(text,final=True))
        with self._lock:
            stream = self._stream
            self._stream = None
            self._reply_language=""
            self._language_method=""
            self._voice_selection={}
        if stream:
            stream.cancel()
        return self._say(text,can_start)

    def _say(self,text,can_start=None):
        if not isinstance(text,str) or not text.strip() or len(text)>100000:
            return False
        with self._lock:
            self._generation+=1
            generation=self._generation
            self._pending_say=generation
            output,settings=self._output,self._settings
            if not (settings or {}).get("voice") and not self._reply_language:
                self._reply_language,self._language_method=detect_reply_language(text)
            language,method=self._reply_language,self._language_method
        if output is not None:
            def authorized():
                with self._lock:
                    if generation!=self._generation or self._output is not output:return False
                if can_start is not None:
                    try:
                        if can_start() is not True:return False
                    except Exception:return False
                with self._lock:return generation==self._generation and self._output is output
            try:
                result=output.speak(text,{**(settings or {}),"automatic_language":language,"language_method":method},authorized)
            finally:
                with self._lock:
                    if self._pending_say==generation:self._pending_say=None
            if result:
                with self._lock:
                    self.playback_count += 1
            return result
        def start():
            from AppKit import NSSpeechSynthesizer
            with self._lock:
                # Stop can run on another thread before AppKit drains this
                # queued callback. Never revive playback after that stop.
                if generation!=self._generation:
                    return False
            # The host predicate may acquire its own lock. Do not hold the
            # speech lock across it: account/voice cleanup can call stop while
            # holding that host lock. Recheck the generation before playback.
            if can_start is not None:
                try:
                    if not callable(can_start) or can_start() is not True:
                        return False
                except Exception:
                    return False
            with self._lock:
                if generation!=self._generation:
                    return False
                if self._synth is not None:
                    self._synth.stopSpeaking()
                try:
                    voices=self.voices()
                except Exception:
                    voices=[]
                selection=select_installed_voice(voices,language,(settings or {}).get("voice",""),self._voice_selection.get("voice",""),method)
                self._voice_selection=selection
                if any(row.get("modern") and (not selection["voice"] or row["id"] == selection["voice"]) for row in voices):
                    import AVFoundation
                    if not isinstance(self._synth, _MacVoice) or self._reset_synth:
                        self._synth = _MacVoice(AVFoundation)
                        self._reset_synth = False
                    return self._synth.play(text, selection["voice"], settings or {})
                if self._synth is None or isinstance(self._synth, _MacVoice) or self._reset_synth:
                    self._synth=NSSpeechSynthesizer.alloc().init()
                    self._reset_synth=False
                set_voice=getattr(self._synth,"setVoice_",None)
                if callable(set_voice):
                    if not set_voice(selection["voice"] or None):
                        return False
                elif settings is not None or selection["voice"]:
                    return False
                if settings is not None:
                    self._synth.setRate_(settings["rate"])
                    self._synth.setVolume_(settings["volume"])
                return self._synth.startSpeakingString_(text)
        try:
            result=self._run(start)
            with self._lock:
                if result:
                    self.playback_count += 1
                elif generation == self._generation:
                    self._generation += 1
            return result
        finally:
            with self._lock:
                if self._pending_say==generation:self._pending_say=None

    def stop(self):
        with self._lock:
            stream = self._stream
            self._stream = None
            self._generation+=1
            generation=self._generation
            self._pending_say=None
            output=self._output
            self._reply_language=""
            self._language_method=""
            self._voice_selection={}
        if stream:
            stream.cancel()
        if output is not None:
            return output.stop_playback()
        def stop():
            with self._lock:
                # A later explicit Speak supersedes this queued stop too.
                if generation!=self._generation:
                    return False
                if self._synth is not None:
                    self._synth.stopSpeaking()
                return True
        return self._run(stop)

    def speaking(self):
        """Used to re-arm an opted-in voice session only after playback ends."""
        with self._lock:
            stream = self._stream
            pending=self._pending_say is not None
        return pending or bool(stream and stream.active) or self._native_speaking()

    @property
    def failure(self):
        with self._lock:
            stream=self._stream
        return stream.error if stream is not None else ""

    def voice_status(self):
        """Content-free feedback for native voice settings and audio health."""
        with self._lock:
            output=self._output
            selected=dict(self._voice_selection)
            explicit=bool((self._settings or {}).get("voice"))
        status=getattr(output,"voice_status",None)
        if callable(status):
            return status()
        return selected or {"mode":"explicit" if explicit else "auto","language":"","voice":"","locale":"", "fallback":False,
                            "notice":"Replies use your selected voice." if explicit else "Automatic voice matches the reply language using voices installed on this Mac."}

    def _native_speaking(self):
        with self._lock:output,synth=self._output,self._synth
        if output is not None:
            return output.speaking()
        if synth is None:return False
        completed=[False]
        def query():
            result=self._synth is not None and self._synth.isSpeaking()
            completed[0]=True
            return result
        result=self._run(query)
        if not completed[0]:
            raise RuntimeError("Native speech playback status could not be verified.")
        return result
