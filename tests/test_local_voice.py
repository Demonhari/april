"""Speech simulations use no microphones, owners, provider keys or network."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import local_voice
import native_voice
import voice_devices
import wake_example
from native_duplex import VoiceTextGate
from speech import Speaker, _MacVoice
from speech_language import select_installed_voice
from tests import test_capability_integration as base
from tests.test_native_voice import FakeSpeech
from tests.test_ui_workspace import BrowserHarness

try:
    import numpy as np
except ImportError:
    np = None


class LocalBridgeTests(unittest.TestCase):
    setUp = base.CapabilityIntegrationTests.setUp
    tearDown = base.CapabilityIntegrationTests.tearDown

    def start(self, **opts):
        self.enterContext(patch.object(local_voice, "available", return_value=True))
        self.adapters = []
        self.factories = []
        def adapter(**kwargs):
            self.factories.append(kwargs["local_factory"])
            speech = FakeSpeech()
            self.adapters.append(speech)
            return speech
        self.enterContext(patch.object(native_voice, "_AppleSpeech", side_effect=adapter))
        self.enterContext(patch.object(native_voice.VoiceSession, "_watch", return_value=None))
        self.paid = self.enterContext(patch.object(self.bridge, "start_realtime_voice"))
        self.plan = self.enterContext(patch.object(self.bridge, "_start", return_value={"value": True}))
        self.bridge._project_keys = Mock()
        result = self.bridge.start_voice(self.chat, "model", {"images": True, "extensions": ["example"],
                    "auto_continue": True, "mode":"work"}, engine="local", wake=True, **opts)
        self.assertEqual(result, {"value":True})
        return self.adapters[-1]

    def test_plan_text_only_and_stale_results(self):
        speech = self.start()
        self.assertTrue(self.bridge.voice_health()["value"]["local_auto"])
        self.assertIn("no connected tools", self.bridge._window.create_confirmation_dialog.call_args.args[1])
        speech.result("Hey April, explain rain", True)
        self.plan.assert_called_once_with(self.chat, "explain rain", "model",
                                        {"mode":"chat", "effort":"auto", "speak":True}, _turn_materials=((), None))
        self.bridge.end_voice()
        speech.result("Hey April, replay", True)
        self.assertEqual(self.plan.call_count, 1)
        self.paid.assert_not_called()
        self.bridge._project_keys.get.assert_not_called()

    def test_missing_models_and_unknown_route_cannot_fall_back(self):
        with patch.object(local_voice, "available", return_value=False), patch.object(self.bridge, "_start") as start:
            for engine in ("local", "cloud", "realtime", None):
                self.assertIn("error", self.bridge.start_voice(self.chat, "model", {}, engine=engine))
            start.assert_not_called()
            self.assertIsNone(self.bridge._voice_context)

    def test_uncertain_language_requires_a_manual_send(self):
        adapter = self.start()
        adapter.request = SimpleNamespace(review=True)
        adapter.result("Hey April, ഒരു കഥ പറയൂ", True)
        snapshot = self.bridge._voice_snapshot()
        self.assertEqual(snapshot["state"], "holding")
        self.assertEqual(snapshot["endpoint_reason"], "language_review")
        self.plan.assert_not_called()
        self.bridge.finish_voice_utterance()
        self.plan.assert_called_once()
        self.assertEqual(self.plan.call_args.args[1], "ഒരു കഥ പറയൂ")
        self.paid.assert_not_called()

    def test_local_malayalam_time_and_manual_review(self):
        adapter = self.start(endpointing="manual")
        adapter.result("Hey April, ഇപ്പോൾ സമയം എത്രയായി?", True)
        self.assertEqual(self.bridge._voice_snapshot()["state"], "holding")
        self.bridge._speaker.speak.assert_not_called()
        with patch.object(self.bridge, "_resume_voice"), patch("capabilities.threading.Thread", base.ImmediateThread):
            self.bridge.finish_voice_utterance()
        self.assertIn("ഇപ്പോൾ സമയം", self.bridge._speaker.speak.call_args.args[0])
        self.paid.assert_not_called()
        self.plan.assert_not_called()

    @unittest.skipIf(np is None, "PCM simulation requires NumPy")
    def test_taught_fast_greeting_is_acknowledged_then_rearms_without_a_model_call(self):
        self.start()
        def act(name):
            uid = self.bridge._voice_snapshot()["utterance_id"]
            self.assertTrue(self.bridge.setup_voice_wake(name, uid)["value"])

        def say(seconds):
            errors = []
            request = self.factories[-1](self.adapters[-1].result, errors.append)
            audio = np.pad(PipelineTests.sweep(seconds), (2453, 32000))
            for offset in range(0, len(audio), 1600):
                request.queue.put_nowait((audio[offset:offset + 1600], 16000))
            request._run()
            self.assertFalse(errors)

        with patch("local_voice.WakeDetector") as detector, patch("local_voice.transcribe") as decoder:
            detector.return_value.accept.return_value = None
            act("check")
            say(.23)
            self.assertEqual(self.bridge._voice_snapshot()["example_status"], "ready")
            self.bridge._speaker.speak.assert_not_called()
            act("use")
            with patch("capabilities.threading.Thread", base.ImmediateThread):
                say(.20)
            self.assertEqual(self.bridge._speaker.speak.call_args.args[0], "Yes?")
            self.assertTrue(self.bridge._voice_snapshot()["wake_pending"])
            decoder.assert_not_called()
        self.plan.assert_not_called()
        self.paid.assert_not_called()

    def test_wake_example_is_local_reviewed_and_expires(self):
        self.start()
        def act(name):
            uid = self.bridge._voice_snapshot()["utterance_id"]
            return self.bridge.setup_voice_wake(name, uid)
        self.assertTrue(act("check")["value"])
        request = self.factories[-1](Mock(), Mock())
        self.assertTrue(request.checking)
        first = request.gate.example = object()
        self.adapters[-1].result("", True)
        snapshot = self.bridge._voice_snapshot()
        self.assertTrue(snapshot["example_ready"])
        self.assertFalse(snapshot["wake_sample"])
        self.assertNotIn("wake_examples", snapshot)
        self.assertTrue(act("use")["value"])
        context = self.bridge._voice_context
        self.assertEqual(self.factories[-1](Mock(), Mock()).examples, (first,))
        approved = [first]
        for index in range(3):
            self.assertTrue(act("check")["value"])
            sample = object()
            self.factories[-1](Mock(), Mock()).gate.example = sample
            self.adapters[-1].result("", True)
            self.assertTrue(act("use")["value"])
            approved.append(sample)
            self.assertEqual(self.factories[-1](Mock(), Mock()).examples, tuple(approved[-3:]))
            self.assertEqual(self.bridge._voice_snapshot()["example_count"], min(3, index + 2))
        self.assertTrue(act("check")["value"])
        self.assertTrue(act("cancel")["value"])
        self.assertEqual(self.factories[-1](Mock(), Mock()).examples, tuple(approved[-3:]))
        self.assertTrue(act("clear")["value"])
        self.assertEqual(self.factories[-1](Mock(), Mock()).examples, ())
        self.assertTrue(act("check")["value"])
        self.factories[-1](Mock(), Mock()).gate.example = object()
        self.adapters[-1].result("", True)
        self.assertTrue(act("use")["value"])
        self.bridge.end_voice()
        self.assertNotIn("wake_examples", context)
        self.plan.assert_not_called()
        self.paid.assert_not_called()

    @unittest.skipIf(np is None, "PCM tests require the local NumPy runtime")
    def test_greeting_test_cannot_wake_send_or_train_and_explains_a_live_miss(self):
        self.start()
        snapshot = self.bridge._voice_snapshot
        def act(name):
            return self.bridge.setup_voice_wake(name, snapshot()["utterance_id"])

        def play(clip):
            request = self.factories[-1](self.adapters[-1].result, self.fail)
            audio = np.pad(clip, (4000, 32000))
            for i in range(0, len(audio), 1600):
                request.queue.put_nowait((audio[i:i+1600], 16000))
            request._listen()

        clip = PipelineTests.sweep(.3)
        self.assertIn("error", act("test"))
        with patch("local_voice.transcribe", return_value="") as decode, patch("local_voice.WakeDetector") as kws:
            self.assertTrue(act("check")["value"])
            play(clip)
            self.assertTrue(act("use")["value"])
            self.assertTrue(act("test")["value"])
            self.assertTrue(snapshot()["wake_testing"])
            self.assertIn("error", act("ask"))
            play(clip)
            report = snapshot()["wake_report"]
            self.assertTrue(report["matched"])
            self.assertLess(report["distance"], report["limit"])
            self.assertAlmostEqual(report["duration_ms"], 300, delta=20)  # 20 ms frames
            self.assertNotIn("wake_report", self.bridge.voice_health()["value"])
            self.assertFalse(snapshot()["example_ready"])
            self.assertIn("error", act("use"))
            self.assertTrue(act("test")["value"])
            play(clip[::-1])
            miss = snapshot()["wake_report"]
            self.assertFalse(miss["matched"])
            self.assertTrue(act("cancel")["value"])
            self.assertNotIn("wake_report", snapshot())
            self.assertEqual(snapshot()["example_count"], 1)
            decode.assert_not_called()
            kws.assert_not_called()
            kws.return_value.accept.return_value = None
            play(clip[::-1])
            self.assertEqual(snapshot()["wake_notice"], "unmatched")
            self.assertEqual(snapshot()["wake_report"], miss)
            self.assertFalse(snapshot()["wake_pending"])
        self.bridge._speaker.speak.assert_not_called()
        self.plan.assert_not_called()
        self.paid.assert_not_called()

    def test_ask_now_only_accepts_a_fresh_turn_and_restores_wake_after_one_question(self):
        old = self.start()
        bridge = self.bridge
        def ask():
            return bridge.setup_voice_wake("ask", bridge._voice_snapshot()["utterance_id"])
        uid = bridge._voice_snapshot()["utterance_id"]
        self.assertTrue(ask()["value"])
        self.assertTrue(old.stopped)
        old.result("Hey April, ignore this", True)
        self.assertTrue(bridge._voice_snapshot()["wake_pending"])
        self.assertIn("error", ask())
        with patch("capabilities.threading.Thread", base.ImmediateThread):
            self.adapters[-1].result("What time is it?", True)
        bridge._speaker.speak.assert_called_once()
        self.assertFalse(bridge._voice_snapshot()["wake_pending"])
        self.assertIn("error", bridge.setup_voice_wake("ask", uid))
        self.assertTrue(ask()["value"])
        self.adapters[-1].result("", True)
        self.assertFalse(bridge._voice_snapshot()["wake_pending"])
        self.adapters[-1].result("background conversation", True)
        self.plan.assert_not_called()
        self.paid.assert_not_called()


@unittest.skipIf(np is None, "PCM tests require the local NumPy runtime")
class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.final, self.errors = [], []
        self.interrupt = Mock()
        self.gate = VoiceTextGate(wake=True)
        self.request = local_voice.LocalRequest(self.gate, .4, "fixed", 5,
            lambda text, end: self.final.append((self.gate.filter(text), end)), self.errors.append, self.interrupt)
        self.detector = self.enterContext(patch("local_voice.WakeDetector")).return_value
        self.detector.accept.return_value = None
        self.decode = self.enterContext(patch("local_voice.transcribe", return_value="What time is it?"))

    def feed(self, speech):
        audio = np.concatenate((np.full(speech, .05, dtype=np.float32), np.zeros(16000, dtype=np.float32)))
        for i in range(0, len(audio), 800):
            self.request.queue.put((audio[i:i+800], 16000))
        self.request._run()
        self.assertFalse(self.errors)

    def test_apple_misheard_greeting_cannot_override_acoustic_command(self):
        self.request.english = "I am friend"
        self.detector.accept.side_effect = [None] * 15 + [9600]
        self.feed(20800)
        self.assertEqual(self.final, [("", False), ("What time is it?", True)])
        self.assertEqual(self.decode.call_args.kwargs["english"], "")
        self.assertAlmostEqual(self.decode.call_args.args[0][0], .05)
        self.interrupt.assert_called_once()

    def test_greeting_alone_never_transcribes_silence(self):
        self.detector.accept.side_effect = [None] * 15 + [9600]
        self.feed(10400)
        self.assertEqual(self.final, [("", False), ("", True)])
        self.assertTrue(self.gate.pending)
        self.decode.assert_not_called()

    def test_unmatched_room_audio_and_cancellation_do_not_submit(self):
        self.decode.return_value = "Please say Hey April later"
        self.feed(11200)
        self.assertEqual(self.final, [("",True)])
        self.assertTrue(self.gate.missed)
        self.interrupt.assert_not_called()
        self.request.cancel()
        self.request.appendAudioPCMBuffer_(None)
        self.assertTrue(self.request.queue.empty())

    def test_explicit_malayalam_uses_only_the_local_malayalam_engine(self):
        self.request.language = "ml"
        self.detector.accept.side_effect = [None] * 15 + [9600]
        self.decode.return_value = "സമയം"
        self.feed(20800)
        self.assertEqual(self.decode.call_args.kwargs["language"], "ml")
        self.assertEqual(self.final[-1], ("സമയം", True))

    def test_speech_started_in_window_survives_decoder_latency(self):
        clock=[1.]
        gate=VoiceTextGate(wake=True, clock=lambda:clock[0], pending_until=5.)
        self.request=local_voice.LocalRequest(gate, .4, "fixed", 5,
            lambda text,end:self.final.append(gate.filter(text)),self.errors.append,self.interrupt)
        def slow(*args, **kwargs):
            clock[0]=12.
            return "time"
        self.decode.side_effect=slow
        self.feed(8800)
        self.assertEqual(self.final, ["time"])
        self.detector.accept.assert_not_called()

    def test_cpu_backlog_fails_closed_instead_of_splicing_audio(self):
        self.request.overflow = True
        self.request._run()
        self.assertTrue(self.errors)
        self.assertFalse(self.final)
        self.decode.assert_not_called()

    def test_48k_mic_is_copied_and_resampled(self):
        pcm=np.linspace(-1,1,4800,dtype=np.float32)
        buffer=SimpleNamespace(frameLength=lambda:len(pcm), floatChannelData=lambda:[pcm],
                               format=lambda:SimpleNamespace(sampleRate=lambda:48000))
        data, rate = local_voice.mono(buffer)
        pcm.fill(0)
        self.assertEqual(len(local_voice.resample(data, rate)), 1600)
        self.assertAlmostEqual(data[-1], 1.)
        with self.assertRaises(ValueError):
            local_voice.resample(np.array([np.nan]), 16000)

    def test_explicit_example_accepts_level_change_but_not_silence_or_different_audio(self):
        t=np.arange(16000)/16000
        a=np.sin(2*np.pi*(240+350*t)*t).astype(np.float32)
        pattern=wake_example.features(a)
        self.assertTrue(wake_example.matches(pattern,wake_example.features(.4*a)))
        self.assertFalse(wake_example.matches(pattern,wake_example.features(a[::-1])))
        self.assertIsNone(wake_example.features(a*0))
        self.request.examples=(pattern,)
        self.play(self.request, np.pad(a, (0, 12000)))
        self.assertTrue(self.gate.pending)
        self.decode.assert_not_called()

    def play(self, request, audio, block=2048):
        for i in range(0, len(audio), block):
            request.queue.put_nowait((audio[i:i+block], 16000))
        request._run()
        self.assertFalse(self.errors)

    @staticmethod
    def sweep(duration):
        # Keep the same changing frequencies while varying articulation rate.
        t = np.arange(round(duration * 16000)) / 16000
        return (.5 * np.sin(2*np.pi*(240 + 350*t/duration)*t)).astype(np.float32)

    def test_short_enrolment_and_fast_wake_work_in_both_directions(self):
        for taught, spoken in ((.22,.23), (.62,.22), (.22,.62)):
            with self.subTest(taught=taught, spoken=spoken):
                check = VoiceTextGate(wake=True)
                record = local_voice.LocalRequest(check, 1.6, "fixed", 8, Mock(), self.errors.append,
                                                  self.interrupt, checking=True)
                self.play(record, np.pad(self.sweep(taught), (5120, 32000)))
                self.assertEqual(check.example_status, "ready")
                self.assertIsNotNone(check.example)
                gate = VoiceTextGate(wake=True)
                events = []
                listen = local_voice.LocalRequest(gate, 1.6, "fixed", 60,
                    lambda text, end: events.append((gate.filter(text),end)), self.errors.append,
                    self.interrupt, examples=(check.example,))
                listen.english = "I am friend"
                # Finish before the regular 1.6 s pause or any dictation call.
                self.play(listen, np.pad(self.sweep(spoken)*.6, (3053, 16000)))
                self.assertEqual(events, [("", True)])
                self.assertTrue(gate.bare_wake and gate.pending)
                self.assertFalse(gate.awake)
        self.decode.assert_not_called()

    def test_a_late_example_can_finish_in_the_last_partial_microphone_buffer(self):
        check = local_voice.LocalRequest(self.gate, 1.6, "fixed", 8, Mock(), self.errors.append,
                                         self.interrupt, checking=True)
        self.play(check, np.pad(self.sweep(.23), (118000, 10000)), block=3096)
        self.assertEqual(self.gate.example_status, "ready")
        self.assertIsNotNone(self.gate.example)
        self.decode.assert_not_called()

    def test_steady_headset_noise_does_not_anchor_a_greeting_to_the_start_of_listening(self):
        clip = np.pad(self.sweep(.3), (55000, 15000))
        hum = .007 * np.sin(2*np.pi*120*np.arange(len(clip)) / 16000)
        self.request.examples = (wake_example.features(self.sweep(.32)),)
        self.play(self.request, (clip + hum).astype(np.float32), block=1733)
        self.assertTrue(self.gate.pending)
        self.assertTrue(self.gate.example_report["matched"])
        self.decode.assert_not_called()

    def test_keyword_after_hum_does_not_turn_the_hum_into_a_question(self):
        clip = np.pad(self.sweep(.36), (48000, 19000))
        hum = .007 * np.sin(2*np.pi*120*np.arange(len(clip)) / 16000)
        self.detector.accept.side_effect = [None] * 35 + [52800]
        self.play(self.request, (clip + hum).astype(np.float32), block=1600)
        self.assertEqual(self.final, [("", False), ("", True)])
        self.assertTrue(self.gate.bare_wake and self.gate.pending)
        self.decode.assert_not_called()

    def test_test_and_live_use_the_same_window_under_noise(self):
        clip = np.pad(self.sweep(.32), (10000, 31000))
        audio = clip + np.random.default_rng(4).normal(0, .004, len(clip)).astype(np.float32)
        examples = (wake_example.features(clip),)
        gate = VoiceTextGate(wake=True)
        check = local_voice.LocalRequest(gate, 1.6, "fixed", 8, Mock(), self.errors.append,
                                         self.interrupt, checking=True, examples=examples)
        self.play(check, audio)
        self.request.examples = examples
        self.play(self.request, audio)
        self.assertEqual(gate.example_report, self.gate.example_report)
        self.assertFalse(gate.pending)
        self.assertTrue(self.gate.pending)
        self.decode.assert_not_called()

    def test_paused_retry_can_match_but_continuous_suffix_cannot(self):
        clip = self.sweep(.32)
        self.request.pause = 1.6
        self.request.examples = (wake_example.features(clip),)
        self.play(self.request, np.concatenate((clip[::-1], np.zeros(12500), clip, np.zeros(15000))))
        self.assertTrue(self.gate.bare_wake)
        self.decode.assert_not_called()
        gate = VoiceTextGate(wake=True)
        request = local_voice.LocalRequest(gate, .4, "fixed", 60, lambda t, end: gate.filter(t),
            self.errors.append, self.interrupt, examples=self.request.examples)
        self.play(request, np.concatenate((self.sweep(2.7), clip, np.zeros(16000))))
        self.assertFalse(gate.pending or gate.awake)
        self.assertEqual(gate.example_report["status"], "long")

    def test_noise_only_does_not_train_a_pattern_or_submit_a_question(self):
        request = local_voice.LocalRequest(self.gate, 1.6, "fixed", 8, Mock(), self.errors.append,
            self.interrupt, checking=True)
        self.play(request, np.random.default_rng(5).normal(0, .006, 128000).astype(np.float32))
        self.assertIsNone(self.gate.example)
        self.assertEqual(self.gate.example_status, "quiet")
        self.decode.assert_not_called()

    def test_click_silence_steady_tone_and_long_phrase_do_not_enrol(self):
        for audio in (np.pad(self.sweep(.07), (1600, 3200)), np.zeros(16000), np.ones(16000), self.sweep(3)):
            self.assertIsNone(wake_example.features(audio))

    def test_joined_heyapril_only_matches_an_exact_name_at_the_start(self):
        self.decode.return_value = ""
        for words, expected in (("HeyApril",True), ("HeyApril, time",True),
                                ("HeyApple",False), ("HeyAprils",False), ("ask HeyApril later", False)):
            self.request.english = words
            self.assertEqual(bool(self.request._command(self.sweep(.32), None)), expected)

    def test_cancel_during_decode_prevents_results(self):
        self.detector.accept.side_effect = [None] * 15 + [9600]
        self.decode.side_effect = lambda *a, **kw: self.request.cancel() or "late"
        self.feed(19800)
        self.assertEqual(self.final,[("",False)])

    def test_enrolled_greeting_rejects_a_similar_but_changed_ending(self):
        # Normalized cepstral vectors. The first half matches exactly, the
        # ending has cosine similarity 0.6 and must not arm the next turn.
        reference = np.eye(36)
        candidate = reference.copy()
        candidate[18:] = .6 * reference[18:] + .8 * reference[:18]
        self.assertFalse(wake_example.matches(reference, candidate))
        self.assertTrue(wake_example.matches(reference, np.insert(reference, 9, reference[9], axis=0)))


class PlaybackAndRouteTests(unittest.TestCase):
    def test_pitch_quality_and_explicit_choice(self):
        voices=[{"id":"a","locale":"en-US","quality":3},{"id":"b","locale":"en-GB","female":True,"quality":2}]
        self.assertEqual(select_installed_voice(voices,"en")["voice"],"b")
        self.assertEqual(select_installed_voice(voices,"en","a")["voice"],"a")
        speaker=Speaker()
        for invalid in (True, 1.6, -1, float("nan")):
            with self.assertRaises(ValueError):
                speaker.configure(pitch=invalid)
        audio=Mock()
        backend=_MacVoice(audio)
        self.assertTrue(backend.play("hello","b",speaker.configure(pitch=1.1)))
        audio.AVSpeechUtterance.speechUtteranceWithString_.return_value.setPitchMultiplier_.assert_called_once_with(1.1)
        backend.stopSpeaking()
        backend.synth.stopSpeakingAtBoundary_.assert_called_once()

    def test_route_changes_require_current_choices_and_explicit_authorization(self):
        with patch("voice_devices.Sound") as sound:
            route=sound.return_value
            route.devices.return_value=[(77,{"name":"Headphones","token":"token","selected":False})]
            with self.assertRaises(ValueError):
                voice_devices.choose("input","stale",Mock())
            voice_devices.choose("output","token",Mock(return_value=False))
            route.select.assert_not_called()
            approval=Mock(return_value=True)
            voice_devices.choose("output","token",approval)
            self.assertIn("all apps",approval.call_args.args[1])
            route.select.assert_called_once()


class LocalVoiceBrowserTests(BrowserHarness):
    EXTRA_MOCK = "uiState.capabilities.local_voice_available=true;"

    def test_example_count_review_guidance_and_session_reset(self):
        page=self.page
        page.locator("#voice-open").click()
        def show(**changes):
            page.evaluate("v=>{Object.assign(uiState.capabilities.voice,v);return refreshState()}",changes)
        show(active=True, wake=True, local_auto=True, mode="turn", state="listening",
             utterance_id="second",example_count=1,example_limit=3,wake_tuned=True)
        self.assertEqual(page.locator("#voice-wake-check").text_content(),"Teach another pace")
        self.assertIn("1 example",page.locator("#voice-status").text_content())
        self.assertTrue(page.locator("#voice-wake-ask").is_visible())
        page.locator("#voice-wake-test").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='setup_voice_wake'&&c.args[0]==='test'&&c.args[1]==='second')&&!localBusy")
        show(state="wake_review", wake_check="review",wake_testing=True,
             wake_report={"matched":False, "duration_ms":400, "distance":.14, "limit":.085})
        self.assertIn("No example matched",page.locator("#voice-transcript").text_content())
        self.assertFalse(page.locator("#voice-wake-ask").is_visible())
        self.assertFalse(page.locator("#voice-wake-use").is_visible())
        self.assertEqual(page.locator("#voice-wake-cancel").text_content(), "Done")
        show(wake_testing=False,wake_report=None)
        show(state="wake_review", wake_check="review",example_ready=False,example_status="short")
        self.assertIn("part of the greeting",page.locator("#voice-transcript").text_content())
        self.assertFalse(page.locator("#voice-wake-use").is_visible())
        show(example_count=3,example_ready=True,example_status="ready")
        self.assertIn("oldest",page.locator("#voice-transcript").text_content())
        self.assertTrue(page.locator("#voice-wake-use").is_visible())
        show(state="listening",wake_check=None,example_count=0,wake_tuned=False)
        self.assertIn("Teach my",page.locator("#voice-wake-check").text_content())
        self.assertFalse(page.locator("#voice-wake-test").is_visible())
        page.locator("#voice-wake-ask").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='setup_voice_wake'&&c.args[0]==='ask')&&!localBusy")

    def test_local_default_and_no_activation_on_open(self):
        page=self.page
        page.locator("#voice-open").click()
        self.assertEqual(page.locator("#voice-local-engine").input_value(),"local")
        self.assertTrue(page.locator("#voice-wake-session").is_checked())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='start_voice')"))
        page.locator("#voice-start").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='start_voice')")
        args=page.evaluate("uiCalls.find(c=>c.name==='start_voice').args")
        self.assertEqual(args[5:],[True,"fixed","local"])
        self.assertEqual(set(args[2]),{"effort"})
