"""User-triggered local macOS read-aloud only; no microphone or network."""
import threading

class Speaker:
    def __init__(self):
        self._synth=None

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

    def speak(self,text):
        if not isinstance(text,str) or not text.strip() or len(text)>100000:
            return False
        from AppKit import NSSpeechSynthesizer
        def start():
            if self._synth is None:
                self._synth=NSSpeechSynthesizer.alloc().init()
            self._synth.stopSpeaking()
            return self._synth.startSpeakingString_(text)
        return self._run(start)

    def stop(self):
        def stop():
            if self._synth is not None:
                self._synth.stopSpeaking()
            return True
        return self._run(stop)
