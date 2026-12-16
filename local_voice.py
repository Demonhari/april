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

from runtime_log import event
from voice_wake import split_wake
import wake_example

ROOT = Path(__file__).resolve().parent
BUILD = ROOT if getattr(sys, "frozen", False) else ROOT / ".april-build"
MODELS = BUILD / "voice-models"
LIBRARY = BUILD / ("libapril_whisper.dylib" if sys.platform == "darwin" else "libapril_whisper.so")
RATE = 16000
_LOCK = threading.Lock()
# Dictation can run a quick greeting together as "HeyApril". Require the
# complete name at the start, including when the separator was dropped.
_HEY_APRIL = re.compile(r"^hey[\s,.\-]*april\b", re.I)


class ReviewText(str):
    """An uncertain language decision must be checked before sending."""


@lru_cache(maxsize=1)
def available():
    return LIBRARY.is_file() and all((MODELS / name).is_file() for name in (
        "indicconformer-ml.int8.onnx", "indicconformer-tokens.txt",
        "tokens.txt", "keywords.txt", "encoder.onnx", "decoder.onnx", "joiner.onnx", "ggml-base.bin"))


@lru_cache(maxsize=1)
def spotter():
    from sherpa_onnx import KeywordSpotter
    return KeywordSpotter(
        tokens=str(MODELS / "tokens.txt"), keywords_file=str(MODELS / "keywords.txt"),
        keywords_score=1.8, keywords_threshold=.33, num_trailing_blanks=0,
        num_threads=1, provider="cpu",
        **{name: str(MODELS / (name + ".onnx")) for name in ("encoder", "decoder", "joiner")})


class WakeDetector:
    def __init__(self):
        self.engine = spotter()
        self.stream = self.engine.create_stream()

    def accept(self, audio):
        self.stream.accept_waveform(RATE, audio)
        while self.engine.is_ready(self.stream):
            self.engine.decode_stream(self.stream)
            # Fetch once. The binding consumes the match (including timestamps).
            match = self.engine.keyword_spotter.get_result(self.stream)
            if match.keyword == "APRIL" and match.timestamps:
                return round(match.timestamps[-1] * RATE)
        return None


class Decoder:
    def __init__(self):
        self.lib = c.CDLL(str(LIBRARY))
        self.lib.april_load.argtypes = [c.c_char_p]
        self.lib.april_load.restype = c.c_void_p
        self.lib.april_free.argtypes = [c.c_void_p]
        self.lib.april_free.restype = None
        self.lib.april_decode.argtypes = [c.c_void_p, c.c_void_p, c.c_int, c.c_char_p,
                                           c.c_bool, c.c_char_p, c.c_int]
        self.context = self.lib.april_load(bytes(MODELS / "ggml-base.bin"))
        if not self.context:
            raise RuntimeError("Local voice model unavailable.")

    def close(self):
        if self.context:
            self.lib.april_free(self.context)
            self.context = None

    def decode(self, audio, language="", english=""):
        import numpy as np
        samples = np.ascontiguousarray(audio, dtype=np.float32)
        output = c.create_string_buffer(65536)
        if samples.ndim != 1 or not self.context:
            raise ValueError("Invalid local voice input.")
        status = self.lib.april_decode(self.context, samples.ctypes.data, len(samples),
                                       language.encode("ascii"), bool(english), output, len(output))
        if status < 0:
            raise RuntimeError("Local speech decoding failed.")
        if status in (2, 3):
            text = malayalam(samples)
            return ReviewText(text) if status == 3 else text
        try:
            words = english if status == 1 else output.value.decode("utf-8").strip()
        except UnicodeDecodeError:
            return ""
        # Suppress silence loops and out-of-language guesses before any send.
        if re.search(r"[\u0b80-\u0bff]|(\b[\w]+[,\s.!?]+)\1{3,}", words, re.I):
            return ""
        if len(words.split()) > 8 * len(samples) / RATE + 6:
            return ""
        return words


def malayalam(samples):
    from sherpa_onnx import OfflineRecognizer
    recognizer = OfflineRecognizer.from_nemo_ctc(
        model=str(MODELS / "indicconformer-ml.int8.onnx"), tokens=str(MODELS / "indicconformer-tokens.txt"),
        num_threads=4, provider="cpu")
    stream = recognizer.create_stream()
    stream.accept_waveform(RATE, samples)
    recognizer.decode_stream(stream)
    text = stream.result.text.strip()
    return text if re.search(r"[\u0d00-\u0d7f]", text) else ""


def transcribe(samples, language="", english=""):
    # Free the native context on each turn. No previous owner's model state,
    # audio features or decoder cache can survive into another session.
    with _LOCK:
        if language == "ml":
            return malayalam(samples)
        decoder = Decoder()
        try:
            return decoder.decode(samples, language, english)
        finally:
            decoder.close()


def mono(buffer):
    """Copy from the tap before AVFoundation recycles the buffer."""
    import numpy as np
    count = int(buffer.frameLength())
    rate = float(buffer.format().sampleRate())
    if not 0 < count <= 32768 or not 8000 <= rate <= 192000:
        raise ValueError("Invalid microphone format.")
    channel = buffer.floatChannelData()[0]
    try:
        samples = np.frombuffer(channel.as_buffer(count), dtype=np.float32, count=count).copy()
    except (AttributeError, BufferError, TypeError, ValueError):
        samples = np.fromiter((channel[i] for i in range(count)), dtype=np.float32, count=count)
    return samples, rate


def resample(samples, rate):
    import numpy as np
    if not np.isfinite(samples).all():
        raise ValueError("Bad microphone data.")
    if rate == RATE:
        return samples
    if rate % RATE == 0:
        width = int(rate / RATE)
        used = len(samples) // width * width
        return samples[:used].reshape(-1, width).mean(axis=1)
    return np.interp(np.arange(0, len(samples), rate / RATE), np.arange(len(samples)), samples).astype(np.float32)


def has_speech(samples):
    """Require sustained signal, not a residual syllable, a tap or digital silence."""
    import numpy as np
    size = len(samples) // 320 * 320
    frames = samples[:size].reshape(-1, 320)
    return np.count_nonzero(np.mean(frames * frames, axis=1) >= .003 ** 2) >= 8


class LocalRequest:
    """One bounded microphone turn. Only the worker may decode or emit results."""
    def __init__(self, gate, silence, endpointing, timeout, on_result, fail, interrupt, *,
                 checking=False, examples=(), language=""):
        self.gate, self.timeout = gate, timeout
        self.pause = min(.8, silence) if endpointing == "fast" else silence
        self.endpointing = endpointing
        self.emit, self.fail, self.interrupt = on_result, fail, interrupt
        self.queue = queue.Queue(maxsize=64)
        self.cancelled = threading.Event()
        self.finished = threading.Event()
        self.apple_done = threading.Event()
        self.apple = None
        self.native_task = None
        self.english = ""
        self.decoding = False
        self.heard = False
        self.triggered = False
        self.overflow = False
        self.review = False
        self.pending = gate.pending
        self.checking, self.examples = checking, examples
        self.language = language
        self.requires_wake = gate.wake and not self.pending and not checking
        self.last_audio = time.monotonic()

    def start(self):
        threading.Thread(target=self._run, name="april-local-voice", daemon=True).start()

    def apple_result(self, result, error):
        if self.cancelled.is_set():
            return
        try:
            if (result is not None and not self.requires_wake and self.gate.echo is not None
                    and not self.checking and self.heard):
                partial = str(result.bestTranscription().formattedString()).strip()
                if partial and not self.gate.echo.is_echo(partial):
                    self.interrupt()
            if result is not None and result.isFinal():
                best = result.bestTranscription()
                words = str(best.formattedString()).strip()
                scores = [float(s.confidence()) for s in best.segments()]
                if scores and sum(scores) / len(scores) >= .75 and len(words) <= 4096:
                    self.english = words
                self.apple_done.set()
        except Exception:
            self.apple_done.set()
        if error is not None:
            self.apple_done.set()

    def appendAudioPCMBuffer_(self, buffer):
        if self.cancelled.is_set() or self.finished.is_set():
            return
        try:
            self.queue.put_nowait(mono(buffer))
        except queue.Full:
            self.overflow = True
            return
        if self.apple is not None and not self.apple_done.is_set():
            try:
                self.apple.appendAudioPCMBuffer_(buffer)
            except Exception:
                self.apple_done.set()

    def endAudio(self):
        if not self.finished.is_set():
            self.finished.set()
            if self.apple is not None:
                try:
                    self.apple.endAudio()
                except Exception:
                    self.apple_done.set()

    def cancel(self):
        self.cancelled.set()
        self.apple_done.set()
        self.english = ""
        self.examples = ()
        if self.native_task is not None:
            self.native_task.cancel()

    def _run(self):
        try:
            self._listen()
        except Exception:
            if not self.cancelled.is_set():
                self.fail("Local voice stopped. Check the input or choose Mac speech in Voice conversation.")
        finally:
            self.english = ""
            while not self.queue.empty():
                self.queue.get_nowait()

    def _listen(self):
        import numpy as np
        detector = WakeDetector() if self.requires_wake else None
        activity = wake_example.SpeechActivity() if self.checking or self.gate.wake else None
        frames = []
        total = last = voiced = 0
        first_signal = None
        boundary = detected = None
        checked_through = 0
        while not self.cancelled.is_set():
            if self.overflow:
                self.fail("Microphone audio arrived too quickly. Start voice again.")
                return
            if self.pending and not self.heard and not self.gate.pending:
                self.emit("", True)
                return
            try:
                data, rate = self.queue.get(timeout=.2)
            except queue.Empty:
                if time.monotonic() - self.last_audio > 5:
                    self.fail("No microphone audio. Check Sound → Input and restart voice.")
                    return
                continue
            self.last_audio = time.monotonic()
            block = resample(data, rate)
            total += len(block)
            frames.append(block)
            if activity is not None:
                activity.update(block)
                first_signal, last, voiced = activity.first, activity.last, activity.voiced
            elif len(block) and np.mean(block * block) >= .003 ** 2:
                if not self.heard and total - last - len(block) > RATE * .4:
                    first_signal = None
                    voiced = 0
                if first_signal is None:
                    first_signal = total - len(block)
                last = total
                voiced += len(block)
            if not self.heard and voiced >= RATE * .1:
                self.heard = True
                if self.pending and not self.gate.pending:
                    self.emit("", True)
                    return
                if self.pending:
                    self.gate.capturing = True
            if detector is not None:
                end = detector.accept(block)
                if end is not None and 0 < end <= total:
                    detected = end
                if (detected is not None and activity.recent is not None
                        and 0 < detected - activity.recent < 2.3 * RATE):
                    if self.gate.echo and self.gate.echo.is_echo("Hey April"):
                        self.emit("", True)
                        return
                    boundary = detected
                    detector = None
                    self.triggered = True
                    self.emit("Hey April", False)
                    if self.gate.pending:
                        self.interrupt()
                    else:
                        return
            pause = self.pause
            if self.endpointing == "adaptive":
                pause = min(4., self.pause + min(1., voiced / RATE / 8))
            if self.triggered and last > boundary + .25 * RATE:
                self.gate.capturing = True
            elif self.triggered:
                pause = min(.85, pause)
            # Compare a complete, paused greeting before the longer dictation
            # endpoint. An example only wakes the assistant, never supplies text.
            if (detector is not None and self.examples and self.heard and last > checked_through
                    and total - last >= .56 * RATE):
                checked_through = last
                if last - activity.recent <= 2.3 * RATE:
                    utterance = np.concatenate(frames)[max(0, activity.recent - RATE // 4):last + RATE // 2]
                    candidate, reason = wake_example.analyse(utterance)
                else:
                    candidate, reason = None, "long"
                report = self._example_result(candidate, reason, last - activity.recent)
                if report.get("matched"):
                    self.endAudio()
                    if not self.cancelled.is_set():
                        event("Voice wake example matched")
                        self.emit("Hey April", True)
                    return
            if total >= RATE * (8 if self.checking else 50) or (not self.heard and total >= RATE * self.timeout):
                break
            if self.heard and last and total - last >= RATE * pause:
                # Wait for enough lookahead even with a short pause preference.
                if detector is None or total - last >= RATE * .65:
                    break
        if self.cancelled.is_set():
            return
        self.decoding = True
        self.endAudio()
        if self.checking:
            # The final tap can extend past the eight-second recording limit.
            # Keep the same leading margin as recognition, within that limit.
            start = max(0, (first_signal or 0) - RATE // 4)
            stop = min(8 * RATE, last + RATE // 2) if last else 8 * RATE
            audio = np.concatenate(frames)[start:stop]
            pattern, reason = wake_example.analyse(audio)
            if not self.cancelled.is_set():
                self.gate.example, self.gate.example_status = pattern, reason
                self._example_result(pattern, reason, last - (first_signal or 0))
                self.emit("", True)
            return
        if not self.heard or first_signal is None:
            if self.gate.wake or self.timeout == 60:
                self.emit("", True)
            else:
                self.fail("No speech was detected. Check your microphone and try again.")
            return
        if boundary is not None and last <= boundary + .25 * RATE:
            # Ambient sound beyond the last keyword can satisfy the raw
            # energy check in has_speech. Never decode it as a command.
            self.emit("Hey April", True)
            return
        if self.apple is not None:
            self.apple_done.wait(.55)
        if self.cancelled.is_set():
            return
        audio = np.concatenate(frames)
        # Drop leading idle time but keep the detector's stream-relative
        # boundary for continuous phrases.
        if boundary is None:
            audio = audio[max(0, first_signal - RATE // 4):]
        text = self._command(audio, boundary)
        if not self.cancelled.is_set():
            if self.requires_wake and not text and not self.triggered:
                self.gate.missed = True
            if not self.gate.wake and not text:
                self.fail("No speech was detected. Try again or choose a different microphone.")
            else:
                self.emit(text, True)

    def _example_result(self, candidate, status, samples):
        report = {"status": status, "duration_ms": round(1000 * samples / RATE)}
        report.update(wake_example.compare(self.examples, candidate) or {})
        self.gate.example_report = report
        return report

    def _command(self, audio, boundary):
        apple = self.english
        if self.requires_wake:
            suffix = split_wake(apple)
            if boundary is None:
                # An acoustic miss may recover via a complete, anchored greeting
                # only. Never accept a fuzzy alias or look inside a conversation.
                if suffix is not None and _HEY_APRIL.match(apple):
                    return apple
                if len(audio) > 10 * RATE or not has_speech(audio):
                    return ""
                words = transcribe(audio, "en")
                return words if _HEY_APRIL.match(words) else ""
            # The detector emits with lookahead. Cut at the last keyword
            # token, not the callback time, so a joined command survives.
            audio = audio[boundary:]
            if not has_speech(audio[int(.10 * RATE):]):
                return "Hey April"
            apple = suffix or ""
        if not has_speech(audio):
            return ""
        if apple and not self.language:
            from project_intelligence_capabilities import local_kind
            if local_kind(apple.rstrip("?.!")) in {"time", "date", "reminders", "agenda", "math"}:
                return "Hey April " + apple if self.requires_wake else apple
        command = transcribe(audio, language=self.language, english=apple)
        self.review = isinstance(command, ReviewText)
        if self.requires_wake:
            command = re.sub(r"^[\s,.:;!?\-]+", "", command)
            if command and self.gate.echo and self.gate.echo.is_echo(command):
                return ""
            return ("Hey April " + command).strip()
        return command


def smoke():
    import numpy as np
    if not available():
        raise RuntimeError("Missing bundled voice models.")
    detector = WakeDetector()
    if detector.accept(np.zeros(RATE, dtype=np.float32)) is not None:
        raise RuntimeError("Unexpected wake from silence.")
    transcribe(np.zeros(RATE, dtype=np.float32), "en")
    malayalam(np.zeros(RATE, dtype=np.float32))


if __name__ == "__main__":
    smoke()
    print("APRIL local voice CPU engines loaded.")
