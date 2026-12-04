"""Trusted image entry point. CDP uses pipes only; this file accepts no source.

The OCI policy denies IP sockets before this process starts. Chromium retains its
own namespace/seccomp sandbox. There is no host mount, browser profile or bridge.
"""
import errno
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys

MAX_LIFETIME = 900
BROWSER_PATH_FILE = Path("/opt/april/chromium-path")
BROWSER_FLAGS = (
    "--headless", "--remote-debugging-pipe", "--no-startup-window",
    "--user-data-dir=/tmp/browser-profile", "--no-first-run",
    "--no-default-browser-check", "--disable-background-networking",
    "--disable-component-update", "--disable-sync", "--disable-extensions",
    "--disable-default-apps", "--disable-breakpad", "--disable-crash-reporter",
    "--disable-domain-reliability", "--disable-search-engine-choice-screen",
    "--disable-features=MediaRouter,OptimizationHints,Translate,NetworkTimeServiceQuerying",
    "--metrics-recording-only", "--password-store=basic", "--use-mock-keychain",
    "--force-color-profile=srgb", "--hide-scrollbars", "--mute-audio",
    "--dns-prefetch-disable", "--no-pings", "--enable-automation",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
)


def verify_runtime():
    """Verify the actual policy inside this exact container before any HTML."""
    status = {}
    for line in Path("/proc/self/status").read_text().splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            status[key] = value.strip()
    if os.getuid() != 1000 or os.geteuid() != 1000 or int(status.get("CapEff", "1"), 16):
        raise RuntimeError("The preview must run without root or capabilities.")
    if status.get("Seccomp") != "2" or status.get("NoNewPrivs") != "1":
        raise RuntimeError("The preview kernel policy is unavailable.")
    if not os.statvfs("/").f_flag & os.ST_RDONLY:
        raise RuntimeError("The preview filesystem must be read-only.")
    interfaces = sorted(item.name for item in Path("/sys/class/net").iterdir())
    if interfaces != ["lo"]:
        raise RuntimeError("The preview must have no network interface.")
    denied = 0
    for family in (socket.AF_INET, socket.AF_INET6):
        for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            try:
                connection = socket.socket(family, kind)
            except OSError as exc:
                if exc.errno not in (errno.EPERM, errno.EACCES):
                    raise RuntimeError("The preview IP denial could not be verified.") from None
                denied += 1
            else:
                connection.close()
                raise RuntimeError("The preview allowed an IP socket.")
    left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    with left, right:
        left.settimeout(1); right.settimeout(1)
        left.sendall(b"p")
        if right.recv(1) != b"p":
            raise RuntimeError("Private preview IPC is unavailable.")
    return {"uid": 1000, "seccomp": True, "no_new_privileges": True,
            "read_only": True, "ip_socket_types_denied": denied,
            "unix_ipc": True, "interfaces": interfaces}


def main(args=None):
    args = sys.argv[1:] if args is None else args
    if args not in ([], ["--probe"]):
        raise RuntimeError("Unknown preview entry point input.")
    evidence = verify_runtime()
    if args == ["--probe"]:
        print(json.dumps(evidence, sort_keys=True), flush=True)
        return 0
    browser = Path(BROWSER_PATH_FILE.read_text().strip()).resolve(strict=True)
    if not browser.is_file() or not str(browser).startswith("/ms-playwright/"):
        raise RuntimeError("The fixed preview browser is unavailable.")
    for directory in ("/tmp/browser-profile", "/tmp/home", "/tmp/cache"):
        Path(directory).mkdir(mode=0o700, exist_ok=True)
    # Docker transports stdin/stdout. Chromium's CDP pipe uses descriptors 3/4.
    os.dup2(0, 3); os.dup2(1, 4)
    os.set_inheritable(3, True); os.set_inheritable(4, True)
    process = subprocess.Popen([str(browser), *BROWSER_FLAGS], stdin=subprocess.DEVNULL,
        stdout=sys.stderr, stderr=sys.stderr, pass_fds=(3, 4), start_new_session=True)
    os.close(3); os.close(4)
    def stop(_number=None, _frame=None):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGINT, stop)
    try:
        return process.wait(timeout=MAX_LIFETIME)
    except subprocess.TimeoutExpired:
        stop()
        process.wait(timeout=5)
        return 124
    finally:
        stop()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print("Protected preview unavailable: " + str(exc), file=sys.stderr, flush=True)
        raise SystemExit(1)
