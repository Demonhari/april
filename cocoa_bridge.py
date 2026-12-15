"""CSP-compatible WebKit transport. Dispatch only the existing flat NativeAPI."""
import functools
import hmac
import json
import secrets
import threading
import time

from native_bridge import NativeAPI, UI_METHODS
from runtime_log import event


@functools.lru_cache(maxsize=1)
def _handler_class():
    import objc
    import WebKit

    class APRILMessageHandler(WebKit.NSObject, protocols=[objc.protocolNamed("WKScriptMessageHandlerWithReply")]):
        def userContentController_didReceiveScriptMessage_replyHandler_(self, controller, message, reply):
            from PyObjCTools import AppHelper
            if not message.frameInfo().isMainFrame():
                reply(None, "Invalid APRIL frame.")
                return
            self.transport.receive(message.body(), reply, AppHelper.callAfter)

    return APRILMessageHandler


class CocoaTransport:
    def __init__(self, controller):
        self.api = NativeAPI(controller)
        self.channel = secrets.token_hex(32)
        self._ready = False
        self._state_pending = threading.Lock()

    def attach(self, window):
        # Cocoa fires before_load on the main thread after installing the WKWebView.
        import WebKit
        try:
            content = window.native.contentView().configuration().userContentController()
            handler = _handler_class().alloc().init()
            handler.transport = self
            content.addScriptMessageHandlerWithReply_contentWorld_name_(
                handler, WebKit.WKContentWorld.pageWorld(), "april")
            event("WebKit bridge registered")
        except Exception as exc:
            event("WebKit registration failed", error=exc)
            raise

    def receive(self, body, reply, schedule):
        # No native reflection on WebView input. The per-launch channel also
        # prevents a different top-level document from inheriting access.
        try:
            channel, method, args = json.loads(body)
            if (not isinstance(channel, str) or not hmac.compare_digest(channel, self.channel)
                    or not isinstance(method, str) or method not in UI_METHODS
                    or not isinstance(args, list) or len(args) > 32):
                raise ValueError()
        except (TypeError, ValueError, RecursionError):
            reply(None, "Invalid APRIL request.")
            return
        if method == "state" and not self._state_pending.acquire(blocking=False):
            reply(None, "APRIL is still reading state.")
            return

        def run():
            start = time.monotonic()
            result = failure = None
            try:
                if method not in {"state", "report_ui_status"}:
                    event(f"{method} started")
                elif method == "state" and not self._ready:
                    event("Reading initial state", once=True)
                value = getattr(self.api, method)(*args)
                result = json.dumps(value, allow_nan=False, separators=(",", ":"))
                elapsed = int((time.monotonic() - start) * 1000)
                if method == "state":
                    if not self._ready or elapsed >= 1500:
                        event(f"State ready ({elapsed} ms)")
                    self._ready = True
                elif method != "report_ui_status":
                    outcome = "failed" if isinstance(value, dict) and value.get("error") else "finished"
                    event(f"{method} {outcome} ({elapsed} ms)")
            except Exception as exc:
                event(f"{method} failed", error=exc, once=method == "state")
                failure = "APRIL could not complete this request."
            finally:
                if method == "state":
                    self._state_pending.release()
            schedule(reply, result, failure)

        # Native dialogs, token exchange and pending OAuth must never run on Cocoa's UI thread.
        try:
            threading.Thread(target=run, daemon=True, name="APRIL-" + method).start()
        except RuntimeError as exc:
            if method == "state":
                self._state_pending.release()
            event("Could not start bridge worker", error=exc)
            reply(None, "APRIL could not start this request.")
