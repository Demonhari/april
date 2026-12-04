"""APRIL desktop shell. No server except a temporary OAuth callback."""
import asyncio
import fcntl
import hmac
import os
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from april_common.credentials import CredentialKey, CredentialStoreError, MacOSKeychain
from services.tri_triag.chatgpt_signin import ChatGPTAccount, ChatGPTConnectionError
from chat import ChatError, Store, discover, render, chat_with_tools, external_url
from clipboard import copy_text

USAGE_URL = "https://chatgpt.com/#settings/usage"

class LocalCallback(HTTPServer):
    def get_request(self):
        conn, address = super().get_request()
        conn.settimeout(3)
        return conn, address

def sign_in(account):
    result = {}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query, keep_blank_values=True)
            state = query.get("state", [""])[0]
            pending = account.pending
            valid = (self.headers.get("Host") == "127.0.0.1:" + str(self.server.server_port)
                     and parsed.path == "/auth/callback" and not parsed.scheme
                     and pending is not None and hmac.compare_digest(state, pending.state)
                     and all(len(query.get(key, [])) <= 1 for key in ("state", "code", "client_id", "error")))
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            if valid:
                result.update({key: query.get(key, [None])[0]
                               for key in ("state", "code", "client_id", "error")})
            self.wfile.write(b"Authorization received. Return to APRIL." if valid
                             else b"Invalid authorization callback.")

    with LocalCallback(("127.0.0.1", 0), Handler) as server:
        server.timeout = 0.5
        try:
            url = account.begin(port=server.server_port, returning=account.read() is not None)
            if not webbrowser.open(url):
                raise ChatError("Could not open the browser.")
            deadline = time.monotonic() + 300
            while not result and time.monotonic() < deadline:
                server.handle_request()
            if not result:
                raise ChatError("Sign-in timed out. Please try again.")
            return asyncio.run(account.finish(state=result["state"], code=result["code"],
                returned_client_id=result["client_id"], error=result["error"]))
        finally:
            account.pending = None

def safe_error(exc):
    if isinstance(exc, (ChatError, ChatGPTConnectionError, CredentialStoreError)):
        return str(exc)
    return "APRIL could not complete this action. Please retry."

class Bridge:
    """Only explicitly named chat operations are exposed to the local UI."""
    def __init__(self, directory):
        self.store = Store(directory / "chats.sqlite3")
        self.keys = MacOSKeychain()
        self.account = ChatGPTAccount(directory / "auth", credential_store=self.keys)
        self.guard = threading.RLock()
        self.owner = None
        self.email = None
        self.models = []
        self.busy = False
        self.error = ""
        self.activity = ""
        self.loop = None
        self.task = None
        self.cancel = False
        self._identity()

    def _identity(self):
        self.owner = self.email = None
        self.models = []
        try:
            record = self.account.read()
            if record and self.account.status().get("plan_usage_enabled"):
                subject = record.get("subject")
                if not isinstance(subject, str) or not subject:
                    raise ChatError("Invalid account identity. Sign in again.")
                self.owner = subject
                self.email = record.get("email") or "ChatGPT account"
        except Exception as exc:
            self.error = safe_error(exc)

    def _action(self, function):
        with self.guard:
            if self.busy:
                return {"error": "Wait for the current action to finish."}
            try:
                self.error = ""
                value = function()
                return {"value": value}
            except Exception as exc:
                self.error = safe_error(exc)
                return {"error": self.error}

    def _require(self):
        if not self.owner:
            raise ChatError("Continue with ChatGPT first.")
        return self.owner

    def _refresh(self):
        self.models = []
        self.models = asyncio.run(discover(self.account))

    def connect(self):
        # Mark busy but release the lock while browser authorization is pending.
        with self.guard:
            if self.busy:
                return {"error": "Another action is running."}
            self.busy = True
            self.error = ""
        try:
            sign_in(self.account)
            with self.guard:
                self._identity()
            self._refresh()
            return {"value": True}
        except Exception as exc:
            with self.guard:
                self.error = safe_error(exc)
            return {"error": self.error}
        finally:
            with self.guard:
                self.busy = False

    def refresh_models(self):
        def action():
            self._require()
            self._refresh()
        return self._action(action)

    def disconnect(self):
        def action():
            self.keys.delete(CredentialKey.CHATGPT_OAUTH)
            self.account.invalidate_model_cache()
            self._identity()
        return self._action(action)

    def copy_text(self, text):
        return copy_text(text)

    def manage_usage(self):
        webbrowser.open(USAGE_URL)

    def open_link(self, url):
        url = external_url(url)
        if not url:
            return {"error": "Only valid HTTPS links can be opened."}
        return {"value": bool(webbrowser.open(url))}

    def state(self, chat_id=None):
        with self.guard:
            messages = []
            chats = self.store.list(self.owner) if self.owner else []
            if self.owner and chat_id and any(c["id"] == chat_id for c in chats):
                messages = self.store.messages(self.owner, chat_id)
                for row in messages:
                    if row["role"] == "assistant" and row["body"]:
                        row["html"] = render(row["body"])
            return {"connected": bool(self.owner), "email": self.email,
                    "models": self.models, "chats": chats, "messages": messages,
                    "busy": self.busy, "error": self.error, "activity": self.activity}

    def new_chat(self):
        return self._action(lambda: self.store.create(self._require()))

    def rename_chat(self, chat_id, title):
        return self._action(lambda: self.store.rename(self._require(), chat_id, title))

    def delete_chat(self, chat_id):
        return self._action(lambda: self.store.delete(self._require(), chat_id))

    def send(self, chat_id, text, model):
        return self._start(chat_id, text, model)

    def retry(self, chat_id, model):
        return self._start(chat_id, None, model)

    def _start(self, chat_id, text, model):
        with self.guard:
            if self.busy:
                return {"error": "A response is already running."}
            try:
                self.error = ""
                owner = self._require()
                if model not in {m["slug"] for m in self.models}:
                    raise ChatError("Choose an available model.")
                mid, prompt = self.store.start(owner, chat_id, text)
                self.busy, self.cancel = True, False
                self.activity = "Thinking…"
                threading.Thread(target=self._worker,
                    args=(owner, chat_id, mid, model, prompt), daemon=True).start()
                return {"value": True}
            except Exception as exc:
                self.busy = False
                self.error = safe_error(exc)
                return {"error": self.error}

    def _worker(self, owner, chat_id, mid, model, prompt):
        pieces = []
        status = "failed"
        error = ""
        async def work():
            with self.guard:
                self.loop = asyncio.get_running_loop()
                self.task = asyncio.current_task()
                if self.cancel:
                    raise asyncio.CancelledError()
            def delta(value):
                pieces.append(value)
                self.store.save(owner, chat_id, mid, "".join(pieces), "streaming")
            def activity(value):
                with self.guard:
                    self.activity = value
            await chat_with_tools(self.account, model, prompt, delta, on_activity=activity)
        try:
            asyncio.run(work())
            status = "complete"
        except asyncio.CancelledError:
            status = "stopped"
        except Exception as exc:
            error = safe_error(exc)
        finally:
            with self.guard:
                try:
                    self.store.save(owner, chat_id, mid, "".join(pieces), status)
                except Exception as exc:
                    error = safe_error(exc)
                self.loop = self.task = None
                self.activity = ""
                self.busy = False
                self.error = error

    def stop(self):
        with self.guard:
            self.cancel = True
            if self.loop is not None and self.task is not None:
                try:
                    self.loop.call_soon_threadsafe(self.task.cancel)
                except RuntimeError:
                    pass
            return {"value": True}

def main():
    if sys.platform != "darwin":
        raise SystemExit("APRIL requires macOS.")
    import webview
    os.umask(0o077)
    directory = Path.home() / "Library" / "Application Support" / "APRIL Chat"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    # One app instance per new profile; no interference with the legacy app.
    with (directory / "instance.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("APRIL Chat is already running.")
        bridge = Bridge(directory)
        html = (Path(__file__).resolve().parent / "april.html").read_text(encoding="utf-8")
        window = webview.create_window("APRIL", html=html, js_api=bridge,
                                       width=1100, height=760, min_size=(720, 480), text_select=True)
        window.events.closing += lambda: bridge.stop() and True
        webview.start(gui="cocoa", debug=False, http_server=False)

if __name__ == "__main__":
    main()
