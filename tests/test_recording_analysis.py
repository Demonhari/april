"""Recording API contracts, immutable sources and cancellation boundaries."""
import asyncio
import base64
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import wave
from unittest.mock import Mock, patch

import httpx

from chat import ChatError
from model_capabilities import public_model, reasoning_levels
from recording_analysis import RecordingAnalysis, RecordingError, MODEL, SERVICE, MAX_OUTPUT_TOKENS, read_recording
from recording_decoder import probe_recording, read_segment, validate_segment
from workspace import WorkspaceStore


class Keys:
    def __init__(self): self.values = {}
    def get_password(self, service, key): return self.values.get((service, key))
    def set_password(self, service, key, value): self.values[service, key] = value
    def delete_password(self, service, key): self.values.pop((service, key), None)


def wav_bytes():
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1); stream.setsampwidth(2); stream.setframerate(16000)
        stream.writeframes(b"\0\0" * 1600)
    return output.getvalue()


def answer(text="Observed sound at 00:01."):
    return {"status": "completed", "output": [{"type": "message", "status": "completed", "role": "assistant",
            "content": [{"type": "output_text", "text": text}]}]}


class RecordingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store=WorkspaceStore(":memory:");self.addCleanup(self.store.db.close)
        self.owner="owner";self.chat=self.store.create(self.owner)
        self.other_chat=self.store.create(self.owner)
        self.keys=Keys();self.service=RecordingAnalysis(self.store,self.keys)
        self.token="sk-"+"a"*30;self.service.connect(self.owner,self.token)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"recording.wav";self.path.write_bytes(wav_bytes())
        self.record=self.service.prepare(self.owner,self.chat,self.path,probe=lambda *_,**__: {"duration_seconds":.1,"has_audio":True})

    async def test_inline_audio_exact_contract_no_oauth_upload_or_retry(self):
        requests=[];reviews=[]
        def respond(request):
            requests.append(request)
            self.assertEqual(str(request.url),"https://api.openai.com/v1/responses")
            self.assertEqual(request.headers["authorization"],"Bearer "+self.token)
            payload=json.loads(request.content)
            self.assertEqual(payload["model"],MODEL)
            self.assertEqual(payload["max_output_tokens"],MAX_OUTPUT_TOKENS)
            self.assertIs(payload["store"],False)
            self.assertNotIn("previous_response_id",payload)
            self.assertNotIn("tools",payload)
            part=payload["input"][0]["content"][0]
            self.assertEqual(part["type"],"input_audio")
            self.assertEqual(base64.b64decode(part["audio_url"].split(",")[1]),wav_bytes())
            return httpx.Response(200,json=answer())
        result=await self.service.analyze(self.owner,self.chat,self.record["id"],"What sound?",lambda review:reviews.append(review) or True,transport=httpx.MockTransport(respond))
        self.assertEqual(len(requests),1);self.assertEqual(len(reviews),1)
        self.assertEqual(result["status"],"complete");self.assertEqual(result["source"]["sha256"],self.record["sha256"])
        self.assertNotIn("data",result["source"])
        self.assertEqual(len(self.service.results(self.owner,self.chat)),1)
        self.assertEqual(self.service.results(self.owner,self.other_chat),[])
        with self.assertRaises(RecordingError): self.service.result(self.owner,self.other_chat,result["id"])
        self.assertNotIn(self.token,json.dumps(result))

    async def test_declined_changed_connection_and_wrong_chat_never_send(self):
        def network(_): self.fail("No request should be sent")
        transport=httpx.MockTransport(network)
        with self.assertRaisesRegex(RecordingError,"declined"):
            await self.service.analyze(self.owner,self.chat,self.record["id"],"Question",lambda _:False,transport=transport)
        def replace(_): self.service.connect(self.owner,"sk-"+"b"*30);return True
        with self.assertRaisesRegex(RecordingError,"connection changed"):
            await self.service.analyze(self.owner,self.chat,self.record["id"],"Question",replace,transport=transport)
        with self.assertRaises(RecordingError):
            await self.service.analyze(self.owner,self.other_chat,self.record["id"],"Question",lambda _:True,transport=transport)
        with self.assertRaises(ChatError):
            await self.service.analyze("another",self.chat,self.record["id"],"Question",lambda _:True,transport=transport)

    async def test_http_failure_incomplete_and_tool_outputs_never_become_results(self):
        for response in (httpx.Response(429,json={"error":self.token}),
                         httpx.Response(200,content=b'{"status":"completed","output":[],"extra":NaN}'),
                         httpx.Response(200,json=[answer()]),
                         httpx.Response(200,json={"status":"incomplete","output":answer()["output"]}),
                         httpx.Response(200,json={"status":"completed","output":[{"type":"function_call","name":"read_file","arguments":"/private"}]})):
            with self.subTest(response=response),self.assertRaises(RecordingError):
                await self.service.analyze(self.owner,self.chat,self.record["id"],"Question",lambda _:True,transport=httpx.MockTransport(lambda _:response))
        self.assertEqual(self.service.results(self.owner,self.chat),[])

    def video(self):
        self.path=Path(self.tmp.name)/"video.mp4";self.path.write_bytes(b"\x00\x00\x00\x20ftyp"+b"x"*32)
        return self.service.prepare(self.owner,self.chat,self.path,probe=lambda *_,**__: {"duration_seconds":10.,"has_audio":True,"width":640,"height":360,"source_fps":30.})

    async def test_video_requests_only_selected_source_and_replays_exact_outputs(self):
        record=self.video();requests=[];seen=[]
        meta={"type":"video_metadata_call","id":"vmeta_1","call_id":"call_meta","execution":"client","status":"completed","video_id":record["id"]}
        read={"type":"video_read_call","id":"vrc_1","call_id":"call_read","execution":"client","status":"completed","video_id":record["id"],"start_seconds":1,"end_seconds":2,"modalities":["frames","audio"],"frames":{"fps":1,"size":{"width":320,"height":180}},"compression":.05}
        def respond(request):
            value=json.loads(request.content);requests.append(value)
            if len(requests)==1:
                self.assertEqual(value["tools"],[{"type":"video_read","execution":"client"}])
                return httpx.Response(200,json={"status":"completed","output":[meta,read]})
            self.assertEqual(value["input"][1:3],[meta,read])
            self.assertEqual(value["input"][3]["call_id"],"call_meta")
            self.assertEqual(value["input"][4]["call_id"],"call_read")
            self.assertEqual(value["input"][4]["output"]["audio"]["start_seconds"],1)
            return httpx.Response(200,json=answer("At 00:01 a sound follows the visible event."))
        def decoder(raw,metadata,call,check):
            check();seen.append(call)
            return {"frames":[{"timestamp_seconds":1,"image_url":"data:image/jpeg;base64,eA=="}],"audio":{"start_seconds":1,"audio_url":"data:audio/wav;base64,eA=="}}
        result=await self.service.analyze(self.owner,self.chat,record["id"],"Compare sound and motion",lambda _:True,transport=httpx.MockTransport(respond),decoder=decoder)
        self.assertEqual(len(seen),1);self.assertEqual(result["requests"],2)
        self.assertEqual(result["video_reads"][0]["frame_count"],1)
        self.assertEqual(result["video_reads"][0]["frame_times_seconds"],[1])
        self.assertTrue(result["video_reads"][0]["audio_returned"])
        self.assertNotIn("data:",json.dumps(result))

    async def test_foreign_video_id_and_cancelled_decode_cannot_store_or_continue(self):
        record=self.video()
        call={"type":"video_read_call","call_id":"call_read","execution":"client","video_id":"foreign"}
        def reply(_):return httpx.Response(200,json={"status":"completed","output":[call]})
        def decoder(*_,**__):self.fail("Foreign recording must not decode")
        with self.assertRaisesRegex(RecordingError,"invalid"):
            await self.service.analyze(self.owner,self.chat,record["id"],"Question",lambda _:True,transport=httpx.MockTransport(reply),decoder=decoder)
        call["video_id"]=record["id"]
        def cancel(*_,**__):self.service.cancelled.set();return {"frames":[]}
        with self.assertRaisesRegex(RecordingError,"cancelled"):
            await self.service.analyze(self.owner,self.chat,record["id"],"Question",lambda _:True,transport=httpx.MockTransport(reply),decoder=cancel)
        self.assertEqual(self.service.results(self.owner,self.chat),[])

    def test_symlinks_formats_credentials_and_catalog_entitlements(self):
        link=Path(self.tmp.name)/"link.wav";link.symlink_to(self.path)
        with self.assertRaises(RecordingError):read_recording(link)
        self.path.write_bytes(b"not audio")
        with self.assertRaises(RecordingError):read_recording(self.path)
        for token in ("oauth-token",self.token+"\n",""):
            with self.assertRaises(RecordingError):self.service.connect(self.owner,token)
        self.assertEqual(public_model({"slug":"gpt-6.3-astra"})["context_window"],1050000)
        self.assertEqual(reasoning_levels({"slug":"gpt-6.3-astra","supports_reasoning":False}),[])
        self.assertEqual(reasoning_levels({"slug":"gpt-6.3-astra-fake"}),[])
        self.assertNotIn("audio",public_model({"slug":"gpt-6.3-astra"}))

    def test_expired_recording_is_released(self):
        self.service.prepared[self.record["id"]]["expires"]=0
        with self.assertRaises(RecordingError):self.service._selected(self.owner,self.chat,self.record["id"])
        self.assertEqual(self.service.prepared,{})


class RecordingDecoderTests(unittest.TestCase):
    def test_segment_bounds_refuse_nonfinite_injection_and_large_reads(self):
        metadata={"duration_seconds":100,"width":640,"height":480,"has_audio":True}
        valid={"start_seconds":0,"end_seconds":2,"modalities":["frames"],"frames":{"fps":2,"size":{"width":320,"height":240}}}
        self.assertEqual(validate_segment(valid,metadata)["count"],4)
        bads=[{**valid,"start_seconds":float("nan")},{**valid,"end_seconds":90},
              {**valid,"modalities":[{}]},
              {**valid,"frames":{"fps":8,"size":{"width":320,"height":240}}},
              {**valid,"frames":{"fps":"2;cat /etc/passwd","size":{"width":320,"height":240}}},
              {**valid,"frames":{"fps":2,"size":{"width":True,"height":240}}},
              {**valid,"frames":{"fps":2,"size":{"width":320,"height":240},"crop":{"x":500,"y":0,"width":320,"height":240}}}]
        for call in bads:
            with self.subTest(call=call),self.assertRaises(RecordingError):validate_segment(call,metadata)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg is not installed")
    def test_real_local_decoder_reads_video_and_audio_using_only_pipes(self):
        raw=Path(__file__).with_name("fixtures").joinpath("video_sample.mp4").read_bytes()
        metadata=probe_recording(raw,video=True)
        self.assertEqual((metadata["width"],metadata["height"]),(160,90))
        call={"start_seconds":.1,"end_seconds":.6,"modalities":["frames","audio"],"frames":{"fps":2,"size":{"width":160,"height":90}}}
        result=read_segment(raw,metadata,call)
        self.assertEqual(len(result["frames"]),1);self.assertNotIn("audio",result)
        self.assertTrue(.1<=result["frames"][0]["timestamp_seconds"]<.6)
        self.assertEqual(probe_recording(wav_bytes())["duration_seconds"],.1)
        # Generate a tiny local sound-and-motion source to exercise the actual
        # soundtrack branch; the checked-in sample intentionally has no audio.
        generated=subprocess.run([shutil.which("ffmpeg"),"-v","error","-f","lavfi","-i",
            "color=c=black:s=160x90:r=10:d=1","-f","lavfi","-i","sine=frequency=440:duration=1",
            "-shortest","-threads","1","-c:v","mpeg4","-c:a","aac","-movflags","frag_keyframe+empty_moov",
            "-f","mp4","pipe:1"],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10,check=True).stdout
        metadata=probe_recording(generated,video=True)
        self.assertTrue(metadata["has_audio"])
        sound=read_segment(generated,metadata,call)["audio"]
        self.assertEqual(sound["start_seconds"],.1)
        with wave.open(io.BytesIO(base64.b64decode(sound["audio_url"].split(",",1)[1])),"rb") as stream:
            self.assertEqual((stream.getnchannels(),stream.getsampwidth(),stream.getframerate()),(1,2,16000))
            self.assertEqual(len(stream.readframes(8001)),16000)

    def test_decoder_cannot_open_external_protocols_or_shell_commands(self):
        class Reply:
            returncode=0
            stdout=b'{"format":{"duration":"1"},"streams":[{"codec_type":"video","width":16,"height":16,"avg_frame_rate":"1/1"}]}'
        with patch("recording_decoder.shutil.which",return_value="/trusted/ffprobe"),patch("recording_decoder.subprocess.run",return_value=Reply()) as run:
            probe_recording(b"selected bytes",video=True)
        args,kwargs=run.call_args
        self.assertEqual(args[0][args[0].index("-protocol_whitelist")+1],"pipe")
        self.assertEqual(args[0][-1],"pipe:0");self.assertEqual(kwargs["input"],b"selected bytes")
        self.assertTrue(kwargs["close_fds"]);self.assertNotIn("shell",kwargs)


class RecordingBridgeTests(unittest.TestCase):
    # Use the application's offline bridge setup without inheriting unrelated
    # capability tests. These cases exercise the composed native lifecycle.
    from tests.test_capability_integration import CapabilityIntegrationTests as _Fixture
    setUp=_Fixture.setUp
    tearDown=_Fixture.tearDown

    def prepare(self):
        path=Path(self.temp.name)/"selected.wav";path.write_bytes(wav_bytes())
        self.bridge.recording_analysis.connect("owner","sk-"+"x"*30)
        return self.bridge.recording_analysis.prepare("owner",self.chat,path,
            probe=lambda *_,**__: {"duration_seconds":.1,"has_audio":True})

    def test_optional_keychain_state_is_cached_and_signed_out_state_has_no_reads(self):
        with patch.object(self.bridge.recording_analysis,"connected",return_value=False) as read:
            self.bridge._recording_analysis_state();self.bridge._recording_analysis_state()
            read.assert_called_once_with("owner")
            self.bridge.owner=None
            self.assertFalse(self.bridge._recording_analysis_state()["recording_analysis"]["connected"])
            read.assert_called_once()
        self.bridge.owner="owner";self.bridge._capability_cache.clear()
        with patch.object(self.bridge.recording_analysis,"connected",side_effect=RuntimeError("Keychain private detail")):
            state=self.bridge._recording_analysis_state()["recording_analysis"]
        self.assertIn("Reconnect",state["error"])
        self.assertNotIn("private detail",json.dumps(state))

    def test_native_review_discloses_model_billing_budget_and_attaches_only_explicitly(self):
        from tests.test_capability_integration import ImmediateThread
        record=self.prepare();client=httpx.AsyncClient
        def factory(**kwargs):
            kwargs["transport"]=httpx.MockTransport(lambda _:httpx.Response(200,json=answer()))
            return client(**kwargs)
        with patch("recording_analysis.httpx.AsyncClient",side_effect=factory),patch("recording_analysis_capabilities.threading.Thread",ImmediateThread):
            result=self.bridge.recording_start(self.chat,record["id"],"Describe the sound")
        self.assertEqual(result["value"]["status"],"complete")
        review=self.bridge._window.create_confirmation_dialog.call_args.args[1]
        for expected in (MODEL,record["sha256"],"Describe the sound","Separate OpenAI API charges",str(MAX_OUTPUT_TOKENS)):
            self.assertIn(expected,review)
        self.assertEqual(self.bridge.pending_files,[])
        status=self.bridge.recording_status(self.chat)["value"]
        self.assertEqual(len(status["results"]),1)
        self.assertIn("value",self.bridge.recording_attach_result(self.chat,status["results"][0]["id"]))
        self.assertEqual(len(self.bridge.pending_files),1)
        self.assertEqual(self.bridge.store.messages("owner",self.chat),[])

    def test_failed_worker_releases_job_and_account_reset_discards_source(self):
        record=self.prepare()
        with patch("recording_analysis_capabilities.threading.Thread") as thread:
            thread.return_value.start.side_effect=RuntimeError("worker unavailable")
            value=self.bridge.recording_start(self.chat,record["id"],"Question")
        self.assertIn("could not start",value["error"])
        self.assertIsNone(self.bridge._recording_job)
        self.bridge._reset_recording_analysis()
        self.assertEqual(self.bridge.recording_analysis.prepared,{})
        self.assertTrue(self.bridge.recording_analysis.cancelled.is_set())

    def test_cancel_is_scoped_and_disconnect_clears_private_in_memory_state(self):
        record=self.prepare()
        job={"id":"job","owner":"owner","chat_id":self.chat,"status":"running"}
        self.bridge._recording_job=job
        other=self.bridge.store.create("owner")
        self.bridge.recording_cancel(other)
        self.assertEqual(job["status"],"running")
        self.bridge.recording_cancel(self.chat)
        self.assertEqual(job["status"],"cancelled")
        self.assertTrue(self.bridge.recording_analysis.cancelled.is_set())
        self.assertIn("value",self.bridge.recording_disconnect())
        self.assertFalse(self.bridge.recording_analysis.connected("owner"))
        self.assertEqual(self.bridge.recording_analysis.prepared,{})
        self.assertIsNone(self.bridge._recording_job)

    def test_cancelled_worker_cannot_resume_after_a_new_job_clears_the_cancel_event(self):
        record=self.prepare();workers=[];requests=[];client=httpx.AsyncClient
        class DeferredThread:
            def __init__(self,target,**_):self.target=target
            def start(self):workers.append(self.target)
        def respond(request):
            requests.append(request)
            return httpx.Response(200,json=answer())
        def factory(**kwargs):
            kwargs["transport"]=httpx.MockTransport(respond)
            return client(**kwargs)
        with patch("recording_analysis_capabilities.threading.Thread",DeferredThread):
            first=self.bridge.recording_start(self.chat,record["id"],"Old question")["value"]
            self.bridge.recording_cancel(self.chat)
            second=self.bridge.recording_start(self.chat,record["id"],"New question")["value"]
        self.assertNotEqual(first["id"],second["id"])
        with patch("recording_analysis.httpx.AsyncClient",side_effect=factory):
            workers[1]()
            workers[0]()
        self.assertEqual(len(requests),1)
        self.assertEqual(self.bridge._recording_job["status"],"complete")
        results=self.bridge.recording_analysis.results("owner",self.chat)
        self.assertEqual(len(results),1)
        self.assertEqual(results[0]["question"],"New question")


if __name__=="__main__":unittest.main()
