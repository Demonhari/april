"""Offline coverage of rolling speech and the Mac guide's authority boundary."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from continuous_dictation import MAX_SECONDS, SEGMENT_SECONDS, RollingRecognition
from desktop_guide import layout, visible_bounds
from desktop_tools import DesktopSession, _BLOCKED_BUNDLES
from dictation import Dictation
from native_voice import VoiceError, VoiceSession
from tests.test_desktop_upgrade import FakeAX


class RollingTests(unittest.TestCase):
    def setUp(self):
        self.valid = True
        self.tasks = []
        self.updates = []
        self.timers = []
        self.errors = []
        self.recognizer = Mock()
        def listen(request, callback):
            task = Mock()
            self.tasks.append((task, request, callback))
            return task
        self.recognizer.recognitionTaskWithRequest_resultHandler_.side_effect = listen
        self.pipe = RollingRecognition(
            self.recognizer, Mock(), Mock, lambda *args: self.updates.append(args),
            self.errors.append, lambda: self.valid, lambda fn, *args: fn(*args),
            lambda *args: self.timers.append(args))
        self.addCleanup(self.pipe.cancel)

    def emit(self, text, final=False, target=-1):
        value = Mock()
        value.bestTranscription.return_value.formattedString.return_value = text
        value.isFinal.return_value = final
        self.tasks[target][2](value, None)

    def tick(self, seconds):
        delay, fn, token = self.timers.pop(0)
        self.assertEqual(delay, seconds)
        fn(token)

    def test_rollover_routes_audio_while_previous_segment_finalizes(self):
        self.pipe.appendAudioPCMBuffer_("before")
        self.emit("Four")
        self.tick(SEGMENT_SECONDS)
        self.pipe.appendAudioPCMBuffer_("during")
        self.emit("Floor", True)
        self.pipe.appendAudioPCMBuffer_("after")
        self.assertEqual(self.updates[-1], ("Floor", False))
        self.emit("duplicate", True, 0)
        self.tick(1)
        self.assertEqual(len(self.tasks), 2)
        self.tasks[0][1].appendAudioPCMBuffer_.assert_called_once_with("before")
        self.assertEqual([c.args[0] for c in self.tasks[1][1].appendAudioPCMBuffer_.call_args_list],
                         ["during", "after"])
        self.emit("plan")
        self.assertEqual(self.updates[-1], ("Floor plan", False))
        self.pipe.endAudio()
        self.pipe.finish()
        self.emit("plan.", True)
        self.emit("late", True)
        self.assertEqual(self.updates[-1], ("Floor plan.", True))
        self.assertEqual(sum(final for _, final in self.updates), 1)
        self.assertEqual(self.errors, [])

    def test_finish_during_timeout_includes_pending_tail(self):
        self.emit("Beginning")
        self.tick(SEGMENT_SECONDS)
        self.pipe.appendAudioPCMBuffer_("tail")
        self.pipe.endAudio()
        self.tick(1)
        self.tasks[1][1].endAudio.assert_called_once_with()
        self.emit("end", True)
        self.assertEqual(self.updates[-1], ("Beginning end", True))

    def test_early_finals_and_cancelled_timers_cannot_leak_words(self):
        self.emit("First", True)
        self.emit("Second", True)
        self.emit("Third")
        self.assertEqual(self.updates[-1], ("First Second Third", False))
        self.pipe.cancel()
        self.emit("stale", True)
        self.tick(SEGMENT_SECONDS)
        self.assertEqual(self.pipe.text, "")
        self.assertEqual(len(self.tasks), 3)
        self.assertEqual(self.updates[-1], ("First Second Third", False))

    def test_each_new_task_rechecks_offline_availability(self):
        self.recognizer.supportsOnDeviceRecognition.return_value = False
        self.emit("Final", True)
        self.assertIn("unavailable", self.errors[0])
        self.assertEqual(len(self.tasks), 1)


class ContinuousTests(unittest.TestCase):
    def setUp(self):
        self.clock = 0
        self.adapter = Mock()
        self.adapter.start.side_effect = lambda locale, result, error, ready: ready()
        self.dictation = Dictation(lambda **kw: VoiceSession(
            adapter=self.adapter, clock=lambda: self.clock, **kw))
        self.addCleanup(self.dictation.cancel)
        self.id = self.dictation.start("owner", "chat", "en-US", continuous=True)["id"]
        self.session = self.dictation._current["session"]
        self.result, self.fail_speech = self.adapter.start.call_args.args[1:3]

    def test_beyond_fifty_seconds_does_not_release_until_approved(self):
        self.result("long text", False)
        self.clock = 900
        self.session._tick(self.session._generation)
        self.assertEqual(self.dictation.status("owner")["state"], "listening")
        self.clock = MAX_SECONDS
        self.session._tick(self.session._generation)
        self.adapter.finish.assert_called_once_with()
        self.result("long text.", True)
        self.assertFalse(self.dictation.status("owner")["ready"])
        self.dictation.finish("owner", self.id)
        self.assertEqual(self.dictation.take("owner", self.id, "chat")["text"], "long text.")

    def test_partial_transcript_requires_review_and_rejects_late_updates(self):
        self.result("captured", False)
        self.fail_speech("Device changed.")
        self.result("ignored", True)
        self.assertIn("incomplete", self.dictation.status("owner")["error"])
        self.assertEqual(self.dictation.status("other"), {"active": False})
        with self.assertRaises(VoiceError):
            self.dictation.take("owner", self.id, "chat")
        self.dictation.finish("owner", self.id)
        self.assertEqual(self.dictation.take("owner", self.id, "chat")["text"], "captured")


class GuideTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ax = FakeAX()
        self.ax.guide_bounds = Mock(return_value=(120, 50, 90, 25))
        self.guide = Mock()
        self.guide.show.side_effect = lambda box, cue, check: check()
        self.session = DesktopSession("owner", {"name": "TextEdit", "pid": 10}, Mock(return_value=False),
                                      adapter=self.ax, guide=self.guide)
        self.addCleanup(self.session.close)

    async def request(self, **changes):
        snapshot = await self.session.run("owner", {"name": "snapshot"})
        return {"name": "point_at", "arguments": json.dumps({
            "snapshot": snapshot["snapshot"], "element": 2, "cue": "locate", **changes})}

    async def test_guides_only_current_controls_and_never_executes(self):
        request = await self.request()
        self.assertIn("error", await self.session.run("other", request))
        self.guide.show.assert_not_called()
        result = await self.session.run("owner", request)
        self.assertEqual(result["status"], "highlighted")
        self.assertFalse(result["app_changed"])
        self.assertFalse(self.ax.actions)
        check = self.guide.show.call_args.args[-1]
        self.ax.nodes[2]["label"] = "Password"
        self.assertFalse(check())
        self.session.close()
        self.guide.clear.assert_called_once()

    async def test_opt_in_schema_and_freshness(self):
        self.assertIn("com.apple.Passwords", _BLOCKED_BUNDLES)
        for args in ({"cue": "click here"}, {"x": 10}, {"element": 4}, {"element": True}):
            self.assertIn("error", await self.session.run("owner", await self.request(**args)))
        old = await self.request()
        fresh = await self.request()
        self.assertIn("error", await self.session.run("owner", old))
        self.session.guide = None
        self.assertIn("error", await self.session.run("owner", fresh))
        self.guide.show.assert_not_called()

    def test_multiple_displays_and_hidden_controls(self):
        displays = [(0, 0, 1200, 800), (-800, -100, 800, 600)]
        self.assertEqual(layout((-500, 490, 90, 24), displays)[0], (-504, 282, 98, 32))
        with self.assertRaises(ValueError):
            layout((5000, 490, 90, 24), displays)
        adapter = SimpleNamespace(ax=Mock(), _attribute=lambda ref, key, default=None: {
            "AXWindow": 1, "AXPosition": "point", "AXSize": "size"}.get(key, default))
        adapter.ax.AXUIElementCopyElementAtPosition.return_value = (0, 999)
        with patch("desktop_guide.accessibility_pair", side_effect=[(120, 45), (22, 16)]):
            with self.assertRaises(ValueError):
                visible_bounds(adapter, 1, 2)
