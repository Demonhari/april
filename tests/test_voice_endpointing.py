"""Deterministic timing and manual-turn tests; no microphone or API claims."""
import unittest

from native_voice import VoiceSession, VoiceError
from voice_metrics import collect_turn, summarize_turns
from tests.test_native_voice import FakeSpeech


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.now=0.;self.adapter=FakeSpeech();self.finals=[];self.session=None
    def tearDown(self):
        if self.session:self.session.stop()
    def start(self,mode):
        self.session=VoiceSession(adapter=self.adapter,clock=lambda:self.now,on_final=self.finals.append,endpointing=mode)
        self.session.start();return self.session
    def test_pcm_endpoints_use_saved_pause_and_manual_review_never_auto_sends(self):
        from wake_listener import WakeListener
        from tests.test_wake_listener import Vad, blocks
        for mode, quiet in (("fast", 25), ("fixed", 50), ("adaptive", 54), ("manual", 50)):
            events = []
            listener = WakeListener(None, Vad(), lambda kind, _: events.append(kind),
                                    wake=False, pause=1.6, endpointing=mode)
            listener.feed(blocks(32, .3))
            listener.feed(blocks(quiet - 1))
            self.assertEqual(events, ["capturing"], mode)
            listener.feed(blocks(1))
            self.assertEqual(events, ["capturing", "command"], mode)

    def test_local_session_rearms_without_stopping_adapter_or_accepting_stale_final(self):
        from unittest.mock import Mock
        self.adapter.local_endpoint = True
        self.adapter.request = Mock(review=False)
        session = self.start("manual")
        stale = self.adapter.result
        stale("Review", True)
        self.assertEqual(session.status()["state"], "holding")
        self.assertFalse(self.finals)
        session.finish_utterance()
        session.rearm_local(Mock())
        stale("stale", True)
        self.assertEqual(self.finals, ["Review"])
        self.assertEqual(self.adapter.stopped, 0)
        self.now = 7200
        session._tick(session._generation)
        self.assertEqual(session.status()["state"], "listening")

    def test_fast_mode_has_bounded_pause_and_records_partial_timeout(self):
        session=self.start("fast");self.now=.2;self.adapter.result("A quick request",False)
        self.now=1.01;session._tick(session._generation)
        self.assertEqual(session.status()["state"],"finalizing")
        self.now=1.77;session._tick(session._generation)
        self.assertEqual(self.finals,["A quick request"])
        status=session.status();self.assertEqual(status["completion_reason"],"finalization_timeout")
        self.assertEqual(status["first_transcript_ms"],200)
        self.assertEqual(status["finalization_ms"],760)
    def test_adaptive_mode_extends_slow_cadence_without_exceeding_four_seconds(self):
        session=self.start("adaptive");self.adapter.result("One",False)
        self.now=2.;self.adapter.result("One more phrase",False)
        self.assertEqual(session.status()["active_silence_seconds"],3.)
        self.now=3.7;session._tick(session._generation)
        self.assertEqual(session.status()["state"],"listening")
        self.now=5.1;session._tick(session._generation)
        self.assertEqual(session.status()["state"],"finalizing")
    def test_manual_native_final_stops_recognizer_until_explicit_send(self):
        session=self.start("manual");old_result=self.adapter.result
        self.now=1.;self.adapter.result("Review this before sending",True)
        self.assertEqual(session.status()["state"],"holding")
        self.assertEqual(self.finals,[]);self.assertGreater(self.adapter.stopped,0)
        old_result("Late stale correction",True)
        self.assertEqual(session.status()["text"],"Review this before sending")
        self.now=601.
        session.finish_utterance()
        self.assertEqual(self.finals,["Review this before sending"])
        self.assertEqual(session.status()["completion_reason"],"manual_send")
        self.assertIsNone(session.status()["finalization_ms"])
        self.assertEqual(session.status()["utterance_ms"],1000)
        self.assertEqual(session.status()["review_wait_ms"],600000)
    def test_manual_long_turn_stops_recognition_but_never_auto_submits(self):
        session=self.start("manual");self.adapter.result("Long thought",False)
        self.now=20.;session._tick(session._generation)
        self.assertEqual(session.status()["state"],"listening")
        self.now=50.;session._tick(session._generation)
        self.assertEqual(session.status()["state"],"finalizing")
        self.now=51.6;session._tick(session._generation)
        self.assertEqual(session.status()["state"],"holding");self.assertEqual(self.finals,[])
        session.stop();self.assertEqual(self.finals,[])
    def test_filtered_final_cannot_submit_an_earlier_manual_partial(self):
        self.session=VoiceSession(adapter=self.adapter,clock=lambda:self.now,on_final=self.finals.append,
            endpointing="manual",text_filter=lambda text:"" if text=="filtered echo" else text)
        self.session.start();self.adapter.result("Unsent private draft",False)
        self.adapter.result("filtered echo",True)
        self.assertEqual(self.finals,[])
        self.assertEqual(self.session.status()["state"],"holding")
        self.assertEqual(self.session.status()["text"],"Unsent private draft")
        self.session.finish_utterance()
        self.assertEqual(self.finals,["Unsent private draft"])
    def test_measurements_are_content_free_bounded_and_count_each_turn_once(self):
        context={}
        for number in range(65):
            row={"utterance_id":str(number),"state":"idle","text":"Private spoken words",
                "completion_reason":"recognizer_final","first_transcript_ms":number*10,"finalization_ms":None,"utterance_ms":1000}
            collect_turn(context,row);collect_turn(context,row)
        result=summarize_turns(context["measurements"])
        self.assertEqual(result["sample_count"],60)
        self.assertEqual(result["metrics"]["first_transcript_ms"]["median"],345)
        self.assertEqual(result["metrics"]["first_transcript_ms"]["p95"],610)
        self.assertNotIn("Private",str(context));self.assertNotIn("utterance_id",str(result))
        collect_turn(context,{"utterance_id":"cancelled","state":"idle","text":"Draft","completion_reason":"cancelled"})
        self.assertEqual(result["sample_count"],len(context["measurements"]))
    def test_completion_counts_use_only_observed_completed_turns(self):
        rows = [{"completion_reason": "recognizer_final"}, {"completion_reason": "manual_send"}, {"completion_reason": "finalization_timeout"}, {"completion_reason": "finalization_timeout"}]
        self.assertEqual(summarize_turns(rows)["completion_counts"], {"recognizer_final": 1, "manual_send": 1, "finalization_timeout": 2})

    def test_invalid_endpointing_is_rejected_before_capture(self):
        with self.assertRaises(VoiceError):VoiceSession(adapter=self.adapter,endpointing="unbounded")
