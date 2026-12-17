"""Session-local acoustic wake and bilingual recognition. No networking or file output."""
from __future__ import annotations

import ctypes as c
from functools import lru_cache
from pathlib import Path
import queue
import re
import sys
import threading
import time

from wake_listener import Silero, WakeListener
from wake_model import make_detector
from voice_pcm import TapConverter

ROOT = Path(__file__).resolve().parent
BUILD = ROOT if getattr(sys, "frozen", False) else ROOT / ".april-build"
MODELS = BUILD / "voice-models"
LIBRARY = BUILD / ("libapril_whisper.dylib" if sys.platform == "darwin" else "libapril_whisper.so")
RATE = 16000


class ReviewText(str):
    """An uncertain language decision must be checked before sending."""


@lru_cache(maxsize=1)
def available():
    return LIBRARY.is_file() and all((MODELS / name).is_file() for name in (
        "indicconformer-ml.int8.onnx", "indicconformer-tokens.txt",
        "silero_vad.onnx", "tokens.txt", "keywords.txt", "encoder.onnx", "decoder.onnx", "joiner.onnx", "ggml-base.bin"))


class Decoder:
    def __init__(self):
        self.lib = c.CDLL(str(LIBRARY))
        self.lib.april_load.argtypes = [c.c_char_p]
        self.lib.april_load.restype = c.c_void_p
        self.lib.april_free.argtypes = [c.c_void_p]
        self.lib.april_free.restype = None
        self.lib.april_decode_command.argtypes = [c.c_void_p, c.c_void_p, c.c_int, c.c_char_p,
                                           c.c_char_p, c.c_int]
        self.context = self.indic = None

    def _load(self):
        self.context = self.lib.april_load(bytes(MODELS / "ggml-base.bin"))
        if not self.context:
            raise RuntimeError("Local voice model unavailable.")

    def close(self):
        self.indic = None
        if self.context:
            self.lib.april_free(self.context)
            self.context = None

    def decode(self, audio, language=""):
        import numpy as np
        samples = np.ascontiguousarray(audio, dtype=np.float32)
        output = c.create_string_buffer(65536)
        if samples.ndim != 1 or not 1600 <= len(samples) <= 55 * RATE:
            raise ValueError("Invalid local voice input.")
        if language == "ml":
            return self.malayalam(samples)
        if not self.context:
            self._load()
        status = self.lib.april_decode_command(self.context, samples.ctypes.data, len(samples),
                                       language.encode("ascii"), output, len(output))
        if status < 0:
            raise RuntimeError("Local speech decoding failed.")
        if status in (2, 3):
            text = self.malayalam(samples)
            return ReviewText(text) if status == 3 else text
        try:
            words = output.value.decode("utf-8").strip()
        except UnicodeDecodeError:
            return ""
        # Suppress silence loops and out-of-language guesses before any send.
        if re.search(r"[\u0b80-\u0bff]|(\b[\w]+[,\s.!?]+)\1{3,}", words, re.I):
            return ""
        if len(words.split()) > 8 * len(samples) / RATE + 6:
            return ""
        return words

    def malayalam(self, samples):
        if self.indic is None:
            from sherpa_onnx import OfflineRecognizer
            self.indic = OfflineRecognizer.from_nemo_ctc(
                model=str(MODELS / "indicconformer-ml.int8.onnx"),
                tokens=str(MODELS / "indicconformer-tokens.txt"), num_threads=4, provider="cpu")
        stream = self.indic.create_stream()
        stream.accept_waveform(RATE, samples)
        self.indic.decode_stream(stream)
        text = stream.result.text.strip()
        return text if re.search(r"[\u0d00-\u0d7f]", text) else ""


class LocalRequest:
    """One tap and one serial consumer for the entire explicit voice session."""
    def __init__(self, gate, silence, endpointing, on_result, fail, interrupt, *, language=""):
        self.gate, self.silence, self.endpointing = gate, silence, endpointing
        self.result, self.fail, self.interrupt = on_result, fail, interrupt
        self.language = language
        self.queue = queue.Queue(maxsize=128)
        self.cancelled = threading.Event()
        self.converter = TapConverter()
        self.listener = self.decoder = None
        self.revision = self.active = 0
        self.review = self.decoding = False
        self.overflow = False

    def start(self):
        self.worker = threading.Thread(target=self._run, name="april-local-voice", daemon=True)
        self.worker.start()

    def _put(self, kind, value=None):
        if not self.cancelled.is_set():
            try:
                self.queue.put_nowait((self.revision, kind, value))
            except queue.Full:
                self.overflow = True

    def appendAudioPCMBuffer_(self, buffer, when=None):
        revision = self.revision
        if self.cancelled.is_set():
            return
        samples = self.converter.convert(buffer)
        timing = None
        if when is not None and when.isSampleTimeValid():
            timing = (int(when.sampleTime()), int(buffer.frameLength()), self.converter.format[0])
        if self.revision == revision and not self.decoding:
            self._put("pcm", (samples, self.converter.format, timing))

    def arm(self, gate, result, *, playback=False, acknowledged=False):
        self.revision += 1
        self._put("arm", (gate, result, playback, acknowledged))

    def suspend(self):
        self.revision += 1

    def playback_started(self):
        self._put("playback")

    def cancel(self):
        self.cancelled.set()
        try:
            self.queue.put_nowait((0, "stop", None))
        except queue.Full:
            pass

    endAudio = cancel

    def _current(self):
        return self.active == self.revision and not self.cancelled.is_set()

    def _emit(self, kind, data):
        if not self._current():
            return
        if kind in ("detected", "capturing"):
            self.gate.pending = True
            self.interrupt()
            return
        if kind == "ack":
            self.gate.bare_wake = True
            self.result("", True)
        elif kind == "example":
            self.gate.example, self.gate.example_report = data
            self.gate.example_status = data[1]["status"]
            self.result("", True)
        elif kind == "command":
            self.decoding = True
            start = time.monotonic()
            try:
                if self.decoder is None:
                    self.decoder = Decoder()
                text = self.decoder.decode(data, self.language)
                self.review = isinstance(text, ReviewText)
                if self.gate.echo and self.gate.echo.is_echo(text):
                    text = ""
            finally:
                self.listener.decode_ms = round((time.monotonic() - start) * 1000)
                self.decoding = False
            if not text.strip() and self.listener.decision == "joined":
                # Breath or room sound after the name looked like a joined
                # question but decoded to nothing. Treat it as the greeting.
                self.listener.decision = "wake"
                if self._current():
                    self.gate.bare_wake = True
                    self.result("", True)
                return
            if self._current():
                self.result(text, True)

    def _run(self):
        try:
            detector = make_detector(MODELS) if self.gate.wake else None
            self.listener = WakeListener(detector, Silero(MODELS), self._emit, pause=self.silence,
                                         endpointing=self.endpointing, wake=self.gate.wake, echo=self.gate.echo)
            last = time.monotonic()
            while not self.cancelled.is_set():
                if self.overflow:
                    self.fail("Microphone audio arrived too quickly. Start voice again.")
                    return
                try:
                    revision, kind, value = self.queue.get(timeout=.2)
                except queue.Empty:
                    if time.monotonic() - last > 5:
                        self.fail("No microphone audio. Check Sound → Input and restart voice.")
                        return
                    continue
                if self.cancelled.is_set():
                    return
                if kind == "playback" and revision == self.active:
                    self.listener.playback_started()
                    continue
                if revision != self.revision:
                    continue
                if kind == "arm":
                    self.gate, self.result, playback, acknowledged = value
                    self.active, self.review = revision, False
                    self.listener.resume(acknowledged=acknowledged, playback=playback,
                                         ask=self.gate.pending, checking=self.gate.checking,
                                         examples=self.gate.examples)
                elif kind == "pcm":
                    last = time.monotonic()
                    if self._current():
                        samples, self.listener.input_format, timing = value
                        if timing:
                            self.listener.note_input(*timing)
                        self.listener.feed(samples)
                        last = time.monotonic()
                        if self.listener.state == "LISTENING":
                            self.gate.pending = False
        except Exception:
            if not self.cancelled.is_set():
                self.fail("Local voice stopped. Check the input or choose Mac speech in Voice conversation.")
        finally:
            self.cancelled.set()
            if self.decoder is not None:
                self.decoder.close()
                self.decoder = None
            if self.listener is not None:
                listener, self.listener = self.listener, None
                listener.close()
            self.gate.examples = ()
            self.gate.example = None
            self.converter = self.result = self.interrupt = self.fail = None
            while not self.queue.empty():
                self.queue.get_nowait()


def smoke():
    import numpy as np
    if not available():
        raise RuntimeError("Missing bundled voice models.")
    detector, vad = make_detector(MODELS), Silero(MODELS)
    silence = np.zeros(RATE, dtype=np.float32)
    if detector.accept(silence) is not None or vad.accept(silence[:512]):
        raise RuntimeError("Unexpected wake from silence.")
    decoder = Decoder()
    try:
        decoder.decode(silence, "en")
        decoder.decode(silence, "ml")
    finally:
        decoder.close()
    print(f"APRIL local voice CPU engines loaded. Wake detector: {detector.name}")


if __name__ == "__main__":
    smoke()
