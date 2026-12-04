"""User-triggered local macOS read-aloud; microphone input lives in native_voice."""
import threading
import sys

class Speaker:
    def __init__(self):
        self._synth=None
        self._lock=threading.RLock()
        self._generation=0
        self._settings=None
        self._reset_synth=False

    def reset_preferences(self):
        with self._lock:
            self._settings=None
            self._reset_synth=True

    @staticmethod
    def voices():
        if sys.platform != "darwin":
            return []
        from AppKit import NSSpeechSynthesizer, NSVoiceName, NSVoiceLocaleIdentifier
        result=[]
        for ident in NSSpeechSynthesizer.availableVoices()[:250]:
            attributes=NSSpeechSynthesizer.attributesForVoice_(ident)
            result.append({"id":str(ident),"name":str(attributes.get(NSVoiceName,ident)),
                "locale":str(attributes.get(NSVoiceLocaleIdentifier,""))})
        return result

    def configure(self,voice="",rate=175,volume=1.0):
        if (not isinstance(voice,str) or len(voice)>250 or isinstance(rate,bool) or not isinstance(rate,(float,int))
                or not 80<=rate<=400 or isinstance(volume,bool) or not isinstance(volume,(float,int)) or not 0<=volume<=1):
            raise ValueError("Choose a voice rate of 80–400 words per minute and a volume from 0 to 1.")
        if voice and voice not in {item["id"] for item in self.voices()}:
            raise ValueError("Choose an installed macOS voice.")
        with self._lock:
            self._settings={"voice":voice,"rate":float(rate),"volume":float(volume)}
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

    def speak(self,text,can_start=None):
        if not isinstance(text,str) or not text.strip() or len(text)>100000:
            return False
        from AppKit import NSSpeechSynthesizer
        with self._lock:
            self._generation+=1
            generation=self._generation
        def start():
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
                if self._synth is None or self._reset_synth:
                    self._synth=NSSpeechSynthesizer.alloc().init()
                    self._reset_synth=False
                if self._settings is not None:
                    if not self._synth.setVoice_(self._settings["voice"] or None):
                        return False
                    self._synth.setRate_(self._settings["rate"])
                    self._synth.setVolume_(self._settings["volume"])
                return self._synth.startSpeakingString_(text)
        return self._run(start)

    def stop(self):
        with self._lock:
            self._generation+=1
            generation=self._generation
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
        return self._run(lambda: self._synth is not None and self._synth.isSpeaking())
