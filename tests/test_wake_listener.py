"""Sample-clock simulations. No microphone, network or accounts."""
from hashlib import sha256
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

import local_voice
from native_duplex import LocalGate
from voice_pcm import ChannelChoice, TapConverter, resample
from wake_listener import ACK_WAIT, FRAME, LOOKBACK, RATE, TAIL, WINDOW, Silero, WakeListener
import wake_model


class Detector:
    name = "fallback"

    def __init__(self, hits=()):
        self.hits = dict(hits)
        self.resets = []
        self.position = self.score = 0

    def accept(self, block):
        self.position += len(block)
        hit = self.hits.get(self.position)
        self.score = float(hit is not None)
        return hit

    def reset(self, position):
        self.resets.append(position)
        self.position = position


class Vad:
    def __init__(self):
        self.resets = self.frames = 0

    def accept(self, block):
        self.frames += 1
        return bool(block.any())

    def reset(self):
        self.resets += 1


# Blocks of quiet that always pass the acknowledgement wait.
AFTER = ACK_WAIT // FRAME + 2


def blocks(count, value=0):
    return np.full(count * FRAME, value, np.float32)


class ListenerTests(unittest.TestCase):
    def make(self, hits=(), **kwargs):
        self.events = []
        self.log = Mock()
        self.vad = Vad()
        self.detector = Detector(hits)
        self.listener = WakeListener(self.detector, self.vad, lambda *ev: self.events.append(ev),
                                     pause=.4, log=self.log, **kwargs)
        return self.listener

    def emitted(self, kind):
        return [v for k, v in self.events if k == kind]

    def test_retry_300_ms_after_miss_without_a_gap_or_reset(self):
        listener = self.make([(44 * FRAME, 44 * FRAME)])
        listener.feed(blocks(14, .2))
        listener.feed(np.zeros(4800, np.float32))
        listener.feed(np.full(30 * FRAME - 4800, .3, np.float32))
        listener.feed(blocks(AFTER))
        self.assertEqual(self.detector.position, (44 + -(-ACK_WAIT // FRAME)) * FRAME)
        self.assertFalse(self.detector.resets)
        self.assertEqual(listener.counters["none"], 1)
        self.assertEqual(self.emitted("ack"), [None])
        self.assertFalse(self.emitted("command"))

    def test_single_ack_and_one_command_even_with_repeated_hits(self):
        listener = self.make([(20 * FRAME, 20 * FRAME), (22 * FRAME, 21 * FRAME)])
        listener.feed(blocks(20, 1))
        listener.feed(blocks(AFTER))
        self.assertEqual(listener.state, "ACKNOWLEDGING")
        listener.playback_started()
        listener.feed(blocks(40, 1))
        listener.resume(acknowledged=True, playback=True)
        listener.feed(np.zeros(TAIL, np.float32))
        self.assertEqual(listener.state, "QUESTION_WINDOW")
        listener.feed(blocks(20, .2))
        listener.feed(blocks(90))
        self.assertEqual(self.emitted("ack"), [None])
        self.assertEqual(len(self.emitted("command")), 1)
        self.assertEqual(self.emitted("command")[0][0], np.float32(.2))
        self.assertEqual(listener.state, "HELD")

    def test_joined_command_keeps_exact_sample_even_for_late_detection(self):
        cut = 90 * FRAME + 57
        listener = self.make([(104 * FRAME, cut)])
        audio = np.arange(120 * FRAME, dtype=np.float32)
        for block in np.array_split(audio, 119):
            listener.feed(block)
        listener.feed(blocks(100))
        self.assertEqual(self.emitted("ack"), [])
        command, = self.emitted("command")
        np.testing.assert_array_equal(command[:len(audio) - cut], audio[cut:])
        self.assertLessEqual(len(listener.history) * FRAME, LOOKBACK + FRAME)
        self.assertEqual(listener.decision, "joined")

    def test_window_measured_from_end_of_playback_and_expires_without_send(self):
        listener = self.make([(20 * FRAME, 20 * FRAME)])
        listener.feed(blocks(20, 1))
        listener.feed(blocks(12))
        listener.playback_started()
        listener.feed(blocks(200, .3))
        listener.resume(acknowledged=True, playback=True)
        # The echo tail is not taken from the owner's five seconds.
        listener.feed(np.zeros(TAIL + WINDOW - 1, np.float32))
        self.assertEqual(listener.state, "QUESTION_WINDOW")
        listener.feed(np.zeros(1, np.float32))
        self.assertEqual(listener.state, "LISTENING")
        self.assertEqual(listener.counters["window_expired"], 1)
        self.assertFalse(self.emitted("command"))
        self.assertIn("decision=window_expired", self.log.call_args.args[0])

    def test_slow_joined_question_after_a_breath_is_captured_not_acknowledged(self):
        listener = self.make([(20 * FRAME, 20 * FRAME)])
        listener.feed(blocks(20, 1))
        listener.feed(blocks(15))          # 480 ms breath after the name
        listener.feed(blocks(20, .3))      # "what time is it"
        listener.feed(blocks(20))
        self.assertFalse(self.emitted("ack"))
        command, = self.emitted("command")
        self.assertEqual(listener.decision, "joined")
        self.assertTrue(np.any(command == np.float32(.3)))

    def test_hangover_alone_never_counts_as_a_joined_question(self):
        listener = self.make([(20 * FRAME, 20 * FRAME)])
        listener.feed(blocks(20, 1))
        listener.feed(blocks(4, .2))       # 128 ms Silero hangover
        listener.feed(blocks(AFTER))
        self.assertEqual(self.emitted("ack"), [None])
        self.assertFalse(self.emitted("command"))

    def test_early_detection_tail_of_the_name_is_not_a_joined_question(self):
        listener = self.make([(20 * FRAME, 20 * FRAME)])
        listener.feed(blocks(20, 1))
        listener.feed(blocks(9, .2))       # 288 ms of "-ril" after an early hit
        listener.feed(blocks(AFTER))
        self.assertEqual(self.emitted("ack"), [None])
        self.assertFalse(self.emitted("command"))

    def test_single_vad_dropout_is_not_a_pause(self):
        listener = self.make([(20 * FRAME, 20 * FRAME)])
        listener.feed(blocks(20, 1))
        listener.feed(np.concatenate((blocks(3, .2), blocks(1), blocks(3, .2))))
        listener.feed(blocks(AFTER))
        self.assertEqual(self.emitted("ack"), [None])

    def test_question_without_any_pause_is_joined(self):
        listener = self.make([(20 * FRAME, 20 * FRAME)])
        listener.feed(blocks(20, 1))
        listener.feed(blocks(30, .3))
        listener.feed(blocks(20))
        self.assertFalse(self.emitted("ack"))
        self.assertEqual(len(self.emitted("command")), 1)

    def test_playback_and_tail_never_reach_vad_or_detector(self):
        listener = self.make([(FRAME, FRAME)])
        listener.playback_started()
        listener.feed(blocks(100, 1))
        listener.resume(playback=True)
        listener.feed(np.ones(TAIL, np.float32))
        self.assertFalse(self.events)
        self.assertEqual(self.detector.resets, [100 * FRAME + TAIL])
        self.assertEqual(self.vad.frames, 0)
        self.assertEqual(self.vad.resets, 1)
        self.assertFalse(listener.history)
        listener.feed(blocks(2))
        self.assertEqual(self.vad.frames, 2)

    def test_gap_comes_from_native_sample_time(self):
        listener = self.make()
        listener.note_input(1024, 480, 48000)
        listener.note_input(1984, 480, 48000)
        listener.feed(blocks(12, .5))
        listener.feed(blocks(20))
        self.assertIn("gap_ms=10", self.log.call_args.args[0])

    def test_content_free_attempts_rate_limit_and_long_idle_do_not_rearm(self):
        listener = self.make(clock=lambda: 100.)
        listener.input_format = (44100, 2)
        for _ in range(40):
            listener.feed(blocks(10, .33321))
            listener.feed(blocks(20))
        self.assertEqual(self.log.call_count, 30)
        self.assertEqual(listener.counters["none"], 40)
        self.assertFalse(self.detector.resets)
        for call in self.log.call_args_list:
            self.assertIs(call.kwargs["once"], False)
            self.assertIn("rate=44100 channels=2 vpio=off", call.args[0])
            self.assertIn("gap_ms=0", call.args[0])
            self.assertNotIn("33321", call.args[0])
        listener.close()
        listener.feed(blocks(400, 1))
        self.assertEqual(listener.state, "CLOSED")
        self.assertFalse(listener.history)
        self.assertFalse(self.events)

    def test_teach_test_and_live_comparison_share_only_fallback_patterns(self):
        listener = self.make()
        t = np.arange(12 * FRAME) / RATE
        greeting = np.sin(2 * np.pi * (240 + 900 * t) * t).astype(np.float32)
        clip = np.concatenate([blocks(5), greeting, blocks(AFTER + 2)])
        listener.resume(checking=True)
        listener.feed(clip)
        pattern, report = self.emitted("example")[0]
        self.assertEqual(report["status"], "ready")
        listener.resume(checking=True, examples=(pattern,))
        listener.feed(clip)
        self.assertTrue(self.emitted("example")[-1][1]["matched"])
        self.assertFalse(self.emitted("ack"))
        self.detector.name = "dedicated"
        listener.resume(examples=(pattern,))
        listener.feed(clip)
        self.assertFalse(self.emitted("ack"))
        self.detector.name = "fallback"
        listener.resume(examples=(pattern,))
        listener.feed(clip)
        self.assertEqual(self.emitted("ack"), [None])
        listener.close()
        self.assertEqual(listener.examples, ())


class WorkerTests(unittest.TestCase):
    def test_one_worker_two_questions_then_end_voice_releases_decoder_and_tap(self):
        from native_voice import VoiceSession
        ready, delivered = threading.Event(), threading.Event()
        answers = []
        gate = LocalGate(wake=True)
        failure = Mock()
        detector = Detector([(20 * FRAME, 20 * FRAME)])
        adapter = Mock(local_endpoint=True)
        def start(locale, result, error, on_ready):
            adapter.request = local_voice.LocalRequest(gate, .4, "fixed", result, error, Mock())
            adapter.request.start()
            on_ready()
        adapter.start.side_effect = start
        adapter.stop.side_effect = lambda: adapter.request.cancel()
        def final(words):
            answers.append(words)
            delivered.set()
        voice = VoiceSession(adapter=adapter, on_empty=ready.set, on_final=final, on_error=failure)
        with patch("local_voice.make_detector", return_value=detector) as create, \
                patch("local_voice.Decoder") as decoder, patch("local_voice.Silero", return_value=Vad()):
            decoder.return_value.decode.return_value = "time"
            voice.start()
            worker = adapter.request
            def feed(audio):
                worker._put("pcm", (audio, (RATE, 1), None))
            try:
                feed(np.concatenate((blocks(20, 1), blocks(AFTER))))
                self.assertTrue(ready.wait(2))
                decoder.assert_not_called()
                self.assertTrue(gate.bare_wake)
                worker.playback_started()
                voice.rearm_local(LocalGate(wake=True, pending=True), playback=True, acknowledged=True)
                feed(np.zeros(TAIL, np.float32))
                for i in range(2):
                    if i:
                        voice.rearm_local(LocalGate(wake=True, pending=True))
                    delivered.clear()
                    feed(np.concatenate((blocks(20, .3), blocks(20))))
                    self.assertTrue(delivered.wait(2))
                self.assertEqual(answers, ["time", "time"])
                decoder.assert_called_once()
                create.assert_called_once()
                adapter.start.assert_called_once()
                adapter.stop.assert_not_called()
            finally:
                voice.stop()
                worker.worker.join(2)
            adapter.stop.assert_called_once()
            decoder.return_value.close.assert_called_once()
            self.assertFalse(worker.worker.is_alive())
            self.assertFalse(worker.gate.examples)
            failure.assert_not_called()

    def test_empty_joined_decode_becomes_one_greeting_acknowledgement(self):
        from native_voice import VoiceSession
        ready = threading.Event()
        gate = LocalGate(wake=True)
        final = Mock()
        adapter = Mock(local_endpoint=True)
        def start(locale, result, error, on_ready):
            adapter.request = local_voice.LocalRequest(gate, .4, "fixed", result, error, Mock())
            adapter.request.start()
            on_ready()
        adapter.start.side_effect = start
        adapter.stop.side_effect = lambda: adapter.request.cancel()
        voice = VoiceSession(adapter=adapter, on_empty=ready.set, on_final=final, on_error=Mock())
        with patch("local_voice.make_detector", return_value=Detector([(20 * FRAME, 20 * FRAME)])), \
                patch("local_voice.Decoder") as decoder, patch("local_voice.Silero", return_value=Vad()):
            decoder.return_value.decode.return_value = ""
            voice.start()
            worker = adapter.request
            try:
                worker._put("pcm", (np.concatenate((blocks(20, 1), blocks(8), blocks(6, .2), blocks(30))),
                                    (RATE, 1), None))
                self.assertTrue(ready.wait(2))
                decoder.return_value.decode.assert_called_once()
                self.assertTrue(gate.bare_wake)
                self.assertTrue(gate.pending)
                self.assertEqual(worker.listener.decision, "wake")
                final.assert_not_called()
            finally:
                voice.stop()
                worker.worker.join(2)

    def test_cancel_in_flight_never_emits_and_frees_models(self):
        entered, release = threading.Event(), threading.Event()

        def decode(*args):
            entered.set()
            release.wait(3)
            return "late"

        result, failure = Mock(), Mock()
        worker = local_voice.LocalRequest(LocalGate(wake=False), .4, "fixed", result, failure, Mock())
        with patch("local_voice.Decoder") as decoder, patch("local_voice.Silero", return_value=Vad()):
            decoder.return_value.decode.side_effect = decode
            worker.converter.format = (RATE, 1)
            worker.start()
            worker._put("pcm", (np.concatenate((blocks(10, 1), blocks(20))), (RATE, 1), None))
            self.assertTrue(entered.wait(3))
            worker.cancel()
            release.set()
            worker.worker.join(3)
            self.assertFalse(worker.worker.is_alive())
            decoder.return_value.close.assert_called_once()
            self.assertIsNone(worker.listener)
            self.assertTrue(worker.queue.empty())
        result.assert_not_called()
        failure.assert_not_called()

    def test_queue_overflow_stops_instead_of_splicing_audio(self):
        fail = Mock()
        worker = local_voice.LocalRequest(LocalGate(wake=False), .4, "fixed", Mock(), fail, Mock())
        for _ in range(worker.queue.maxsize + 1):
            worker._put("pcm", blocks(1))
        with patch("local_voice.Silero", return_value=Vad()):
            worker._run()
        fail.assert_called_once()
        self.assertTrue(worker.cancelled.is_set())


class ModelTests(unittest.TestCase):
    def test_build_pins_and_cleans_a_removed_optional_head(self):
        from voice_engine import prepare
        with tempfile.TemporaryDirectory() as tmp, patch.object(prepare, "asset") as asset:
            src = Path(tmp)
            dst = src / "models"
            dst.mkdir()
            with patch.object(prepare, "HERE", src), patch.object(prepare, "MODELS", dst):
                prepare.prepare_wake()
                self.assertEqual([c.args[0] for c in asset.call_args_list],
                                 ["silero_vad.onnx", "melspectrogram.onnx", "embedding_model.onnx"])
                (src / "hey_april.onnx").write_bytes(b"test")
                (src / "hey_april.sha256").write_text(sha256(b"test").hexdigest())
                prepare.prepare_wake()
                self.assertEqual(wake_model.verified_head(dst), b"test")
                (src / "hey_april.sha256").unlink()
                prepare.prepare_wake()
                self.assertFalse((dst / "hey_april.onnx").exists())

    def test_dedicated_uses_80ms_frames_two_scores_and_preserves_lookahead(self):
        def model(shape, output):
            obj = Mock()
            obj.get_inputs.return_value = [SimpleNamespace(name="x", shape=shape)]
            obj.run.return_value = [np.full(output, .7, np.float32)]
            return obj
        mel = model((1, 1760), (1, 1, 8, 32))
        embedding = model((1, 76, 32, 1), (1, 1, 1, 96))
        head = model((1, 16, 96), (1, 1))
        ort = Mock()
        ort.InferenceSession.side_effect = [mel, embedding, head]
        with patch.dict("sys.modules", onnxruntime=ort):
            detector = wake_model.Dedicated(Path("."), b"head")
            self.assertIsNone(detector.accept(np.zeros(6 * 1280 + 100, np.float32)))
            self.assertEqual(detector.accept(np.zeros(1180, np.float32)), 6 * 1280)
        self.assertEqual(mel.run.call_args.args[1]["x"].shape, (1, 1760))
        self.assertEqual(embedding.run.call_args.args[1]["x"].shape, (1, 76, 32, 1))
        self.assertEqual(head.run.call_args.args[1]["x"].shape, (1, 16, 96))

    def test_missing_corrupt_and_verified_head(self):
        with tempfile.TemporaryDirectory() as tmp, patch("wake_model.KeywordDetector") as kws, \
                patch("wake_model.Dedicated") as head:
            d = Path(tmp)
            self.assertIs(wake_model.make_detector(d), kws.return_value)
            (d / "hey_april.onnx").write_bytes(b"private")
            (d / "hey_april.sha256").write_text("0" * 64)
            self.assertIs(wake_model.make_detector(d), kws.return_value)
            head.assert_not_called()
            (d / "hey_april.sha256").write_text(sha256(b"private").hexdigest())
            self.assertIs(wake_model.make_detector(d), head.return_value)
            head.side_effect = ValueError()
            self.assertIs(wake_model.make_detector(d), kws.return_value)

    def test_fallback_resets_only_after_reading_match_and_keeps_stream_clock(self):
        engine = Mock()
        engine.is_ready.side_effect = [True, False, True, True]
        engine.keyword_spotter.get_result.side_effect = [
            SimpleNamespace(keyword=""), SimpleNamespace(keyword="APRIL", timestamps=[.4]),
            SimpleNamespace(keyword="APRIL", timestamps=[.08])]
        with patch.dict("sys.modules", sherpa_onnx=SimpleNamespace(KeywordSpotter=Mock(return_value=engine))):
            model = wake_model.KeywordDetector(Path("."))
            self.assertIsNone(model.accept(blocks(10)))
            engine.reset_stream.assert_not_called()
            self.assertEqual(model.accept(blocks(10)), 7040)
            self.assertEqual(model.accept(blocks(10)), 12160)
            self.assertEqual(engine.reset_stream.call_count, 2)

    @unittest.skipUnless(importlib.util.find_spec("sherpa_onnx") and
                         all((local_voice.MODELS / f).is_file() for f in
                             ("encoder.onnx", "joiner.onnx", "decoder.onnx", "silero_vad.onnx", "tokens.txt", "keywords.txt")),
                         "optional pinned models not installed")
    def test_pinned_models_ignore_silence(self):
        callback = Mock()
        listener = WakeListener(wake_model.make_detector(local_voice.MODELS), Silero(local_voice.MODELS), callback)
        listener.feed(blocks(200))
        callback.assert_not_called()


class InputTests(unittest.TestCase):
    def test_tones_and_stop_band(self):
        for rate in (44100, 48000, 24000, 8000):
            with self.subTest(rate=rate):
                def tone(hz):
                    return np.sin(2 * np.pi * hz * np.arange(rate) / rate).astype(np.float32)
                converted = resample(tone(1000), rate)
                self.assertEqual((converted.dtype, len(converted)), (np.float32, RATE))
                ideal = np.sin(2 * np.pi * 1000 * np.arange(RATE) / RATE)
                self.assertLess(np.std((converted - ideal)[200:-200]), .001)
                if rate > RATE:
                    self.assertLess(np.std(resample(tone(10000), rate)[200:-200]), .007)
                else:
                    spectrum = abs(np.fft.rfft(converted))
                    self.assertLess(spectrum[7000] / spectrum[1000], .01)

    def test_channel_choice_holds_and_switches_only_on_sustained_difference(self):
        def buffer(left, right, frames=4800):
            data = [np.full(frames, left, np.float32), np.full(frames, right, np.float32)]
            return SimpleNamespace(frameLength=lambda: frames, floatChannelData=lambda: data)
        choice = ChannelChoice()
        self.assertEqual(choice.select(buffer(0, 0), 2, 48000), 0)      # nothing heard yet
        self.assertEqual(choice.select(buffer(0, .1), 2, 48000), 1)     # first signal locks
        for i in range(20):                                             # similar mics, 2 dB apart
            louder = .126 if i % 2 else .1
            self.assertEqual(choice.select(buffer(louder, .1), 2, 48000), 1)
        for _ in range(9):                                              # 0.9 s clearly louder
            self.assertEqual(choice.select(buffer(.5, .1), 2, 48000), 1)
        self.assertEqual(choice.select(buffer(.1, .1), 2, 48000), 1)    # interruption resets
        for _ in range(9):
            choice.select(buffer(.5, .1), 2, 48000)
        self.assertEqual(choice.select(buffer(.5, .1), 2, 48000), 0)    # 1.0 s sustained
        self.assertEqual(choice.select(buffer(.1, 0, 3), 1, 48000), 0)

    def test_native_converter_supplies_once_and_selects_non_silent_channel(self):
        fmt = SimpleNamespace(sampleRate=lambda: 48000, channelCount=lambda: 2, isEqual_=lambda _: True)
        source = SimpleNamespace(format=lambda: fmt, frameLength=lambda: 3, floatChannelData=lambda: [[0]*3, [1]*3])
        av = Mock(AVAudioConverterInputStatus_HaveData=0, AVAudioConverterInputStatus_NoDataNow=1,
                  AVAudioConverterOutputStatus_Error=3)
        converter = av.AVAudioConverter.alloc().initFromFormat_toFormat_.return_value
        converter.inputFormat.return_value = fmt
        def convert(output, error, supply):
            self.assertEqual(supply(0, None), (source, 0))
            self.assertEqual(supply(0, None), (None, 1))
            output.frameLength.return_value = 1
            output.floatChannelData.return_value = [[.5]]
            return 0, None
        converter.convertToBuffer_error_withInputFromBlock_.side_effect = convert
        with patch.dict("sys.modules", AVFoundation=av), patch("voice_pcm.sys.platform", "darwin"):
            tap = TapConverter()
            for _ in range(2):
                self.assertEqual(tap.convert(source).tolist(), [.5])
        converter.setChannelMap_.assert_called_once_with([1])
        av.AVAudioConverter.alloc().initFromFormat_toFormat_.assert_called_once()
