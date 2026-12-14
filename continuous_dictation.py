"""Keep a single microphone tap while rotating on-device Apple Speech requests.

AppKit owns all transitions. Only the AVAudioEngine tap calls append concurrently.
The next request accepts audio while the previous request resolves its final words.
"""
import threading

MAX_SECONDS = 20 * 60
SEGMENT_SECONDS = 45
MAX_SEGMENTS = 200


class RollingRecognition:
    """Adapter exposing the request + task methods used by _AppleSpeech."""
    def __init__(self, recognizer, request, make_request, emit, fail, valid, dispatch, later):
        self.recognizer = recognizer
        self.make_request = make_request
        self.emit, self.fail, self.valid = emit, fail, valid
        self.dispatch, self.later = dispatch, later
        self.lock = threading.Lock()
        self.text = self.partial = ""
        self.segment = 0
        self.closed = self.ending = False
        self.task = None
        self.current = self.input = request
        self._listen()

    def _active(self, segment):
        return not self.closed and self.valid() and self.segment == segment

    def _listen(self):
        if self.segment >= MAX_SEGMENTS:
            self.fail("Dictation reached the segment limit. Review the captured words.")
            return
        if not self.recognizer.supportsOnDeviceRecognition() or not self.recognizer.isAvailable():
            self.fail("The on-device speech recognizer became unavailable.")
            return
        self.segment += 1
        token = self.segment
        if self.task is not None:
            self.task.cancel()
            self.task = None

        def result(value, error):
            if self._active(token):
                self.dispatch(self._recognized, token, value, error is not None)

        self.task = self.recognizer.recognitionTaskWithRequest_resultHandler_(self.current, result)
        if self.task is None:
            self.fail("The on-device speech recognizer could not start.")
        elif self.ending:
            self._flush()
        else:
            self.later(SEGMENT_SECONDS, self._rotate, token)

    def appendAudioPCMBuffer_(self, buffer):
        with self.lock:
            if not self.closed and not self.ending and self.valid():
                self.input.appendAudioPCMBuffer_(buffer)

    def _rotate(self, token):
        if not self._active(token) or self.ending or self.input is not self.current:
            return
        try:
            # Change the destination before ending the old stream. No PCM is
            # stored in Python, sent to another service, or written to disk.
            request = self.make_request()
            with self.lock:
                self.input = request
            self._flush()
            self.later(1.0, self._advance, token)
        except Exception:
            self.fail("The next on-device speech segment could not start.")

    def _flush(self):
        self.current.endAudio()
        self.task.finish()

    def _joined(self):
        return " ".join(part for part in (self.text, self.partial) if part)

    def _recognized(self, token, value, failed):
        if not self._active(token):
            return
        try:
            if value is not None:
                text = str(value.bestTranscription().formattedString()).strip()
                if text:
                    self.partial = text
                    self.emit(self._joined(), False)
                if value.isFinal():
                    self._advance(token)
                    return
            if failed:
                self.fail("Speech was interrupted on this Mac. Check the microphone and installed language.")
        except Exception:
            self.fail("The on-device transcript could not be read.")

    def _advance(self, token):
        if not self._active(token):
            return
        try:
            self.text, self.partial = self._joined(), ""
            if self.current is self.input:
                if self.ending:
                    self.closed = True
                    self.emit(self.text, True)
                    return
                # An early final can also come from the recognizer itself.
                request = self.make_request()
                with self.lock:
                    self.input = request
            self.current = self.input
            self._listen()
        except Exception:
            self.fail("On-device dictation stopped at a segment boundary.")

    def endAudio(self):
        if self.closed or self.ending or not self.valid():
            return
        with self.lock:
            self.ending = True
        if self.current is self.input:
            self._flush()
        # Otherwise _advance starts and flushes the buffered tail.

    def finish(self):
        self.endAudio()

    def cancel(self):
        with self.lock:
            self.closed = True
            self.input = self.current = None
        self.text = self.partial = ""
        task, self.task = self.task, None
        self.emit = self.fail = self.make_request = self.recognizer = None
        if task is not None:
            task.cancel()
