"""Optional Apple voice-processing audio graph for spoken interruption.

Input and synthesized PCM output share one AVAudioEngine. We do not claim echo
cancellation for NSSpeechSynthesizer playing through a separate audio graph.
Unavailable voice processing fails closed; the owner can choose turn-based voice.
"""
import math
import re
import sys
import threading
import time
from collections import deque
from difflib import SequenceMatcher

from native_voice import VoiceError
from runtime_log import event
from speech_language import detect_reply_language, select_installed_voice
from voice_wake import sample_phrase, split_wake


class EchoGuard:
    """Conservative suppression of recent playback transcripts, never recording audio."""
    def __init__(self, clock=time.monotonic):
        self.clock=clock
        self.rows=deque(maxlen=12)
        self.lock=threading.Lock()
        self.playing=False
        self.tail_until=0.0

    @staticmethod
    def words(text):
        return re.findall(r"\w+", text.casefold(), flags=re.UNICODE)

    def spoken(self, text):
        with self.lock:
            self.rows.append((self.clock(),self.words(text)))
            self.playing=True

    def stopped(self):
        with self.lock:
            self.playing=False
            self.tail_until=self.clock()+.6

    def is_echo(self, text):
        words=self.words(text)
        if not words:return True
        now=self.clock()
        with self.lock:
            if not self.playing and now>=self.tail_until:return False
            rows=[tokens for stamp,tokens in self.rows if self.playing or now-stamp<12]
        for tokens in rows:
            if len(words)>len(tokens)+2:continue
            if any(tokens[index:index+len(words)]==words for index in range(max(0,len(tokens)-len(words)+1))):
                return True
            if len(words)>=3:
                best=SequenceMatcher(None,words,tokens,autojunk=False).find_longest_match(0,len(words),0,len(tokens))
                if best.size/len(words)>=.85:return True
        return False


class LocalGate:
    """Per-turn state shared with the acoustic worker. No transcript matching."""
    def __init__(self, *, wake, echo=None, checking=False, pending=False, examples=()):
        self.wake, self.echo = wake, echo
        self.checking, self.pending = checking, pending
        self.examples = examples
        self.bare_wake = False
        self.example = self.example_report = None
        self.sample = ""


class VoiceTextGate:
    """Apple Speech only. Local voice uses LocalGate instead."""
    def __init__(self, *, echo=None, wake=False, clock=time.monotonic, pending_until=0.0, phrase=""):
        self.echo = echo
        self.wake = wake
        self.awake = not wake
        self.clock = clock
        self.pending_until = pending_until
        self.bare_wake = False
        self.capturing = False
        self.missed = False
        self.phrase = phrase

    @property
    def pending(self):
        return not self.awake and (self.capturing or self.clock() < self.pending_until)

    def filter(self, text):
        if self.echo is not None and self.echo.is_echo(text):
            return ""
        text = text.strip()
        if not self.wake:
            return text
        # Apple revises the entire utterance. Repeated greetings and changes
        # to punctuation must neither submit a greeting nor renew the timer.
        command = split_wake(text)
        matched = command is not None
        if not matched:
            command = text
        if self.bare_wake and not self.awake and not self.pending:
            if not matched:
                self.bare_wake = False
            return ""
        if matched and not command:
            self.missed = False
            self.awake = False
            if not self.bare_wake:
                self.bare_wake = True
                self.pending_until = self.clock() + 5
                event("Voice wake detected")
            self.capturing = False
            return ""
        if not self.awake:
            if not command or (not matched and not self.pending):
                if command:
                    self.missed = True
                return ""
            event("Voice command detected")
            self.awake = True
        self.missed = False
        return command


class WakeCheck(VoiceTextGate):
    """A single, deliberately selected check. Never emit command text."""
    def __init__(self):
        super().__init__(wake=True)
        self.sample = ""

    def filter(self, text):
        if text.strip():
            self.sample = sample_phrase(text)
        return ""


class DuplexAudio:
    """One per explicitly authorized session; native objects live on AppKit's thread."""
    def __init__(self, *, clock=time.monotonic):
        if sys.platform!="darwin":
            raise VoiceError("Spoken interruption requires the macOS app and native voice processing.")
        try:
            import AVFoundation
            from Foundation import NSNotificationCenter, NSOperationQueue
            from PyObjCTools import AppHelper
        except ImportError:
            raise VoiceError("Native voice-processing dependencies are unavailable. Choose turn-based voice or rebuild APRIL.") from None
        self.audio=AVFoundation
        self.center,self.queue=NSNotificationCenter,NSOperationQueue
        self.dispatch=AppHelper.callAfter
        self.clock=clock
        self.echo=EchoGuard(clock)
        self.lock=threading.RLock()
        self.engine=self.player=self.synth=self.observer=self.format=self.converter=None
        self._receiver=self._error=None
        self._input_owner=None
        self._closed=False
        self._play_generation=0
        self._pending=0
        self._synthesizing=False
        self._queued_seconds=0.0
        self._last_audio=0.0
        self._rms=0.0
        self._started=0.0
        self._sample_rate=0.0
        self._channels=0
        self._error_message=""
        self._voice_selection={}

    def _call(self, callback):
        if threading.current_thread() is threading.main_thread():
            try:return callback()
            except Exception:
                self._fail("The native audio operation failed. Start voice again or choose turn-based voice.")
                return False
        done=threading.Event();result=[False];active=[True]
        def run():
            if not active[0]:return
            try:result[0]=callback()
            except Exception:
                self._fail("The native audio operation failed. Start voice again or choose turn-based voice.")
            finally:done.set()
        self.dispatch(run)
        if not done.wait(5):
            active[0]=False
            return False
        return result[0]

    def start(self, receiver, error, request):
        """Called only after permission for the selected input path succeeds."""
        with self.lock:
            if self._closed:raise VoiceError("This voice session has ended.")
            self._receiver,self._error,self._input_owner=receiver,error,request
        if self.engine is not None:
            if not self.engine.isRunning():raise VoiceError("The voice audio device stopped. Restart the voice session.")
            return
        try:
            engine=self.audio.AVAudioEngine.alloc().init()
            self.engine=engine
            node=engine.inputNode()
            enable=getattr(node,"setVoiceProcessingEnabled_error_",None)
            if not callable(enable):raise VoiceError("This Mac does not expose native echo cancellation. Choose turn-based voice.")
            result=enable(True,None)
            success=result[0] if isinstance(result,tuple) else result
            if not success or not node.isVoiceProcessingEnabled():
                raise VoiceError("Native echo cancellation could not be enabled for this audio device. Choose turn-based voice.")
            audio_format=node.outputFormatForBus_(0)
            self._sample_rate=float(audio_format.sampleRate());self._channels=int(audio_format.channelCount())
            if not math.isfinite(self._sample_rate) or self._sample_rate<=0 or self._channels<1:
                raise VoiceError("No usable microphone is connected. Check macOS Sound input settings.")
            self.format=self.audio.AVAudioFormat.alloc().initStandardFormatWithSampleRate_channels_(48000.0,1)
            self.player=self.audio.AVAudioPlayerNode.alloc().init()
            engine.attachNode_(self.player)
            engine.connect_to_format_(self.player,engine.mainMixerNode(),self.format)
            self.synth=self.audio.AVSpeechSynthesizer.alloc().init()
            if not callable(getattr(self.synth,"writeUtterance_toBufferCallback_",None)):
                raise VoiceError("This Mac cannot route native speech through the echo-cancelled audio engine. Choose turn-based voice.")
            def receive(buffer, when):
                with self.lock:
                    if self._closed:return
                    callback=self._receiver
                    self._last_audio=self.clock()
                    try:
                        channels=buffer.floatChannelData()
                        count=min(int(buffer.frameLength()),1024)
                        samples=channels[0] if channels is not None and count else None
                        self._rms=math.sqrt(sum(float(samples[i])**2 for i in range(count))/count) if samples is not None else 0
                    except Exception:self._rms=0
                if callback is not None:
                    try:callback(buffer,when)
                    except Exception:self.dispatch(self._fail,"The microphone stream stopped unexpectedly. Start voice again.")
            node.installTapOnBus_bufferSize_format_block_(0,1024,audio_format,receive)
            engine.prepare()
            started=engine.startAndReturnError_(None)
            if not (started[0] if isinstance(started,tuple) else started):
                raise VoiceError("The shared microphone/playback device could not start. Check macOS Sound settings.")
            self._started=self.clock()
            self.observer=self.center.defaultCenter().addObserverForName_object_queue_usingBlock_(
                self.audio.AVAudioEngineConfigurationChangeNotification,engine,self.queue.mainQueue(),
                lambda _note:self._fail("Your input or output device changed. Voice stopped safely; select the new device in macOS Sound and start voice again."))
        except Exception as exc:
            self.close()
            if isinstance(exc,VoiceError):raise
            raise VoiceError("Native voice processing could not start. Choose turn-based voice; no cloud fallback was used.") from None

    def detach_input(self, request):
        with self.lock:
            if self._input_owner is request:
                self._receiver=None;self._input_owner=None

    def health(self):
        with self.lock:
            return {"voice_processing":self.engine is not None and not self._closed,
                "sample_rate":self._sample_rate,"channels":self._channels,
                "input_level":round(min(1,max(0,self._rms)),3),
                "last_audio_ms":round(max(0,self.clock()-self._last_audio)*1000) if self._last_audio else None,
                "playback_seconds_queued":round(self._queued_seconds,2),"error":self._error_message,
                "route":"macOS system input/output; device changes stop the session"}

    def voice_status(self):
        with self.lock:
            return dict(getattr(self,"_voice_selection",{})) or {"mode":"auto","voice":"","locale":"","language":"", "fallback":False,
                "notice":"Automatic voice matches the reply language using voices installed on this Mac."}

    def _fail(self, message):
        with self.lock:
            if self._closed:return
            callback=self._error
            self._error_message=message
        self.close()
        if callback:callback(message)

    def _converted(self, buffer):
        source_format=buffer.format()
        rate=float(source_format.sampleRate())
        frames=int(buffer.frameLength())
        if not math.isfinite(rate) or rate<=0 or not 0<frames<=3_000_000:
            raise VoiceError("Native speech supplied an invalid audio buffer.")
        if self.converter is None or not self.converter.inputFormat().isEqual_(source_format):
            self.converter=self.audio.AVAudioConverter.alloc().initFromFormat_toFormat_(source_format,self.format)
        if self.converter is None:raise VoiceError("Native speech could not be converted for this audio device.")
        capacity=math.ceil(frames*48000/rate)+512
        if capacity>6_000_000:raise VoiceError("Native speech exceeded the bounded playback buffer.")
        output=self.audio.AVAudioPCMBuffer.alloc().initWithPCMFormat_frameCapacity_(self.format,capacity)
        provided=[False]
        def supply(_count, _status):
            # PyObjC marks the status pointer as an out argument: return it
            # alongside the buffer, rather than treating it as a Python list.
            if provided[0]:return None,self.audio.AVAudioConverterInputStatus_NoDataNow
            provided[0]=True
            return buffer,self.audio.AVAudioConverterInputStatus_HaveData
        result=self.converter.convertToBuffer_error_withInputFromBlock_(output,None,supply)
        status=result[0] if isinstance(result,tuple) else result
        if status==self.audio.AVAudioConverterOutputStatus_Error:
            raise VoiceError("Native speech audio conversion failed.")
        return output

    def speak(self, text, settings, can_start=None):
        if not isinstance(text,str) or not text.strip() or len(text)>1800:
            self._fail("This voice mode requires bounded spoken chunks. Use streamed replies or choose turn-based voice for long read-aloud selections.")
            return False
        with self.lock:
            if self._closed or self.engine is None:return False
            self._play_generation+=1;generation=self._play_generation
            self._synthesizing=True;self._pending=0;self._queued_seconds=0
        def valid():
            with self.lock:
                allowed=not self._closed and generation==self._play_generation
            if not allowed:return False
            try:return can_start is None or can_start() is True
            except Exception:return False
        def begin():
            if not valid():return False
            self.player.stop();self.synth.stopSpeakingAtBoundary_(self.audio.AVSpeechBoundaryImmediate)
            self.converter=None
            utterance=self.audio.AVSpeechUtterance.speechUtteranceWithString_(text)
            settings_value=settings or {}
            language=settings_value.get("automatic_language","")
            method=settings_value.get("language_method","")
            if not language:
                language,method=detect_reply_language(text)
            inventory=[]
            try:
                for item in self.audio.AVSpeechSynthesisVoice.speechVoices()[:250]:
                    inventory.append({"id":str(item.identifier()),"name":str(item.name()),"locale":str(item.language()),
                                      "quality":int(item.quality()), "female":getattr(item, "gender", lambda: 0)()==2})
            except Exception:
                inventory=[]
            selection=select_installed_voice(inventory,language,settings_value.get("voice",""),
                                             getattr(self,"_voice_selection",{}).get("voice",""),method)
            with self.lock:self._voice_selection=selection
            if selection["voice"]:
                voice=self.audio.AVSpeechSynthesisVoice.voiceWithIdentifier_(selection["voice"])
                if voice is None:
                    self._fail("The selected system voice does not support buffered playback. Choose Automatic in Voice settings and try again.")
                    return False
                utterance.setVoice_(voice)
            if settings:
                utterance.setRate_(min(.7,max(.15,float(settings.get("rate",175))/350)))
                utterance.setVolume_(float(settings.get("volume",1)))
                if hasattr(utterance, "setPitchMultiplier_"):
                    utterance.setPitchMultiplier_(float(settings.get("pitch",1)))
            self.echo.spoken(text)
            def converted(buffer):
                if not valid():return
                def enqueue():
                    if not valid():return
                    try:
                        if int(buffer.frameLength())==0:
                            with self.lock:
                                self._synthesizing=False
                                if self._pending==0:self.echo.stopped()
                            return
                        output=self._converted(buffer)
                        if not int(output.frameLength()):return
                        duration=int(output.frameLength())/48000
                        with self.lock:
                            if self._queued_seconds+duration>120:
                                raise VoiceError("Native speech exceeded two minutes of queued playback. Start voice again.")
                            self._pending+=1;self._queued_seconds+=duration
                        def played(_kind):
                            with self.lock:
                                if generation==self._play_generation:
                                    self._pending=max(0,self._pending-1);self._queued_seconds=max(0,self._queued_seconds-duration)
                                    if self._pending==0 and not self._synthesizing:self.echo.stopped()
                        self.player.scheduleBuffer_completionCallbackType_completionHandler_(
                            output,self.audio.AVAudioPlayerNodeCompletionDataPlayedBack,played)
                        if not self.player.isPlaying():self.player.play()
                    except Exception as exc:
                        self._fail(str(exc) if isinstance(exc,VoiceError) else "Native speech playback failed. Restart voice or choose turn-based voice.")
                self.dispatch(enqueue)
            self.synth.writeUtterance_toBufferCallback_(utterance,converted)
            return True
        return bool(self._call(begin))

    def speaking(self):
        with self.lock:return not self._closed and (self._synthesizing or self._pending>0)

    def stop_playback(self):
        with self.lock:
            self._play_generation+=1;generation=self._play_generation
            self._synthesizing=False;self._pending=0;self._queued_seconds=0
            self.echo.stopped()
        def stop():
            with self.lock:
                if generation!=self._play_generation:return False
            if self.player is not None:self.player.stop()
            if self.synth is not None:self.synth.stopSpeakingAtBoundary_(self.audio.AVSpeechBoundaryImmediate)
            return True
        return self._call(stop)

    def close(self):
        with self.lock:
            if self._closed:return
            self._closed=True;self._receiver=None;self._input_owner=None
            self._play_generation+=1;self._synthesizing=False;self._pending=0;self._queued_seconds=0
            self.echo.stopped()
        def cleanup():
            if self.observer is not None:
                try:self.center.defaultCenter().removeObserver_(self.observer)
                except Exception:pass
                self.observer=None
            if self.synth is not None:
                try:self.synth.stopSpeakingAtBoundary_(self.audio.AVSpeechBoundaryImmediate)
                except Exception:pass
            if self.player is not None:
                try:self.player.stop()
                except Exception:pass
            if self.engine is not None:
                try:self.engine.stop()
                except Exception:pass
                try:self.engine.inputNode().removeTapOnBus_(0)
                except Exception:pass
            self.engine=self.player=self.synth=self.converter=None
        self.dispatch(cleanup)
