"""Offline turn-detection protocol, queue races and content-free observations."""
import asyncio
import base64
import copy
import json
import unittest
from unittest.mock import AsyncMock, patch

from realtime_conversation import ContextRealtimeSession
from realtime_voice import (RealtimeSession, RealtimeVoiceError, TURN_STYLES,
    MAX_MANUAL_BYTES, session_configuration, validate_configuration)
from tests.test_realtime_voice import Audio, Socket, Harness, until


class TurnConfigurationTests(unittest.TestCase):
    def test_selected_style_is_exactly_acknowledged_and_context_preserves_it(self):
        for style in TURN_STYLES:
            with self.subTest(style=style):
                expected = session_configuration("cedar", turn_style=style)
                validate_configuration({"type": "session.updated", "session": expected["session"]}, "cedar", expected)
                session = ContextRealtimeSession("unused", "owner", Audio(), voice="cedar", turn_style=style)
                self.assertEqual(session.configuration["session"]["audio"]["input"]["turn_detection"],
                    expected["session"]["audio"]["input"]["turn_detection"])
                for changed in (None, {"type": "server_vad", "create_response": True, "interrupt_response": True}):
                    value = copy.deepcopy(expected)
                    value["session"]["audio"]["input"]["turn_detection"] = changed
                    if changed != expected["session"]["audio"]["input"]["turn_detection"]:
                        with self.assertRaises(RealtimeVoiceError):
                            validate_configuration({"type": "session.updated", "session": value["session"]}, "cedar", expected)
        with self.assertRaises(RealtimeVoiceError):
            session_configuration("marin", turn_style="unknown")

    def test_native_review_names_exact_turn_style_and_explicit_transmission(self):
        host = Harness(); host._realtime_keys.connect("owner", "sk-" + "x" * 30)
        reviewed = []
        host._confirm_native = lambda title, message: reviewed.append(message) or True
        with patch("realtime_voice_capabilities.sys.platform", "darwin"), \
             patch("native_realtime_audio.NativeRealtimeAudio", return_value=Audio()), \
             patch("realtime_voice_capabilities.RealtimeSession") as factory:
            host.start_realtime_voice(turn_style="manual")
            self.assertEqual(factory.call_args.kwargs["turn_style"], "manual")
            self.assertIn("Audio is transmitted while listening", reviewed[0])
            self.assertIn("automatic interruption is off", reviewed[0])
            factory.return_value.start.assert_called_once()

    def test_manual_bridge_requires_current_owner_and_active_mode(self):
        host = Harness()
        self.assertIn("error", host.submit_realtime_turn())
        host._realtime_voice = RealtimeSession("unused", "owner", Audio(), turn_style="manual")
        host.owner = "other"
        self.assertIn("error", host.submit_realtime_turn())
        host.owner = "owner"
        self.assertIn("error", host.submit_realtime_turn())


class ManualTurnTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.audio, self.socket = Audio(), Socket()
        self.session = RealtimeSession("unused", "owner", self.audio, turn_style="manual", connector=lambda *_: self.socket)
        self.session._used = True
        self.task = asyncio.create_task(self.session.run())
        self.socket.feed({"type": "session.created"})
        self.socket.feed({"type": "session.updated", "session": self.session.configuration["session"]})
        await until(lambda: self.session._ready)

    async def asyncTearDown(self):
        self.session.stop()
        await self.task

    async def test_explicit_send_commits_audio_then_requests_one_response(self):
        with self.assertRaises(RealtimeVoiceError): self.session.submit_turn()
        self.session.input_audio(b"\0" * 4800)
        self.assertTrue(self.session.status()["can_submit_turn"])
        self.assertTrue(self.session.submit_turn())
        self.session.input_audio(b"\0" * 4800)  # Input stays paused while replying.
        with self.assertRaises(RealtimeVoiceError): self.session.submit_turn()
        await until(lambda: any(row["type"] == "response.create" for row in self.socket.sent))
        self.assertEqual([row["type"] for row in self.socket.sent[1:]],
            ["input_audio_buffer.append", "input_audio_buffer.commit", "response.create"])
        self.assertEqual(self.session.status()["manual_input_ms"], 0)
        await self.session.handle_event({"type": "response.created", "response": {"id": "resp_manual"}}, self.socket)
        await self.session.handle_event({"type": "response.done", "response": {"id": "resp_manual", "status": "completed"}}, self.socket)
        self.session.input_audio(b"\0" * 4800)
        self.assertTrue(self.session.status()["can_submit_turn"])

    async def test_mute_discards_queued_turn_and_input_without_committing(self):
        self.session.input_audio(b"\0" * 4800)
        self.session.submit_turn()
        self.session.mute(True)
        await until(lambda: any(row["type"] == "input_audio_buffer.clear" for row in self.socket.sent))
        self.assertFalse(any(row["type"] in {"input_audio_buffer.append", "input_audio_buffer.commit", "response.create"} for row in self.socket.sent))
        self.assertEqual(self.session.status()["manual_input_ms"], 0)
        self.assertEqual(self.session.status()["state"], "listening")
        self.session.mute(False)
        with self.assertRaises(RealtimeVoiceError): self.session.submit_turn()

    async def test_end_or_revoked_scope_after_commit_never_requests_a_reply(self):
        committed, release = asyncio.Event(), asyncio.Event()
        original = self.socket.send
        async def send(value):
            await original(value)
            if json.loads(value)["type"] == "input_audio_buffer.commit":
                committed.set(); await release.wait()
        self.socket.send = send
        self.session.input_audio(b"\0" * 4800); self.session.submit_turn()
        await committed.wait()
        self.session._outbound_current = lambda: False
        release.set(); await asyncio.sleep(.01)
        self.assertFalse(any(row["type"] == "response.create" for row in self.socket.sent))

    async def test_mute_after_commit_starts_no_extra_turn_and_does_not_replay(self):
        committed, release = asyncio.Event(), asyncio.Event()
        original = self.socket.send
        async def send(value):
            await original(value)
            if json.loads(value)["type"] == "input_audio_buffer.commit":
                committed.set(); await release.wait()
        self.socket.send = send
        self.session.input_audio(b"\0" * 4800); self.session.submit_turn()
        await committed.wait(); self.session.mute(True); release.set()
        await until(lambda: any(row["type"] == "input_audio_buffer.clear" for row in self.socket.sent))
        types = [row["type"] for row in self.socket.sent]
        self.assertEqual(types.count("input_audio_buffer.commit"), 1)
        self.assertEqual(types.count("response.create"), 1)
        self.assertLess(types.index("response.create"), types.index("input_audio_buffer.clear"))
        self.assertFalse(self.session.status()["can_submit_turn"])

    async def test_manual_buffer_cap_stops_transmission_until_send(self):
        self.session._manual_bytes = MAX_MANUAL_BYTES - 2
        self.session.input_audio(b"\0" * 200)
        self.session.input_audio(b"\0" * 200)
        await until(lambda: any(row["type"] == "input_audio_buffer.append" for row in self.socket.sent))
        chunks = [base64.b64decode(row["audio"]) for row in self.socket.sent if row["type"] == "input_audio_buffer.append"]
        self.assertEqual(chunks, [b"\0\0"])
        self.assertEqual(self.session.status()["manual_input_ms"], 60000)

    async def test_response_done_waits_for_native_playback_before_next_manual_turn(self):
        played = [False]
        self.audio.playback_complete = lambda _: played[0]
        await self.session.handle_event({"type": "response.created", "response": {"id": "resp_playing"}}, self.socket)
        await self.session.handle_event({"type": "response.output_audio.delta", "response_id": "resp_playing",
            "item_id": "item_playing", "delta": base64.b64encode(b"\0\0" * 100).decode()}, self.socket)
        await self.session.handle_event({"type": "response.done", "response": {"id": "resp_playing", "status": "completed"}}, self.socket)
        self.session.input_audio(b"\0" * 4800)
        self.assertEqual(self.session.status()["manual_input_ms"], 0)
        self.assertEqual(self.session.status()["state"], "playing")
        with self.assertRaisesRegex(RealtimeVoiceError, "finish playing"):
            self.session.submit_turn()
        played[0] = True
        self.session.input_audio(b"\0" * 4800)
        self.assertEqual(self.session.status()["state"], "listening")
        self.assertTrue(self.session.status()["can_submit_turn"])


class RealtimeTimingTests(unittest.IsolatedAsyncioTestCase):
    async def test_manual_tool_followup_keeps_input_paused_and_counts_read_wait(self):
        now = [1.0]
        session = ContextRealtimeSession("unused", "owner", Audio(), turn_style="manual",
            clock=lambda: now[0], tool_handler=AsyncMock())
        session._ready = True
        session._turn_finished_at = now[0]
        socket = Socket()
        await session.handle_event({"type": "response.created", "response": {"id": "resp_read"}}, socket)
        now[0] = 2
        await session.handle_event({"type": "response.done", "response": {"id": "resp_read", "status": "completed",
            "output": [{"type": "function_call", "name": "unknown", "call_id": "call_read", "arguments": "{}"}]}}, socket)
        session.input_audio(b"\0" * 4800)
        self.assertEqual(session.status()["manual_input_ms"], 0)
        self.assertEqual(session.status()["state"], "responding")
        await session._tool_task
        now[0] = 3
        await session.handle_event({"type": "response.created", "response": {"id": "resp_after"}}, socket)
        now[0] = 4
        await session.handle_event({"type": "response.output_audio.delta", "response_id": "resp_after",
            "item_id": "item_after", "delta": base64.b64encode(b"\0\0" * 100).decode()}, socket)
        self.assertEqual(session.status()["timing"]["latest_first_audio_ms"], 3000)

    async def test_reviewed_visual_or_task_input_does_not_mix_unsent_manual_audio(self):
        session = ContextRealtimeSession("unused", "owner", Audio(), turn_style="manual")
        session._ready = True; session._phase = "listening"; session._manual_bytes = 4800
        with self.assertRaisesRegex(RealtimeVoiceError, "current spoken turn"):
            session.submit_visual([], "Review images")
        with self.assertRaisesRegex(RealtimeVoiceError, "current spoken turn"):
            session.submit_task_context({})

    async def test_only_actual_audio_counts_and_interrupted_late_audio_is_excluded(self):
        now = [0.0]
        session = RealtimeSession("unused", "owner", Audio(), clock=lambda: now[0])
        socket = Socket()
        now[0] = 1
        await session.handle_event({"type": "input_audio_buffer.speech_stopped"}, socket)
        now[0] = 1.2
        await session.handle_event({"type": "response.created", "response": {"id": "resp_timed"}}, socket)
        self.assertEqual(session.status()["timing"]["samples"], 0)
        now[0] = 1.6
        delta = {"type": "response.output_audio.delta", "response_id": "resp_timed", "item_id": "item_timed", "delta": base64.b64encode(b"\0\0" * 100).decode()}
        await session.handle_event(delta, socket)
        await session.handle_event(delta, socket)
        self.assertEqual(session.status()["timing"]["samples"], 1)
        self.assertEqual(session.status()["timing"]["latest_first_audio_ms"], 600)
        await session.handle_event({"type": "input_audio_buffer.speech_started"}, socket)
        await session.handle_event(delta, socket)
        self.assertEqual(session.status()["timing"]["samples"], 1)
        self.assertEqual(session.status()["timing"]["interrupted_responses"], 1)
        self.assertNotIn("resp_timed", json.dumps(session.status()["timing"]))


if __name__ == "__main__":
    unittest.main()
