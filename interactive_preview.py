"""Explicit HTML previews in an offline browser, never the application WebView.

The opaque iframe has no same-origin, forms, popup, download or navigation grant.
Browser interception/CSP are defense in depth: macOS Seatbelt also denies network
operations for the browser and its descendants, including WebRTC traffic which
Playwright's offline mode alone does not block. Missing restrictions fail closed.

References: https://playwright.dev/python/docs/api/class-browsercontext
https://chromium.googlesource.com/chromium/src/+/refs/heads/main/sandbox/mac/
"""
import hashlib
from html import escape
import importlib.util
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import threading
import time

from chat import ChatError

MAX_HTML = 120000
MAX_LIFETIME = 900
SANDBOX = "/usr/bin/sandbox-exec"
NETWORK_PROFILE = "(version 1) (allow default) (deny network*)"
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
       "img-src data:; font-src data:; connect-src 'none'; object-src 'none'; "
       "frame-src 'none'; worker-src 'none'; media-src 'none'; base-uri 'none'; form-action 'none'")


class PreviewError(ChatError):
    pass


def validate_html(source):
    if not isinstance(source,str) or not source.strip() or len(source)>MAX_HTML or "\0" in source:
        raise PreviewError("Choose a self-contained HTML block of 1–120,000 characters.")
    return source


def preview_document(source):
    """Escape the complete source into a sandboxed opaque-origin iframe."""
    validate_html(source)
    inner='<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="'+escape(CSP,quote=True)+'">'+source
    return ('<!doctype html><html><head><meta charset="utf-8"><title>APRIL · Offline preview</title>'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; img-src data:; font-src data:; frame-src about:; object-src \'none\'; base-uri \'none\'; form-action \'none\'">'
            '<style>html,body{height:100%;margin:0;background:#fff;color:#17211f;font:14px system-ui}header{height:40px;box-sizing:border-box;padding:10px 16px;background:#eef3f0}iframe{display:block;width:100%;height:calc(100% - 40px);border:0}</style>'
            '</head><body><header>Offline preview · no network, saved website data or APRIL account access</header>'
            '<iframe title="Generated HTML preview" sandbox="allow-scripts" referrerpolicy="no-referrer" srcdoc="'+
            escape(inner,quote=True)+'"></iframe></body></html>')


def preview_support():
    if sys.platform!="darwin" or not Path(SANDBOX).is_file():
        return {"available":False,"reason":"Interactive previews require macOS network sandbox support."}
    if importlib.util.find_spec("playwright") is None:
        return {"available":False,"reason":"Install the optional Playwright browser components to use interactive previews."}
    return {"available":True,"reason":"Self-contained HTML and inline JavaScript run in a separate offline window. External packages and web services are unavailable."}


def probe_network_denial():
    """Trusted subprocess probe: success means TCP/UDP/IPv6 were all denied."""
    import errno
    import socket
    denied=[]
    for family,kind,address in ((socket.AF_INET,socket.SOCK_STREAM,("127.0.0.1",9)),
                                (socket.AF_INET,socket.SOCK_DGRAM,("127.0.0.1",9)),
                                (socket.AF_INET6,socket.SOCK_STREAM,("::1",9))):
        connection=None
        try:
            connection=socket.socket(family,kind)
            connection.settimeout(1)
            outcome=connection.connect_ex(address) if kind==socket.SOCK_STREAM else connection.sendto(b"",address)
        except OSError as exc:
            outcome=exc.errno
        finally:
            if connection is not None:
                connection.close()
        denied.append(outcome in (errno.EPERM,errno.EACCES))
    return 0 if all(denied) else 1


def sandbox_launcher(browser_path,directory):
    """Create a trusted launcher after testing the network-denial profile.

    Browser code is never put in this launcher. The browser receives only normal
    Playwright arguments; the original Chromium process sandbox stays enabled.
    """
    if sys.platform!="darwin" or not Path(SANDBOX).is_file() or not Path(browser_path).is_file():
        raise PreviewError("The isolated preview runtime is unavailable. Install Playwright Chromium on this Mac.")
    # A bundled APRIL executable is not a Python interpreter. Its entry point
    # handles this exact private flag before constructing the application.
    probe_command=([sys.executable,"--april-preview-network-probe"] if getattr(sys,"frozen",False) else
                   [sys.executable,"-c","from interactive_preview import probe_network_denial; raise SystemExit(probe_network_denial())"])
    try:
        checked=subprocess.run([SANDBOX,"-p",NETWORK_PROFILE,*probe_command],cwd=Path(__file__).resolve().parent,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=8,check=False)
    except (OSError,subprocess.SubprocessError):
        raise PreviewError("The preview network sandbox could not be verified. No preview was started.") from None
    if checked.returncode!=0:
        raise PreviewError("The preview network sandbox is unavailable. No preview was started.")
    launcher=Path(directory)/"offline-browser"
    # All shell words are fixed application values or quoted installed paths.
    # There is no user/model text, environment expansion or shell command input.
    launcher.write_text("#!/bin/sh\nexec "+" ".join(shlex.quote(arg) for arg in
        (SANDBOX,"-p",NETWORK_PROFILE,str(browser_path)))+' "$@"\n',encoding="utf-8")
    os.chmod(launcher,0o700)
    return str(launcher)


def configure_context(browser):
    """Install restrictions before any page or untrusted code exists."""
    context=browser.new_context(java_script_enabled=True,offline=True,service_workers="block",
        accept_downloads=False,permissions=[],viewport={"width":1100,"height":760})
    try:
        context.clear_permissions()
        context.route("**/*",lambda route:route.abort("blockedbyclient"))
        if not hasattr(context,"route_web_socket"):
            raise PreviewError("Update Playwright to a version with WebSocket interception before running a preview.")
        context.route_web_socket("**/*",lambda route:route.close())
        context.add_init_script("""(() => {
          for (const name of ['RTCPeerConnection','webkitRTCPeerConnection','RTCDataChannel','WebSocket','Worker','SharedWorker']) {
            try { Object.defineProperty(window,name,{value:undefined,writable:false,configurable:false}); } catch (_) {}
          }
        })();""")
        # Sandbox blocks navigations and popups; these guards also cover browser
        # interactions initiated outside the generated frame.
        pages=[]
        def opened(page):
            if pages:
                page.close()
                return
            pages.append(page)
            page.on("dialog",lambda dialog:dialog.dismiss())
            page.on("filechooser",lambda chooser:chooser.set_files([]))
            page.on("download",lambda download:download.cancel())
            def navigated(frame):
                if frame.url not in {"about:blank","about:srcdoc"} and not frame.url.startswith("about:srcdoc#"):
                    page.close()
            page.on("framenavigated",navigated)
        context.on("page",opened)
        return context
    except Exception:
        context.close()
        raise


class InteractivePreview:
    """One disposable browser process, owned by the currently signed-in account."""
    def __init__(self,owner,source):
        validate_html(source)
        support=preview_support()
        if not support["available"]:
            raise PreviewError(support["reason"])
        if not isinstance(owner,str) or not owner:
            raise PreviewError("Sign in before opening a preview.")
        self.owner=owner
        self.digest=hashlib.sha256(source.encode("utf-8")).hexdigest()
        self.characters=len(source)
        self._stop=threading.Event();self._ready=threading.Event();self._error=None;self._active=False
        self._thread=threading.Thread(target=self._run,args=(source,),daemon=True)
        self._thread.start()
        if not self._ready.wait(30):
            self.close()
            raise PreviewError("The isolated browser did not start in time. No unprotected preview was opened.")
        if self._error:
            self.close()
            raise PreviewError(self._error)

    def _run(self,source):
        try:
            from playwright.sync_api import sync_playwright
            with tempfile.TemporaryDirectory(prefix="april-preview-") as directory,sync_playwright() as driver:
                launcher=sandbox_launcher(driver.chromium.executable_path,directory)
                browser=driver.chromium.launch(executable_path=launcher,headless=False,chromium_sandbox=True,
                    timeout=15000,args=["--disable-background-networking","--disable-component-update",
                    "--disable-domain-reliability","--dns-prefetch-disable","--no-pings","--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
                context=None
                try:
                    context=configure_context(browser)
                    page=context.new_page()
                    page.set_content(preview_document(source),wait_until="domcontentloaded",timeout=5000)
                    self._active=True;self._ready.set();started=time.monotonic()
                    while not self._stop.is_set() and time.monotonic()-started<MAX_LIFETIME and browser.is_connected() and not page.is_closed():
                        page.wait_for_timeout(200)
                finally:
                    try:
                        if context is not None:
                            context.close()
                    finally:
                        browser.close()
        except PreviewError as exc:
            self._error=str(exc)
        except Exception:
            self._error="The isolated preview could not run. Check that Playwright Chromium is installed and its macOS sandbox can start. Network restrictions were not relaxed."
        finally:
            self._active=False;self._ready.set()

    def status(self):
        return {"active":self._active,"sha256":self.digest,"characters":self.characters,
                "expires_after_seconds":MAX_LIFETIME,"network":False,"storage":False,"application_bridge":False}

    def close(self):
        self._stop.set()
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout=3)
        self._active=False
