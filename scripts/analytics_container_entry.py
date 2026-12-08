"""Protected container-only Python kernel. Never imported by the application.

The outer Docker/seccomp policy is the security boundary, not Python filtering.
The supervisor is a separate process: code cannot replace its fifteen-minute
deadline. Signal/ptrace/namespace and network creation syscalls are denied by
the container policy. Docker stops the PID namespace when the supervisor exits.
"""
import base64
from contextlib import redirect_stdout, redirect_stderr
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import time
import traceback

MAX_INPUT_BYTES = 33 * 1024 * 1024
MAX_OUTPUT_BYTES = 32768
MAX_ARTIFACT_BYTES = 8 * 1024 * 1024
MAX_ARTIFACTS = 12
MAX_LIFETIME = 900
OUTPUT_DIR = Path("/tmp/work/output")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z")
SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".csv", ".tsv", ".json", ".txt", ".md", ".pdf", ".xlsx"}


def verify_runtime():
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
    if os.getuid() != 1000 or os.geteuid() != 1000 or int(status.get("CapEff", "1"), 16):
        raise RuntimeError("Python requires a nonroot user without capabilities.")
    if status.get("Seccomp", "").strip() != "2" or status.get("NoNewPrivs", "").strip() != "1":
        raise RuntimeError("Python kernel protections are unavailable.")
    if not os.statvfs("/").f_flag & os.ST_RDONLY:
        raise RuntimeError("Python requires a read-only root filesystem.")
    interfaces = sorted(path.name for path in Path("/sys/class/net").iterdir())
    if interfaces != ["lo"]:
        raise RuntimeError("Python must have no network interface.")
    denied = 0
    for family in (socket.AF_INET, socket.AF_INET6):
        for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            try:
                connection = socket.socket(family, kind)
            except OSError as exc:
                if exc.errno not in {errno.EPERM, errno.EACCES}:
                    raise RuntimeError("Python IP socket denial could not be verified.") from None
                denied += 1
            else:
                connection.close()
                raise RuntimeError("Python network sockets must be denied.")
    # A verified cgroup v2 runtime is required; an unsupported engine fails closed.
    cgroup = Path("/sys/fs/cgroup")
    memory = int((cgroup / "memory.max").read_text().strip())
    pids = int((cgroup / "pids.max").read_text().strip())
    quota, period = (cgroup / "cpu.max").read_text().split()
    if memory != 1073741824 or pids != 64 or int(quota) / int(period) != 2:
        raise RuntimeError("Python's memory, process and CPU limits are unavailable.")
    try:
        os.kill(os.getpid(), 0)
    except PermissionError:
        pass
    else:
        raise RuntimeError("Python supervisor signal protection is unavailable.")
    return {"uid": 1000, "seccomp": True, "no_new_privileges": True, "read_only": True,
            "ip_socket_types_denied": denied, "interfaces": interfaces,
            "memory_bytes": memory, "pids": pids, "cpu_limit": 2}


class BoundedText(io.TextIOBase):
    def __init__(self):
        self.parts = []
        self.byte_count = 0
        self.truncated = False

    def writable(self):
        return True

    @property
    def encoding(self):
        return "utf-8"

    def write(self, value):
        if not isinstance(value, str):
            raise TypeError("Text output requires a string.")
        # Bound before encoding: one large write must not allocate a second
        # unbounded buffer. Code itself remains subject to the cgroup memory cap.
        room = max(0, MAX_OUTPUT_BYTES - self.byte_count)
        prefix = value[:room].replace("\x00", "\ufffd").encode("utf-8", errors="replace")
        accepted = prefix[:room].decode("utf-8", errors="ignore")
        self.byte_count += len(accepted.encode("utf-8"))
        if accepted:
            self.parts.append(accepted)
        if len(accepted) != len(value):
            self.truncated = True
        return len(value)

    def value(self):
        return "".join(self.parts)


def _read_artifact(name, directory=OUTPUT_DIR):
    if not isinstance(name, str) or not NAME.fullmatch(name) or Path(name).suffix.lower() not in SUFFIXES:
        raise ValueError("Unsupported artifact name.")
    # Directory/file opens both reject symlinks. No recursive traversal, FIFO,
    # device, hard link or path supplied by generated code is followed.
    root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_ARTIFACT_BYTES:
                raise ValueError("Unsupported artifact file.")
            data = stream.read(MAX_ARTIFACT_BYTES + 1)
            after = os.fstat(stream.fileno())
            if (len(data) > MAX_ARTIFACT_BYTES or len(data) != info.st_size or
                    (info.st_size, info.st_mtime_ns, info.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino)):
                raise ValueError("Artifact changed during retrieval.")
            return data
    finally:
        os.close(root)


def inventory(directory=OUTPUT_DIR):
    results = []; total = 0; truncated = False
    try:
        # A bounded iterator prevents a directory with millions of tiny names
        # from allocating an unbounded list before the host deadline applies.
        with os.scandir(directory) as entries:
            for index, item in enumerate(entries):
                if index >= 200:
                    truncated = True; break
                if not NAME.fullmatch(item.name) or Path(item.name).suffix.lower() not in SUFFIXES:
                    continue
                if len(results) >= MAX_ARTIFACTS:
                    truncated = True; break
                try:
                    data = _read_artifact(item.name, directory)
                except (OSError, ValueError):
                    truncated = True; continue
                if total + len(data) > 32 * 1024 * 1024:
                    truncated = True; continue
                total += len(data)
                results.append({"name": item.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    except OSError:
        truncated = True
    return sorted(results, key=lambda item: item["name"]), truncated


def initialize(items):
    import numpy as np
    import pandas as pd
    import matplotlib
    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt
    import scipy
    if not isinstance(items, list) or len(items) > 3:
        raise ValueError("Invalid imported snapshots.")
    datasets = {}
    for item in items:
        if (not isinstance(item, dict) or set(item) != {"id", "columns", "rows"}
                or not isinstance(item["id"], str) or item["id"] in datasets
                or not isinstance(item["columns"], list) or not 1 <= len(item["columns"]) <= 100
                or not all(isinstance(value, str) for value in item["columns"])
                or not isinstance(item["rows"], list) or len(item["rows"]) > 100000
                or len(item["rows"]) * len(item["columns"]) > 1000000
                or any(not isinstance(row, list) or len(row) != len(item["columns"]) or
                       any(not isinstance(value, str) for value in row) for row in item["rows"])):
            raise ValueError("Invalid imported snapshot data.")
        datasets[item["id"]] = pd.DataFrame(item["rows"], columns=item["columns"], dtype=str)
    plt.show = lambda *args, **kwargs: None
    scope = {"__name__": "__april_analysis__", "np": np, "pd": pd, "plt": plt, "scipy": scipy,
             "datasets": datasets, "OUTPUT_DIR": str(OUTPUT_DIR)}
    if datasets:
        scope["df"] = next(iter(datasets.values())).copy(deep=True)
    versions = {"python": sys.version.split()[0], "pandas": pd.__version__, "numpy": np.__version__,
                "matplotlib": matplotlib.__version__, "scipy": scipy.__version__}
    return scope, versions


def execute_cell(code, scope, number):
    if not isinstance(code, str) or not 0 < len(code.encode("utf-8")) <= 16000 or "\x00" in code:
        raise ValueError("Invalid Python source.")
    stdout, stderr = BoundedText(), BoundedText()
    status, error = "complete", ""
    with redirect_stdout(stdout), redirect_stderr(stderr):
        try:
            # This is the only arbitrary source evaluation in the feature; it
            # runs only after the container-only entry's verified policy gate.
            exec(compile(code, "<april-cell-%d>" % number, "exec"), scope, scope)
        except BaseException:
            status = "failed"
            error = traceback.format_exc(limit=8).encode("utf-8", errors="replace")[-8000:].decode("utf-8", errors="ignore").replace("\x00", "\ufffd")
        try:
            import matplotlib.pyplot as plt
            for index, ident in enumerate(plt.get_fignums()[:6], 1):
                figure = plt.figure(ident)
                # Bound automatic raster size independently of user rcParams.
                figure.set_size_inches(min(12, figure.get_figwidth()), min(9, figure.get_figheight()))
                figure.savefig(OUTPUT_DIR / ("plot-%02d-%02d.png" % (number, index)), format="png", dpi=120)
            plt.close("all")
        except BaseException:
            stderr.write("A matplotlib figure could not be exported. Save a bounded artifact explicitly.\n")
    artifacts, truncated = inventory()
    return {"kind": "result", "status": status, "stdout": stdout.value(), "stderr": stderr.value(),
            "stdout_truncated": stdout.truncated, "stderr_truncated": stderr.truncated,
            "error": error, "artifacts": artifacts, "artifacts_truncated": truncated}


def _send(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")
    sys.stdout.flush()


def worker():
    for directory in (Path("/tmp/home"), Path("/tmp/matplotlib"), OUTPUT_DIR):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chdir(OUTPUT_DIR.parent)
    scope = None; cells = 0
    while True:
        line = sys.stdin.buffer.readline(MAX_INPUT_BYTES + 1)
        if not line:
            return 0
        if len(line) > MAX_INPUT_BYTES or not line.endswith(b"\n"):
            raise ValueError("Input limit reached.")
        request = json.loads(line)
        if not isinstance(request, dict) or not re.fullmatch(r"[0-9a-f]{32}", request.get("id", "")):
            raise ValueError("Invalid request identity.")
        kind = request.get("kind")
        if kind == "init" and set(request) == {"id", "kind", "datasets"} and scope is None:
            scope, versions = initialize(request["datasets"])
            result = {"kind": "initialized", "versions": versions}
        elif kind == "run" and set(request) == {"id", "kind", "code"} and scope is not None and cells < 24:
            cells += 1
            result = execute_cell(request["code"], scope, cells)
        elif kind == "artifact" and set(request) == {"id", "kind", "name", "sha256"} and scope is not None:
            try:
                data = _read_artifact(request["name"])
                if hashlib.sha256(data).hexdigest() != request["sha256"]:
                    raise ValueError("Artifact changed.")
                result = {"kind": "artifact", "data": base64.b64encode(data).decode("ascii")}
            except (OSError, ValueError):
                result = {"kind": "artifact_error", "error": "Artifact changed or unavailable."}
        else:
            raise ValueError("Unsupported Python operation.")
        _send({"id": request["id"], **result})


def main(args=None):
    args = sys.argv[1:] if args is None else args
    # The internal worker path still verifies the same actual kernel policy.
    # There is no command line switch to run source outside the container.
    if args not in ([], ["--probe"], ["--worker"]):
        raise RuntimeError("Unknown Python entry input.")
    evidence = verify_runtime()
    if args == ["--probe"]:
        _send(evidence); return 0
    if args == ["--worker"]:
        return worker()
    if os.getpid() != 1:
        raise RuntimeError("The protected Python supervisor must own its PID namespace.")
    # Deny a same-UID worker access to the supervisor through /proc/PID/mem or
    # descriptors, even on a host whose Yama ptrace policy is permissive.
    import ctypes
    if ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0) != 0:  # PR_SET_DUMPABLE
        raise RuntimeError("Python supervisor isolation is unavailable.")
    _send({"kind": "ready", "policy": evidence})
    process = subprocess.Popen([sys.executable, "-I", __file__, "--worker"], stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr)
    return supervise(process)


def supervise(process):
    """As protected PID 1, reap orphans and bound the entire namespace lifetime."""
    deadline = time.monotonic() + MAX_LIFETIME
    while True:
        try:
            pid, status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return 1
        if pid == process.pid:
            process.returncode = os.waitstatus_to_exitcode(status)
            return process.returncode
        if time.monotonic() >= deadline:
            # Exiting PID 1 kills every remaining process in the namespace,
            # even if executed code disabled its signals or spawned children.
            return 124
        if pid == 0:
            time.sleep(0.05)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print("Protected Python runtime failed closed.", file=sys.stderr, flush=True)
        raise SystemExit(1)
