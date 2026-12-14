"""Explicit HTML previews in an offline browser, never the application WebView.

The opaque iframe has no same-origin, forms, popup, download or navigation grant.
Browser interception/CSP are defense in depth: macOS Seatbelt also denies network
operations for the browser and its descendants, including WebRTC traffic which
Playwright's offline mode alone does not block. Missing restrictions fail closed.

References: https://playwright.dev/python/docs/api/class-browsercontext
https://chromium.googlesource.com/chromium/src/+/refs/heads/main/sandbox/mac/
"""
from contextlib import contextmanager
import base64
import json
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
import uuid
from types import MappingProxyType

from chat import ChatError

MAX_HTML = 120000


class ProjectHTML(str):
    """Native verified bundles may include offline static assets."""

    def __new__(cls, text, modules=None, handler=None, viewport="desktop"):
        if viewport not in ("phone","tablet","desktop"):
            raise PreviewError("Choose a supported preview width.")
        value = super().__new__(cls, text)
        value.modules = MappingProxyType(dict(modules or {}))
        value.handler = handler
        value.viewport = viewport
        return value


MAX_LIFETIME = 900
SANDBOX = "/usr/bin/sandbox-exec"
IPC_PARENT = "/private/tmp"
# Chromium's ProcessSingleton needs a Unix socket in its temporary directory.
# Keep that exception scoped to one private preview directory, never all AF_UNIX
# sockets or the system temporary directory. Parameterized path filters follow
# https://github.com/openai/codex/blob/main/codex-rs/sandboxing/src/seatbelt.rs.
NETWORK_PROFILE = '''(version 1)
(allow default)
(deny network*)
(allow network-bind (local unix-socket (subpath (param "PREVIEW_IPC"))))
(allow network-inbound (local unix-socket (subpath (param "PREVIEW_IPC"))))
(allow network-outbound (remote unix-socket (subpath (param "PREVIEW_IPC"))))'''
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
       "img-src data:; font-src data:; connect-src 'none'; object-src 'none'; "
       "frame-src 'none'; worker-src 'none'; media-src 'none'; base-uri 'none'; form-action 'none'")
OUTER_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
             "img-src data:; font-src data:; frame-src about:; object-src 'none'; "
             "base-uri 'none'; form-action 'none'")
LOCKDOWN_SCRIPT = """(() => {
  for (const name of ['RTCPeerConnection','webkitRTCPeerConnection','RTCDataChannel','WebSocket','Worker','SharedWorker']) {
    Object.defineProperty(window,name,{value:undefined,writable:false,configurable:false});
  }
})();"""


class PreviewError(ChatError):
    pass


def validate_html(source):
    if not isinstance(source,str) or not source.strip() or len(source)>(6_000_000 if isinstance(source, ProjectHTML) else MAX_HTML) or "\0" in source:
        raise PreviewError("Choose a self-contained HTML block of 1–120,000 characters.")
    return source


ORIGIN = "https://april-preview.invalid"


def _policy(source, outer=False):
    policy = OUTER_CSP if outer else CSP
    if isinstance(source, ProjectHTML):
        if source.modules or 'src="data:text/javascript;base64,' in source:
            policy = policy.replace("script-src ", "script-src data: ")
        if source.handler:
            policy = policy.replace("base-uri 'none'", "base-uri "+ORIGIN+"/")
    return policy


# These two scripts run exclusively in the protected Chromium instance. The
# trusted outer page queues bounded JSON strings for the other container. No
# exposed Python functions, browser network requests or native app handles.
_API_HOST = r"""<script>(() => {
  const queue=[];
  let port=null;
  window.addEventListener('message', event => {
    if(event.origin!=='null'||event.source!==document.querySelector('iframe')?.contentWindow||
       event.ports.length!==1||typeof event.data!=='string')return;
    const channel=event.ports[0];
    if(event.data.length>60000||queue.length>=8){channel.postMessage(null);channel.close();return;}
    queue.push([channel,event.data]);
  });
  Object.defineProperty(window,'takePreviewRequest',{value:()=>{
    if(port||!queue.length)return null;
    const [reply,data]=queue.shift();port=reply;return data;
  }});
  Object.defineProperty(window,'finishPreviewRequest',{value:body=>{
    if(port){port.postMessage(body);port.close();port=null;}
  }});
})();</script>"""

_API_CLIENT = r"""<script>(() => {
  const base='https://april-preview.invalid/';
  const localFetch=async (input,options)=>{
    const request=new Request(input instanceof Request?input:new URL(input,base),options);
    const url=new URL(request.url);
    if(url.origin!==new URL(base).origin||!url.pathname.startsWith('/api/')||
       !['GET','POST','PUT','PATCH','DELETE'].includes(request.method))throw new TypeError('Only local API routes are available');
    const body=await request.text();
    if(new TextEncoder().encode(body).length>8192)throw new TypeError('Preview request too large');
    const channel=new MessageChannel();
    return new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>{channel.port1.close();reject(new Error('Preview API timed out'));},10000);
      channel.port1.onmessage=event=>{
        clearTimeout(timer);channel.port1.close();
        resolve(new Response(event.data||'{"error":"Preview API unavailable"}',{
          status:event.data?200:502,headers:{'Content-Type':'application/json'}}));
      };
      parent.postMessage(JSON.stringify([request.method,url.pathname+url.search,body]),new URL(base).origin,[channel.port2]);
    });
  };
  Object.defineProperty(window,'fetch',{value:localFetch});
})();</script>"""


def service_preview_api(page,backend):
    """Relay only a bounded JSON exchange with the disposable preview handler."""
    raw=page.evaluate("() => window.takePreviewRequest()")
    if raw is None:
        return False
    result=None
    try:
        if not isinstance(raw,str) or len(raw)>60000:
            raise ValueError()
        parts=json.loads(raw)
        if not isinstance(parts,list) or len(parts)!=3 or any(not isinstance(v,str) for v in parts):
            raise ValueError()
        method,path,body=parts
        if method in ("GET","POST","PUT","PATCH","DELETE") and path.startswith("/api/") and len(path)<=1024 and len(body.encode())<=8192:
            result=backend.request(method,path,body.encode())
    except (ValueError,RecursionError):
        pass
    page.evaluate("body => window.finishPreviewRequest(body)",result.decode() if result else None)
    return True


def _local_bootstrap(source):
    if not isinstance(source,ProjectHTML):
        return ""
    # Avoid depending on a cross-origin srcdoc inheriting the outer page URL
    # or on an offline browser intercepting module subrequests.
    prefix='<base href="'+ORIGIN+'/">'+_API_CLIENT if source.handler else ""
    if source.modules:
        imports={"april-local-"+str(i):"data:text/javascript;base64,"+base64.b64encode(data).decode("ascii")
                 for i,data in enumerate(source.modules.values())}
        prefix+='<script type="importmap">'+json.dumps({"imports":imports})+'</script>'
    return prefix


def preview_document(source):
    """Escape the complete source into a sandboxed opaque-origin iframe."""
    validate_html(source)
    # Chromium does not consistently apply Playwright init scripts to an opaque
    # srcdoc realm. The fixed lockdown therefore precedes every generated byte
    # inside that realm as well as being registered on the browser context.
    width={"phone":390,"tablet":768,"desktop":1100}[getattr(source,"viewport","desktop")]
    host=_API_HOST if isinstance(source,ProjectHTML) and source.handler else ""
    inner=('<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="'+
           escape(_policy(source),quote=True)+'"><script>'+LOCKDOWN_SCRIPT+'</script>'+_local_bootstrap(source)+source)
    if isinstance(source,ProjectHTML):
        # An out-of-process sandboxed frame starts at 0×0 until Chromium
        # delivers its first layout. Keep *all* project code (including
        # synchronous scripts, module imports and server markup) behind the
        # same size barrier, inside that very frame. Never reload an app or
        # replay its initial API requests on a resize.
        payload=json.dumps(inner,ensure_ascii=False).replace("<",r"\u003c")
        inner=('<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="'+
               escape(_policy(source),quote=True)+'"><script>'+LOCKDOWN_SCRIPT+
               '(() => {const start=()=>{if(innerWidth!=='+str(width)+'||innerHeight<=0)return;'
               'removeEventListener("resize",start);document.open();document.write('+payload+');document.close()};'
               'addEventListener("resize",start);start()})();</script>')
    return ('<!doctype html><html><head><meta charset="utf-8"><title>APRIL · Offline preview</title>'
            '<meta http-equiv="Content-Security-Policy" content="'+escape(_policy(source,True),quote=True)+'">'
            '<style>html,body{height:100%;margin:0;background:#fff;color:#17211f;font:14px system-ui}header{height:40px;box-sizing:border-box;padding:10px 16px;background:#eef3f0}iframe{display:block;margin:auto;width:'+str(width)+'px;height:calc(100% - 40px);border:0}</style>'
            '</head><body><header>Offline preview · no network, saved website data or APRIL account access</header>'+host+
            '<iframe title="Generated HTML preview" sandbox="allow-scripts" referrerpolicy="no-referrer" srcdoc="'+
            escape(inner,quote=True)+'"></iframe></body></html>')


def preview_support():
    # Real Apple Silicon and Intel CI both reject Chromium's child sandbox
    # initialization inside inherited Seatbelt confinement. Keep this legacy
    # launcher unavailable; product previews use the independent container
    # network boundary in container_preview instead of disabling either layer.
    return {"available":False,"reason":"Direct Mac previews are unavailable because Chromium cannot initialize its sandbox inside macOS network confinement. Configure the isolated local container preview runtime instead."}


def probe_network_denial():
    """Probe the exact browser policy: IP denied, only private socket IPC works."""
    import errno
    import socket
    denied=[]
    for family,host in ((socket.AF_INET,"127.0.0.1"),(socket.AF_INET6,"::1")):
        for kind in (socket.SOCK_STREAM,socket.SOCK_DGRAM):
            for operation in ("outbound","bind"):
                connection=None
                try:
                    connection=socket.socket(family,kind)
                    connection.settimeout(1)
                    if operation=="bind":
                        connection.bind((host,0));outcome=0
                    else:
                        outcome=connection.connect_ex((host,9)) if kind==socket.SOCK_STREAM else connection.sendto(b"",(host,9))
                except OSError as exc:
                    outcome=exc.errno
                finally:
                    if connection is not None:
                        connection.close()
                denied.append(outcome in (errno.EPERM,errno.EACCES))
    if not all(denied):
        return 1
    directory=os.environ.get("APRIL_PREVIEW_IPC_DIR")
    return 0 if directory is None or _probe_private_ipc(directory) else 1


def _probe_private_ipc(directory):
    """Run only in the trusted probe subprocess, before generated code exists."""
    import errno
    import socket
    previous=Path.cwd();bound=[];connections=[]
    name="probe-"+str(os.getpid())
    try:
        # Relative socket addresses avoid sockaddr_un path-length limits when
        # macOS supplies a long per-user temporary directory. Seatbelt resolves
        # them against this canonical, privately created working directory.
        os.chdir(directory)
        listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);connections.append(listener)
        listener.settimeout(1);listener.bind(name);bound.append(name);listener.listen(1)
        client=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);connections.append(client)
        client.settimeout(1);client.connect(name)
        accepted,_=listener.accept();connections.append(accepted);accepted.settimeout(1)
        client.sendall(b"p")
        if accepted.recv(1)!=b"p":return False
        outside=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);connections.append(outside)
        try:
            outside.bind("../"+name);bound.append("../"+name)
        except OSError as exc:
            return exc.errno in (errno.EPERM,errno.EACCES)
        return False
    except OSError:
        return False
    finally:
        for connection in connections:connection.close()
        for path in bound:
            try:os.unlink(path)
            except OSError:pass
        os.chdir(previous)


@contextmanager
def sandbox_launcher(browser_path,directory):
    """Own a short private IPC directory and a verified browser launcher.

    Browser code is never put in this launcher. The browser receives only normal
    Playwright arguments; the original Chromium process sandbox stays enabled.
    """
    if sys.platform!="darwin" or not Path(SANDBOX).is_file() or not Path(browser_path).is_file():
        raise PreviewError("The isolated preview runtime is unavailable. Install Playwright Chromium on this Mac.")
    try:
        temporary=tempfile.TemporaryDirectory(prefix="apr-ipc-",dir=IPC_PARENT)
    except OSError:
        raise PreviewError("A private preview IPC directory could not be created. No preview was started.") from None
    # macOS's normal per-user temporary paths can exceed sockaddr_un limits
    # after Chromium adds its own directory and SingletonSocket names. Own a
    # separate short directory until the browser has closed, even if the caller
    # supplied a long launcher path. Only this exact directory is granted.
    with temporary as private:
        ipc=Path(private).resolve()
        os.chmod(ipc,0o700)
        sandbox_args=[SANDBOX,"-D","PREVIEW_IPC="+str(ipc),"-p",NETWORK_PROFILE]
        # Chromium's macOS GetTempDir intentionally uses MAC_CHROMIUM_TMPDIR
        # before NSTemporaryDirectory, not TMPDIR. Set both for Chromium and
        # other subprocesses to use the same private location.
        # https://chromium.googlesource.com/chromium/src/+/main/base/files/file_util_apple.mm
        environment={**os.environ,"TMPDIR":str(ipc),"MAC_CHROMIUM_TMPDIR":str(ipc),"APRIL_PREVIEW_IPC_DIR":str(ipc)}
        # A bundled APRIL executable is not a Python interpreter. Its entry
        # point handles this private flag before constructing the application.
        probe_command=([sys.executable,"--april-preview-network-probe"] if getattr(sys,"frozen",False) else
                       [sys.executable,"-c","from interactive_preview import probe_network_denial; raise SystemExit(probe_network_denial())"])
        try:
            checked=subprocess.run([*sandbox_args,*probe_command],cwd=Path(__file__).resolve().parent,env=environment,
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=12,check=False)
        except (OSError,subprocess.SubprocessError):
            raise PreviewError("The preview network sandbox could not be verified. No preview was started.") from None
        if checked.returncode!=0:
            raise PreviewError("The preview network sandbox is unavailable. No preview was started.")
        launcher=Path(directory)/"offline-browser"
        # All shell words are fixed application values or quoted installed
        # paths. No user/model text or shell command input enters this script.
        launcher.write_text("#!/bin/sh\nexport TMPDIR="+shlex.quote(str(ipc))+"\nexport MAC_CHROMIUM_TMPDIR="+shlex.quote(str(ipc))+"\nexport APRIL_PREVIEW_IPC_DIR="+shlex.quote(str(ipc))+"\nexec "+
            " ".join(shlex.quote(arg) for arg in (*sandbox_args,str(browser_path)))+' "$@"\n',encoding="utf-8")
        os.chmod(launcher,0o700)
        try:
            yield str(launcher)
        finally:
            launcher.unlink(missing_ok=True)


def configure_context(browser):
    """Install restrictions before any page or untrusted code exists."""
    context=browser.new_context(java_script_enabled=True,offline=True,service_workers="block",
        accept_downloads=False,permissions=[],viewport={"width":1100,"height":760})
    bootstrap={"page":None,"url":None,"document":None,"used":False}
    context._april_preview_bootstrap=bootstrap
    try:
        context.clear_permissions()
        def requested(route):
            request=route.request
            # No request reaches the network. Only the one trusted main-frame
            # document navigation is fulfilled locally, without redirects.
            if (bootstrap["url"] is not None and not bootstrap["used"]
                    and request.url==bootstrap["url"] and request.method=="GET"
                    and request.is_navigation_request() and request.resource_type=="document"
                    and request.redirected_from is None
                    and request.frame is bootstrap["page"].main_frame
                    and isinstance(bootstrap["document"],str)):
                bootstrap["used"]=True
                document=bootstrap["document"];bootstrap["document"]=None
                route.fulfill(status=200,content_type="text/html; charset=utf-8",body=document,
                    headers={"Content-Security-Policy":_policy(bootstrap.get("project"),True),"Cache-Control":"no-store",
                             "Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff"})
            else:
                route.abort("blockedbyclient")
        context.route("**/*",requested)
        if not hasattr(context,"route_web_socket"):
            raise PreviewError("Update Playwright to a version with WebSocket interception before running a preview.")
        context.route_web_socket("**/*",lambda route:route.close())
        context.add_init_script(LOCKDOWN_SCRIPT)
        # Sandbox blocks navigations and popups; these guards also cover browser
        # interactions initiated outside the generated frame.
        pages=[]
        def opened(page):
            if pages:
                page.close()
                return
            pages.append(page)
            bootstrap["page"]=page
            page.on("dialog",lambda dialog:dialog.dismiss())
            page.on("filechooser",lambda chooser:chooser.set_files([]))
            page.on("download",lambda download:download.cancel())
            def navigated(frame):
                if frame is page.main_frame:
                    allowed=(frame.url=="about:blank" and not bootstrap["used"]) or (
                        bootstrap["used"] and frame.url==bootstrap["url"])
                else:
                    allowed=frame.url in {"about:blank","about:srcdoc"} or frame.url.startswith("about:srcdoc#")
                if not allowed:
                    page.close()
            page.on("framenavigated",navigated)
        context.on("page",opened)
        return context
    except Exception:
        context.close()
        raise


def load_preview_page(page,source):
    """Load one in-memory document into an already restricted context.

    Giving the outer document a site before creating its opaque srcdoc child
    avoids Chromium's SiteInstance assertion on initial about:blank documents.
    The random .invalid URL is an internal address: its exact GET is fulfilled
    by the context route, never continued or served by a local/network server.
    """
    document=preview_document(source)
    bootstrap=getattr(page.context,"_april_preview_bootstrap",None)
    if (not isinstance(bootstrap,dict) or bootstrap.get("page") is not page
            or bootstrap.get("url") is not None or page.is_closed()):
        raise PreviewError("Use a fresh restricted preview window to load this document.")
    bootstrap["url"]="https://april-preview.invalid/"+uuid.uuid4().hex
    if isinstance(source,ProjectHTML):
        bootstrap["project"]=source
    bootstrap["document"]=document
    try:
        page.goto(bootstrap["url"],wait_until="domcontentloaded",timeout=5000)
        if not bootstrap["used"]:
            raise PreviewError("The preview document was not loaded by its isolated local route.")
    finally:
        bootstrap["document"]=None
    return page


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
            with tempfile.TemporaryDirectory(prefix="april-preview-") as directory,sync_playwright() as driver,\
                    sandbox_launcher(driver.chromium.executable_path,directory) as launcher:
                browser=driver.chromium.launch(executable_path=launcher,headless=False,chromium_sandbox=True,
                    timeout=15000,args=["--disable-background-networking","--disable-component-update",
                    "--disable-domain-reliability","--dns-prefetch-disable","--no-pings","--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
                context=None
                try:
                    context=configure_context(browser)
                    page=context.new_page()
                    load_preview_page(page,source)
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
