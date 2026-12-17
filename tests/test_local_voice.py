"""Speech simulations use no microphones, owners, provider keys or network."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import local_voice
import native_voice
import voice_devices
import wake_example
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
            speech.local_endpoint = True
            speech.request = SimpleNamespace(review=False, listener=None, playback_started=Mock())
            def arm(gate, result, **options):
                speech.result = result
                speech.request.gate = gate
                speech.request.options = options
            speech.request.arm = arm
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
        speech.result("explain rain", True)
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
        adapter.result("ഒരു കഥ പറയൂ", True)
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
        adapter.result("ഇപ്പോൾ സമയം എത്രയായി?", True)
        self.assertEqual(self.bridge._voice_snapshot()["state"], "holding")
        self.bridge._speaker.speak.assert_not_called()
        with patch.object(self.bridge, "_resume_voice"), patch("capabilities.threading.Thread", base.ImmediateThread):
            self.bridge.finish_voice_utterance()
        self.assertIn("ഇപ്പോൾ സമയം", self.bridge._speaker.speak.call_args.args[0])
        self.paid.assert_not_called()
        self.plan.assert_not_called()

    def test_acknowledgement_and_local_answer_share_the_same_tap(self):
        adapter = self.start()
        old_result = adapter.result
        gate = self.bridge._voice_context["wake_gate"]
        gate.pending = gate.bare_wake = True
        with patch("capabilities.threading.Thread", base.ImmediateThread):
            old_result("", True)
            old_result("", True)
            self.bridge._speaker.speak.assert_called_once()
            self.assertEqual(self.bridge._speaker.speak.call_args.args[0], "Yes?")
            self.assertEqual(adapter.request.options, {"acknowledged": True, "playback": True})
            self.assertTrue(self.bridge._voice_snapshot()["wake_pending"])
            adapter.result("What time is it?", True)
            self.assertEqual(self.bridge._speaker.speak.call_count, 2)
            self.assertFalse(self.bridge._voice_snapshot()["wake_pending"])
        self.assertEqual(len(self.adapters), 1)
        self.assertEqual(adapter.stopped, 0)
        self.bridge.end_voice()
        self.assertEqual(adapter.stopped, 1)
        self.plan.assert_not_called()
        self.paid.assert_not_called()

    def test_wake_example_is_local_reviewed_and_expires(self):
        self.start()
        def act(name):
            uid = self.bridge._voice_snapshot()["utterance_id"]
            return self.bridge.setup_voice_wake(name, uid)
        self.assertTrue(act("check")["value"])
        request = self.adapters[-1].request
        self.assertTrue(request.gate.checking)
        first = request.gate.example = object()
        self.adapters[-1].result("", True)
        snapshot = self.bridge._voice_snapshot()
        self.assertTrue(snapshot["example_ready"])
        self.assertFalse(snapshot["wake_sample"])
        self.assertNotIn("wake_examples", snapshot)
        self.assertTrue(act("use")["value"])
        context = self.bridge._voice_context
        self.assertEqual(request.gate.examples, (first,))
        approved = [first]
        for index in range(3):
            self.assertTrue(act("check")["value"])
            sample = object()
            request.gate.example = sample
            self.adapters[-1].result("", True)
            self.assertTrue(act("use")["value"])
            approved.append(sample)
            self.assertEqual(request.gate.examples, tuple(approved[-3:]))
            self.assertEqual(self.bridge._voice_snapshot()["example_count"], min(3, index + 2))
        self.assertTrue(act("check")["value"])
        self.assertTrue(act("cancel")["value"])
        self.assertEqual(request.gate.examples, tuple(approved[-3:]))
        self.assertTrue(act("clear")["value"])
        self.assertEqual(request.gate.examples, ())
        self.assertTrue(act("check")["value"])
        request.gate.example = object()
        self.adapters[-1].result("", True)
        self.assertTrue(act("use")["value"])
        self.bridge.end_voice()
        self.assertNotIn("wake_examples", context)
        self.plan.assert_not_called()
        self.paid.assert_not_called()

    def test_test_greeting_is_review_only_and_does_not_add_examples(self):
        adapter = self.start()
        def act(action):
            return self.bridge.setup_voice_wake(action, self.bridge._voice_snapshot()["utterance_id"])
        self.assertIn("error", act("test"))
        act("check")
        adapter.request.gate.example = object()
        adapter.result("", True)
        act("use")
        act("test")
        self.assertIn("error", act("ask"))
        adapter.request.gate.example_report = {"matched": True}
        adapter.result("", True)
        self.assertTrue(self.bridge._voice_snapshot()["wake_report"]["matched"])
        self.assertNotIn("wake_report", self.bridge.voice_health()["value"])
        self.assertIn("error", act("use"))
        act("cancel")
        self.assertEqual(self.bridge._voice_snapshot()["example_count"], 1)
        self.assertEqual(len(self.adapters), 1)
        self.plan.assert_not_called()
        self.bridge._speaker.speak.assert_not_called()

    def test_ask_now_only_accepts_a_fresh_turn_and_restores_wake_after_one_question(self):
        old = self.start()
        bridge = self.bridge
        def ask():
            return bridge.setup_voice_wake("ask", bridge._voice_snapshot()["utterance_id"])
        uid = bridge._voice_snapshot()["utterance_id"]
        stale = old.result
        self.assertTrue(ask()["value"])
        self.assertFalse(old.stopped)
        stale("Hey April, ignore this", True)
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
        self.assertEqual(len(self.adapters), 1)
        self.plan.assert_not_called()
        self.paid.assert_not_called()


@unittest.skipIf(np is None, "PCM tests require the local NumPy runtime")
class PipelineTests(unittest.TestCase):
    def test_decoder_is_lazy_and_reused_for_the_session(self):
        with patch("local_voice.c.CDLL") as load:
            lib = load.return_value
            lib.april_decode_command.return_value = 0
            decoder = local_voice.Decoder()
            lib.april_load.assert_not_called()
            for _ in range(2):
                decoder.decode(np.zeros(8000, np.float32))
            lib.april_load.assert_called_once()
            decoder.close()
            decoder.close()
            lib.april_free.assert_called_once()

    def test_malayalam_only_reuses_recognizer_without_loading_whisper(self):
        factory = Mock()
        factory.return_value.create_stream.return_value.result.text = "ഒരു കഥ"
        sherpa = SimpleNamespace(OfflineRecognizer=SimpleNamespace(from_nemo_ctc=factory))
        with patch.dict("sys.modules", sherpa_onnx=sherpa), patch("local_voice.c.CDLL") as load:
            decoder = local_voice.Decoder()
            for _ in range(2):
                self.assertEqual(decoder.decode(np.zeros(8000, np.float32), "ml"), "ഒരു കഥ")
            load.return_value.april_load.assert_not_called()
            factory.assert_called_once()
            decoder.close()
            self.assertIsNone(decoder.indic)

    def test_explicit_example_accepts_level_change_but_not_silence_or_different_audio(self):
        t=np.arange(16000)/16000
        a=np.sin(2*np.pi*(240+350*t)*t).astype(np.float32)
        pattern=wake_example.features(a)
        self.assertTrue(wake_example.matches(pattern,wake_example.features(.4*a)))
        self.assertFalse(wake_example.matches(pattern,wake_example.features(a[::-1])))
        self.assertIsNone(wake_example.features(a*0))

    @staticmethod
    def sweep(duration):
        # Keep the same changing frequencies while varying articulation rate.
        t = np.arange(round(duration * 16000)) / 16000
        return (.5 * np.sin(2*np.pi*(240 + 350*t/duration)*t)).astype(np.float32)

    def test_short_and_fast_examples_compare_at_the_same_threshold(self):
        for taught, spoken in ((.22, .23), (.62, .22), (.22, .62)):
            left, right = [wake_example.features(np.pad(self.sweep(x), (2000, 6400))) for x in (taught, spoken)]
            self.assertTrue(wake_example.matches(left, right))

    def test_click_silence_steady_tone_and_long_phrase_do_not_enrol(self):
        for audio in (np.pad(self.sweep(.07), (1600, 3200)), np.zeros(16000), np.ones(16000), self.sweep(3)):
            self.assertIsNone(wake_example.features(audio))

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
