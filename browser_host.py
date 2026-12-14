"""Owner-initiated connection to one trusted, pre-installed APRIL browser host."""
import os
import re
import select
import socket
import subprocess
import time

from browser_tools import BrowserError

SESSION_LIMIT = 3600
_MANAGER_COMMANDS = {"1password": b"1password\n", "keepassxc": b"keepassxc\n"}


def destination(endpoint):
    if not isinstance(endpoint,str) or not re.fullmatch(
            r"ssh://[a-zA-Z_][a-zA-Z0-9_-]{0,62}@[a-zA-Z0-9][a-zA-Z0-9.-]{0,127}",endpoint):
        raise BrowserError("Use ssh://user@hostname with a verified SSH host key.")
    if endpoint[6:].partition("@")[0].lower()=="root":
        raise BrowserError("Choose an unprivileged account for the browser host.")
    return endpoint[6:]


def arguments(endpoint, interactive, port):
    if type(interactive) is not bool or type(port) is not int or not 1024 <= port <= 65535:
        raise BrowserError("Choose a supported private browser mode.")
    args = ["/usr/bin/ssh", "-F", "/dev/null", "-T", "-x", "-a", "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=10",
            "-o", "PermitLocalCommand=no", "-o", "ProxyCommand=none", "-o", "ControlMaster=no",
            "-o", "ControlPath=none", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=20",
            "-o", "ServerAliveCountMax=2", "-L", f"127.0.0.1:{port}:127.0.0.1:18768",
            destination(endpoint), "node", "april-browser/host_browser.cjs", "--paired"]
    if interactive:
        args.append("--interactive")
    return args


def _line(stream, timeout, limit):
    # Only the single expected protocol reply may pass this boundary. Never
    # surface host banners, diagnostics or the private browser endpoint.
    deadline = time.monotonic()+timeout
    data = bytearray()
    while len(data) < limit and time.monotonic() < deadline:
        if not select.select([stream], [], [], max(0,deadline-time.monotonic()))[0]:
            break
        byte = os.read(stream.fileno(),1)
        if byte == b"\n":
            return bytes(data)
        if not byte:
            break
        data.extend(byte)
    raise OSError("The private browser host did not answer.")


class BrowserHost:
    """One SSH process owns the forward, browser and private control channel."""
    def __init__(self, endpoint, interactive):
        self.proc = None
        self.interactive = interactive
        self.started = time.monotonic()
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                self.port = sock.getsockname()[1]
            args = arguments(endpoint, interactive, self.port)
            self.proc = subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,bufsize=0,
                env={k:os.environ[k] for k in ("HOME","USER","SSH_AUTH_SOCK") if k in os.environ})
            ready = _line(self.proc.stdout,25,96)
            match = re.fullmatch(rb"APRIL/1 (public|interactive) ([a-f0-9]{64})",ready)
            if (not match or (match[1]==b"interactive") != interactive or not self.alive()):
                raise OSError()
            self.key=match[2].decode("ascii")
        except (OSError,ValueError,subprocess.SubprocessError):
            self.close()
            raise BrowserError("Could not start the private browser. Check the SSH key, host, installed browser and mode.") from None

    def alive(self):
        proc = self.proc
        return bool(proc and proc.poll() is None and time.monotonic()-self.started<SESSION_LIMIT)

    def open_manager(self, manager):
        if not self.interactive or manager not in _MANAGER_COMMANDS or not self.alive():
            raise BrowserError("An interactive SSH browser is required.")
        try:
            self.proc.stdin.write(_MANAGER_COMMANDS[manager])
            result = _line(self.proc.stdout,5,24)
        except (OSError,ValueError,AttributeError):
            self.close()
            raise BrowserError("The manager launch is unconfirmed. Check the trusted desktop and reconnect.") from None
        if result != b"opened":
            raise BrowserError("Could not launch the selected app. Open it manually on your browser host.")

    def close(self):
        self.key = None
        proc,self.proc = self.proc,None
        if proc is None:
            return
        # EOF also shuts down the host. The one-hour host timer is independent.
        try:
            proc.stdin.close()
            proc.wait(timeout=2)
        except (OSError,subprocess.TimeoutExpired):
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=2)
        finally:
            proc.stdout.close()
