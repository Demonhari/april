"""Offline tests for independent chats, scoped updates and optional side chat."""
import asyncio
import json
import os
from pathlib import Path
import socket
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch

from chat import ChatError
from desktop_workspace import DesktopWorkspace
from parallel_task_capabilities import GroupStore
from schedules import ScheduleError
from side_chat import SideChat
from tests import test_task_runtime as tasks, test_schedules as timing
from tests.test_desktop_upgrade import FakeAX
from tests import test_voice_concurrent_tasks as voices
from turn_assistance import project_handoff


class WatchTests(unittest.TestCase):
    setUp = timing.ScheduleTests.setUp

    def watch(self, limit=3, match=""):
        return self.schedules.add("alice","Check","Observe evidence","model",["gmail"],False,
                                  timing.WHEN,300,limit=limit,match=match)

    def check(self, index, result):
        when = timing.NOW+index*300
        row = self.schedules.claim("alice",when)
        chat = self.store.create("alice")
        watch = self.schedules.observe("alice",row["id"],[{"result":result}],chat)
        self.schedules.finish("alice",row["id"],chat,now=when)
        return watch

    def test_stop_on_change_and_prevent_silent_expansion(self):
        watch = self.watch()
        with self.assertRaises(ScheduleError):
            self.schedules.configure_monitor("alice",watch,"always")
        self.assertEqual(self.check(0,{"text":"first"})["state"],"baseline")
        self.assertEqual(self.check(1,{"text":"second"})["state"],"changed")
        row = self.schedules.list("alice")[0]
        self.assertEqual((row["watch_count"],row["watch_stop"],row["enabled"]),(2,"changed",0))
        with self.assertRaises(ScheduleError):
            self.schedules.update("alice",watch,True)
        self.assertIsNone(self.schedules.claim("alice",timing.NOW+800))

    def test_limit_counts_failed_reads(self):
        self.watch(1,"ready")
        observation = self.check(0,{"error":"ready"})
        self.assertEqual(observation["state"],"no_evidence")
        self.assertTrue(observation["notify"])
        self.assertEqual(self.schedules.list("alice")[0]["watch_stop"],"limit reached")

    def test_literal_stop_and_validation(self):
        for limit in (True,0,101):
            with self.assertRaises(ScheduleError):
                self.watch(limit,"ready")
        self.watch(4,"ready")
        self.assertTrue(self.check(0,{"text":"READY"})["notify"])
        self.assertEqual(self.schedules.list("alice")[0]["watch_stop"],"matched")


class IntegrationTests(unittest.TestCase):
    setUp = tasks.TaskBridgeTests.setUp
    tearDown = tasks.TaskBridgeTests.tearDown
    wait_until = tasks.TaskBridgeTests.wait_until
    live = voices.ConcurrentTaskTests.live

    def test_groups_can_be_steered_individually_without_composer_materials(self):
        app = self.bridge
        gate = threading.Event()
        results = {}
        async def respond(account,model,prompt,delta,**kwargs):
            options = kwargs["options"]
            while not gate.is_set():
                await asyncio.sleep(.005)
            options["_drain_followups"]()
            results[prompt[-1]["content"]] = options["research_domains"]
            delta("output of "+prompt[-1]["content"])
        app.pending_files = [{"name":"stay.txt"}]
        with patch("app.chat_with_tools",respond):
            group = app.start_parallel_chats(["one","two"],"model",True,["example.com"])["value"]
            try:
                target = group["results"][0]["chat_id"]
                self.assertEqual(len(app.tasks.active()),2)
                self.assertEqual(len(app.pending_files),1)
                self.assertIn("error",app.parallel_chats(group["batch"]))
                task = app.tasks.active("owner",target)[0]
                self.assertIn("error",app.revise_research(target,"wrong",[],"focus"))
                self.assertIn("error",app.revise_research(target,task.id,["http://bad"],"focus"))
                self.assertTrue(app.revise_research(target,task.id,["nasa.gov"],"new focus")["value"])
            finally:
                gate.set()
            self.wait_until(lambda:not app.busy)
        self.assertEqual(results,{"one":["nasa.gov"],"two":["example.com"]})
        draft = app.parallel_chats(group["batch"])["value"]
        for text in ("output of one","output of two"):
            self.assertIn(text,draft)
        with self.assertRaises(ChatError):
            GroupStore(app.store).draft("different",group["batch"])

    def test_plan_is_unsent_and_without_search(self):
        async def make(account,model,prompt,delta,options):
            self.assertEqual(options,{"web":False})
            delta("Compare sources")
        with patch("parallel_task_capabilities.stream",make):
            self.assertEqual(self.bridge.draft_research_plan("Check this","model")["value"],"Compare sources")
        self.assertFalse(self.bridge.store.messages("owner",self.chat))

    def test_voice_correction_is_text_only_and_consumed_once(self):
        app = self.bridge
        session, review = self.live()
        target = app.store.create("owner")
        task = app.tasks.start("owner",target,{})
        task.saved_chat = True
        args = (review["id"],0,self.chat,"Focus on tests",task.id)
        try:
            self.assertIn("error",app.steer_realtime_task(*args[:-1],"wrong"))
            self.assertTrue(app.steer_realtime_task(*args)["value"]["queued"])
            self.assertIn("error",app.steer_realtime_task(*args))
            self.assertTrue(session.status()["active"])
            self.assertEqual([r["body"] for r in app.task_followups(target)["value"]],["Focus on tests"])
        finally:
            app.tasks.finish(task,"stopped")

    def test_appshot_review_and_atomic_output(self):
        app = self.bridge
        adapter = FakeAX()
        app.desktop = DesktopWorkspace("owner",[{"name":"Editor","pid":122}],app._confirm_native,adapter)
        approval = app._window.create_confirmation_dialog
        approval.return_value = False
        self.assertIn("error",app.capture_appshot())
        self.assertEqual(app.pending_files,[])
        approval.return_value = True
        result = app.capture_appshot()["value"]
        self.assertIn("Original",result["preview"])
        self.assertNotIn("never read",result["preview"])
        self.assertEqual([f["part"]["type"] for f in app.pending_files],["input_image","input_text"])
        self.assertEqual(self.bridge.store.messages("owner",self.chat),[])

    def test_side_panel_direct_message_and_release(self):
        app = self.bridge
        app._side_chat = panel = SideChat(app,"model")
        async def respond(account,model,prompt,delta,**kwargs):
            self.assertIn("untrusted data",str(prompt))
            delta("Answer")
        payload = dict(op="ask",prompt="Question?",origin="https://example.org",excerpt="text",thread="")
        with patch("app.chat_with_tools",respond):
            accepted = panel.exchange(payload)
            self.wait_until(lambda:not app.busy)
        request = dict(op="reply",ticket=accepted["ticket"])
        self.assertEqual(panel.exchange(request)["text"],"Answer")
        with self.assertRaises(ChatError):
            panel.exchange(request)
        panel.close()
        with self.assertRaises(ChatError):
            panel.exchange(payload)

    def test_side_panel_real_local_socket_exact_reply_and_replay(self):
        try:
            with socket.socket(socket.AF_UNIX):
                pass
        except PermissionError:
            self.skipTest("The local execution environment denies Unix sockets.")
        app = self.bridge
        app._side_chat = panel = SideChat(app,"model")
        with tempfile.TemporaryDirectory() as root:
            sock = Path(root)/"app.sock"
            panel.start(Path(root))
            def rpc(value):
                with socket.socket(socket.AF_UNIX) as client:
                    client.settimeout(5)
                    client.connect(str(sock))
                    body = json.dumps(value).encode()
                    client.sendall(struct.pack("=I",len(body))+body)
                    with client.makefile("rb") as stream:
                        size, = struct.unpack("=I",stream.read(4))
                        return json.loads(stream.read(size))
            async def respond(account,model,prompt,delta,**kwargs):
                self.assertNotIn("local draft",str(prompt))
                self.assertIn("untrusted data",str(prompt))
                delta("Reviewed answer")
            try:
                self.assertEqual(sock.stat().st_mode & 0o777,0o600)
                app.pending_files=[{"name":"local draft"}]
                payload=dict(op="ask",prompt="What is this?",origin="https://example.org",excerpt="example",thread="")
                self.assertIn("error",rpc({**payload,"origin":"https://example.org/?query"}))
                self.assertIn("error",rpc({**payload,"extras":"more"}))
                with patch("app.chat_with_tools",respond):
                    accepted = rpc(payload)
                    self.wait_until(lambda:not app.busy)
                self.assertEqual(len(app.pending_files),1)
                request = dict(op="reply",ticket=accepted["ticket"])
                app._window.create_confirmation_dialog.return_value = False
                self.assertIn("error",rpc(request))
                app._window.create_confirmation_dialog.return_value = True
                self.assertEqual(rpc(request)["text"],"Reviewed answer")
                self.assertIn("error",rpc(request))
            finally:
                panel.close()
            self.assertFalse(sock.exists())

    def test_resume_two_topics_retains_both_and_excludes_unrelated(self):
        store = self.bridge.store
        store.save_project("owner","Personal","")
        for question in ("Optimize billing","Add voice","New sidebar"):
            chat = store.create("owner","Personal")
            mid,*_ = store.begin_turn("owner",chat,question)
            store.save("owner",chat,mid,"Result for "+question,"complete")
        result = project_handoff(store.db,"owner","Personal",self.chat,"Resume voice and billing")
        self.assertIn("Add voice",result)
        self.assertIn("Optimize billing",result)
        self.assertNotIn("sidebar",result)


class MediaClipTests(unittest.TestCase):
    def test_clip_duration_restrictions_precede_disclosure(self):
        from audio_review import review_recording_clip
        from native_voice import VoiceError
        for start,seconds in [(-1,2),(True,15),(0,301),(1,0)]:
            with self.assertRaises(VoiceError):
                review_recording_clip("unavailable","en-US",start,seconds,None)

    def test_selected_clip_real_decoding_and_transient_wave(self):
        import shutil
        import wave
        from audio_review import review_recording_clip
        if not all(shutil.which(cmd) for cmd in ("ffmpeg","ffprobe")):
            self.skipTest("Local FFmpeg and FFprobe required.")
        paths = []
        def recognize(path,locale):
            paths.append(path)
            with wave.open(str(path),"rb") as clip:
                self.assertEqual(clip.getnframes(),16000)
                self.assertEqual(clip.readframes(10),bytes([10,0])*10)
            return {"on_device":True,"text":"reviewed result"}
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)/"input.wav"
            with wave.open(str(src),"wb") as clip:
                clip.setparams((1,2,16000,0,"NONE","not compressed"))
                clip.writeframes(bytes(32000)+bytes([10,0])*16000+bytes(32000))
            result = review_recording_clip(src,"en-US",1,1,recognize)
            self.assertEqual(result["seconds"],1)
            self.assertFalse(paths[0].exists())
            self.assertEqual(result["name"],src.name)
            self.assertNotIn("data",result)


class NativeHostTests(unittest.TestCase):
    def test_install_remove_exact_origin_and_framing(self):
        import io
        from scripts.install_sidechat import install
        from scripts.sidechat_host import receive
        ident = "a"*32
        with tempfile.TemporaryDirectory() as root, patch("scripts.install_sidechat.Path.home", return_value=Path(root)):
            with self.assertRaises(ValueError):
                install("chrome","other")
            for browser in ("chrome","edge"):
                install(browser,ident)
                manifest, = list(Path(root).rglob("local.april.sidechat.json"))
                conf = json.loads(manifest.read_text())
                self.assertEqual(conf["allowed_origins"],["chrome-extension://"+ident+"/"])
                host = Path(conf["path"])
                self.assertEqual(host.stat().st_mode & 0o777,0o700)
                with self.assertRaises(ValueError):
                    install(browser,"b"*32,True)
                install(browser,ident,True)
                self.assertFalse(host.exists())
                self.assertFalse(manifest.exists())
        self.assertEqual(receive(io.BytesIO(struct.pack("=I",2)+b"{}"),10),b"{}")
        with self.assertRaises(ValueError):
            receive(io.BytesIO(struct.pack("=I",11)),10)
        with self.assertRaises(EOFError):
            receive(io.BytesIO(struct.pack("=I",5)+b"{}"),10)
