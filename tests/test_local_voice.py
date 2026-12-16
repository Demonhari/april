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

    def test_wake_example_is_local_reviewed_and_expires(self):
        self.start()
        def act(name):
            uid = self.bridge._voice_snapshot()["utterance_id"]
            return self.bridge.setup_voice_wake(name, uid)
        self.assertTrue(act("check")["value"])
        request = self.factories[-1](Mock(), Mock())
        self.assertTrue(request.checking)
        request.gate.example = object()
        self.adapters[-1].result("", True)
        snapshot = self.bridge._voice_snapshot()
        self.assertTrue(snapshot["example_ready"])
        self.assertFalse(snapshot["wake_sample"])
        self.assertNotIn("wake_example", snapshot)
        self.assertTrue(act("use")["value"])
        context = self.bridge._voice_context
        self.assertIs(self.factories[-1](Mock(), Mock()).example, context["wake_example"])
        self.bridge.end_voice()
        self.assertNotIn("wake_example", context)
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
        self.request.example=pattern
        self.assertEqual(self.request._command(a,None),"Hey April")
        self.decode.assert_not_called()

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
