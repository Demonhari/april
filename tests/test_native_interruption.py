import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from capabilities import CapabilitiesMixin
from native_duplex import DuplexAudio, EchoGuard, VoiceTextGate
from native_voice import VoiceError, VoiceSession
from tests.test_native_voice import FakeSpeech


class TextGateTests(unittest.TestCase):
    def test_recent_playback_is_suppressed_but_own_speech_and_later_repetition_survive(self):
        now=[1.0]
        echo=EchoGuard(lambda:now[0]);echo.spoken("Here is the answer about green paint")
        self.assertTrue(echo.is_echo("the answer about green paint"))
        self.assertFalse(echo.is_echo("Actually change that to blue"))
        now[0]=45
        self.assertTrue(echo.is_echo("the answer about green paint"))
        echo.stopped();now[0]+=1
        self.assertFalse(echo.is_echo("the answer about green paint"))

    def test_wake_requires_explicit_session_gate_and_strips_only_prefix(self):
        gate=VoiceTextGate(wake=True)
        self.assertEqual(gate.filter("Please open the calendar"),"")
        self.assertEqual(gate.filter("Hey April, please open the calendar"),"please open the calendar")
        self.assertEqual(gate.filter("Hey April, please open tomorrow's calendar"),"please open tomorrow's calendar")
        next_turn=VoiceTextGate(wake=True)
        self.assertEqual(next_turn.filter("Open tomorrow's calendar"),"")
        normal=VoiceTextGate()
        self.assertEqual(normal.filter("Hey April, hello"),"Hey April, hello")

    def test_local_acoustic_echo_cannot_interrupt_the_shared_reply(self):
        from wake_listener import WakeListener
        from tests.test_wake_listener import Detector, Vad, blocks, FRAME
        echo = EchoGuard()
        echo.spoken("You can say Hey April to ask another question")
        emit = Mock()
        listener = WakeListener(Detector([(12 * FRAME, 12 * FRAME)]), Vad(), emit, echo=echo)
        listener.feed(blocks(12, .3))
        listener.feed(blocks(20))
        emit.assert_not_called()
        self.assertEqual(listener.state, "LISTENING")

    def test_filtered_speech_never_triggers_interrupt_or_submission(self):
        adapter=FakeSpeech();interrupt=[];final=[];empty=[]
        echo=EchoGuard();echo.spoken("An answer that must not submit itself")
        voice=VoiceSession(adapter=adapter,text_filter=VoiceTextGate(echo=echo).filter,
            on_speech=lambda:interrupt.append(True),on_final=final.append,on_empty=lambda:empty.append(True))
        try:
            voice.start();adapter.result("An answer that must not submit itself",False)
            self.assertEqual(voice.status()["text"],"")
            adapter.result("An answer that must not submit itself",True)
            self.assertEqual(interrupt,[]);self.assertEqual(final,[]);self.assertEqual(empty,[True])
        finally:voice.stop()

    def test_cancelled_callback_does_not_even_invoke_filter(self):
        adapter=FakeSpeech();filter_text=Mock(return_value="late text")
        voice=VoiceSession(adapter=adapter,text_filter=filter_text)
        voice.start();callback=adapter.result;voice.stop();callback("late",True)
        filter_text.assert_not_called()


class FakeDuplex:
    def __init__(self):
        self.echo=EchoGuard();self.closed=False
    def close(self):self.closed=True
    def health(self):return {"voice_processing":not self.closed,"input_level":.1}


class Host(CapabilitiesMixin):
    def __init__(self):
        self.guard=threading.RLock();self.owner="owner";self.models=[{"slug":"model"}]
        self.connection_state={};self._voice_context=None;self._voice_generation=0
        self._voice=VoiceSession();self._voice_state=self._voice.status()
        self._speaker=SimpleNamespace(set_output=Mock(),stop=Mock(),speaking=Mock(return_value=False))
        self._window=SimpleNamespace(create_confirmation_dialog=Mock(return_value=True))
        self.error="";self.submitted=[];self.stopped=[];self.running={};self.busy=False
    def _action(self, action):
        try:return {"value":action()}
        except Exception as exc:return {"error":str(exc)}
    def _require(self):return self.owner
    def _confirm_native(self,title,message):return self._window.create_confirmation_dialog(title,message)
    def _chat_store(self, owner, chat):return None
    def _voice_session_kwargs(self):return {"silence_seconds":.4}
    def _chat_busy(self, chat):return self.running.get(chat,False)
    def _start(self, chat, text, model, options):
        self.submitted.append((chat,text,model,dict(options)));self.running[chat]=True
        return {"value":True}
    def stop(self, chat_id=None):
        self.stopped.append(chat_id);self.running[chat_id]=False;self._speaker.stop()
        return {"value":True}
    def stop_speech(self):return self._speaker.stop()


class ConversationInterruptionTests(unittest.TestCase):
    def setUp(self):
        self.host=Host();self.adapters=[]
        def speech(**kwargs):
            adapter=FakeSpeech();self.adapters.append(adapter);return adapter
        self.native=patch("native_voice._AppleSpeech",side_effect=speech);self.native.start()
        self.audio=patch("native_duplex.DuplexAudio",FakeDuplex);self.audio.start()

    def tearDown(self):
        self.host.end_voice();self.native.stop();self.audio.stop()

    def start(self, wake=False):
        result=self.host.start_voice("voice-chat","model",{},"en-US","interrupt",wake)
        self.assertEqual(result,{"value":True})

    def test_spoken_interruption_cancels_only_own_reply_and_keeps_first_words(self):
        self.start();self.adapters[-1].result("Explain the garden plan",True)
        self.assertEqual(self.host.submitted[0][1],"Explain the garden plan")
        self.host.running["other-chat"]=True
        monitor=self.adapters[-1];generation=self.host._voice_context["generation"]
        self.host._voice_context["audio"].echo.spoken("Here is the garden plan")
        monitor.result("Here is the garden plan",False)
        self.assertEqual(self.host._voice_context["generation"],generation)
        self.assertEqual(self.host.stopped,[])
        monitor.result("Actually keep the small pots",False)
        self.assertGreater(self.host._voice_context["generation"],generation)
        self.assertEqual(self.host.stopped,["voice-chat"])
        self.assertTrue(self.host.running["other-chat"])
        self.assertEqual(self.host._voice.status()["text"],"Actually keep the small pots")
        monitor.result("Actually keep the small pots by the path",True)
        self.assertEqual(self.host.submitted[-1][1],"Actually keep the small pots by the path")
        monitor.result("Old late transcript",True)
        self.assertEqual(len(self.host.submitted),2)

    def test_end_voice_revokes_late_results_and_closes_shared_audio(self):
        self.start();adapter=self.adapters[-1];audio=self.host._voice_context["audio"]
        adapter.result("Do not submit after stopping",False)
        self.host.end_voice();adapter.result("Do not submit after stopping",True)
        self.assertEqual(self.host.submitted,[]);self.assertTrue(audio.closed)
        self.assertIsNone(self.host._voice_context)
        self.host._speaker.set_output.assert_called_with(None)

    def test_session_wake_never_submits_ambient_words(self):
        self.start(wake=True)
        self.adapters[-1].result("Background conversation",True)
        self.assertEqual(self.host.submitted,[])
        self.adapters[-1].result("Hey April, show me the plan",True)
        self.assertEqual(self.host.submitted[-1][1],"show me the plan")
        self.adapters[-1].result("Unrelated room speech",False)
        self.assertEqual(self.host.stopped,[])
        self.assertEqual(len(self.host.submitted),1)

    def test_unavailable_native_processing_does_not_open_a_microphone(self):
        with patch("native_duplex.DuplexAudio",side_effect=VoiceError("Native echo cancellation unavailable")):
            result=self.host.start_voice("voice-chat","model",{},"en-US","interrupt")
        self.assertIn("unavailable",result["error"])
        self.assertEqual(self.adapters,[]);self.assertIsNone(self.host._voice_context)

    def test_active_realtime_session_prevents_second_microphone_session(self):
        self.host._realtime_voice=SimpleNamespace(status=lambda:{"active":True})
        result=self.host.start_voice("voice-chat","model",{},"en-US","interrupt")
        self.assertIn("current voice session",result["error"])
        self.assertEqual(self.adapters,[])
        self.assertIsNone(self.host._voice_context)

    def test_stale_listener_error_cannot_end_new_utterance(self):
        self.start();old=self.adapters[-1];old.result("First request",True)
        current=self.host._voice
        old.error("Old microphone error")
        self.assertIs(self.host._voice,current)
        self.assertIsNotNone(self.host._voice_context)

    def test_resume_uses_own_chat_activity_and_playback_failures_stop_safely(self):
        self.start();self.adapters[-1].result("First request",True)
        context=self.host._voice_context;generation=context["generation"]
        self.host.running["voice-chat"]=False;self.host.running["other-chat"]=True
        self.host._resume_voice(generation)
        self.assertFalse(context["monitor"])
        self.host._speaker.speaking.side_effect=RuntimeError("Device gone")
        self.host._resume_voice(generation)
        self.assertIsNone(self.host._voice_context)
        self.assertIn("playback status",self.host.error)
        self.assertTrue(self.host.running["other-chat"])


class NativeGraphBoundaryTests(unittest.TestCase):
    def test_failed_echo_cancellation_never_installs_capture_or_plays(self):
        node=SimpleNamespace(setVoiceProcessingEnabled_error_=Mock(return_value=(False,None)),
            isVoiceProcessingEnabled=Mock(return_value=False),removeTapOnBus_=Mock(),installTapOnBus_bufferSize_format_block_=Mock())
        engine=SimpleNamespace(inputNode=lambda:node,stop=Mock())
        audio=SimpleNamespace(AVAudioEngine=SimpleNamespace(alloc=lambda:SimpleNamespace(init=lambda:engine)))
        modules={"AVFoundation":audio,"Foundation":SimpleNamespace(NSNotificationCenter=object,NSOperationQueue=object),
            "PyObjCTools":SimpleNamespace(AppHelper=SimpleNamespace(callAfter=lambda fn,*args:fn(*args)))}
        with patch("native_duplex.sys.platform","darwin"),patch.dict("sys.modules",modules):
            graph=DuplexAudio()
            with self.assertRaisesRegex(VoiceError,"echo cancellation"):
                graph.start(lambda *_:None,lambda *_:None,object())
        node.installTapOnBus_bufferSize_format_block_.assert_not_called()
        self.assertFalse(graph.health()["voice_processing"])

    def test_pcm_converter_uses_pyobjc_out_status_and_rejects_bad_rates(self):
        source_format=SimpleNamespace(sampleRate=lambda:22050.0)
        source=SimpleNamespace(format=lambda:source_format,frameLength=lambda:1024)
        output=object();calls=[]
        def convert(destination,error,provider):
            calls.append(provider(1024,None));calls.append(provider(1024,None))
            self.assertIs(destination,output)
            return (1,None)
        converter=SimpleNamespace(convertToBuffer_error_withInputFromBlock_=convert)
        graph=DuplexAudio.__new__(DuplexAudio);graph.converter=None;graph.format=object()
        graph.audio=SimpleNamespace(AVAudioConverter=SimpleNamespace(alloc=lambda:SimpleNamespace(initFromFormat_toFormat_=lambda *_:converter)),
            AVAudioPCMBuffer=SimpleNamespace(alloc=lambda:SimpleNamespace(initWithPCMFormat_frameCapacity_=lambda *_:output)),
            AVAudioConverterInputStatus_NoDataNow=1,AVAudioConverterInputStatus_HaveData=0,AVAudioConverterOutputStatus_Error=3)
        self.assertIs(graph._converted(source),output)
        self.assertEqual(calls,[(source,0),(None,1)])
        source_format.sampleRate=lambda:float("nan")
        with self.assertRaises(VoiceError):graph._converted(source)


if __name__=="__main__":unittest.main()
