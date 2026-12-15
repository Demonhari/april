"""Offline startup, local log privacy and native message transport regressions."""
import json
import os
from pathlib import Path
import queue
import select
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import app
from cocoa_bridge import CocoaTransport
from runtime_log import event, live_log
from tests import test_capability_integration as foundation
from ui_bundle import load_ui


class RuntimeLogTests(unittest.TestCase):
    def test_terminal_launch_private_rotation_and_shutdown(self):
        with tempfile.TemporaryDirectory() as tmp, patch("runtime_log.subprocess.run") as launch:
            folder = Path(tmp) / "APRIL's test folder"
            started = threading.Event()
            launch.side_effect = lambda *a, **kw: started.set()
            with live_log(folder):
                self.assertTrue(started.wait(2))
                command = launch.call_args.args[0]
                self.assertEqual(command[:-1], ["/usr/bin/open", "-g", "-b", "com.apple.Terminal"])
                script = Path(command[-1])
                self.assertEqual(script.stat().st_mode & 0o777, 0o700)
                self.assertIn("/usr/bin/tail", script.read_text())
                self.assertIn(str(os.getpid()), script.read_text())
                try:
                    raise ValueError("PRIVATE_TEXT access_token=SECRET")
                except ValueError as exc:
                    event("Startup error", error=exc)
                for _ in range(3):
                    event("Polling failed", once=True)
                log = folder / "session.log"
                self.assertEqual(log.stat().st_mode & 0o777, 0o600)
                self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
                self.assertIn("ValueError", log.read_text())
                self.assertNotIn("SECRET", log.read_text())
                self.assertEqual(log.read_text().count("Polling failed"), 1)
            self.assertFalse(script.exists())
            with live_log(folder):
                self.assertIn("APRIL stopped", (folder / "previous.log").read_text())
                self.assertNotIn("ValueError", log.read_text())

    def test_viewer_follows_log_and_exits_with_app(self):
        with tempfile.TemporaryDirectory() as tmp:
            started = threading.Event()
            processes = []
            def launch(command):
                processes.append(subprocess.Popen(["/bin/sh", str(command)], stdout=subprocess.PIPE, stderr=subprocess.PIPE))
                started.set()
            with patch("runtime_log._open_terminal", launch), live_log(Path(tmp) / "A 'folder'"):
                self.assertTrue(started.wait(2))
                event("WebKit test started")
                stream = processes[0].stdout
                deadline = time.monotonic() + 4
                output = b""
                while b"WebKit test started" not in output and time.monotonic() < deadline:
                    if select.select([stream], [], [], 0.2)[0]:
                        chunk = os.read(stream.fileno(), 4096)
                        if not chunk:
                            break
                        output += chunk
            _, errors = processes[0].communicate(timeout=5)
            self.assertEqual(processes[0].returncode, 0, errors)
            self.assertIn(b"APRIL starting", output)
            self.assertIn(b"WebKit test started", output)

    def test_symlink_is_never_followed_and_logging_failure_does_not_block_launch(self):
        with tempfile.TemporaryDirectory() as tmp, patch("runtime_log._open_terminal") as launch:
            root = Path(tmp)
            other = root / "unrelated"
            other.write_text("preserve")
            (root / "session.log").symlink_to(other)
            with live_log(root):
                event("Opening app")
            self.assertEqual(other.read_text(), "preserve")
            launch.assert_not_called()

    def test_only_interactive_launch_opens_terminal(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app.sys, "platform", "darwin"), \
                patch("app.Path.home", return_value=Path(tmp)), patch("app.os.umask"), \
                patch("app.live_log") as logs, patch("app._open_desktop") as desktop, \
                patch("app.Bridge"), patch("background.tick"):
            with patch.object(app.sys, "argv", ["app", "--background-once"]):
                app.main()
            logs.assert_not_called()
            desktop.assert_not_called()
            with patch.object(app.sys, "argv", ["app"]):
                app.main()
            logs.assert_called_once_with()
            desktop.assert_called_once()


class TransportTests(unittest.TestCase):
    setUp = foundation.CapabilityIntegrationTests.setUp
    tearDown = foundation.CapabilityIntegrationTests.tearDown

    def request(self, transport, method, args, channel=None):
        replies = queue.Queue()
        transport.receive(json.dumps([channel or transport.channel, method, args]),
                          lambda value, error: replies.put((value, error)), lambda fn, *args: fn(*args))
        return replies

    def test_calls_use_flat_api_and_reject_untrusted_frame_data(self):
        transport = CocoaTransport(self.bridge)
        with self.assertRaises(ValueError):
            load_ui(channel="</script>")
        for name, arguments, channel in (("account", [], None), ("_refresh", [], None),
                                         ("state", {}, None), ("state", [], "wrong")):
            value, error = self.request(transport, name, arguments, channel).get(timeout=2)
            self.assertIsNone(value)
            self.assertEqual(error, "Invalid APRIL request.")
        value, error = self.request(transport, "state", [None, ""]).get(timeout=5)
        self.assertIsNone(error)
        self.assertTrue(json.loads(value)["connected"])
        self.assertNotIn(transport.channel, value)

    def test_slow_state_does_not_block_cancel_or_stack_duplicate_reads(self):
        gate, waiting = threading.Event(), threading.Event()
        def slow(*args):
            waiting.set()
            gate.wait(4)
            return {"connected": False}
        transport = CocoaTransport(self.bridge)
        transport.api.state = slow
        pending = self.request(transport, "state", [None, ""])
        try:
            self.assertTrue(waiting.wait(1))
            self.assertIn("still reading", self.request(transport, "state", [None, ""]).get(timeout=1)[1])
            self.assertEqual(json.loads(self.request(transport, "cancel_sign_in", []).get(timeout=1)[0]), {"value": True})
            self.assertTrue(self.bridge._signin_cancel.is_set())
        finally:
            gate.set()
        self.assertIsNone(pending.get(timeout=2)[1])

    def test_errors_and_webview_input_never_reach_the_log(self):
        transport = CocoaTransport(self.bridge)
        with tempfile.TemporaryDirectory() as tmp, patch("runtime_log._open_terminal"), live_log(Path(tmp)):
            transport.api.state = Mock(side_effect=RuntimeError("SECRET_TOKEN"))
            value, error = self.request(transport, "state", [None, "PRIVATE_QUERY"]).get(timeout=2)
            self.assertIsNone(value)
            self.assertNotIn("SECRET_TOKEN", error)
            self.assertFalse(transport.api.report_ui_status("PRIVATE_CHAT")["value"])
            self.assertTrue(transport.api.report_ui_status("render-failed")["value"])
            log = (Path(tmp) / "session.log").read_text()
            self.assertIn("RuntimeError", log)
            self.assertIn("UI render-failed", log)
            self.assertNotIn("PRIVATE", log)
            self.assertNotIn("SECRET", log)

    def test_optional_failure_does_not_block_chat_and_signed_out_skips_probes(self):
        with patch.object(self.bridge, "_capability_state", side_effect=OSError("private path")) as probe:
            state = self.bridge.state(self.chat)
            self.assertTrue(state["connected"])
            self.assertTrue(state["models"])
            self.assertFalse(state["capabilities"]["execution"]["enabled"])
            self.assertNotIn("private path", json.dumps(state))
            self.bridge.owner = None
            self.bridge.models = []
            self.bridge.signing_in = True
            state = self.bridge.state()
            self.assertFalse(state["connected"])
            self.assertTrue(state["signing_in"])
            probe.assert_called_once()

    def test_model_discovery_allows_polling_and_rejects_late_account_results(self):
        waiting, release = threading.Event(), threading.Event()
        transport = CocoaTransport(self.bridge)

        async def discover(account):
            waiting.set()
            release.wait(5)
            return [{"slug": "stale"}]

        with patch("app.discover", discover):
            pending = self.request(transport, "refresh_models", [])
            try:
                self.assertTrue(waiting.wait(2))
                state = self.request(transport, "state", [None, ""]).get(timeout=2)
                self.assertTrue(json.loads(state[0])["busy"])
                self.bridge.owner = "different-owner"
            finally:
                release.set()
            self.assertIn("Account changed", json.loads(pending.get(timeout=2)[0])["error"])
            self.assertEqual(self.bridge.models, [])
            self.assertFalse(self.bridge.busy)
