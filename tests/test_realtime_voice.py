"""Offline protocol, privacy and native-boundary regressions; no microphone/API."""
import asyncio
import base64
import copy
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from realtime_voice import (RealtimeKeys, RealtimeSession, RealtimeVoiceError,
    session_configuration, validate_configuration, websocket_connection, SERVICE, ENDPOINT, MODEL)
from native_realtime_audio import float_pcm16, pcm16_float
from realtime_voice_capabilities import RealtimeVoiceCapabilitiesMixin


class Keychain:
    def __init__(self): self.values = {}
    def get_password(self, service, key): return self.values.get((service, key))
    def set_password(self, service, key, value): self.values[service, key] = value
    def delete_password(self, service, key): del self.values[service, key]


class Socket:
    def __init__(self): self.incoming = asyncio.Queue(); self.sent = []; self.closed = False
    async def send(self, value): self.sent.append(json.loads(value))
    async def recv(self): return await self.incoming.get()
    async def __aenter__(self): return self
    async def __aexit__(self, *_): self.closed = True
    def feed(self, value): self.incoming.put_nowait(json.dumps(value))


class Audio:
    def __init__(self): self.starts = 0; self.closed = False; self.played = []; self.interruptions = []; self.callback = None
    def start(self, callback, error): self.starts += 1; self.callback = callback
    def play(self, pcm, item): self.played.append((pcm, item))
    def interrupt(self, item): self.interruptions.append(item); return 125
    def close(self): self.closed = True


async def until(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(.002)


class RealtimeProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.audio, self.socket = Audio(), Socket()
        self.connections = []
        def connect(token, owner):
            self.connections.append((token, owner)); return self.socket
        self.session = RealtimeSession("sk-" + "x" * 30, "owner", self.audio, connector=connect)
        self.session._used = True
        self.task = asyncio.create_task(self.session.run())

    async def asyncTearDown(self):
        self.session.stop()
        await self.task

    async def ready(self):
        self.socket.feed({"type": "session.created"})
        self.socket.feed({"type": "session.updated", "session": session_configuration("marin")["session"]})
        await until(lambda: self.session._ready)

    async def test_microphone_waits_for_exact_configuration_and_no_tools_or_history_are_sent(self):
        await asyncio.sleep(.01)
        self.assertEqual(self.audio.starts, 0)
        self.socket.feed({"type": "session.created"})
        await until(lambda: self.socket.sent)
        self.assertEqual(self.audio.starts, 0)
        self.assertEqual(self.socket.sent[0]["session"]["tools"], [])
        self.assertIsNone(self.socket.sent[0]["session"]["audio"]["input"]["transcription"])
        self.socket.feed({"type": "session.updated", "session": session_configuration("marin")["session"]})
        await until(lambda: self.session._ready)
        self.assertEqual(self.audio.starts, 1)
        self.assertNotIn("sk-", json.dumps(self.session.status()))

    async def test_rejected_format_never_opens_microphone(self):
        value = session_configuration("marin")["session"]
        value["audio"]["output"]["format"] = {"type": "audio/pcmu"}
        self.socket.feed({"type": "session.created"})
        self.socket.feed({"type": "session.updated", "session": value})
        await self.task
        self.assertEqual(self.audio.starts, 0)
        self.assertIn("not opened", self.session.status()["error"])

    async def test_mute_discards_queued_audio_and_ending_prevents_late_callbacks(self):
        await self.ready()
        self.session.input_audio(b"\x01\x00" * 100)
        self.session.mute(True)
        await until(lambda: any(e["type"] == "input_audio_buffer.clear" for e in self.socket.sent))
        self.assertFalse(any(e["type"] == "input_audio_buffer.append" for e in self.socket.sent))
        self.session.input_audio(b"\x02\x00" * 100)
        self.session.mute(False)
        self.session.input_audio(b"\x03\x00" * 100)
        await until(lambda: any(e["type"] == "input_audio_buffer.append" for e in self.socket.sent))
        payloads = [base64.b64decode(e["audio"]) for e in self.socket.sent if e["type"] == "input_audio_buffer.append"]
        self.assertEqual(payloads, [b"\x03\x00" * 100])
        self.session.stop()
        self.session.input_audio(b"\x04\x00" * 100)
        await self.task
        self.assertTrue(self.audio.closed)
        self.assertTrue(self.socket.closed)
        self.assertFalse(self.session.status()["active"])
        self.assertEqual(len(self.connections), 1)

    async def test_interruption_truncates_at_played_audio_and_ignores_late_chunks(self):
        await self.ready()
        event = {"type": "response.output_audio.delta", "response_id": "resp_123", "item_id": "item_123", "content_index": 0,
                 "delta": base64.b64encode(b"\0\0" * 2400).decode()}
        await self.session.handle_event(event, self.socket)
        await self.session.handle_event({"type": "input_audio_buffer.speech_started"}, self.socket)
        await self.session.handle_event(event, self.socket)
        self.assertEqual(len(self.audio.played), 1)
        self.assertEqual(self.socket.sent[-1], {"type": "conversation.item.truncate", "item_id": "item_123", "content_index": 0, "audio_end_ms": 125})
        self.assertEqual(self.audio.interruptions, ["item_123"])

    async def test_interruption_before_first_audio_drops_cancelled_response_chunks(self):
        await self.ready()
        await self.session.handle_event({"type": "response.created", "response": {"id": "resp_early"}}, self.socket)
        await self.session.handle_event({"type": "input_audio_buffer.speech_started"}, self.socket)
        await self.session.handle_event({"type": "response.output_audio.delta", "response_id": "resp_early",
            "item_id": "item_early", "delta": base64.b64encode(b"\0\0" * 200).decode()}, self.socket)
        await self.session.handle_event({"type": "response.output_audio_transcript.delta", "response_id": "resp_early",
            "item_id": "item_early", "delta": "should not appear"}, self.socket)
        self.assertEqual(self.audio.played, [])
        self.assertEqual(self.session.status()["caption"], "")
        self.assertEqual(self.session.status()["response_status"], "interrupted")
        await self.session.handle_event({"type": "response.created", "response": {"id": "resp_new"}}, self.socket)
        await self.session.handle_event({"type": "response.done", "response": {"id": "resp_early", "status": "cancelled"}}, self.socket)
        self.assertEqual(self.session.status()["state"], "responding")

    async def test_failure_is_not_completed_and_provider_error_text_is_not_exposed(self):
        await self.ready()
        self.socket.feed({"type": "error", "error": {"message": "Bearer secret-value and raw provider detail"}})
        await self.task
        state = self.session.status()
        self.assertEqual(state["state"], "error")
        self.assertNotIn("secret-value", json.dumps(state))
        self.assertNotEqual(state["response_status"], "completed")
        self.assertTrue(self.audio.closed)
        self.assertEqual(len(self.connections), 1)

    async def test_input_backpressure_stops_instead_of_replaying_audio(self):
        await self.ready()
        for _ in range(7): self.session.input_audio(b"\0" * 8192)
        await self.task
        self.assertIn("fell behind", self.session.status()["error"])
        self.assertTrue(self.audio.closed)

    async def test_deadline_closes_microphone_and_socket(self):
        await self.ready()
        # Restart an independently reviewed session with an already elapsed test clock.
        self.session.stop(); await self.task
        audio, socket = Audio(), Socket()
        session = RealtimeSession("sk-" + "x" * 30, "owner", audio, connector=lambda *_: socket, clock=lambda: 301, minutes=5)
        session._started = 0
        socket.feed({"type": "session.created"})
        socket.feed({"type": "session.updated", "session": session_configuration("marin")["session"]})
        await session.run()
        self.assertEqual(session.status()["state"], "time_limit")
        self.assertTrue(audio.closed); self.assertTrue(socket.closed)

    async def test_invalid_audio_and_incomplete_responses_fail_closed(self):
        await self.ready()
        for event in ({"type": "response.output_audio.delta", "item_id": "item_1", "delta": "not-base64!"},
                      {"type": "response.done", "response": {"status": "incomplete"}}):
            with self.assertRaises(RealtimeVoiceError): await self.session.handle_event(event, self.socket)
        self.assertEqual(self.audio.played, [])


class RealtimeBoundaryTests(unittest.TestCase):
    def test_keys_are_account_scoped_and_separate_from_chatgpt_and_images(self):
        backend = Keychain(); keys = RealtimeKeys(backend)
        keys.connect("one", "sk-" + "x" * 30)
        self.assertTrue(keys.connected("one")); self.assertFalse(keys.connected("two"))
        self.assertEqual(next(iter(backend.values))[0], SERVICE)
        self.assertNotIn("one", next(iter(backend.values))[1])
        for invalid in ("Bearer abc", "sk-" + "a" * 20 + "\n", "oauth-token", None):
            with self.assertRaises(RealtimeVoiceError): keys.connect("one", invalid)
        keys.disconnect("one"); self.assertFalse(keys.connected("one"))

    def test_transport_refuses_redirects_proxy_and_logging(self):
        async def inspect_connection():
            value = websocket_connection("sk-" + "x" * 30, "owner")
            self.assertEqual(value.uri, ENDPOINT)
            self.assertIsNone(value.proxy)
            self.assertTrue(value.logger.disabled)
            error = RuntimeError("redirect")
            self.assertIs(value.process_redirect(error), error)
        asyncio.run(inspect_connection())

    def test_pcm_roundtrip_clamps_nonfinite_and_is_little_endian(self):
        raw = float_pcm16([-2, -.5, 0, .5, 2, float("nan"), float("inf")])
        values = pcm16_float(raw)
        self.assertEqual(raw[4:6], b"\0\0")
        for value, expected in zip(values, [-1, -.5, 0, .5, 1, 0, 0]):
            self.assertAlmostEqual(value, expected, places=4)

    def test_configuration_rejects_tool_injection_and_cloud_transcription(self):
        for mutate in (lambda v: v.update(tools=[{"type": "function", "name": "read_files"}]),
                       lambda v: v["audio"]["input"].update(transcription={"model": "other"})):
            event = {"type": "session.updated", "session": session_configuration("marin")["session"]}
            mutate(event["session"])
            with self.assertRaises(RealtimeVoiceError): validate_configuration(event, "marin")


class Harness(RealtimeVoiceCapabilitiesMixin):
    def __init__(self):
        self.owner = "owner"; self.connections = SimpleNamespace(backend=Keychain())
        self.guard = threading.RLock(); self._native_review_lock = threading.RLock()
        self._capability_cache = {}; self._voice_context = None
        self._speaker = SimpleNamespace(speaking=lambda: False)
        self.tasks = SimpleNamespace(active=lambda: [])
        self._init_realtime_voice()
    def _require(self): return self.owner
    def _confirm_native(self, *_): return True
    def _action(self, action, **_): return action()
    def _cached_capability(self, key, read): return read()


class RealtimeOwnerTests(unittest.TestCase):
    def test_end_and_disconnect_invalidate_a_start_waiting_for_native_review(self):
        for command in ("end_realtime_voice", "disconnect_realtime_voice"):
            with self.subTest(command=command):
                host = Harness(); host._realtime_keys.connect("owner", "sk-" + "x" * 30)
                entered, release, stopped = threading.Event(), threading.Event(), threading.Event()
                outcomes = {}
                def action(callback, **_):
                    with host.guard:
                        try: return {"value": callback()}
                        except RealtimeVoiceError as exc: return {"error": str(exc)}
                        except Exception as exc: return {"error": str(exc)}
                host._action = action
                def review(*_): entered.set(); release.wait(3); return True
                host._confirm_native = review
                original_end = host._end_realtime_voice
                def ending(**kwargs): original_end(**kwargs); stopped.set()
                host._end_realtime_voice = ending
                with patch("realtime_voice_capabilities.sys.platform", "darwin"), \
                     patch("native_realtime_audio.NativeRealtimeAudio", return_value=Audio()) as native, \
                     patch("realtime_voice_capabilities.RealtimeSession") as session:
                    start = threading.Thread(target=lambda: outcomes.update(start=host.start_realtime_voice()))
                    stop = threading.Thread(target=lambda: outcomes.update(stop=getattr(host, command)()))
                    start.start(); self.assertTrue(entered.wait(2))
                    stop.start(); self.assertTrue(stopped.wait(2))
                    release.set(); start.join(3); stop.join(3)
                    self.assertFalse(start.is_alive()); self.assertFalse(stop.is_alive())
                    self.assertIn("cancelled", outcomes["start"]["error"])
                    self.assertEqual(outcomes["stop"], {"value": True})
                    self.assertIsNone(host._realtime_voice)
                    native.assert_not_called(); session.assert_not_called()
                if command == "disconnect_realtime_voice":
                    self.assertFalse(host._realtime_keys.connected("owner"))

    def test_review_account_change_never_starts_audio(self):
        host = Harness(); host._realtime_keys.connect("owner", "sk-" + "x" * 30)
        def review(*_): host.owner = "other"; return True
        host._confirm_native = review
        with patch("realtime_voice_capabilities.sys.platform", "darwin"):
            with self.assertRaisesRegex(Exception, "changed during review"): host.start_realtime_voice()
        self.assertIsNone(host._realtime_voice)

    def test_disconnecting_stops_active_session_before_removing_key(self):
        host = Harness(); host._realtime_keys.connect("owner", "sk-" + "x" * 30)
        audio = Audio(); host._realtime_voice = RealtimeSession("unused", "owner", audio)
        host.disconnect_realtime_voice()
        self.assertTrue(audio.closed); self.assertFalse(host._realtime_keys.connected("owner"))

    def test_state_cannot_show_another_accounts_caption(self):
        host = Harness(); session = RealtimeSession("unused", "other", Audio())
        session._caption = "private reply"; session._used = True
        host._realtime_voice = session
        self.assertNotIn("private reply", json.dumps(host._realtime_voice_state()))

    def test_native_mute_and_end_bypass_foreground_task_gate(self):
        host = Harness(); audio = Audio()
        session = RealtimeSession("unused", "owner", audio)
        session._used = session._ready = True
        host._realtime_voice = session
        def forbidden(*_, **__): raise AssertionError("Foreground task gate must not block microphone controls")
        host._action = forbidden
        self.assertEqual(host.mute_realtime_voice(True), {"value": True})
        self.assertTrue(session.status()["muted"])
        self.assertEqual(host.end_realtime_voice(), {"value": True})
        self.assertTrue(audio.closed)
