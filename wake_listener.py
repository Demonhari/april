"""One sample clock for acoustic wake, question capture and playback suppression."""
from collections import Counter, deque
import time

import numpy as np

from runtime_log import event
from wake_model import RATE
import wake_example

FRAME = 512
LOOKBACK = 2 * RATE
# A joined question may follow a short breath after the name. Acknowledge
# only after this much quiet, so a slow "Hey April, what time is it?" is
# captured instead of being talked over by "Yes?".
ACK_WAIT = round(.950 * RATE)
# Without a pause, speech must run this far past the detected name to count
# as a joined question. A detector can fire before the last syllable ends,
# and Silero keeps reporting speech briefly after it.
CONTINUE = round(.400 * RATE)
# Two 32 ms VAD frames of silence count as a real pause between name and question.
PAUSE_FRAMES = 2
WINDOW = 5 * RATE
TAIL = round(.300 * RATE)


class Silero:
    def __init__(self, directory):
        import sherpa_onnx
        config = sherpa_onnx.VadModelConfig()
        config.sample_rate = RATE
        config.num_threads = 1
        config.silero_vad.model = str(directory / "silero_vad.onnx")
        config.silero_vad.window_size = FRAME
        config.silero_vad.min_speech_duration = .064
        config.silero_vad.min_silence_duration = .064
        config.silero_vad.max_speech_duration = 50.
        self.engine = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=55)
        self.reset()

    def reset(self):
        self.engine.reset()
        self.onset = None

    def accept(self, frame):
        self.engine.accept_waveform(frame)
        active = self.engine.is_speech_detected()
        if active and self.onset is None:
            self.onset = self.engine.current_segment.start
        elif not active:
            self.onset = None
        while not self.engine.empty():
            self.engine.pop()
        return active


class WakeListener:
    """Single worker, no timers or native objects. Callbacks run on the feeder.

    The detector returns stream-relative sample offsets. A miss only completes
    a diagnostic row. It never closes a stream, stops capture or waits for ASR.
    """
    def __init__(self, detector, vad, emit, *, pause=1.6, endpointing="fixed",
                 wake=True, echo=None, clock=time.monotonic, log=event):
        self.detector, self.vad, self.emit = detector, vad, emit
        self.wake, self.echo = wake, echo
        self.pause = min(.8, pause) if endpointing == "fast" else pause
        self.endpointing = endpointing
        self.clock, self.log = clock, log
        self.counters = Counter()
        self.logged = deque()
        self.input_format = (RATE, 1)
        self.position = 0
        self.next_tap = None
        self.examples = ()
        self.state = "LISTENING"
        self.checking = False
        self.deadline = self.tail = None
        self.window = False
        self.remaining = np.empty(0, np.float32)
        self._clear()
        self._new_attempt()

    def _clear(self):
        self.history = deque(maxlen=(LOOKBACK + FRAME - 1) // FRAME)
        self.capture = []
        self.origin = self.position
        self.first = self.last = self.boundary = None
        self.voiced = 0

    def _reset(self):
        self._clear()
        self.vad.reset()
        if self.detector:
            self.detector.reset(self.position)

    def note_input(self, start, count, rate):
        """Count gaps on the native sample clock, independent of worker load."""
        if self.next_tap is not None and self.next_tap[1] == rate:
            missing = max(0, start - self.next_tap[0])
            if self.state == "LISTENING":
                self.counters["gap_ms"] += round(missing * 1000 / rate)
        self.next_tap = (start + count, rate)

    def _new_attempt(self):
        self.counters["gap_ms"] = 0
        self.decision = None
        self.peak = self.speech = self.decode_ms = 0
        self.played = False

    def _finish(self, decision):
        self.counters["attempts"] += 1
        self.counters[decision] += 1
        now = self.clock()
        while self.logged and self.logged[0] <= now - 60:
            self.logged.popleft()
        if len(self.logged) < 30:
            self.logged.append(now)
            rate, channels = self.input_format
            name = self.detector.name if self.detector else "off"
            self.log(f"Voice attempt={self.counters['attempts']} detector={name} "
                     f"rate={int(rate)} channels={int(channels)} vpio={'on' if self.echo else 'off'} "
                     f"vad_ms={round(self.speech * 1000 / RATE)} score_max={self.peak:.2f} "
                     f"decision={decision} decode_ms={self.decode_ms} "
                     f"playback={'yes' if self.played else 'no'} gap_ms={self.counters['gap_ms']}",
                     once=False)
        self._new_attempt()

    def resume(self, *, acknowledged=False, playback=False, ask=False, checking=False, examples=()):
        if self.state == "CLOSED":
            return
        if not acknowledged:
            if self.decision:
                self._finish(self.decision)
            else:
                self._new_attempt()
        self.examples = examples
        self.checking = checking
        self.remaining = np.empty(0, np.float32)
        # The five-second window starts after playback and its echo tail.
        self.window = bool(acknowledged or ask)
        self.deadline = self.position + WINDOW if self.window and not playback else None
        self.tail = self.position + TAIL if playback else None
        if playback:
            self.state = "PLAYBACK_GATED"
        else:
            self._reset()
            self.state = "QUESTION_WINDOW" if ask or acknowledged else "LISTENING"

    def playback_started(self):
        self.played = True
        self.state = "PLAYBACK_GATED"
        self.tail = None
        self._clear()

    def close(self):
        if self.decision:
            self._finish(self.decision)
        self.state = "CLOSED"
        self.tail = self.deadline = None
        self._clear()
        self.vad = self.detector = None
        self.remaining = np.empty(0, np.float32)
        self.examples = ()
        self.emit = None

    def feed(self, audio):
        if self.state == "CLOSED":
            return
        data = np.concatenate((self.remaining, np.asarray(audio, np.float32)))
        self.remaining = np.empty(0, np.float32)
        while len(data):
            if self.state in ("ACKNOWLEDGING", "PLAYBACK_GATED", "HELD", "CLOSED"):
                if self.tail is None:
                    self.position += len(data)
                    return
                skip = min(len(data), self.tail - self.position)
                self.position += skip
                data = data[skip:]
                if self.position == self.tail:
                    self.tail = None
                    self._reset()
                    if self.window:
                        self.deadline = self.position + WINDOW
                    self.state = "QUESTION_WINDOW" if self.window else "LISTENING"
                continue
            if len(data) < FRAME:
                self.remaining = data.copy()
                if self.deadline is not None and self.position + len(data) >= self.deadline:
                    self._expire()
                return
            frame, data = data[:FRAME].copy(), data[FRAME:]
            self.position += FRAME
            self._step(frame)

    def _expire(self):
        self.deadline = None
        self.window = False
        self.state = "LISTENING"
        self._finish("window_expired")
        self.first = self.last = None

    def _audio(self, start):
        return np.concatenate([f for _, f, _ in self.history])[-min(LOOKBACK, self.position - start):]

    def _example(self):
        audio = self._audio(max(self.origin, self.first - RATE // 4)) if self.first is not None else []
        if self.first is not None and self.last - self.first > LOOKBACK:
            pattern, status = None, "long"
        else:
            pattern, status = wake_example.analyse(audio) if len(audio) else (None, "quiet")
        report = {"status": status, "duration_ms": round(1000 * ((self.last or 0) - (self.first or 0)) / RATE)}
        report.update(wake_example.compare(self.examples, pattern) or {})
        return pattern, report

    def _capture(self, start):
        self.state = "CAPTURING"
        self.deadline = None
        self.window = False
        self.start = start
        self.capture = [self._audio(start)]
        self.voiced = sum(FRAME for end, _, active in self.history if active and end > start)
        self.emit("capturing", None)

    def _step(self, frame):
        end = self.position
        active = self.vad.accept(frame)
        self.history.append((end, frame, active))
        if len(self.history) == self.history.maxlen:
            stamp, first, speech = self.history[0]
            self.history[0] = (stamp, first[-(LOOKBACK % FRAME):].copy(), speech)
        if (active and self.state == "LISTENING" and self.boundary is None and self.last is not None
                and end - FRAME - self.last >= .20 * RATE and not self.checking):
            # Another attempt can start before KWS lookahead drains. Account
            # for the miss without recycling either detector or dropping PCM.
            self._finish("none")
            self.first = self.last = None
            self.voiced = 0
        if active:
            if self.first is None:
                onset = getattr(self.vad, "onset", None)
                self.first = self.origin + onset if onset is not None else end - FRAME
            self.last = end
            self.speech += FRAME
            self.voiced += FRAME
        quiet = end - self.last if self.last is not None else 0
        if self.checking:
            if quiet >= .40 * RATE or end - self.origin >= 8 * RATE:
                self.state = "HELD"
                self.emit("example", self._example())
            return

        hit = self.detector.accept(frame) if self.detector else None
        if self.detector and self.state == "LISTENING":
            self.peak = max(self.peak, self.detector.score)
        if self.state == "CAPTURING":
            self.capture.append(frame)
            pause = self.pause
            if self.endpointing == "adaptive":
                pause = min(4., pause + min(1., self.voiced / RATE / 8))
            if quiet >= round(pause * RATE) or end - self.start >= 50 * RATE:
                audio = np.concatenate(self.capture)
                self.capture.clear()
                self.state = "HELD"
                self.emit("command", audio)
            return
        if self.state == "QUESTION_WINDOW" or not self.wake:
            if active and (self.deadline is None or self.first < self.deadline):
                self._capture(self.first)
            elif self.deadline is not None and end >= self.deadline:
                self._expire()
            return

        if hit is not None and self.boundary is None and end - LOOKBACK < hit <= end:
            if self.echo is None or not self.echo.is_echo("Hey April"):
                self.boundary = hit
                self.emit("detected", None)
        if self.boundary is None and quiet >= .50 * RATE:
            if (self.examples and self.detector.name == "fallback" and self._example()[1].get("matched")
                    and (self.echo is None or not self.echo.is_echo("Hey April"))):
                self.boundary = self.last
                self.emit("detected", None)
            else:
                self._finish("none")
                self.first = self.last = None
                self.voiced = 0
                return

        if self.boundary is not None:
            cut = self.boundary
            # Inspect look-back too: a detector can report the name after
            # speech has resumed. Ignore the tail of the name and Silero's
            # hangover, but accept any speech that follows a real pause.
            continued = paused = False
            quiet_frames = 0
            for stamp, _, speech in self.history:
                if stamp > cut:
                    if speech and (paused or stamp > cut + CONTINUE):
                        continued = True
                        break
                    quiet_frames = 0 if speech else quiet_frames + 1
                    paused |= quiet_frames >= PAUSE_FRAMES
            if continued:
                self.decision = "joined"
                self._capture(cut)
            elif end >= max(cut, self.last or cut) + ACK_WAIT:
                # Count the quiet from the end of the spoken name, not from
                # the detector's estimate, which can come early.
                self.decision = "wake"
                self.state = "ACKNOWLEDGING"
                self.emit("ack", None)
