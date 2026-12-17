import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from native_voice import VoiceSession, VoiceError


class FakeSpeech:
    def __init__(self):
        self.finished = self.stopped = 0

    def start(self, locale, result, error, ready):
        self.locale, self.result, self.error, self.ready = locale, result, error, ready
        ready()

    def finish(self):
        self.finished += 1

    def stop(self):
        self.stopped += 1


class VoiceTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.adapter = FakeSpeech()
        self.updates, self.finals, self.errors = [], [], []
        self.session = VoiceSession(self.updates.append, self.finals.append, self.errors.append,
            adapter=self.adapter, clock=lambda: self.now)

    def tearDown(self):
        self.session.stop()

    def test_silence_ends_audio_then_final_transcript_submits_once(self):
        self.session.start("en-IN")
        generation = self.session._generation
        self.adapter.result("Hello there", False)
        self.now = 1.7
        self.session._tick(generation)
        self.assertEqual(self.adapter.finished, 1)
        self.assertEqual(self.session.status()["state"], "finalizing")
        self.adapter.result("Hello there.", True)
        self.assertEqual(self.finals, ["Hello there."])
        self.adapter.result("Duplicate", True)
        self.session._tick(generation)
        self.assertEqual(self.finals, ["Hello there."])
        self.assertEqual(self.session.status()["state"], "idle")

    def test_final_timeout_uses_latest_partial_without_recording_forever(self):
        self.session.start()
        generation = self.session._generation
        self.adapter.result("Latest words", False)
        self.now = 2
        self.session._tick(generation)
        self.now = 4
        self.session._tick(generation)
        self.assertEqual(self.finals, ["Latest words"])
        self.assertGreater(self.adapter.stopped, 0)

    def test_stop_and_late_callbacks_never_submit(self):
        self.session.start()
        old_result = self.adapter.result
        self.adapter.result("Do not send", False)
        self.session.stop()
        old_result("Do not send", True)
        self.assertEqual(self.finals, [])
        self.session.start()
        old_result("Old session", True)
        self.assertEqual(self.finals, [])
        self.assertEqual(self.session.status()["state"], "listening")

    def test_no_speech_and_interruption_stop_microphone(self):
        self.session.start()
        self.now = 13
        self.session._tick(self.session._generation)
        self.assertEqual(self.session.status()["state"], "idle")
        self.assertIn("No speech", self.errors[0])
        self.session.start()
        self.adapter.error("Device removed")
        self.assertEqual(self.session.status()["state"], "idle")
        self.assertEqual(self.errors[-1], "Device removed")
        self.assertEqual(self.finals, [])

    def test_ongoing_speech_updates_endpoint_and_long_turn_is_bounded(self):
        self.session.start()
        generation = self.session._generation
        self.adapter.result("One", False)
        self.now = 1
        self.adapter.result("One two", False)
        self.now = 2
        self.session._tick(generation)
        self.assertEqual(self.session.status()["state"], "listening")
        self.now = 51
        self.adapter.result("One two three", False)
        self.session._tick(generation)
        self.assertEqual(self.session.status()["state"], "finalizing")

    def test_locale_validation_and_duplicate_start(self):
        with self.assertRaises(VoiceError):
            self.session.start("../../locale")
        self.session.start()
        with self.assertRaises(VoiceError):
            self.session.start()


class AppleAdapterTests(unittest.TestCase):
    def modules(self, *, supported=False, pending=False):
        self.required_flags = []
        self.authorization = []
        self.microphone_checks = []
        flags, authorization, microphone_checks = self.required_flags, self.authorization, self.microphone_checks
        class Recognizer:
            @classmethod
            def authorizationStatus(cls):
                return 0 if pending else 3
            @classmethod
            def requestAuthorization_(cls, callback):
                authorization.append(callback)
            @classmethod
            def alloc(cls):
                return cls()
            def initWithLocale_(self, _locale):
                return self
            def supportsOnDeviceRecognition(self):
                return supported
            def isAvailable(self):
                return True
        class Request:
            @classmethod
            def alloc(cls):
                return cls()
            def init(self):
                return self
            def setRequiresOnDeviceRecognition_(self, value):
                flags.append(value)
            def setShouldReportPartialResults_(self, _value):
                pass
            def endAudio(self):
                pass
        class Capture:
            @classmethod
            def authorizationStatusForMediaType_(cls, _media):
                microphone_checks.append(True)
                return 3
        return {
            "Speech": SimpleNamespace(SFSpeechRecognizer=Recognizer,
                SFSpeechAudioBufferRecognitionRequest=Request,
                SFSpeechRecognizerAuthorizationStatusAuthorized=3,
                SFSpeechRecognizerAuthorizationStatusNotDetermined=0),
            "AVFoundation": SimpleNamespace(AVCaptureDevice=Capture, AVMediaTypeAudio="audio",
                AVAuthorizationStatusAuthorized=3, AVAuthorizationStatusNotDetermined=0),
            "Foundation": SimpleNamespace(NSLocale=SimpleNamespace(localeWithLocaleIdentifier_=lambda value: value),
                NSNotificationCenter=object, NSOperationQueue=object),
            "PyObjCTools": SimpleNamespace(AppHelper=SimpleNamespace(callAfter=lambda fn, *args: fn(*args)))
        }

    def test_unavailable_on_device_recognition_fails_without_network_fallback(self):
        from native_voice import _AppleSpeech
        errors = []
        with patch.dict("sys.modules", self.modules()):
            adapter = _AppleSpeech()
            adapter.start("en-US", lambda *_: self.fail("No audio should be recognized"), errors.append,
                lambda: self.fail("Microphone must not start"))
        self.assertIn("On-device speech is unavailable", errors[0])
        self.assertEqual(self.required_flags, [])

    def test_supported_recognizer_sets_requires_on_device_before_audio_engine(self):
        from native_voice import _AppleSpeech
        errors = []
        with patch.dict("sys.modules", self.modules(supported=True)):
            adapter = _AppleSpeech()
            # The fake deliberately has no audio engine. The mandatory offline
            # flag must already be set before any microphone can be started.
            adapter.start("en-US", lambda *_: None, errors.append, lambda: None)
        self.assertEqual(self.required_flags, [True])
        self.assertEqual(len(errors), 1)

    def test_wake_hints_and_audio_health_are_scoped_to_opted_in_input(self):
        from native_voice import _AppleSpeech
        for wake in (False, True):
            modules = self.modules(supported=True)
            speech, audio = modules["Speech"], modules["AVFoundation"]
            hints, append, results = Mock(), Mock(), Mock()
            request = speech.SFSpeechAudioBufferRecognitionRequest
            request.setContextualStrings_ = hints
            request.appendAudioPCMBuffer_ = append
            speech.SFSpeechRecognizer.recognitionTaskWithRequest_resultHandler_ = Mock()
            audio.AVAudioEngine = Mock()
            engine = audio.AVAudioEngine.alloc().init.return_value
            node = engine.inputNode()
            node.outputFormatForBus_.return_value = SimpleNamespace(sampleRate=lambda: 48000, channelCount=lambda: 1)
            engine.startAndReturnError_.return_value = (True, None)
            audio.AVAudioEngineConfigurationChangeNotification = "audio changed"
            modules["Foundation"].NSNotificationCenter = Mock()
            modules["Foundation"].NSOperationQueue = Mock()
            with patch.dict("sys.modules", modules):
                adapter = _AppleSpeech(wake=wake)
                ready = Mock()
                adapter.start("en-US", results, self.fail, ready)
                ready.assert_called_once()
                self.assertEqual(self.required_flags, [True])
                tap = node.installTapOnBus_bufferSize_format_block_.call_args.args[-1]
                buffer = SimpleNamespace(frameLength=lambda: 2, floatChannelData=lambda: [[.5, .1]])
                tap(buffer, None)
                append.assert_called_once_with(buffer)
                if wake:
                    self.assertIn("Hey April", hints.call_args.args[0])
                    self.assertEqual(adapter.input_health()["input_level"], .5)
                    self.assertIsNone(adapter.input_health()["last_signal_ms"])
                    with patch("native_voice.time.monotonic", return_value=adapter._last_buffer[0]+.1):
                        tap(buffer, None)
                        self.assertEqual(adapter.input_health()["last_signal_ms"], 0)
                else:
                    hints.assert_not_called()
                    self.assertIsNone(adapter.input_health())
                count = append.call_count
                adapter.stop()
                tap(buffer, None)
                self.assertIsNone(adapter.input_health())
                self.assertEqual(append.call_count, count)
                results.assert_not_called()

    def test_native_wake_alternatives_and_empty_audio_errors_stay_scoped(self):
        from native_voice import _AppleSpeech
        for wake, code in ((True, 1110), (True, 1107), (False, 1110)):
            modules = self.modules(supported=True)
            speech, audio = modules["Speech"], modules["AVFoundation"]
            register = speech.SFSpeechRecognizer.recognitionTaskWithRequest_resultHandler_ = Mock()
            audio.AVAudioEngine = Mock()
            engine = audio.AVAudioEngine.alloc().init.return_value
            engine.inputNode().outputFormatForBus_.return_value = SimpleNamespace(
                sampleRate=lambda: 48000, channelCount=lambda: 1)
            engine.startAndReturnError_.return_value = (True, None)
            audio.AVAudioEngineConfigurationChangeNotification = "audio changed"
            modules["Foundation"].NSNotificationCenter = Mock()
            modules["Foundation"].NSOperationQueue = Mock()
            with patch.dict("sys.modules", modules):
                adapter = _AppleSpeech(wake=wake)
                results, errors = Mock(), Mock()
                adapter.start("en-US", results, errors, Mock())
                callback = register.call_args.args[-1]
                first = SimpleNamespace(formattedString=lambda: "Hey Apryl")
                alternate = SimpleNamespace(formattedString=lambda: "Hey April")
                result = SimpleNamespace(bestTranscription=lambda: first, isFinal=lambda: False,
                                         transcriptions=Mock(return_value=[first, alternate]))
                callback(result, None)
                results.assert_called_once_with("Hey Apryl", False)
                result.transcriptions.assert_not_called()
                result.isFinal = lambda: True
                callback(result, None)
                self.assertEqual(results.call_args.args[0].strip(), "Hey April" if wake else "Hey Apryl")
                self.assertEqual(result.transcriptions.call_count, int(wake))
                adapter.finish()
                callback(None, SimpleNamespace(domain=lambda: "kAFAssistantErrorDomain", code=lambda: code))
                errors.assert_called_once()
                self.assertEqual(errors.call_args.args[0].startswith("No speech was detected"), wake and code == 1110)
                callback(result, None)
                self.assertEqual(results.call_count, 2)
                adapter.stop()

    def mock_route(self, *, wake=False, local_factory=None):
        from native_voice import _AppleSpeech
        modules = self.modules(supported=True)
        speech, audio = modules["Speech"], modules["AVFoundation"]
        self.input = Mock()
        self.input.uniqueID.return_value = "local-id-only"
        audio.AVCaptureDevice.defaultDeviceWithMediaType_ = Mock(return_value=self.input)
        self.register = speech.SFSpeechRecognizer.recognitionTaskWithRequest_resultHandler_ = Mock()
        self.append = speech.SFSpeechAudioBufferRecognitionRequest.appendAudioPCMBuffer_ = Mock()
        audio.AVAudioEngine = Mock()
        self.engine = audio.AVAudioEngine.alloc().init.return_value
        self.node = self.engine.inputNode()
        self.node.outputFormatForBus_.return_value = SimpleNamespace(sampleRate=lambda: 48000, channelCount=lambda: 1)
        self.engine.startAndReturnError_.return_value = (True, None)
        self.engine.isRunning.return_value = True
        audio.AVAudioEngineConfigurationChangeNotification = "configuration"
        center = modules["Foundation"].NSNotificationCenter = Mock()
        modules["Foundation"].NSOperationQueue = Mock()
        self.results, self.errors, self.ready = Mock(), Mock(), Mock()
        with patch.dict("sys.modules", modules):
            self.adapter = _AppleSpeech(wake=wake, local_factory=local_factory)
            self.adapter.start("en-US", self.results, self.errors, self.ready)
        self.addCleanup(self.adapter.stop)
        self.ready.assert_called_once()
        self.tap = self.node.installTapOnBus_bufferSize_format_block_.call_args.args[-1]
        self.callback = self.register.call_args.args[-1] if self.register.called else None
        self.notice = center.defaultCenter().addObserverForName_object_queue_usingBlock_.call_args.args[-1]

    @staticmethod
    def recognition(words, final):
        return SimpleNamespace(bestTranscription=lambda: SimpleNamespace(formattedString=lambda: words),
                               isFinal=lambda: final)

    def test_local_session_has_no_speech_task_or_vpio_and_refreshes_same_graph(self):
        request = Mock()
        self.mock_route(wake=True, local_factory=Mock(return_value=request))
        self.register.assert_not_called()
        self.assertFalse(self.required_flags)
        self.node.setVoiceProcessingEnabled_error_.assert_not_called()
        request.start.assert_called_once()
        self.tap("first", None)
        self.node.outputFormatForBus_.return_value = SimpleNamespace(sampleRate=lambda: 44100, channelCount=lambda: 2)
        self.notice(None)
        self.assertIs(self.adapter.engine, self.engine)
        self.assertIs(self.adapter.request, request)
        request.start.assert_called_once()
        self.assertEqual(self.adapter.input_health()["sample_rate"], 44100)
        self.assertFalse(self.adapter.input_health()["voice_processing"])
        self.engine.isRunning.return_value = False
        self.adapter.stop()
        self.tap("late", None)
        request.appendAudioPCMBuffer_.assert_called_once_with("first", None)
        self.assertIsNone(self.adapter.engine)
        self.assertFalse(self.adapter.tap_installed)
        self.assertEqual(self.engine.stop.call_count, 2)
        self.assertEqual(self.node.removeTapOnBus_.call_count, 2)
        self.errors.assert_not_called()

    def test_configuration_notice_preserves_dictation_on_the_same_input(self):
        self.mock_route()
        self.callback(self.recognition("Hey", False), None)
        with patch("native_voice.event") as log:
            self.notice(None)
            self.assertEqual(self.engine.startAndReturnError_.call_count, 1)
            self.engine.isRunning.return_value = False
            self.notice(None)
            self.assertEqual(self.engine.startAndReturnError_.call_count, 2)
            self.tap("new buffer", None)
            self.append.assert_called_once_with("new buffer")
            self.callback(self.recognition("Hey April", True), None)
            self.results.assert_called_with("Hey April", True)
            self.assertNotIn("local-id-only", str(log.call_args_list))
            self.assertNotIn("Hey", str(log.call_args_list))
        self.register.assert_called_once()
        self.errors.assert_not_called()

    def test_format_refresh_replaces_empty_wake_request_and_rejects_stale_callbacks(self):
        self.mock_route(wake=True)
        self.node.outputFormatForBus_.return_value = SimpleNamespace(sampleRate=lambda: 44100, channelCount=lambda: 1)
        self.notice(None)
        self.assertEqual(self.required_flags, [True, True])
        self.assertEqual(self.adapter.input_health()["sample_rate"], 44100)
        self.ready.assert_called_once()
        self.callback(self.recognition("old words", True), None)
        self.notice(None)
        self.tap("old buffer", None)
        self.append.assert_not_called()
        self.register.call_args.args[-1](self.recognition("Hey April", True), None)
        self.results.assert_called_once_with("Hey April", True)
        self.errors.assert_not_called()

    def test_input_change_and_unknown_input_stop_without_restarting(self):
        for device in ("another-device", None):
            self.mock_route()
            self.input.uniqueID.return_value = device
            self.notice(None)
            self.assertIn("Sound → Input", self.errors.call_args.args[0])
            self.callback(self.recognition("late words", True), None)
            self.results.assert_not_called()
            self.engine.startAndReturnError_.assert_called_once()

    def test_storm_and_queued_change_after_finish_or_stop_do_not_reopen_mic(self):
        for action in ("stop", "finish"):
            self.mock_route()
            self.engine.isRunning.return_value = False
            pending = []
            self.adapter.dispatch = lambda fn, *args: pending.append(lambda: fn(*args))
            self.notice(None)
            self.notice(None)
            self.assertEqual(len(pending), 1)
            getattr(self.adapter, action)()
            for run in pending:
                run()
            self.notice(None)
            self.engine.startAndReturnError_.assert_called_once()
            self.errors.assert_not_called()
        self.mock_route()
        self.engine.isRunning.return_value = False
        for _ in range(4):
            self.notice(None)
        self.errors.assert_called_once()
        self.assertEqual(self.engine.startAndReturnError_.call_count, 3)

    def test_format_change_during_words_never_auto_submits_a_fragment(self):
        self.mock_route()
        self.callback(self.recognition("partial", False), None)
        self.node.outputFormatForBus_.return_value = SimpleNamespace(sampleRate=lambda: 44100, channelCount=lambda: 1)
        self.notice(None)
        self.errors.assert_called_once()
        self.results.assert_called_once_with("partial", False)
        self.engine.startAndReturnError_.assert_called_once()

    def test_cancelled_permission_prompt_cannot_later_start_microphone(self):
        from native_voice import _AppleSpeech
        with patch.dict("sys.modules", self.modules(pending=True)):
            adapter = _AppleSpeech()
            adapter.start("en-US", lambda *_: self.fail("stale result"), lambda _: None, lambda: self.fail("stale ready"))
            adapter.stop()
            self.authorization[0](3)
        self.assertEqual(self.microphone_checks, [])


class QueuedSpeechTests(unittest.TestCase):
    def setUp(self):
        from speech import Speaker
        self.queued = []
        self.spoken = []
        self.playing = False
        owner = self
        class Synthesizer:
            @classmethod
            def alloc(cls):
                return cls()

            def init(self):
                return self

            def stopSpeaking(self):
                owner.playing = False

            def startSpeakingString_(self, text):
                owner.spoken.append(text)
                owner.playing = True
                return True

        modules = patch.dict("sys.modules", {"AppKit": SimpleNamespace(NSSpeechSynthesizer=Synthesizer)})
        modules.start()
        self.addCleanup(modules.stop)
        self.speaker = Speaker()
        # AppKit can drain these callbacks after the caller has ended voice.
        self.speaker._run = lambda callback: self.queued.append(callback) or True

    def test_stop_invalidates_speech_before_native_queue_drains(self):
        self.speaker.speak("Do not play after End voice")
        self.speaker.stop()
        self.assertFalse(self.queued[0]())
        self.assertTrue(self.queued[1]())
        self.assertEqual(self.spoken, [])
        self.assertIsNone(self.speaker._synth)

    def test_new_explicit_speech_supersedes_old_start_and_stop(self):
        self.speaker.speak("Old utterance")
        self.speaker.stop()
        self.speaker.speak("New explicit utterance")
        self.assertFalse(self.queued[0]())
        self.assertTrue(self.queued[2]())
        self.assertFalse(self.queued[1]())
        self.assertEqual(self.spoken, ["New explicit utterance"])
        self.assertTrue(self.playing)

    def test_stop_ends_active_playback_and_rejects_queued_replacement(self):
        self.speaker.speak("Playing now")
        self.assertTrue(self.queued[0]())
        self.assertTrue(self.playing)
        self.speaker.speak("Queued replacement")
        self.speaker.stop()
        self.assertFalse(self.queued[1]())
        self.assertTrue(self.queued[2]())
        self.assertEqual(self.spoken, ["Playing now"])
        self.assertFalse(self.playing)

    def test_host_permission_is_checked_when_native_start_runs(self):
        active = [True]
        self.speaker.speak("Voice session ended", can_start=lambda: active[0])
        active[0] = False
        self.assertFalse(self.queued[0]())
        self.assertEqual(self.spoken, [])

    def test_stop_during_host_predicate_invalidates_start(self):
        def permitted():
            self.speaker.stop()
            return True
        self.speaker.speak("Cancelled while checking", can_start=permitted)
        self.assertFalse(self.queued[0]())
        self.assertEqual(self.spoken, [])

    def test_host_predicate_failure_never_starts_playback(self):
        def unavailable():
            raise RuntimeError("Host session is unavailable")
        self.speaker.speak("Do not play", can_start=unavailable)
        self.assertFalse(self.queued[0]())
        self.assertEqual(self.spoken, [])

    def test_unavailable_native_runtime_releases_pending_playback(self):
        self.speaker._run=lambda callback:callback()
        with patch.dict("sys.modules", {"AppKit":None}):
            with self.assertRaises(ImportError):
                self.speaker.speak("Unavailable native runtime")
        self.assertIsNone(self.speaker._pending_say)
        self.assertFalse(self.speaker.speaking())

    def test_native_start_timeout_invalidates_callback_before_it_can_later_play(self):
        self.speaker._run=lambda callback:self.queued.append(callback) or False
        self.assertFalse(self.speaker.speak("Do not play after a native queue timeout"))
        self.assertFalse(self.queued[0]())
        self.assertEqual(self.spoken,[])

    def test_native_status_timeout_is_unknown_instead_of_silent(self):
        self.speaker._synth=SimpleNamespace(isSpeaking=lambda:True)
        self.speaker._run=lambda callback:False
        with self.assertRaisesRegex(RuntimeError,"could not be verified"):
            self.speaker.speaking()


if __name__ == "__main__":
    unittest.main()
