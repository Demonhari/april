import asyncio
import copy
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from browser_tools import BrowserError, BrowserProfile, BrowserSession, _upload_bytes, _save_download_bytes, _origin, _public_url
from desktop_tools import DesktopError, DesktopSession
from native_voice import VoiceError, VoiceSession


class FakeAX:
    def __init__(self):
        self.running = self.permission = True
        self.actions = []
        self.nodes = {
            1: {"role": "AXWindow", "label": "Document", "value": "", "actions": [], "editable": False},
            2: {"role": "AXButton", "label": "Save", "value": "", "actions": ["press"], "editable": False},
            3: {"role": "AXTextArea", "label": "Document body", "value": "Original", "actions": [], "editable": True},
            4: {"role": "AXTextField", "subrole": "AXSecureTextField", "label": "Password", "value": "never read"},
            5: {"role": "AXTextField", "label": "Other application", "value": "never read"},
        }

    def available(self): return True
    def alive(self, app): return self.running
    def trusted(self, prompt=False): return self.permission
    def windows(self, app): return [1]
    def describe(self, ref): return copy.deepcopy(self.nodes[ref])
    def belongs(self, ref, app): return ref in self.nodes and ref != 5
    def identity(self, ref): return ref
    def children(self, ref): return [2, 3, 4, 5] if ref == 1 else []
    def act(self, ref, action): self.actions.append((ref, action))
    def set_text(self, ref, text): self.actions.append((ref, text))
    def raise_window(self, ref): self.actions.append((ref, "raise"))
    def screenshot(self, app, title): return b"mocked-jpeg"


class DesktopTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.adapter = FakeAX()
        self.now = 0
        self.reviews = []
        self.session = DesktopSession("account-a", {"name": "TextEdit", "pid": 123, "bundle_id": "com.apple.TextEdit"},
            lambda title, body: self.reviews.append((title, body)) or True,
            adapter=self.adapter, clock=lambda: self.now)

    async def call(self, name, args=None, owner="account-a"):
        return await self.session.run(owner, {"name": "desktop." + name, "arguments": json.dumps(args or {})})

    async def test_snapshot_bound_to_selected_app_and_omits_secure_controls(self):
        snapshot = await self.call("snapshot")
        self.assertEqual([item["label"] for item in snapshot["controls"]], ["Document", "Save", "Document body"])
        self.assertNotIn("never read", json.dumps(snapshot))
        self.assertNotIn("_value_hash", json.dumps(snapshot))

    async def test_reviewed_action_is_single_use_and_account_bound(self):
        snapshot = await self.call("snapshot")
        args = {"snapshot": snapshot["snapshot"], "element": 2, "action": "press"}
        self.assertIn("error", await self.call("act", args, owner="other"))
        self.assertEqual(self.adapter.actions, [])
        self.assertEqual((await self.call("act", args))["status"], "performed")
        self.assertEqual(self.adapter.actions, [(2, "AXPress")])
        self.assertIn("Save", self.reviews[0][1])
        self.assertIn("error", await self.call("act", args))
        self.assertEqual(len(self.adapter.actions), 1)

    async def test_change_during_native_approval_cancels_action(self):
        snapshot = await self.call("snapshot")
        def changed(*_):
            self.adapter.nodes[2]["label"] = "Delete"
            return True
        self.session.approve = changed
        result = await self.call("act", {"snapshot": snapshot["snapshot"], "element": 2, "action": "press"})
        self.assertIn("changed", result["error"])
        self.assertEqual(self.adapter.actions, [])

    async def test_revocation_while_approval_open_cancels_action(self):
        snapshot = await self.call("snapshot")
        def revoked(*_):
            self.session.close()
            return True
        self.session.approve = revoked
        result = await self.call("set_text", {"snapshot": snapshot["snapshot"], "element": 3, "text": "Replaced"})
        self.assertIn("ended", result["error"])
        self.assertEqual(self.adapter.actions, [])

    async def test_expiry_and_process_restart_require_fresh_selection(self):
        snapshot = await self.call("snapshot")
        self.now = 121
        result = await self.call("act", {"snapshot": snapshot["snapshot"], "element": 2, "action": "press"})
        self.assertIn("new desktop snapshot", result["error"])
        self.adapter.running = False
        self.assertIn("restarted", (await self.call("snapshot"))["error"])
        self.assertFalse(self.session.status()["enabled"])

    async def test_screenshot_has_its_own_disclosure_review(self):
        result = await self.call("screenshot")
        self.assertTrue(result["_image_inputs"][0].startswith("data:image/jpeg;base64,"))
        self.assertIn("sensitive content", self.reviews[0][1])


class MemoryKeychain:
    def __init__(self): self.values = {}
    def get_password(self, service, owner): return self.values.get((service, owner))
    def set_password(self, service, owner, value): self.values[service, owner] = value
    def delete_password(self, service, owner): del self.values[service, owner]


class BrowserProfileTests(unittest.TestCase):
    def test_oauth_codes_and_session_parameters_are_not_exposed_to_the_model(self):
        value = _public_url("https://example.com/callback?code=hidden-code&state=hidden-state&q=ordinary#access_token=hidden-token")
        self.assertNotIn("hidden-", value)
        self.assertIn("q=ordinary", value)

    def test_persistence_is_encrypted_account_scoped_and_forget_prevents_queued_save(self):
        with tempfile.TemporaryDirectory() as temporary:
            keys = MemoryKeychain()
            profile = BrowserProfile(temporary, "first-account", keys)
            state = {"cookies": [{"value": "private-cookie-value"}], "origins": []}
            profile.save(state)
            self.assertNotIn(b"private-cookie-value", profile.path.read_bytes())
            self.assertEqual(BrowserProfile(temporary, "first-account", keys).load(), state)
            self.assertIsNone(BrowserProfile(temporary, "second-account", keys).load())
            self.assertEqual(profile.path.stat().st_mode & 0o777, 0o600)
            profile.clear()
            profile.save(state)
            self.assertFalse(profile.path.exists())
            self.assertFalse(keys.values)

    def test_corrupt_or_symlink_profile_is_never_restored(self):
        with tempfile.TemporaryDirectory() as temporary:
            profile = BrowserProfile(temporary, "account", MemoryKeychain())
            profile.save({"cookies": [], "origins": []})
            data = bytearray(profile.path.read_bytes())
            data[-1] ^= 1
            profile.path.write_bytes(data)
            with self.assertRaises(BrowserError): profile.load()
            profile.path.unlink()
            target = Path(temporary) / "private"
            target.write_text("private")
            profile.path.symlink_to(target)
            with self.assertRaises(BrowserError): profile.load()

    def test_file_transfer_is_bounded_and_rejects_symlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "selected.txt"
            path.write_bytes(b"selected bytes")
            self.assertEqual(_upload_bytes(path)["buffer"], b"selected bytes")
            with self.assertRaises(BrowserError): _upload_bytes(path, 4)
            link = Path(temporary) / "link.txt"
            link.symlink_to(path)
            with self.assertRaises(OSError): _upload_bytes(link)
            with self.assertRaises(BrowserError): _save_download_bytes(link, b"overwritten")
            self.assertEqual(path.read_bytes(), b"selected bytes")
            _save_download_bytes(path, b"new approved bytes")
            self.assertEqual(path.read_bytes(), b"new approved bytes")


class BrowserTabsTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_socket_requires_opt_in_and_same_origin_in_its_own_tab(self):
        session = BrowserSession.__new__(BrowserSession)
        page = SimpleNamespace(url="https://example.com")
        session._page, session._tabs = page, {1: page}
        session._closed, session.allow_local, session.allow_websockets = False, True, True
        session._domains = {_origin(page.url), _origin("http://localhost:3000")}
        allowed = SimpleNamespace(url="wss://example.com/live", connect_to_server=Mock(), close=AsyncMock())
        with patch("browser_tools.network_url", new=AsyncMock()):
            await session._guard_socket(allowed, page)
        allowed.connect_to_server.assert_called_once()
        local = SimpleNamespace(url="ws://localhost:3000/private", connect_to_server=Mock(), close=AsyncMock())
        await session._guard_socket(local, page)
        local.connect_to_server.assert_not_called()
        local.close.assert_awaited_once()
        session.allow_websockets = False
        blocked = SimpleNamespace(url="wss://example.com/live", connect_to_server=Mock(), close=AsyncMock())
        await session._guard_socket(blocked, page)
        blocked.connect_to_server.assert_not_called()
        blocked.close.assert_awaited_once()

    async def test_tab_switch_clears_old_control_ids(self):
        session = BrowserSession.__new__(BrowserSession)
        page = SimpleNamespace(url="https://example.com", bring_to_front=AsyncMock())
        session._tabs = {2: page}
        session._page = SimpleNamespace(url="https://before.example")
        session._elements = {1: "old control"}
        session._ensure = AsyncMock()
        session._snapshot = AsyncMock(return_value={"tab": 2})
        result = await session._perform("select_tab", {"tab": 2})
        self.assertEqual(result["tab"], 2)
        self.assertEqual(session._elements, {})
        page.bring_to_front.assert_awaited_once()

    async def test_background_tab_cannot_request_a_local_preview(self):
        session = BrowserSession.__new__(BrowserSession)
        active = SimpleNamespace(url="http://localhost:3000")
        other = SimpleNamespace(url="https://example.com")
        frame = SimpleNamespace(parent_frame=None, page=other)
        other.main_frame = frame
        session._page, session._tabs = active, {1: active, 2: other}
        session._closed, session.allow_local = False, True
        session._domains = {_origin("http://localhost:3000")}
        session._last_network_error = ""
        request = SimpleNamespace(url="http://localhost:3000/private", frame=frame, redirected_from=None, is_navigation_request=lambda: False)
        route = SimpleNamespace(request=request, abort=AsyncMock(), continue_=AsyncMock())
        await session._route(route)
        route.abort.assert_awaited_once()
        route.continue_.assert_not_awaited()

    async def test_file_input_can_only_receive_native_picked_file_after_review(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "selected.txt"
            path.write_bytes(b"owned file")
            session = BrowserSession.__new__(BrowserSession)
            session._closed = False
            session._page = SimpleNamespace(url="https://example.com")
            session._snapshot_url = session._page.url
            info = {"tag": "input", "type": "file", "label": "Attachment", "name": "file", "autocomplete": "", "href": ""}
            handle = SimpleNamespace(evaluate=AsyncMock(return_value=info), set_input_files=AsyncMock())
            session._elements = {1: (handle, info)}
            session._ensure, session._confirm, session._snapshot = AsyncMock(), AsyncMock(), AsyncMock(return_value={"done": True})
            session.pick_upload = lambda: path
            await session._perform("upload", {"element": 1})
            payload = handle.set_input_files.call_args.args[0]
            self.assertEqual(payload["buffer"], b"owned file")
            self.assertNotIn("path", payload)
            self.assertIn("selected.txt", session._confirm.call_args.args[1])


class VoiceUpgradeTests(unittest.TestCase):
    def test_invalid_timing_rejected_and_explicit_finish_preserves_transcript(self):
        for kwargs in ({"silence_seconds": 0}, {"initial_timeout": float("inf")}, {"max_seconds": 100}):
            with self.assertRaises(VoiceError): VoiceSession(**kwargs)
        adapter = SimpleNamespace(start=lambda locale, result, error, ready: ready(), stop=lambda: None, finish=lambda: None)
        finals = []
        voice = VoiceSession(adapter=adapter, on_final=finals.append)
        voice.start()
        voice._result(voice._generation, "Send these words", False)
        voice.finish_utterance()
        self.assertEqual(voice.status()["state"], "finalizing")
        voice._complete(voice._generation)
        self.assertEqual(finals, ["Send these words"])
        voice.stop()

    def test_repeated_partial_does_not_extend_silence_forever(self):
        now = [0]
        adapter = SimpleNamespace(start=lambda locale, result, error, ready: ready(), stop=lambda: None, finish=lambda: None)
        voice = VoiceSession(adapter=adapter, clock=lambda: now[0])
        voice.start()
        generation = voice._generation
        voice._result(generation, "Same words", False)
        now[0] = 2
        voice._result(generation, "Same words", False)
        voice._tick(generation)
        self.assertEqual(voice.status()["state"], "finalizing")
        voice.stop()


if __name__ == "__main__":
    unittest.main()
