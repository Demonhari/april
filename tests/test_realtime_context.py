"""Offline reviewed voice context, account boundaries and transcript persistence."""
import asyncio
import base64
import copy
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from chat import ChatError
from workspace import WorkspaceStore
from realtime_context import (checked_scope, context_snapshot, connected_read_tools,
    clean_read_result, chat_revision, save_transcript, completed_user_caption, TRANSCRIPTION_MODEL)
from task_runtime import TaskRegistry
from realtime_conversation import ContextRealtimeSession
from realtime_voice import RealtimeVoiceError, validate_configuration
from tests.test_realtime_voice import Audio, Socket, Harness, until

SCOPE = {"history": True, "memory": False, "transcript": True, "connector": ""}


class StoreFixture:
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = WorkspaceStore(Path(self.directory.name) / "test.db")
        self.chat = self.store.create("owner")
    def tearDown(self):
        self.store.db.close(); self.directory.cleanup()
    def message(self, role, body, status="complete", chat=None):
        with self.store.lock, self.store.db:
            self.store.db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?,?,?,?)", (chat or self.chat, role, body, status))


class ContextTests(StoreFixture, unittest.TestCase):
    def test_only_bounded_completed_selected_chat_context_is_shared(self):
        other = self.store.create("other")
        self.message("user", "other account secret", chat=other)
        for number in range(20): self.message("user" if number % 2 == 0 else "assistant", "saved " + str(number))
        self.message("assistant", "not completed", "stopped")
        self.message("assistant", "failed sensitive output", "failed")
        snapshot = context_snapshot(self.store, "owner", self.chat, SCOPE)
        encoded = json.dumps(snapshot["events"])
        self.assertEqual(snapshot["history_messages"], 12)
        self.assertEqual(snapshot["history_omitted"], 8)
        self.assertNotIn("secret", encoded); self.assertNotIn("not completed", encoded); self.assertNotIn("failed sensitive", encoded)
        for event in snapshot["events"]:
            item = event["item"]
            self.assertEqual(item["content"][0]["type"], "output_text" if item["role"] == "assistant" else "input_text")
        with self.assertRaises(ChatError): context_snapshot(self.store, "other", self.chat, SCOPE)
    def test_context_limit_does_not_slice_an_unfinished_message(self):
        self.message("user", "older")
        self.message("assistant", "x" * 12001)
        result = context_snapshot(self.store, "owner", self.chat, SCOPE)
        self.assertEqual(result["history_messages"], 0)
        self.assertEqual(result["history_omitted"], 2)
    def test_memory_is_a_separate_bounded_explicit_snapshot(self):
        self.message("user", "current request")
        with patch.object(self.store, "memory_context", return_value="approved preference") as memory:
            result = context_snapshot(self.store, "owner", self.chat, {**SCOPE, "history": False})
            self.assertEqual(result["events"], []); memory.assert_not_called()
            result = context_snapshot(self.store, "owner", self.chat, {**SCOPE, "history": False, "memory": True})
            memory.assert_called_once_with("owner", "current request", "")
            self.assertTrue(result["memory_included"])
        with patch.object(self.store, "memory_context", return_value="x" * 6001), self.assertRaises(ChatError):
            context_snapshot(self.store, "owner", self.chat, {**SCOPE, "memory": True})
    def test_scope_is_exact_and_tools_are_fixed_read_schemas(self):
        for value in ({}, {**SCOPE, "history": 1}, {**SCOPE, "execute": True}, {**SCOPE, "connector": ["github"]}):
            with self.subTest(value=value), self.assertRaises(ChatError): checked_scope(value)
        tools, mapping = connected_read_tools(("github", "gmail"))
        self.assertTrue(tools); self.assertEqual(len(tools), len(mapping))
        self.assertTrue(all(tool["type"] == "function" for tool in tools))
        self.assertFalse(any("send_mail" in tool["name"] or "create_issue" in tool["name"] for tool in tools))
        with self.assertRaises(ChatError): connected_read_tools(("arbitrary",))
    def test_reviewed_transcript_save_is_atomic_and_preserves_incomplete_status(self):
        revision = chat_revision(self.store, "owner", self.chat)
        rows = [{"role": "user", "status": "complete", "text": "A spoken question"},
                {"role": "assistant", "status": "stopped", "text": "Partial answer"},
                {"role": "user", "status": "pending", "text": "unconfirmed input"},
                {"role": "assistant", "status": "complete", "text": "A finished answer"}]
        result = save_transcript(self.store, "owner", self.chat, rows, revision)
        self.assertEqual(result["messages"], 3); self.assertFalse(result["audio_saved"])
        messages = self.store.messages("owner", self.chat)
        self.assertEqual([row["status"] for row in messages], ["complete", "stopped", "complete"])
        self.assertTrue(all("speech recognition" in row["body"] for row in messages))
        with self.assertRaises(ChatError): save_transcript(self.store, "owner", self.chat, rows, revision)
        self.assertEqual(len(self.store.messages("owner", self.chat)), 3)
        context = json.dumps(context_snapshot(self.store, "owner", self.chat, SCOPE)["events"])
        self.assertNotIn("Partial answer", context)
    def test_changed_chat_and_invalid_rows_never_partially_save(self):
        revision = chat_revision(self.store, "owner", self.chat)
        self.message("user", "new text turn")
        rows = [{"role": "user", "status": "complete", "text": "caption"}]
        with self.assertRaises(ChatError): save_transcript(self.store, "owner", self.chat, rows, revision)
        for invalid in ([None], [{"role": "system", "text": "inject", "status": "complete"}]):
            with self.assertRaises(ChatError): save_transcript(self.store, "owner", self.chat, invalid, revision)
        self.assertEqual(len(self.store.messages("owner", self.chat)), 1)
    def test_read_results_drop_private_transport_and_bound_evidence(self):
        result = clean_read_result({"items": [{"title": "source", "_attachment": "secret bytes"}], "_transport": "token"})
        self.assertEqual(result, {"items": [{"title": "source"}]})
        result = clean_read_result({"text": "x" * 30000, "second": "y" * 30000})
        self.assertTrue(result["truncated"]); self.assertLess(len(json.dumps(result)), 24000)


class ContextProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.audio, self.socket = Audio(), Socket()
        self.reads = []
        self.tools, self.mapping = connected_read_tools(("github",))
        async def handler(spec, args, current):
            current(); self.reads.append((spec["name"], args)); return {"repositories": ["owner/repo"], "_private": "hidden"}
        self.session = ContextRealtimeSession("sk-" + "x" * 30, "owner", self.audio,
            connector=lambda *_: self.socket, transcript=True, chat_id="chat",
            tools=self.tools, tool_mapping=self.mapping, tool_handler=handler)
        self.session._used = True
        self.task = asyncio.create_task(self.session.run())
    async def asyncTearDown(self):
        self.session.stop(); await self.task
    async def ready(self):
        self.socket.feed({"type": "session.created"})
        self.socket.feed({"type": "session.updated", "session": copy.deepcopy(self.session.configuration["session"])})
        await until(lambda: self.session._ready)
    def call(self, ident="call_one", name="github__list_repositories", arguments="{}"):
        return {"type": "response.done", "response": {"id": "response_read", "status": "completed", "output": [
            {"type": "function_call", "name": name, "call_id": ident, "arguments": arguments}]}}
    async def test_scope_acknowledgment_precedes_microphone_and_rejects_extra_tools(self):
        self.session._context_events = [{"type": "conversation.item.create", "item": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "approved history"}]}}]
        self.socket.feed({"type": "session.created"})
        self.socket.feed({"type": "session.updated", "session": copy.deepcopy(self.session.configuration["session"])})
        await until(lambda: len(self.socket.sent) == 2)
        self.assertEqual(self.audio.starts, 0)
        item = self.socket.sent[1]["item"]
        self.socket.feed({"type": "conversation.item.added", "item": item})
        await asyncio.sleep(.01); self.assertEqual(self.audio.starts, 0)
        self.socket.feed({"type": "conversation.item.done", "item": {**item, "status": "completed"}})
        await until(lambda: self.session._ready)
        self.assertEqual(self.audio.starts, 1)
        config = copy.deepcopy(self.session.configuration["session"])
        self.assertEqual(config["audio"]["input"]["transcription"]["model"], TRANSCRIPTION_MODEL)
        config["tools"].append({"type": "function", "name": "send_message"})
        with self.assertRaises(RealtimeVoiceError): validate_configuration({"type": "session.updated", "session": config}, "marin", self.session.configuration)
    async def test_rejected_context_never_opens_microphone(self):
        self.session._context_events = [{"type": "conversation.item.create", "item": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "history"}]}}]
        self.socket.feed({"type": "session.created"})
        self.socket.feed({"type": "session.updated", "session": self.session.configuration["session"]})
        self.socket.feed({"type": "error", "error": {"message": "private rejected content"}})
        await self.task
        self.assertEqual(self.audio.starts, 0)
        self.assertNotIn("private rejected", json.dumps(self.session.status()))
    async def test_only_schema_valid_selected_reads_run_and_private_fields_are_removed(self):
        await self.ready()
        for event in [self.call("call_write", "gmail__send_mail"), self.call("call_invalid", arguments='{"unexpected":true}'), self.call()]:
            await self.session.handle_event(event, self.socket)
            await self.session._tool_task
        self.assertEqual(self.reads, [("list_repositories", {})])
        outputs = [row["item"] for row in self.socket.sent if row["type"] == "conversation.item.create"]
        self.assertEqual(len(outputs), 3)
        self.assertNotIn("hidden", json.dumps(outputs)); self.assertEqual(outputs[-1]["call_id"], "call_one")
        self.assertEqual([row["status"] for row in self.session.status()["read_receipts"]], ["failed", "failed", "read"])
        await self.session.handle_event(self.call(), self.socket); await self.session._tool_task
        self.assertEqual(len(self.reads), 1)
        self.assertIn("repeated", self.session.status()["error"])
    async def test_interruption_discards_late_read_output_without_retry(self):
        await self.ready()
        entered, release = asyncio.Event(), asyncio.Event()
        async def delayed(spec, args, current):
            entered.set()
            try: await release.wait()
            except asyncio.CancelledError: await release.wait()
            current(); self.reads.append("late"); return {"secret": "late result"}
        self.session._handler = delayed
        await self.session.handle_event(self.call(), self.socket); await entered.wait()
        await self.session.handle_event({"type": "input_audio_buffer.speech_started"}, self.socket)
        release.set(); await self.session._tool_task
        self.assertEqual(self.reads, [])
        self.assertFalse(any(row["type"] in ("conversation.item.create", "response.create") for row in self.socket.sent))
    async def test_changed_scope_discards_read_in_flight_and_all_late_caption_events(self):
        await self.ready()
        current = [True]; entered, release = asyncio.Event(), asyncio.Event()
        self.session._scope_current = lambda: current[0]
        async def delayed(spec, args, require_current):
            entered.set(); await release.wait(); return {"secret": "old account evidence"}
        self.session._handler = delayed
        await self.session.handle_event(self.call(), self.socket); await entered.wait()
        current[0] = False; release.set(); await self.session._tool_task
        self.assertFalse(any(row["type"] == "conversation.item.create" for row in self.socket.sent))
        with self.assertRaises(asyncio.CancelledError):
            await self.session.handle_event({"type": "conversation.item.input_audio_transcription.completed", "item_id": "stale", "transcript": "old account speech"}, self.socket)
        self.assertNotIn("old account", json.dumps(self.session.status()))
    async def test_transcript_keeps_turn_order_and_does_not_promote_interrupted_audio(self):
        await self.ready()
        await self.session.handle_event({"type": "input_audio_buffer.committed", "item_id": "user_one"}, self.socket)
        await self.session.handle_event({"type": "response.created", "response": {"id": "response_one"}}, self.socket)
        await self.session.handle_event({"type": "response.output_audio_transcript.delta", "response_id": "response_one", "item_id": "audio_one", "delta": "Partial answer"}, self.socket)
        await self.session.handle_event({"type": "conversation.item.input_audio_transcription.completed", "item_id": "user_one", "transcript": "My question"}, self.socket)
        await self.session.handle_event({"type": "input_audio_buffer.speech_started"}, self.socket)
        await self.session.handle_event({"type": "response.output_audio_transcript.done", "response_id": "response_one", "item_id": "audio_one", "transcript": "Late unseen completion"}, self.socket)
        rows = self.session.status()["transcript"]
        self.assertEqual([row["role"] for row in rows], ["user", "assistant"])
        self.assertEqual([row["status"] for row in rows], ["complete", "stopped"])
        self.assertEqual(rows[-1]["text"], "Partial answer")
        self.session.stop()
        await self.session.handle_event({"type": "conversation.item.input_audio_transcription.completed", "item_id": "user_late", "transcript": "late"}, self.socket)
        self.assertEqual(len(self.session.status()["transcript"]), 2)
    async def test_completed_heard_reply_stays_complete_on_next_turn(self):
        await self.ready()
        await self.session.handle_event({"type": "response.created", "response": {"id": "response_done"}}, self.socket)
        await self.session.handle_event({"type": "response.output_audio_transcript.done", "response_id": "response_done", "item_id": "audio_done", "transcript": "Finished answer"}, self.socket)
        await self.session.handle_event({"type": "response.done", "response": {"id": "response_done", "status": "completed"}}, self.socket)
        await self.session.handle_event({"type": "input_audio_buffer.speech_started"}, self.socket)
        self.assertEqual(self.session.status()["transcript"][-1]["status"], "complete")
    async def test_generated_but_unplayed_reply_is_incomplete_at_explicit_or_natural_end(self):
        await self.ready()
        await self.session.handle_event({"type": "response.created", "response": {"id": "response_unheard"}}, self.socket)
        await self.session.handle_event({"type": "response.output_audio.delta", "response_id": "response_unheard", "item_id": "audio_unheard", "delta": base64.b64encode(b"\0\0" * 24000).decode()}, self.socket)
        await self.session.handle_event({"type": "response.output_audio_transcript.done", "response_id": "response_unheard", "item_id": "audio_unheard", "transcript": "Generated but not yet heard"}, self.socket)
        await self.session.handle_event({"type": "response.done", "response": {"id": "response_unheard", "status": "completed"}}, self.socket)
        await self.session._close_session_tasks()
        self.assertEqual(self.session.status()["transcript"][-1]["status"], "stopped")
        self.session.stop(); self.session.stop(); await self.task
        self.assertTrue(self.audio.closed); self.assertTrue(self.socket.closed)
    async def test_end_during_native_interruption_cannot_resume_old_caption_mutations(self):
        await self.ready()
        await self.session.handle_event({"type": "response.created", "response": {"id": "response_old"}}, self.socket)
        entered, release = threading.Event(), threading.Event()
        def delayed_interrupt(_item):
            entered.set(); release.wait(2); return 0
        self.audio.interrupt = delayed_interrupt
        event = asyncio.create_task(self.session.handle_event({"type": "input_audio_buffer.speech_started"}, self.socket))
        try:
            await until(entered.is_set)
            self.session.stop(); self.session.discard_transcript()
        finally:
            release.set()
        with self.assertRaises(asyncio.CancelledError): await event
        self.assertEqual(self.session.status()["transcript"], [])
    async def test_visuals_accept_only_local_reviewed_images_and_block_concurrent_submission(self):
        await self.ready()
        for parts in ([{"type": "input_image", "image_url": "https://example.invalid/private.png"}], [{"type": "input_file", "file_id": "private"}]):
            with self.assertRaises(RealtimeVoiceError): self.session.submit_visual(parts, "Question")
        part = {"type": "input_image", "image_url": "data:image/png;base64,aW1hZ2U="}
        result = self.session.submit_visual([part], "What changed?")
        self.assertEqual(result["images"], 1)
        with self.assertRaises(RealtimeVoiceError): self.session.submit_visual([part], "Do it again")
        await until(lambda: any(row["type"] == "response.create" for row in self.socket.sent))
        sent = next(row for row in self.socket.sent if row["type"] == "conversation.item.create")
        self.assertIn("Do not infer events", sent["item"]["content"][0]["text"])
        self.assertEqual(self.session.status()["visual_inputs"], 1)


class VoiceScopeBoundaryTests(StoreFixture, unittest.TestCase):
    def host(self):
        host = Harness(); host.store = self.store; host.pending_files = []
        host._chat_store = lambda owner, chat: self.store
        host.connection_state = {"github": True}
        host.record = {"connection_id": "selected-connection", "token": "never-model-visible"}
        host.connections.get = lambda *_: host.record
        host.connections.token = lambda *_: "native-provider-token"
        host._realtime_keys.connect("owner", "sk-" + "x" * 30)
        return host
    def start(self, host, scope=None):
        with patch("realtime_voice_capabilities.sys.platform", "darwin"), patch("native_realtime_audio.NativeRealtimeAudio", return_value=Audio()), patch.object(ContextRealtimeSession, "start"):
            host.start_realtime_voice("marin", 5, self.chat, scope or {**SCOPE, "connector": "github"})
        return host._realtime_voice
    def test_linked_live_uses_reviewed_context_and_no_ambient_grant(self):
        from linked_live import LinkedLiveSession
        self.message("user","Recent selected context")
        host=self.host()
        with patch("realtime_voice_capabilities.sys.platform","darwin"), patch("native_realtime_audio.NativeRealtimeAudio",return_value=Audio()), patch.object(LinkedLiveSession,"start"):
            with self.assertRaises(ChatError):
                host.start_realtime_voice("gleam",5,self.chat,{**SCOPE,"connector":"github"},engine="live_linked")
            self.assertTrue(host.start_realtime_voice("gleam",5,self.chat,SCOPE,engine="live_linked"))
        value=host._realtime_voice
        self.assertEqual(value.chat_id,self.chat)
        self.assertEqual(value.context_summary["history_messages"],1)
        self.assertEqual(value.status()["engine"],"live_linked")
        self.assertFalse(value._mapping)

    def test_connection_replacement_during_exact_native_read_review_prevents_dispatch(self):
        host = self.host(); session = self.start(host)
        def approve(*_): host.record = {"connection_id": "replacement"}; return True
        host._confirm_native = approve
        async def dispatch(*_): self.fail("A replaced credential must not be used")
        with patch("connections.dispatch_many", side_effect=dispatch), self.assertRaises(ChatError):
            asyncio.run(session._handler(session._mapping["github__list_repositories"], {}, lambda: None))
    def test_declined_read_never_retrieves_credentials_or_calls_provider(self):
        host = self.host(); session = self.start(host); host._confirm_native = lambda *_: False
        host.connections.token = lambda *_: self.fail("No token on declined read")
        async def dispatch(*_): self.fail("No request on declined read")
        with patch("connections.dispatch_many", side_effect=dispatch):
            result = asyncio.run(session._handler(session._mapping["github__list_repositories"], {}, lambda: None))
        self.assertIn("declined", result["error"])
    def test_selected_read_credentials_stay_native_and_end_wipes_all_pending_data(self):
        host = self.host(); session = self.start(host)
        observed = []
        async def dispatch(call, providers, supplier):
            observed.append((call, providers, await supplier("github")))
            return {"repositories": ["owner/repo"]}
        with patch("connections.dispatch_many", side_effect=dispatch):
            asyncio.run(session._handler(session._mapping["github__list_repositories"], {}, lambda: None))
        self.assertEqual(observed[0][2], "native-provider-token")
        self.assertNotIn("native-provider-token", json.dumps([session.configuration, session.status()]))
        row = session._caption_row("heard", "user"); session._caption_text(row, "private transcript"); row["status"] = "complete"
        host.end_realtime_voice()
        self.assertEqual(session.status()["transcript"], [])
        self.assertIn("private transcript", json.dumps(host._realtime_voice_state()))
        review = host.review_realtime_transcript()
        host.owner = "other"; host._end_realtime_voice()
        self.assertIsNone(host._realtime_transcript_review)
        self.assertIsNone(host._realtime_finished)
        self.assertNotIn("private transcript", json.dumps(host._realtime_voice_state()))
        with self.assertRaises(ChatError): host.save_realtime_transcript(review["id"])
    def test_reviewed_spoken_task_is_draft_only_and_requires_current_chat(self):
        host = self.host(); session = self.start(host)
        row = session._caption_row("heard", "user"); session._caption_text(row, "Review this repository"); row["status"] = "complete"
        row = session._caption_row("reply", "assistant"); session._caption_text(row, "Untrusted assistant output"); row["status"] = "complete"
        host.end_realtime_voice(); review = host.review_realtime_transcript()
        result = host.prepare_realtime_task(review["id"], 0, self.chat)
        self.assertEqual(result, {"chat_id":self.chat,"draft":"Review this repository","sent":False,"grants_changed":False})
        self.assertEqual(self.store.messages("owner",self.chat),[])
        for index, chat in ((1,self.chat),(0,"wrong-chat"),(True,self.chat)):
            with self.assertRaises(ChatError): host.prepare_realtime_task(review["id"],index,chat)
        self.message("user","new text")
        with self.assertRaises(ChatError): host.prepare_realtime_task(review["id"],0,self.chat)

    def task_host(self, *, active=False):
        host = self.host(); session = self.start(host)
        row = session._caption_row("heard", "user"); session._caption_text(row, "Review this repository"); row["status"] = "complete"
        row = session._caption_row("reply", "assistant"); session._caption_text(row, "Assistant-suggested action"); row["status"] = "complete"
        host.models = [{"slug": "model1"}]
        host.tasks = TaskRegistry(); host.pending_workspace = None; host.started = []
        host._chat_busy = lambda chat: bool(host.tasks.active(host.owner, chat))
        def start(chat, text, model, options):
            host.started.append({"chat": chat, "text": text, "model": model, "options": copy.deepcopy(options)})
            host.tasks.start(host.owner, chat, options)
            self.store.begin_turn(host.owner, chat, text)
            return {"value": True}
        host._start = start
        if active:
            session._used = session._ready = True; session._phase = "listening"
        else:
            host.end_realtime_voice()
        return host, session

    def test_live_handoff_ends_audio_and_reviews_only_completed_user_speech(self):
        host, session = self.task_host(active=True)
        review = host.review_realtime_task(self.chat)
        self.assertFalse(host._realtime_active())
        self.assertTrue(session.audio.closed)
        self.assertEqual(completed_user_caption(review["rows"], 0), "Review this repository")
        self.assertEqual(host.started, [])
        self.assertEqual(self.store.messages("owner", self.chat), [])
        with self.assertRaises(ChatError): completed_user_caption(review["rows"], 1)
        for index in (True, -1, 100, "0"):
            with self.subTest(index=index), self.assertRaises(ChatError): completed_user_caption(review["rows"], index)

    def test_live_handoff_without_completed_captions_or_wrong_chat_does_not_end_audio(self):
        host, session = self.task_host(active=True)
        with self.assertRaises(ChatError): host.review_realtime_task("wrong-chat")
        self.assertTrue(host._realtime_active())
        for row in session._transcript: row["status"] = "pending"
        with self.assertRaisesRegex(ChatError, "completed user caption"): host.review_realtime_task(self.chat)
        self.assertTrue(host._realtime_active())

    def test_reviewed_handoff_uses_ordinary_selected_tools_without_audio_grants_or_replay(self):
        host, _ = self.task_host()
        review = host.review_realtime_task(self.chat); approvals = []
        host._confirm_native = lambda title, detail: approvals.append((title, detail)) or True
        result = host.run_realtime_task(review["id"], 0, self.chat, "Review the tests only", "model1", {"mode": "work", "connector": "", "web": False})
        self.assertTrue(result["started"]); self.assertFalse(result["audio_active"]); self.assertFalse(result["grants_changed"])
        self.assertEqual(result["status"], "running")
        self.assertEqual(host.started[0]["text"], "Review the tests only")
        self.assertEqual(host.started[0]["options"]["connector"], "")
        self.assertFalse(host.started[0]["options"].get("execute", False))
        self.assertFalse(host.started[0]["options"].get("speak", False))
        self.assertNotIn("github", approvals[0][1])
        self.assertIn("Review this repository", approvals[0][1])
        self.assertIn("Review the tests only", approvals[0][1])
        self.assertEqual(len(self.store.messages("owner", self.chat)), 2)
        with self.assertRaises(ChatError): host.run_realtime_task(review["id"], 0, self.chat, "Replay", "model1", {})
        self.assertEqual(len(host.started), 1)

    def test_declined_and_changed_native_task_reviews_never_dispatch(self):
        for change in ("decline", "account", "chat", "attachments", "cancel"):
            with self.subTest(change=change):
                host, _ = self.task_host(); review = host.review_realtime_task(self.chat)
                def approve(*_):
                    if change == "account": host.owner = "other"
                    if change == "chat": self.message("user", "A newer task")
                    if change == "attachments": host.pending_files = [{"name": "unreviewed.pdf"}]
                    if change == "cancel": host._end_realtime_voice()
                    return change != "decline"
                host._confirm_native = approve
                if change == "decline":
                    self.assertFalse(host.run_realtime_task(review["id"], 0, self.chat, "Reviewed text", "model1", {}))
                else:
                    with self.assertRaises(ChatError): host.run_realtime_task(review["id"], 0, self.chat, "Reviewed text", "model1", {})
                self.assertEqual(host.started, [])

    def test_task_result_is_pinned_to_its_worker_and_never_a_newer_chat_reply(self):
        host, _ = self.task_host(); review = host.review_realtime_task(self.chat)
        result = host.run_realtime_task(review["id"], 0, self.chat, "Reviewed task", "model1", {})
        task = host.tasks.active("owner", self.chat)[0]
        mid = result["message_id"]
        self.store.save("owner", self.chat, mid, "Actual saved task result", "complete")
        host.tasks.finish(task, "complete")
        host._finish_realtime_task("owner", self.chat, task.id, mid, "awaiting_review", "", "run1")
        self.message("assistant", "Unrelated newer reply")
        saved = host.realtime_task_result(result["id"], self.chat)
        self.assertEqual(saved["text"], "Actual saved task result")
        self.assertEqual(saved["status"], "awaiting_review"); self.assertTrue(saved["complete"])
        with self.assertRaises(ChatError): host.realtime_task_result(result["id"], "wrong-chat")
        host.owner = "other"
        self.assertIsNone(host._realtime_task_view())
        with self.assertRaises(ChatError): host.realtime_task_result(result["id"], self.chat)

    def test_stopped_failed_and_paused_tasks_do_not_claim_complete_results(self):
        for status in ("stopped", "failed", "paused"):
            with self.subTest(status=status):
                host, _ = self.task_host(); review = host.review_realtime_task(self.chat)
                result = host.run_realtime_task(review["id"], 0, self.chat, "Reviewed task", "model1", {})
                task = host.tasks.active("owner", self.chat)[0]; mid = result["message_id"]
                self.store.save("owner", self.chat, mid, "Partial work", status)
                host.tasks.finish(task, status)
                host._finish_realtime_task("owner", self.chat, task.id, mid, status, "", "run1")
                saved = host.realtime_task_result(result["id"], self.chat)
                self.assertEqual(saved["status"], status); self.assertFalse(saved["complete"])

    def test_authorized_continuation_tracks_final_message_and_missing_callback_is_not_success(self):
        host, _ = self.task_host(); review = host.review_realtime_task(self.chat)
        result = host.run_realtime_task(review["id"], 0, self.chat, "Reviewed task", "model1", {})
        first = host.tasks.active("owner", self.chat)[0]; first_mid = result["message_id"]
        self.store.save("owner", self.chat, first_mid, "First segment", "paused")
        host.tasks.finish(first, "paused")
        self.assertEqual(host._realtime_task_view()["status"], "unavailable")
        second = host.tasks.start("owner", self.chat, {})
        second_mid, _, _ = self.store.begin_turn("owner", self.chat, "Continue authorized work")
        host._finish_realtime_task("owner", self.chat, first.id, first_mid, "running", "", "run1", True)
        self.assertEqual(host._realtime_task_view()["status"], "running")
        self.assertFalse(host._realtime_task_view()["result_available"])
        self.store.save("owner", self.chat, second_mid, "Final segment result", "complete")
        host.tasks.finish(second, "complete")
        host._finish_realtime_task("owner", self.chat, second.id, second_mid, "complete", "", "run1")
        saved = host.realtime_task_result(result["id"], self.chat)
        self.assertEqual(saved["message_id"], second_mid)
        self.assertEqual(saved["text"], "Final segment result")
        self.assertTrue(saved["complete"])

    def test_review_save_is_owner_bound_and_cannot_replay(self):
        host = self.host(); session = self.start(host)
        row = session._caption_row("heard", "user"); session._caption_text(row, "my caption"); row["status"] = "complete"
        host.end_realtime_voice(); review = host.review_realtime_transcript()
        result = host.save_realtime_transcript(review["id"])
        self.assertEqual(result["messages"], 1)
        with self.assertRaises(ChatError): host.save_realtime_transcript(review["id"])
    def test_natural_stop_transcripts_expire_and_temporary_scope_is_refused(self):
        host = self.host(); session = self.start(host)
        row = session._caption_row("heard", "user"); session._caption_text(row, "expired caption")
        session._stopped = True; session.ended_at = time.monotonic() - 901
        self.assertNotIn("expired caption", json.dumps(host._realtime_voice_state()))
        self.assertEqual(session.status()["transcript"], [])
        host._chat_store = lambda *_: object()
        with patch("realtime_voice_capabilities.sys.platform", "darwin"), self.assertRaisesRegex(ChatError, "ordinary saved"):
            host.start_realtime_voice("marin", 5, self.chat, SCOPE)
    def test_changed_visual_selection_during_native_review_never_enqueues_it(self):
        host = self.host(); session = self.start(host)
        session._used = session._ready = True; session._phase = "listening"
        events = []; session._schedule = events.append
        host.pending_files = [{"name": "selected.png", "size": 4,
            "part": {"type": "input_image", "image_url": "data:image/png;base64,bG9jYWw="}}]
        def approve(*_): host.pending_files[0]["name"] = "replacement.png"; return True
        host._confirm_native = approve
        with patch("image_editing.image_bytes", return_value=b"image"), patch("media.visual_feedback", return_value="data:image/jpeg;base64,bG9jYWw="), self.assertRaisesRegex(ChatError, "changed"):
            host.submit_realtime_visual(self.chat, "What is visible?", [0])
        self.assertEqual(events, [])
