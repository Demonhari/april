"""Exercise wake listening through the bridge with no microphone, profile or API."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import patch

import native_voice
from native_duplex import VoiceTextGate
from voice_wake import wake_transcription
from tests import test_capability_integration as base
from tests.test_native_voice import FakeSpeech
from tests.test_ui_workspace import BrowserHarness


class WakeConversationTests(unittest.TestCase):
    setUp = base.CapabilityIntegrationTests.setUp
    tearDown = base.CapabilityIntegrationTests.tearDown

    def start(self, endpointing="fixed"):
        self.adapters = []
        self.rearmed = threading.Event()
        self.now = 10.
        bridge = self.bridge

        def adapter(**kwargs):
            self.assertTrue(kwargs["wake"])
            speech = FakeSpeech()
            self.adapters.append(speech)
            return speech

        def session(**kwargs):
            kwargs["wake_gate"].clock = lambda: self.now
            return native_voice.VoiceSession(**kwargs, clock=lambda: self.now)

        self.enterContext(patch.object(native_voice, "sys", SimpleNamespace(platform="darwin")))
        self.enterContext(patch.object(native_voice, "_AppleSpeech", side_effect=adapter))
        self.enterContext(patch.object(native_voice.VoiceSession, "_watch", return_value=None))
        self.enterContext(patch("capabilities.VoiceSession", side_effect=session))
        self.network = self.enterContext(patch.object(bridge, "_start"))
        original_resume = bridge._resume_voice

        def on_resume(generation):
            original_resume(generation)
            self.rearmed.set()

        self.enterContext(patch.object(bridge, "_resume_voice", on_resume))
        self.assertEqual(bridge.start_voice(self.chat, "model", {}, wake=True,
                                            endpointing=endpointing), {"value": True})
        return self.adapters[-1]

    def test_greeting_alone_acknowledged_once_then_followup_uses_local_clock(self):
        adapter = self.start()
        bridge = self.bridge
        adapter.result("Hey, April", False)
        health = bridge.voice_health()["value"]
        self.assertTrue(health["wake_pending"])
        self.assertEqual(health["text"], "")
        adapter.result("Hey April.", True)
        self.assertTrue(self.rearmed.wait(3))
        bridge._speaker.speak.assert_called_once()
        self.assertEqual(bridge._speaker.speak.call_args.args[0], "Yes?")
        self.assertTrue(adapter.stopped)
        self.assertTrue(bridge._voice_snapshot()["wake_pending"])
        self.assertEqual(len(self.adapters), 2)
        adapter.result("Hey April, stale speech", True)
        self.rearmed.clear()
        self.now += 2
        self.adapters[-1].result("What time is it?", True)
        self.assertTrue(self.rearmed.wait(3))
        self.assertRegex(bridge._speaker.speak.call_args.args[0], r"^\d\d:\d\d")
        self.assertFalse(bridge._voice_snapshot()["wake_pending"])
        self.adapters[-1].result("Room speech", True)
        self.adapters[-1].result("Hey April, end voice.", True)
        self.assertIsNone(bridge._voice_context)
        self.assertEqual(bridge._speaker.speak.call_count, 2)
        self.network.assert_not_called()

    def test_continuous_question_does_not_speak_over_the_command(self):
        adapter = self.start()
        adapter.result("Hey", False)
        adapter.result("Hey April", False)
        adapter.result("Hey April, what's on", False)
        self.assertEqual(self.bridge._voice_snapshot()["text"], "what's on")
        adapter.result("Hey April, what’s on my agenda?", True)
        self.assertTrue(self.rearmed.wait(3))
        self.bridge._speaker.speak.assert_called_once()
        self.assertNotEqual(self.bridge._speaker.speak.call_args.args[0], "Yes?")
        self.network.assert_not_called()

    def test_final_greeting_retracts_a_partial_instead_of_submitting_it(self):
        adapter = self.start()
        adapter.result("Hey April hey", False)
        adapter.result("Hey April, hey April.", True)
        self.assertTrue(self.rearmed.wait(3))
        self.assertEqual(self.bridge._speaker.speak.call_args.args[0], "Yes?")
        self.network.assert_not_called()

    def test_microphone_activity_without_partials_requests_the_final_words(self):
        adapter = self.start()
        voice = self.bridge._voice
        health = {"last_audio_ms": 5, "last_signal_ms": None}
        adapter.input_health = lambda: health
        for age, signal in ((3.0, None), (4.0, 20), (4.5, 520)):
            self.now = 10 + age
            health["last_signal_ms"] = signal
            voice._tick(voice._generation)
            self.assertEqual(adapter.finished, 0)
        self.now += 2
        health.update(last_signal_ms=2520, last_audio_ms=2400)
        voice._tick(voice._generation)
        self.assertEqual(adapter.finished, 0, "A stalled tap is not a pause.")
        health["last_audio_ms"] = 5
        voice._tick(voice._generation)
        self.assertEqual(adapter.finished, 1)
        self.assertEqual(voice.status()["endpoint_reason"], "audio_pause")
        self.bridge._speaker.speak.assert_not_called()
        adapter.result("Hey! April, what time is it?", True)
        self.assertTrue(self.rearmed.wait(3))
        self.assertRegex(self.bridge._speaker.speak.call_args.args[0], r"^\d\d:\d\d")
        self.network.assert_not_called()

    def test_signal_never_wakes_and_misses_are_visible_across_listener_restarts(self):
        adapter = self.start()
        voice = self.bridge._voice
        adapter.input_health = lambda: {"last_audio_ms": 10, "last_signal_ms": 2500}
        self.now += 3
        voice._tick(voice._generation)
        self.now += 2
        voice._tick(voice._generation)
        self.assertEqual(self.bridge._voice_snapshot()["wake_notice"], "no_words")
        self.assertFalse(self.bridge._voice_snapshot()["wake_pending"])
        self.assertEqual(len(self.adapters), 2)
        adapter.result("Hey April, stale command", True)
        with patch("capabilities.event") as log:
            self.adapters[-1].result("Private conversation with a friend", True)
            self.assertNotIn("Private conversation", str(log.call_args_list))
        current = self.bridge.voice_health()["value"]
        self.assertEqual(current["wake_notice"], "unmatched")
        self.assertNotIn("Private conversation", str(current))
        self.bridge._speaker.speak.assert_not_called()
        self.adapters[-1].result("Hey April", True)
        self.assertTrue(self.rearmed.wait(3))
        self.assertNotIn("wake_notice", self.bridge._voice_snapshot())
        self.network.assert_not_called()

    def test_continuous_noise_and_empty_partials_never_become_a_command(self):
        adapter = self.start()
        voice = self.bridge._voice
        adapter.input_health = lambda: {"last_audio_ms": 10, "last_signal_ms": 10}
        for _ in range(13):
            self.now += 1
            adapter.result("", False)
            voice._tick(voice._generation)
        self.assertEqual(adapter.finished, 1)
        self.assertEqual(voice.status()["endpoint_reason"], "audio_without_words")
        adapter.result("", True)
        self.assertEqual(self.bridge._voice_snapshot()["wake_notice"], "no_words")
        self.assertEqual(len(self.adapters), 2)
        self.assertFalse(self.bridge._voice_snapshot()["wake_pending"])
        self.bridge._speaker.speak.assert_not_called()
        self.network.assert_not_called()

    def test_silent_finalization_restarts_but_native_faults_end_the_session(self):
        adapter = self.start()
        voice = self.bridge._voice
        adapter.input_health = lambda: {"last_audio_ms": 5, "last_signal_ms": 2100}
        self.now += 3
        voice._tick(voice._generation)
        adapter.error("No speech was detected after the pause.")
        self.assertEqual(self.bridge._voice_snapshot()["wake_notice"], "no_words")
        self.assertEqual(len(self.adapters), 2)
        self.adapters[-1].error("Device changed")
        self.assertIsNone(self.bridge._voice_context)
        self.assertEqual(self.bridge._voice_snapshot()["error"], "Device changed")
        self.network.assert_not_called()

    def test_acknowledgement_does_not_extend_the_five_second_window(self):
        adapter = self.start()
        adapter.result("Hey April", False)
        self.now += 2
        adapter.result("Hey April.", True)
        self.assertTrue(self.rearmed.wait(3))
        self.now += 3.1
        self.adapters[-1].result("Unaddressed speech", True)
        self.assertFalse(self.bridge._voice_snapshot()["wake_pending"])
        self.network.assert_not_called()

    def test_expired_wake_and_late_partial_cannot_submit_room_speech(self):
        adapter = self.start()
        adapter.result("Hey April", False)
        self.now += 4
        adapter.result("Hey, April!", False)
        self.now += 1.1
        voice = self.bridge._voice
        adapter.result("Hey April unrelated room speech", False)
        self.assertFalse(voice._tick(voice._generation))
        self.assertFalse(self.bridge._voice_snapshot()["wake_pending"])
        adapter.result("Hey April unrelated room speech", True)
        self.adapters[-1].result("Other conversation", True)
        self.network.assert_not_called()
        self.bridge._speaker.speak.assert_not_called()

    def test_filtered_partial_rotates_without_waiting_for_one_minute_or_holding_empty_text(self):
        adapter = self.start("manual")
        adapter.result("Unrelated ambient speech", False)
        voice = self.bridge._voice
        self.now += 2
        voice._tick(voice._generation)
        self.assertEqual(adapter.finished, 1)
        self.now += 2
        voice._tick(voice._generation)
        self.assertEqual(len(self.adapters), 2)
        self.adapters[-1].result("Hey April, what time is it?", True)
        self.assertEqual(self.bridge._voice_snapshot()["state"], "holding")
        self.assertEqual(self.bridge._voice_snapshot()["text"], "what time is it?")
        self.network.assert_not_called()
        self.bridge._speaker.speak.assert_not_called()

    def test_command_arriving_at_empty_wake_timeout_still_needs_manual_send(self):
        adapter = self.start("manual")
        voice = self.bridge._voice
        adapter.result("Hey April", False)
        self.now += 2
        voice._tick(voice._generation)
        self.assertEqual(voice.status()["state"], "finalizing")
        complete = voice._complete
        def late_partial(*args, **kwargs):
            adapter.result("Hey April, a late command", False)
            complete(*args, **kwargs)
        self.now += 2
        with patch.object(voice, "_complete", late_partial):
            voice._tick(voice._generation)
        self.assertEqual(voice.status()["state"], "holding")
        self.assertEqual(voice.status()["text"], "a late command")
        self.network.assert_not_called()

    def test_voice_and_reminder_reviews_do_not_block_state_or_survive_revocation(self):
        bridge = self.bridge
        for action in ("voice", "reminder"):
            with self.subTest(action=action), ThreadPoolExecutor(2) as pool:
                waiting, release = threading.Event(), threading.Event()
                def review(*args):
                    waiting.set()
                    return release.wait(6)
                bridge._window.create_confirmation_dialog.side_effect = review
                if action == "voice":
                    pending = pool.submit(bridge.start_voice, self.chat, "model", {}, "en-US", "turn", True)
                else:
                    pending = pool.submit(bridge.send, self.chat, "Remind me in 5 minutes to drink water",
                                          "model", {"intelligence": "local"})
                try:
                    self.assertTrue(waiting.wait(2))
                    state = pool.submit(bridge.state, self.chat).result(timeout=3)
                    self.assertTrue(state["connected"])
                    self.assertFalse(state["capabilities"]["voice"]["active"])
                    if action == "voice":
                        bridge.end_voice()
                    else:
                        bridge._project_keys.clear()
                finally:
                    release.set()
                self.assertIn("error", pending.result(timeout=2))
                self.assertIsNone(bridge._voice_context)
                self.assertEqual(bridge.store.reminders("owner"), [])

    def wake_action(self, action):
        ident = self.bridge._voice_snapshot()["utterance_id"]
        self.assertEqual(self.bridge.setup_voice_wake(action, ident), {"value": True})
        return self.adapters[-1]

    def test_owner_can_check_then_approve_a_misheard_greeting_for_one_session(self):
        old = self.start()
        test = self.wake_action("check")
        old.result("Hey April, stale speech", True)
        self.assertEqual(self.bridge._voice_snapshot()["wake_check"], "recording")
        test.result("Hey Apple", False)
        self.assertNotIn("Apple", str(self.bridge._voice_snapshot()))
        with patch("capabilities.event") as log:
            test.result("Hey Apple.", True)
            self.assertNotIn("Apple", str(log.call_args_list))
        review = self.bridge._voice_snapshot()
        self.assertEqual(review["wake_sample"], "Hey Apple")
        self.assertEqual(review["state"], "wake_review")
        self.assertNotIn("Apple", str(self.bridge.voice_health()))
        self.assertTrue(test.stopped)
        self.bridge._speaker.speak.assert_not_called()
        listening = self.wake_action("use")
        self.assertNotIn("Apple", str(self.bridge._voice_snapshot()))
        self.assertIn("error", self.bridge.setup_voice_wake("use", review["utterance_id"]))
        listening.result("hey, apple!", False)
        self.assertFalse(self.bridge._voice_snapshot()["wake_pending"])
        listening.result("hey, apple!", True)
        self.assertTrue(self.rearmed.wait(3))
        self.bridge._speaker.speak.assert_called_once()
        self.assertEqual(self.bridge._speaker.speak.call_args.args[0], "Yes?")
        self.rearmed.clear()
        self.adapters[-1].result("what time is it?", True)
        self.assertTrue(self.rearmed.wait(3))
        self.assertRegex(self.bridge._speaker.speak.call_args.args[0], r"^\d\d:\d\d")
        self.assertTrue(self.bridge._voice_snapshot()["wake_tuned"])
        self.adapters[-1].result("We heard hey apple", True)
        self.adapters[-1].result("Hey apples what time is it?", True)
        self.assertEqual(self.bridge._speaker.speak.call_count, 2)
        context = self.bridge._voice_context
        self.bridge.end_voice()
        self.assertNotIn("wake_phrase", context)
        self.assertFalse(self.bridge._voice._wake_gate.phrase)
        self.bridge.start_voice(self.chat, "model", {}, wake=True)
        self.adapters[-1].result("Hey Apple", True)
        self.assertEqual(self.bridge._speaker.speak.call_count, 2)
        self.network.assert_not_called()

    def test_check_cannot_submit_commands_and_keeps_manual_review_required(self):
        self.start("manual")
        self.wake_action("check").result("Hey April what time is it", True)
        review = self.bridge._voice_snapshot()
        self.assertFalse(review["wake_sample"])
        self.assertIn("error", self.bridge.setup_voice_wake("use", review["utterance_id"]))
        self.wake_action("check").result("Hay A Pryl", True)
        self.wake_action("use").result("Hay A Pryl, what time is it?", True)
        state = self.bridge._voice_snapshot()
        self.assertEqual((state["state"], state["text"]), ("holding", "what time is it?"))
        self.assertIn("error", self.bridge.setup_voice_wake("check", state["utterance_id"]))
        self.network.assert_not_called()
        self.bridge._speaker.speak.assert_not_called()

    def test_cancel_timeout_and_late_events_never_approve_a_phrase(self):
        self.start()
        test = self.wake_action("check")
        self.now += 8.1
        self.bridge._voice._tick(self.bridge._voice._generation)
        self.assertEqual(self.bridge._voice_snapshot()["wake_check"], "review")
        self.assertFalse(self.bridge._voice_snapshot()["wake_sample"])
        test.result("Hey Apple", True)
        current = self.wake_action("check")
        self.wake_action("cancel")
        current.result("Hey April, what time is it?", True)
        self.assertNotIn("wake_check", self.bridge._voice_snapshot())
        self.wake_action("check").result("Hey Apple", True)
        ident = self.bridge._voice_snapshot()["utterance_id"]
        with patch.object(self.bridge, "owner", "other"):
            self.assertNotIn("Apple", str(self.bridge._voice_snapshot()))
            self.assertIn("error", self.bridge.setup_voice_wake("use", ident))
        self.wake_action("cancel").result("Hey Apple", True)
        self.assertNotIn("wake_tuned", self.bridge._voice_snapshot())
        self.bridge._speaker.speak.assert_not_called()
        self.network.assert_not_called()

    def test_declining_voice_does_not_start_capture(self):
        self.bridge._window.create_confirmation_dialog.return_value = False
        with patch("capabilities.VoiceSession") as capture:
            self.assertEqual(self.bridge.start_voice(self.chat, "model", {}, wake=True), {"value": False})
            capture.assert_not_called()


class WakeGateTests(unittest.TestCase):
    def test_formatted_greetings_and_name_boundaries(self):
        for prefix in ("Hey! April", "…Hey—April", "HeyApril", "Hay April", "“Hey April”", "OK. April"):
            with self.subTest(prefix=prefix):
                gate = VoiceTextGate(wake=True)
                self.assertEqual(gate.filter(prefix + ", what time is it?"), "what time is it?")
        for unrelated in ("Yesterday, hey April", "Hey Apple", "Hey Aprils", "In April", "He said ‘Hey April’"):
            gate = VoiceTextGate(wake=True)
            self.assertEqual(gate.filter(unrelated + " test"), "")
            self.assertFalse(gate.pending or gate.awake)

    def test_alternatives_can_fix_the_name_but_never_replace_a_command(self):
        def recover(best, alternative):
            result = SimpleNamespace(transcriptions=lambda: [
                SimpleNamespace(formattedString=lambda: best),
                SimpleNamespace(formattedString=lambda: alternative)])
            return wake_transcription(result, best).strip()
        self.assertEqual(recover("Hey Apryl", "Hey April"), "Hey April")
        self.assertEqual(recover("Hey Apple, what time is it?", "Hey April what time is it"),
                         "Hey April what time is it?")
        for original, candidate in [
                ("Hey Apple", "Hey April"),
                ("Hey Apple, tell me about my day", "Hey April tell me about my day"),
                ("Some discussion", "Hey April some discussion"),
                ("Hey Apryl delete my file", "Hey April review my file"),
                ("Hey April open it", "Hey April close it"),
                ("Hi Apryl what time is it", "Hey April what time is it")]:
            self.assertEqual(recover(original, candidate), original)

    def test_repeated_greeting_does_not_become_a_command_or_match_mid_sentence(self):
        gate = VoiceTextGate(wake=True)
        self.assertEqual(gate.filter("We talked about Hey April yesterday"), "")
        self.assertFalse(gate.pending)
        self.assertEqual(gate.filter("Hey, April! Hey April."), "")
        self.assertTrue(gate.pending)
        self.assertEqual(gate.filter("Hey, April! Hey April — what time is it?"), "what time is it?")

    def test_input_diagnostics_distinguish_silent_audio_from_stalled_capture(self):
        adapter = native_voice._AppleSpeech.__new__(native_voice._AppleSpeech)
        adapter.wake = adapter._active = True
        adapter.shared_audio = adapter._last_buffer = None
        adapter._format = (48000., 1)
        session = native_voice.VoiceSession(adapter=adapter, clock=lambda: 11)
        self.assertTrue(session.input_health()["stalled"])
        samples = SimpleNamespace(frameLength=lambda: 4, floatChannelData=lambda: [[0., 0., 0., 0.]])
        adapter._observe_input(samples)
        self.assertFalse(session.input_health()["stalled"])
        self.assertEqual(session.input_health()["input_level"], 0)
        samples.floatChannelData = lambda: [[0., .05, -.4, .13]]
        adapter._observe_input(samples)
        self.assertEqual(session.input_health()["input_level"], .4)
        adapter._observe_input(object())
        self.assertIsNone(session.input_health()["input_level"])
        self.assertNotIn("text", session.input_health())
        adapter._active = False
        self.assertIsNone(session.input_health())


class WakeBrowserTests(BrowserHarness):
    def test_check_reviews_a_local_sample_and_submits_only_its_identifier(self):
        page = self.page
        page.locator("#voice-open").click()
        def show(update):
            page.evaluate("""v => { Object.assign(uiState.capabilities.voice, v); return refreshState(); }""", update)
        show({"active":True, "wake":True, "mode":"turn", "state":"listening", "utterance_id":"old"})
        page.locator("#voice-wake-check").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='setup_voice_wake'&&c.args[0]==='check')&&!localBusy")
        show({"wake_check":"recording", "utterance_id":"fresh"})
        self.assertIn("Say just", page.locator("#voice-transcript").text_content())
        self.assertFalse(page.locator("#voice-wake-use").is_visible())
        show({"wake_check":"review", "state":"wake_review", "wake_sample":"Hey Apple"})
        self.assertIn("Hey Apple", page.locator("#voice-transcript").text_content())
        self.assertNotIn("Apple", page.locator("#voice-banner").text_content())
        page.locator("#voice-wake-use").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='setup_voice_wake'&&c.args[0]==='use')&&!localBusy")
        self.assertEqual(page.evaluate("uiCalls.filter(c=>c.name==='setup_voice_wake').map(c=>c.args)"),
                         [["check", "old"], ["use", "fresh"]])
        show({"state":"listening", "wake_check":None, "wake_sample":None, "wake_tuned":True})
        self.assertTrue(page.locator("#voice-wake-clear").is_visible())
        self.assertNotIn("Apple", page.locator("#voice-transcript").text_content())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='start_realtime_voice')"))

    def test_banner_and_voice_dialog_distinguish_wake_from_missing_audio(self):
        page = self.page
        page.locator("#voice-open").click()
        def check(update, expected):
            page.evaluate("""v => { Object.assign(uiState.capabilities.voice, v); return refreshState(); }""", update)
            page.wait_for_function("document.getElementById('voice-status').textContent.includes(" + repr(expected) + ")")
            self.assertIn(expected, page.locator("#voice-banner-label").text_content())
        check({"active": True, "wake": True, "state": "authorizing"}, "Checking native")
        check({"state": "listening", "health": {"stalled": True}}, "No microphone audio")
        self.assertFalse(page.locator("#voice-dialog meter").is_visible())
        check({"health": {"stalled": False, "speech_detected": True, "input_level": .2}}, "Speech heard")
        self.assertTrue(page.locator("#voice-dialog meter").is_visible())
        self.assertEqual(page.locator("#voice-dialog meter").evaluate("m=>m.value"), .2)
        check({"wake_pending": True}, "I’m listening")
        self.assertIn("What time is it?", page.locator("#voice-transcript").text_content())
        check({"wake_pending": False, "health": {}}, "Waiting for")
        check({"wake_notice":"unmatched"}, "Speech heard")
        self.assertIn("Dictate a message", page.locator("#voice-transcript").text_content())
        check({"wake_notice":"no_words"}, "no words recognised")
        self.assertIn("recognition language", page.locator("#voice-transcript").text_content())
        check({"local_auto":True, "detector":"fallback", "listener_state":"LISTENING"}, "Listening for Hey April")
        self.assertIn("fallback", page.locator("#voice-status").text_content())
        check({"wake_pending":True, "listener_state":"QUESTION_WINDOW"}, "Heard you — ask now (5 s)")
        check({"listener_state":"CAPTURING"}, "Listening to your question")
        check({"wake_pending":False, "listener_state":"PLAYBACK_GATED"}, "Answering")
        check({"listener_state":"LISTENING", "wake_notice":"unmatched"}, "Listening for Hey April")
        self.assertNotIn("Speech heard", page.locator("#voice-status").text_content())
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='start_realtime_voice')"))
