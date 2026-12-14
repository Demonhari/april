"""Opt-in local container previews, with no IP sockets or host filesystem mounts.

The app exchanges CDP bytes over pipes; its WebView receives only bounded PNGs.
The trusted image uses nonroot Chromium with its own sandbox. Container setup is
an explicit separate action and preview launch never pulls or builds an image.

Seccomp derives from Microsoft's documented Chromium user-namespace profile:
https://playwright.dev/python/docs/docker#crawling-and-scraping
https://github.com/microsoft/playwright/blob/main/utils/docker/seccomp_profile.json
IP, packet/vsock and legacy socketcall are excluded; io_uring is excluded so it
cannot create sockets outside the syscall filter. AF_UNIX IPC and AF_NETLINK
interface inspection remain local. clone3 returns ENOSYS for safe clone fallback.
The chroot syscall remains available for Chromium to drop filesystem access
inside its own user namespace; the container itself retains no capabilities.
"""
from contextlib import contextmanager
import base64
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import queue
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
import uuid

from interactive_preview import PreviewError, configure_context, load_preview_page, validate_html

PLAYWRIGHT_VERSION = "1.65.2"
IMAGE_TAG = "april-preview-runtime:1"
IMAGE_LABEL = "org.april.preview.runtime"
RUNTIME_VERSION = "1"
WIDTH, HEIGHT = 1100, 760
MAX_LIFETIME = 900
MAX_FRAME_BYTES = 5 * 1024 * 1024  # Base64 plus prefix stays below the bridge's 8 MiB cap.
ASSETS = Path(__file__).resolve().parent / "scripts"
KEYS = frozenset(("Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowUp", "ArrowDown",
                  "ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown", "Space"))
_IMAGE_RE = re.compile(r"sha256:[0-9a-f]{64}\Z")
_NAME_RE = re.compile(r"april-preview-[0-9a-f]{32}\Z")
_support_lock = threading.Lock()
_support_cache = (0.0, None)


def _docker_env():
    # No host credential, SSH agent, proxy, remote-context or builder variables.
    return {key: value for key, value in os.environ.items()
            if key in {"PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL"}}


def _docker_binary():
    candidate = shutil.which("docker")
    if not candidate:
        candidate = next((path for path in ("/usr/local/bin/docker", "/opt/homebrew/bin/docker",
            "/Applications/Docker.app/Contents/Resources/bin/docker") if os.access(path, os.X_OK)), None)
    if not candidate or not Path(candidate).is_file():
        raise PreviewError("Install and start a local Docker engine, then run scripts/setup_preview.sh explicitly.")
    return str(Path(candidate).resolve())


def _endpoint(value, check_socket=True):
    if not isinstance(value, str) or len(value) > 500 or any(ord(c) < 32 for c in value) or "%" in value:
        raise PreviewError("Choose a local Docker Unix socket; remote engines are unsupported.")
    parsed = urlsplit(value)
    if parsed.scheme != "unix" or parsed.netloc or parsed.query or parsed.fragment or not parsed.path.startswith("/"):
        raise PreviewError("Choose a local Docker Unix socket; remote engines are unsupported.")
    path = Path(parsed.path)
    if check_socket:
        try:
            path = path.resolve(strict=True)
            info = path.stat()
        except OSError:
            raise PreviewError("Start the selected local Docker engine before opening a preview.") from None
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid not in {0, os.getuid()} or info.st_mode & 0o002:
            raise PreviewError("The Docker endpoint must be a protected local Unix socket.")
    return "unix://" + str(path)


def _run_json(command, timeout=8, environment=None):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
            timeout=timeout, check=False, env=environment or _docker_env())
    except (OSError, subprocess.SubprocessError):
        raise PreviewError("The local preview engine did not respond. Start Docker and try again.") from None
    if result.returncode or len(result.stdout) > 500000:
        raise PreviewError("The local preview runtime is unavailable. Run scripts/setup_preview.sh explicitly.")
    try:
        return json.loads(result.stdout)
    except (ValueError, UnicodeError):
        raise PreviewError("The local preview engine returned an invalid response.") from None


def _local_engine():
    docker = _docker_binary()
    host = os.environ.get("DOCKER_HOST")
    context = os.environ.get("DOCKER_CONTEXT")
    if host and context:
        raise PreviewError("Select one local Docker context; conflicting engine settings are unsupported.")
    if not host:
        command = [docker, "context", "inspect"]
        if context:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", context):
                raise PreviewError("Choose a valid local Docker context.")
            command.append(context)
        value = _run_json(command)
        try:
            if len(value) != 1:
                raise ValueError()
            host = value[0]["Endpoints"]["docker"]["Host"]
        except (KeyError, IndexError, TypeError, ValueError):
            raise PreviewError("Choose a local Docker Unix-socket context.") from None
    return {"docker": docker, "endpoint": _endpoint(host)}


def _entry_hash():
    try:
        return hashlib.sha256((ASSETS / "preview_container_entry.py").read_bytes()).hexdigest()
    except OSError:
        raise PreviewError("The protected preview assets are missing. Reinstall APRIL.") from None


def _inspect_image(runtime, image=IMAGE_TAG):
    values = _run_json([runtime["docker"], "--host", runtime["endpoint"], "image", "inspect", image])
    try:
        value = values[0]; config = value["Config"]; labels = config["Labels"]
        image_id = value["Id"]
        valid = (len(values) == 1 and _IMAGE_RE.fullmatch(image_id) and value["Os"] == "linux"
            and labels[IMAGE_LABEL] == RUNTIME_VERSION
            and labels["org.april.preview.playwright"] == PLAYWRIGHT_VERSION
            and labels["org.april.preview.entry-sha256"] == _entry_hash()
            and config["User"] == "1000:1000"
            and config["Entrypoint"] == ["/usr/bin/python3", "/opt/april/preview_container_entry.py"]
            and not config.get("Volumes") and not config.get("ExposedPorts") and not config.get("Cmd"))
    except (KeyError, IndexError, TypeError):
        valid = False
    if not valid or (image != IMAGE_TAG and image != image_id):
        raise PreviewError("The local preview image does not match this APRIL version. Run scripts/setup_preview.sh explicitly.")
    return image_id


def _runtime():
    try:
        version = importlib.metadata.version("playwright")
    except importlib.metadata.PackageNotFoundError:
        version = None
    if version != PLAYWRIGHT_VERSION:
        raise PreviewError("Update APRIL's dependencies to Playwright " + PLAYWRIGHT_VERSION + ", then run scripts/setup_preview.sh explicitly.")
    runtime = _local_engine()
    runtime["image_id"] = _inspect_image(runtime)
    _profile_path()
    return runtime


def preview_support():
    global _support_cache
    with _support_lock:
        now = time.monotonic()
        if _support_cache[1] is not None and now - _support_cache[0] < 15:
            return dict(_support_cache[1])
        try:
            _runtime()
            result = {"available": True, "runtime": "local-container",
                "reason": "Self-contained HTML runs in a disposable local container. Network and host files are unavailable; setup and browser sandbox are verified before loading."}
        except PreviewError as exc:
            result = {"available": False, "runtime": "local-container", "reason": str(exc)}
        _support_cache = (now, result)
        return dict(result)


def _profile_path():
    path = ASSETS / "preview_seccomp.json"
    if not path.is_file():
        raise PreviewError("The protected preview policy is missing. Reinstall APRIL.")
    return path


def _docker_args(runtime, name, cidfile, profile_path, probe=False):
    if not _IMAGE_RE.fullmatch(runtime.get("image_id", "")) or not _NAME_RE.fullmatch(name):
        raise PreviewError("Invalid protected preview identity.")
    _endpoint(runtime.get("endpoint"), check_socket=False)
    if not Path(cidfile).is_absolute() or not Path(profile_path).is_absolute():
        raise PreviewError("Invalid protected preview runtime path.")
    # An empty private CLI config prevents Docker's automatic config.json proxy
    # environment injection. Engine selection was already pinned to --host.
    config_directory = Path(cidfile).parent / "docker-empty-config"
    command = [runtime["docker"], "--config", str(config_directory), "--host", runtime["endpoint"], "run", "--rm", "--init", "--interactive",
        "--pull=never", "--name", name, "--cidfile", str(cidfile), "--network", "none", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--security-opt", "seccomp=" + str(profile_path),
        "--user", "1000:1000", "--memory", "1g", "--cpus", "2", "--pids-limit", "256", "--ipc", "private", "--shm-size", "256m",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=256m,mode=700,uid=1000,gid=1000",
        "--log-driver", "none", "--hostname", "april-preview", "--workdir", "/tmp",
        "--env", "HOME=/tmp/home", "--env", "XDG_CACHE_HOME=/tmp/cache", "--env", "TMPDIR=/tmp",
        runtime["image_id"]]
    return command + (["--probe"] if probe else [])


def _remove_container(runtime, name):
    if not _NAME_RE.fullmatch(name):
        return
    try:
        subprocess.run([runtime["docker"], "--host", runtime["endpoint"], "container", "rm", "--force", name],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=_docker_env(), timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        pass  # The image entry's independent 15-minute watchdog still applies.


def container_policy_probe(runtime):
    name = "april-preview-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="april-preview-probe-") as directory:
        try:
            value = _run_json(_docker_args(runtime, name, Path(directory) / "container.cid", _profile_path(), True), timeout=25)
        finally:
            _remove_container(runtime, name)
    expected = {"uid": 1000, "seccomp": True, "no_new_privileges": True, "read_only": True,
                "ip_socket_types_denied": 4, "unix_ipc": True, "interfaces": ["lo"]}
    if value != expected:
        raise PreviewError("The container's network and filesystem protections could not be verified.")
    return value


def _validate_browser_args(arguments):
    # Arguments supplied by the pinned Playwright driver are never forwarded.
    # Only the expected pipe launch shape is accepted; executable/URL input and
    # requests to disable sandboxing are rejected even though flags are ignored.
    if len(arguments) > 100 or "--remote-debugging-pipe" not in arguments:
        raise PreviewError("Use the protected preview pipe launcher.")
    forbidden = ("--no-sandbox", "--disable-setuid-sandbox", "--disable-gpu-sandbox", "--single-process",
                 "--renderer-cmd-prefix", "--utility-cmd-prefix", "--gpu-launcher", "--load-extension",
                 "--remote-debugging-port", "--proxy-server", "--host-resolver-rules")
    for value in arguments:
        if (not isinstance(value, str) or len(value) > 4096 or not value.startswith("--")
                or any(ord(c) < 32 for c in value) or value.split("=", 1)[0] in forbidden):
            raise PreviewError("Unsupported protected preview launch input.")
    if sum(value.startswith("--user-data-dir=") for value in arguments) != 1:
        raise PreviewError("Use a disposable protected preview profile.")


@contextmanager
def _container_launcher(runtime, directory, name):
    path = Path(directory) / "container-browser"
    command = ([sys.executable, "--april-preview-container-launcher"] if getattr(sys, "frozen", False) else
               [sys.executable, str(Path(__file__).resolve()), "--april-preview-container-launcher"])
    command += [runtime["image_id"], runtime["endpoint"]]
    cidfile = Path(directory) / "container.cid"
    path.write_text("#!/bin/sh\nexport APRIL_PREVIEW_CONTAINER_NAME=" + shlex.quote(name) +
        "\nexport APRIL_PREVIEW_CIDFILE=" + shlex.quote(str(cidfile)) + "\nexec " +
        " ".join(shlex.quote(item) for item in command) + ' "$@"\n', encoding="utf-8")
    path.chmod(0o700)
    try:
        yield str(path)
    finally:
        _remove_container(runtime, name)
        path.unlink(missing_ok=True)


def launch_container_stdio(arguments):
    """Private early application hook; only fixed metadata and driver flags."""
    try:
        if len(arguments) < 3 or not _IMAGE_RE.fullmatch(arguments[0]):
            raise PreviewError("Invalid protected preview image.")
        image_id, endpoint = arguments[:2]
        _validate_browser_args(arguments[2:])
        runtime = {"docker": _docker_binary(), "endpoint": _endpoint(endpoint), "image_id": image_id}
        _inspect_image(runtime, image_id)
        name = os.environ.get("APRIL_PREVIEW_CONTAINER_NAME", "")
        cidfile = Path(os.environ.get("APRIL_PREVIEW_CIDFILE", ""))
        parent = cidfile.parent.stat()
        if (not _NAME_RE.fullmatch(name) or not cidfile.is_absolute() or cidfile.name != "container.cid"
                or cidfile.exists() or cidfile.is_symlink() or parent.st_uid != os.getuid() or parent.st_mode & 0o077):
            raise PreviewError("Invalid private preview launch directory.")
        command = _docker_args(runtime, name, cidfile, _profile_path())
        os.fstat(3); os.fstat(4)
        os.dup2(3, 0); os.dup2(4, 1)
        os.close(3); os.close(4)
        os.execve(runtime["docker"], command, _docker_env())
    except Exception:
        print("The protected local preview could not start. No unprotected browser was opened.", file=sys.stderr)
        return 1


def _validate_input(action):
    if not isinstance(action, dict):
        raise PreviewError("Choose a preview interaction.")
    kind = action.get("kind")
    if kind in ("select","style","undo"):
        from preview_design import validate
        valid=validate(action)
    elif kind == "click" and set(action) == {"kind", "x", "y"}:
        valid = type(action["x"]) is int and type(action["y"]) is int and 0 <= action["x"] < WIDTH and 0 <= action["y"] < HEIGHT
    elif kind == "wheel" and set(action) == {"kind", "dx", "dy"}:
        valid = all(type(action[k]) is int and -2000 <= action[k] <= 2000 for k in ("dx", "dy"))
    elif kind == "press" and set(action) == {"kind", "key"}:
        valid = isinstance(action["key"], str) and action["key"] in KEYS
    elif kind == "text" and set(action) == {"kind", "value"}:
        value = action["value"]
        valid = (isinstance(value, str) and 1 <= len(value) <= 2000
                 and all((ord(c) >= 32 and not 127 <= ord(c) <= 159 and not 0xD800 <= ord(c) <= 0xDFFF)
                         or c in "\n\t" for c in value))
    else:
        valid = False
    if not valid:
        raise PreviewError("Unsupported or out-of-bounds preview interaction.")
    return dict(action)


def _verify_browser_sandbox(browser):
    """Inspect Chromium's trusted built-in status before generated code exists."""
    context = browser.new_context(offline=True, accept_downloads=False, permissions=[])
    status_text = ""
    try:
        page = context.new_page()
        page.goto("chrome://sandbox", wait_until="domcontentloaded", timeout=5000)
        # The trusted WebUI populates its table on DOMContentLoaded. Await the
        # exact row before inspecting values instead of accepting an empty UI.
        try:
            page.get_by_text("Seccomp-BPF sandbox", exact=True).wait_for(state="visible", timeout=5000)
        except Exception:
            status_text = " ".join(page.locator("body").inner_text(timeout=1000).split())
            raise PreviewError("Chromium's sandbox status did not become available. No HTML was loaded.") from None
        status_text = " ".join(page.locator("body").inner_text(timeout=5000).split())
        # Current Chromium names its first layer explicitly. Older versions
        # report the same namespace mechanism as a Yes/No row.
        # chromium/chromium: chrome/browser/resources/sandbox_internals/sandbox_internals.ts
        namespace = re.search(r"(?:Namespace sandbox\s+Yes\b|Layer 1 Sandbox\s+Namespace\b)", status_text, re.I)
        seccomp = re.search(r"Seccomp-BPF sandbox\s+Yes\b", status_text, re.I)
        if not namespace or not seccomp:
            raise PreviewError("Chromium's namespace and seccomp sandbox could not be verified. No HTML was loaded.")
    except Exception:
        # This is Chromium's own status page, before any generated source is
        # loaded. Bounded diagnostics contain no account or document content.
        print("Protected preview sandbox status: " + status_text[:1200], file=sys.stderr)
        raise
    finally:
        context.close()


class InteractivePreview:
    """One account-owned renderer; all browser calls belong to its worker thread."""
    def __init__(self, owner, source):
        validate_html(source)
        if not isinstance(owner, str) or not owner:
            raise PreviewError("Sign in before opening a preview.")
        self.owner = owner
        self.digest = hashlib.sha256(source.encode()).hexdigest()
        self.characters = len(source)
        self._runtime_config = _runtime()
        self._container_name = "april-preview-" + uuid.uuid4().hex
        self._lock = threading.RLock(); self._stop = threading.Event(); self._ready = threading.Event()
        self._commands = queue.Queue(maxsize=16)
        self._active = False; self._error = None; self._frame = None
        from preview_design import Design
        self._design=Design()
        self._report={"metrics":{},"events":[]}
        self._sequence = 0; self._input_sequence = 0; self._sandbox_verified = False
        self._thread = threading.Thread(target=self._run, args=(source,), daemon=True)
        self._thread.start()
        if not self._ready.wait(55):
            self.close()
            raise PreviewError("The protected preview did not start in time. Check local Docker setup.")
        if self._error:
            self.close()
            raise PreviewError(self._error)

    def _capture(self, page):
        data = page.screenshot(type="png", timeout=3000)
        if len(data) > MAX_FRAME_BYTES or not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise PreviewError("The preview frame exceeded its safe display limit.")
        with self._lock:
            self._sequence += 1
            self._frame = {"data_url": "data:image/png;base64," + base64.b64encode(data).decode("ascii"),
                           "width": WIDTH, "height": HEIGHT, "sequence": self._sequence}

    def _apply(self, page, action):
        kind = action["kind"]
        if kind in ("select","style","undo"):
            return self._design.apply(page,action)
        if kind == "click":
            page.mouse.click(action["x"], action["y"])
        elif kind == "wheel":
            page.mouse.wheel(action["dx"], action["dy"])
        elif kind == "press":
            page.keyboard.press(action["key"])
        else:
            page.keyboard.insert_text(action["value"])

    def _run(self, source):
        browser = context = api = None
        try:
            container_policy_probe(self._runtime_config)
            if self._stop.is_set():
                return
            from playwright.sync_api import sync_playwright
            with tempfile.TemporaryDirectory(prefix="april-preview-") as directory, sync_playwright() as driver, \
                    _container_launcher(self._runtime_config, directory, self._container_name) as launcher:
                browser = driver.chromium.launch(executable_path=launcher, headless=True, chromium_sandbox=True, timeout=20000)
                try:
                    if self._stop.is_set():
                        return
                    _verify_browser_sandbox(browser)
                    self._sandbox_verified = True
                    if self._stop.is_set():
                        return
                    context = configure_context(browser)
                    if getattr(source,"handler",None):
                        from preview_api import PreviewAPI
                        api = PreviewAPI(self._runtime_config,directory,source.handler,getattr(source,"saved_state",None))
                        if api.markup:
                            from interactive_preview import ProjectHTML
                            slot='<template id="april-server"></template>'
                            if slot not in source:
                                raise PreviewError("Add the april-server template to index.html for server rendering.")
                            source=ProjectHTML(source.replace(slot,api.markup,1),source.modules,source.handler,source.viewport)
                    context.set_default_timeout(2500)
                    page = context.new_page()
                    from dev_inspection import Inspector, preview_layout
                    inspector = Inspector()
                    inspector.attach(page)
                    cdp = None
                    try:
                        cdp = context.new_cdp_session(page)
                        cdp.send("Performance.enable")
                    except Exception:
                        cdp = None
                    measured = 0
                    load_preview_page(page, source)
                    self._capture(page)
                    with self._lock:
                        if self._stop.is_set():
                            return
                        self._active = True
                    self._ready.set(); started = time.monotonic()
                    while not self._stop.is_set() and time.monotonic() - started < MAX_LIFETIME and browser.is_connected() and not page.is_closed():
                        command = None
                        try:
                            command = self._commands.get_nowait()
                        except queue.Empty:
                            pass
                        if command is not None:
                            with self._lock:
                                allowed = not self._stop.is_set() and not command["cancelled"].is_set()
                            if not allowed:
                                command["error"] = "The preview is closed."
                            else:
                                try:
                                    # Never hold the state lock over CDP: close()
                                    # must be able to kill a stalled container.
                                    command["result"]=self._apply(page, command["action"])
                                    with self._lock:
                                        self._input_sequence += 1
                                        if self._stop.is_set():
                                            command["error"] = "The preview is closed."
                                except Exception:
                                    command["error"] = "The preview interaction could not finish."
                            command["event"].set()
                        page.wait_for_timeout(200)
                        if api is not None and not self._stop.is_set():
                            from interactive_preview import service_preview_api
                            before=time.monotonic()
                            if service_preview_api(page,api):
                                inspector.event("local API",f"{(time.monotonic()-before)*1000:.1f} ms")
                        if time.monotonic()-measured >= 1:
                            measured=time.monotonic()
                            try:
                                report=inspector.report(cdp.send("Performance.getMetrics") if cdp else {})
                                if cdp:
                                    report["layout"]=preview_layout(cdp)
                                with self._lock:
                                    self._report=report
                            except Exception:
                                cdp=None
                        self._capture(page)
                finally:
                    try:
                        if context is not None:
                            context.close()
                    finally:
                        if browser is not None:
                            browser.close()
        except PreviewError as exc:
            self._error = str(exc)
        except Exception:
            self._error = "The protected preview could not run. Check that the local Docker engine supports nonroot Chromium namespaces. Restrictions were not relaxed."
        finally:
            self._stop.set()
            with self._lock:
                self._active = False
            self._ready.set()
            while True:
                try:
                    command = self._commands.get_nowait()
                except queue.Empty:
                    break
                command["error"] = "The preview is closed."; command["event"].set()
            _remove_container(self._runtime_config, self._container_name)
            if api:
                api.close()

    def status(self):
        with self._lock:
            return {"active": self._active and not self._stop.is_set(), "sha256": self.digest,
                "characters": self.characters, "expires_after_seconds": MAX_LIFETIME, "network": False,
                "storage": False, "application_bridge": False, "runtime": "local-container",
                "container_name": self._container_name, "sandbox_verified": self._sandbox_verified,
                "sequence": self._sequence, "input_sequence": self._input_sequence}

    def measurements(self):
        with self._lock:
            return dict(self._report)

    def frame(self):
        with self._lock:
            if not self._active or self._stop.is_set() or self._frame is None:
                raise PreviewError("The preview is closed. Open it again to interact.")
            return dict(self._frame)

    def input(self, action):
        action = _validate_input(action)
        command = {"action": action, "event": threading.Event(), "cancelled": threading.Event(), "error": None}
        with self._lock:
            if not self._active or self._stop.is_set():
                raise PreviewError("The preview is closed. Open it again to interact.")
            try:
                self._commands.put_nowait(command)
            except queue.Full:
                raise PreviewError("The preview is busy. Wait for its next frame.") from None
        if not command["event"].wait(5):
            command["cancelled"].set(); self.close()
            raise PreviewError("The preview stopped responding and was closed. Open it again.")
        if command["error"]:
            raise PreviewError(command["error"])
        return command.get("result") or self.status()

    def close(self):
        self._stop.set()
        with self._lock:
            self._active = False; self._frame = None
        _remove_container(self._runtime_config, self._container_name)
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout=2)


def _setup():
    runtime = _local_engine()
    source = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="april-preview-build-") as directory, \
            tempfile.TemporaryDirectory(prefix="april-preview-client-") as client_config:
        shutil.copyfile(source / "Dockerfile.preview", Path(directory) / "Dockerfile")
        shutil.copyfile(ASSETS / "preview_container_entry.py", Path(directory) / "preview_container_entry.py")
        # Use the local engine's classic builder, not a configured remote buildx
        # builder. Only these two trusted files enter the build context.
        environment = {**_docker_env(), "DOCKER_BUILDKIT": "0"}
        command = [runtime["docker"], "--config", client_config, "--host", runtime["endpoint"], "build", "--pull", "--tag", IMAGE_TAG,
                   "--build-arg", "APRIL_ENTRY_SHA256=" + _entry_hash(), directory]
        result = subprocess.run(command, env=environment, check=False)
        if result.returncode:
            raise PreviewError("The local preview image build failed. No preview was enabled.")
    runtime["image_id"] = _inspect_image(runtime)
    container_policy_probe(runtime)
    print("Local protected preview image built and kernel policy verified: " + runtime["image_id"])
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--april-preview-container-launcher"]:
        raise SystemExit(launch_container_stdio(sys.argv[2:]))
    if sys.argv[1:] == ["--setup"]:
        try:
            raise SystemExit(_setup())
        except PreviewError as exc:
            print(str(exc), file=sys.stderr)
            raise SystemExit(1)
    raise SystemExit("Use scripts/setup_preview.sh for explicit setup.")
