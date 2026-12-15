"""Cold-start APRIL in an actual Cocoa WebView, without a profile or credentials."""
from pathlib import Path
import subprocess
import sys
import unittest


def probe():
    import threading
    from types import SimpleNamespace
    import webview
    from cocoa_bridge import CocoaTransport
    from native_bridge import UI_METHODS
    from ui_bundle import load_ui

    ready = threading.Event()
    read = threading.Event()

    def state(chat_id, query):
        read.set()
        return {"connected": False, "models": [], "chats": [], "messages": [],
                "capabilities": {}, "busy": False, "current_valid": False}

    def report(stage, line=0):
        if stage in ("ready", "recovered"):
            ready.set()
        return {"value": True}

    host = SimpleNamespace(**{name: lambda *args: None for name in UI_METHODS})
    host.state = state
    host.report_ui_status = report
    transport = CocoaTransport(host)
    window = webview.create_window("APRIL offline startup", html=load_ui(channel=transport.channel),
                                   hidden=True, text_select=True)
    window.events.before_load += transport.attach

    def close():
        ready.wait(20)
        window.destroy()

    webview.start(close, gui="cocoa", debug=False, http_server=False)
    if not (read.is_set() and ready.is_set()):
        raise RuntimeError("No successful WebKit state round trip")
    print("APRIL WebKit state round trip passed")


@unittest.skipUnless(sys.platform == "darwin", "Real WKWebView requires macOS")
class NativeStartupTests(unittest.TestCase):
    def test_initial_state_round_trip_in_cocoa(self):
        result = subprocess.run([sys.executable, "-m", "tests.test_native_ui_startup", "--probe"],
                                cwd=Path(__file__).resolve().parents[1], timeout=45,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("APRIL WebKit state round trip passed", result.stdout)


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        probe()
    else:
        unittest.main()
