"""Opt-in stateful Python analysis in a verified local Docker container.

Only the protected container entry evaluates source. The application transports
bounded JSON, validates every result, and exports bytes only through its native
save workflow. No host directory, socket, credential or network is mounted.
Docker policy references: https://docs.docker.com/engine/containers/run/ and
https://docs.docker.com/engine/security/seccomp/.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from chat import ChatError
from container_preview import _docker_env, _endpoint, _local_engine, _run_json
from interactive_preview import PreviewError


class AnalyticsError(ChatError):
    pass


IMAGE_TAG = "april-analytics-runtime:1"
IMAGE_LABEL = "org.april.analytics.runtime"
RUNTIME_VERSION = "1"
ASSETS = Path(__file__).resolve().parent / "scripts"
MAX_LIFETIME = 900
MAX_CELL_SECONDS = 45
MAX_CELLS = 24
MAX_CODE_BYTES = 16000
MAX_OUTPUT_BYTES = 32768
MAX_INPUT_BYTES = 32 * 1024 * 1024
MAX_ARTIFACT_BYTES = 8 * 1024 * 1024
MAX_ARTIFACTS = 12
MAX_MESSAGE_BYTES = 12 * 1024 * 1024
_IMAGE_RE = re.compile(r"sha256:[0-9a-f]{64}\Z")
_NAME_RE = re.compile(r"april-analytics-[0-9a-f]{32}\Z")
_SHA_RE = re.compile(r"[0-9a-f]{64}\Z")
_ARTIFACT_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z")
ARTIFACT_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".csv", ".tsv", ".json", ".txt", ".md", ".pdf", ".xlsx"})
POLICY = {"uid": 1000, "seccomp": True, "no_new_privileges": True,
          "read_only": True, "ip_socket_types_denied": 4, "interfaces": ["lo"],
          "memory_bytes": 1073741824, "pids": 64, "cpu_limit": 2}
_support_lock = threading.Lock()
_support_cache = (0.0, None)


def validate_code(code):
    try:
        valid = isinstance(code, str) and 0 < len(code.encode("utf-8")) <= MAX_CODE_BYTES and "\x00" not in code
    except UnicodeError:
        valid = False
    if not valid or not code.strip():
        raise AnalyticsError("Use a nonempty Python cell of at most 16,000 UTF-8 bytes.")
    return code


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def prepare_datasets(snapshots):
    """Copy only the previously selected immutable Dataset objects, never paths."""
    if not isinstance(snapshots, dict) or len(snapshots) > 3:
        raise AnalyticsError("Select at most three immutable dataset snapshots.")
    manifest, payload, total = [], [], 0
    for ident, dataset in snapshots.items():
        metadata = dataset.metadata()
        if ident != metadata["id"]:
            raise AnalyticsError("The selected dataset identity changed.")
        content = {"id": ident, "columns": list(dataset.columns), "rows": [list(row) for row in dataset.rows]}
        encoded = _json_bytes(content)
        total += len(encoded)
        if total > MAX_INPUT_BYTES:
            raise AnalyticsError("The parsed dataset snapshots exceed the 32 MiB Python import limit. Select fewer or smaller datasets.")
        manifest.append({"id": ident, "name": metadata["name"], "source_sha256": metadata["sha256"],
                         "snapshot_sha256": hashlib.sha256(encoded).hexdigest(), "rows": len(dataset.rows),
                         "columns": list(dataset.columns), "sheet": metadata.get("sheet", "")})
        payload.append(content)
    return manifest, payload


def _assets_hash():
    try:
        return hashlib.sha256((ASSETS / "analytics_container_entry.py").read_bytes() +
                              (ASSETS / "analytics_seccomp.json").read_bytes()).hexdigest()
    except OSError:
        raise AnalyticsError("The protected Python runtime assets are missing. Reinstall APRIL.") from None


def _engine():
    try:
        return _local_engine()
    except PreviewError as exc:
        raise AnalyticsError(str(exc).replace("preview", "Python analysis").replace("setup_Python analysis", "setup_analytics")) from None


def _inspect_image(runtime, image=IMAGE_TAG):
    try:
        rows = _run_json([runtime["docker"], "--host", runtime["endpoint"], "image", "inspect", image])
        row = rows[0]; config = row["Config"]; image_id = row["Id"]
        valid = (len(rows) == 1 and _IMAGE_RE.fullmatch(image_id) and row["Os"] == "linux"
                 and config["Labels"][IMAGE_LABEL] == RUNTIME_VERSION
                 and config["Labels"]["org.april.analytics.assets-sha256"] == _assets_hash()
                 and config["User"] == "1000:1000"
                 and config["Entrypoint"] == ["/usr/local/bin/python3", "-I", "/opt/april/analytics_container_entry.py"]
                 and not config.get("Volumes") and not config.get("ExposedPorts") and not config.get("Cmd"))
    except (PreviewError, KeyError, IndexError, TypeError):
        valid = False
    if not valid or (image != IMAGE_TAG and image != image_id):
        raise AnalyticsError("Set up this APRIL version's local Python image by explicitly running scripts/setup_analytics.sh.")
    return image_id


def _runtime():
    runtime = _engine()
    runtime["image_id"] = _inspect_image(runtime)
    return runtime


def analytics_support():
    global _support_cache
    with _support_lock:
        now = time.monotonic()
        if _support_cache[1] is not None and now - _support_cache[0] < 15:
            return dict(_support_cache[1])
        try:
            _runtime()
            value = {"available": True, "reason": "Local Python image ready. Starting a session verifies its actual isolation before importing any selected data."}
        except AnalyticsError as exc:
            value = {"available": False, "reason": str(exc)}
        value.update({"runtime": "local-container", "max_cell_seconds": MAX_CELL_SECONDS,
                      "max_cells": MAX_CELLS, "max_lifetime_seconds": MAX_LIFETIME,
                      "memory_bytes": POLICY["memory_bytes"], "network": False})
        _support_cache = (now, value)
        return dict(value)


def _docker_args(runtime, name, directory, probe=False):
    if not _IMAGE_RE.fullmatch(runtime.get("image_id", "")) or not _NAME_RE.fullmatch(name):
        raise AnalyticsError("Invalid protected Python runtime identity.")
    try:
        _endpoint(runtime.get("endpoint"), check_socket=False)
    except PreviewError:
        raise AnalyticsError("Python analysis requires a protected local Docker Unix socket.") from None
    directory = Path(directory)
    if not directory.is_absolute():
        raise AnalyticsError("Invalid protected Python runtime path.")
    return [runtime["docker"], "--config", str(directory / "docker-empty-config"), "--host", runtime["endpoint"],
        "run", "--rm", "--interactive", "--pull=never", "--name", name,
        "--cidfile", str(directory / "container.cid"), "--network", "none", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--security-opt", "seccomp=" + str(ASSETS / "analytics_seccomp.json"),
        "--user", "1000:1000", "--memory", "1g", "--memory-swap", "1g", "--cpus", "2", "--pids-limit", "64",
        "--ulimit", "nofile=128:128", "--ulimit", "fsize=16777216:16777216", "--ulimit", "core=0:0", "--ulimit", "cpu=120:120",
        "--ipc", "private", "--cgroupns", "private", "--shm-size", "16m",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=128m,mode=700,uid=1000,gid=1000",
        "--log-driver", "none", "--hostname", "april-analytics", "--workdir", "/tmp",
        "--env", "HOME=/tmp/home", "--env", "TMPDIR=/tmp", "--env", "MPLCONFIGDIR=/tmp/matplotlib",
        "--env", "MPLBACKEND=Agg", "--env", "OPENBLAS_NUM_THREADS=1", "--env", "OMP_NUM_THREADS=1",
        "--env", "MKL_NUM_THREADS=1", "--env", "NUMEXPR_NUM_THREADS=1", "--env", "PYTHONDONTWRITEBYTECODE=1",
        runtime["image_id"], *(["--probe"] if probe else [])]


def _remove_container(runtime, name):
    if not _NAME_RE.fullmatch(name):
        return
    try:
        subprocess.run([runtime["docker"], "--host", runtime["endpoint"], "container", "rm", "--force", name],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=_docker_env(), timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        pass  # The isolated supervisor also expires after fifteen minutes.


def _verify_container(runtime, name):
    """Inspect engine-applied settings before passing any dataset or source."""
    try:
        rows = _run_json([runtime["docker"], "--host", runtime["endpoint"], "container", "inspect", name])
        row = rows[0]; host = row["HostConfig"]
        security = host.get("SecurityOpt") or []
        mounts = row.get("Mounts") or []
        profiles = [item.removeprefix("seccomp=") for item in security if item.startswith("seccomp=")]
        exact_profile = (len(profiles) == 1 and json.loads(profiles[0]) ==
                         json.loads((ASSETS / "analytics_seccomp.json").read_text()))
        tmpfs = host.get("Tmpfs", {}).get("/tmp", "")
        tmpfs_parts = tmpfs.split(",") if isinstance(tmpfs, str) else []
        tmpfs_options = dict(item.split("=", 1) if "=" in item else (item, "") for item in tmpfs_parts)
        exact_tmpfs = (len(tmpfs_parts) == len(tmpfs_options) and set(tmpfs_options) ==
                       {"rw", "noexec", "nosuid", "nodev", "size", "mode", "uid", "gid"} and
                       tmpfs_options["size"].lower() in {"128m", "134217728"} and
                       tmpfs_options["mode"] in {"700", "0700"} and tmpfs_options["uid"] == tmpfs_options["gid"] == "1000")
        limits = host.get("Ulimits") or []
        applied_limits = {item["Name"]: (item["Soft"], item["Hard"]) for item in limits}
        expected_limits = {"nofile": (128, 128), "fsize": (16777216, 16777216), "core": (0, 0), "cpu": (120, 120)}
        exact_limits = len(applied_limits) == len(limits) and all(applied_limits.get(key) == value for key, value in expected_limits.items())
        valid = (len(rows) == 1 and row["Image"] == runtime["image_id"] and row["Config"]["User"] == "1000:1000"
                 and row["State"]["Running"] is True and host["NetworkMode"] == "none"
                 and host["ReadonlyRootfs"] is True and not host.get("Privileged")
                 and set(host["CapDrop"]) == {"ALL"} and not host.get("CapAdd")
                 and "no-new-privileges" in security and len(security) == 2 and exact_profile
                 and host["Memory"] == POLICY["memory_bytes"] and host["MemorySwap"] == POLICY["memory_bytes"]
                 and host["NanoCpus"] == 2000000000 and host["PidsLimit"] == 64
                 and host["IpcMode"] == "private" and host.get("CgroupnsMode") == "private" and not host.get("PidMode") and not host.get("UTSMode")
                 and not host.get("Init") and not host.get("Binds") and not host.get("Devices") and not host.get("DeviceRequests")
                 and not host.get("VolumesFrom") and not host.get("PortBindings")
                 and host.get("LogConfig", {}).get("Type") == "none"
                 and set(host.get("Tmpfs", {})) == {"/tmp"} and exact_tmpfs and exact_limits
                 and all(item.get("Type") == "tmpfs" and item.get("Destination") == "/tmp" and not item.get("Source") for item in mounts))
    except (PreviewError, KeyError, IndexError, TypeError, ValueError, OSError):
        valid = False
    if not valid:
        raise AnalyticsError("Docker did not apply every required Python isolation limit. No datasets or code were sent.")


def _bounded_text(value, limit):
    if not isinstance(value, str):
        raise AnalyticsError("The isolated Python runtime returned invalid text.")
    try:
        valid = len(value.encode("utf-8")) <= limit and "\x00" not in value
    except UnicodeError:
        valid = False
    if not valid:
        raise AnalyticsError("The isolated Python runtime exceeded its text limit.")
    return value


def _artifact_metadata(items):
    if not isinstance(items, list) or len(items) > MAX_ARTIFACTS:
        raise AnalyticsError("The isolated Python runtime returned too many artifacts.")
    names = set(); total = 0
    for item in items:
        if not isinstance(item, dict) or set(item) != {"name", "bytes", "sha256"}:
            raise AnalyticsError("The isolated Python runtime returned an invalid artifact.")
        name = item["name"]
        if (not isinstance(name, str) or not _ARTIFACT_NAME_RE.fullmatch(name) or name in names
                or Path(name).suffix.lower() not in ARTIFACT_SUFFIXES
                or type(item["bytes"]) is not int or not 0 <= item["bytes"] <= MAX_ARTIFACT_BYTES
                or not isinstance(item["sha256"], str) or not _SHA_RE.fullmatch(item["sha256"])):
            raise AnalyticsError("The isolated Python runtime returned unsafe artifact metadata.")
        names.add(name); total += item["bytes"]
    if total > 32 * 1024 * 1024:
        raise AnalyticsError("The isolated Python artifacts exceed their total size limit.")
    return items


class AnalyticsSession:
    def __init__(self, owner, chat_id, snapshots):
        self.owner, self.chat_id = owner, chat_id
        self.id = secrets.token_hex(24)
        self.datasets, payload = prepare_datasets(snapshots)
        self.runtime = _runtime()
        self.name = "april-analytics-" + uuid.uuid4().hex
        self.started = time.monotonic()
        self.cells = []
        self.artifacts = {}
        self._closed = threading.Event()
        self._rpc_lock = threading.Lock()
        self._cell_lock = threading.Lock()
        self._replies = queue.Queue(maxsize=2)
        self._directory = tempfile.TemporaryDirectory(prefix="april-analytics-")
        (Path(self._directory.name) / "docker-empty-config").mkdir(mode=0o700)
        self._process = None
        self._timer = threading.Timer(MAX_LIFETIME, self.close)
        self._timer.daemon = True
        self._timer.start()
        try:
            self._process = subprocess.Popen(_docker_args(self.runtime, self.name, self._directory.name),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=_docker_env(), bufsize=65536)
            threading.Thread(target=self._read, daemon=True).start()
            ready = self._receive(30)
            if ready != {"kind": "ready", "policy": POLICY}:
                raise AnalyticsError("The Python container could not prove its required network and filesystem protections.")
            _verify_container(self.runtime, self.name)
            value = self._rpc({"kind": "init", "datasets": payload}, timeout=30)
            if set(value) != {"id", "kind", "versions"} or value["kind"] != "initialized" or not isinstance(value["versions"], dict):
                raise AnalyticsError("The isolated Python environment did not initialize.")
            self.versions = {key: _bounded_text(value["versions"].get(key), 40) for key in ("python", "pandas", "numpy", "matplotlib", "scipy")}
        except Exception as exc:
            self.close()
            if isinstance(exc, AnalyticsError):
                raise
            raise AnalyticsError("The local Python container could not start. Verify the explicit runtime setup.") from None

    def _read(self):
        try:
            while not self._closed.is_set():
                data = self._process.stdout.readline(MAX_MESSAGE_BYTES + 1)
                if not data or len(data) > MAX_MESSAGE_BYTES or not data.endswith(b"\n"):
                    raise ValueError()
                value = json.loads(data)
                if not isinstance(value, dict):
                    raise ValueError()
                self._replies.put_nowait(value)
        except Exception:
            try:
                self._replies.put_nowait(None)
            except queue.Full:
                pass
            self.close()

    def _receive(self, timeout, check_current=None):
        deadline = time.monotonic() + timeout
        while True:
            try:
                if check_current is not None:
                    check_current()
            except BaseException:
                self.close()
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.close()
                raise AnalyticsError("The Python time limit was reached. The session was stopped; uncertain cells are never retried.")
            try:
                value = self._replies.get(timeout=min(remaining, 0.2))
                break
            except queue.Empty:
                if self._closed.is_set():
                    raise AnalyticsError("The Python session was stopped.") from None
        if value is None or self._closed.is_set():
            raise AnalyticsError("The isolated Python session stopped or exceeded an output or resource limit. Start a new session.")
        return value

    def _rpc(self, request, timeout=MAX_CELL_SECONDS, check_current=None):
        with self._rpc_lock:
            self._require_live()
            ident = secrets.token_hex(16)
            encoded = _json_bytes({**request, "id": ident}) + b"\n"
            if len(encoded) > MAX_INPUT_BYTES + 1024 * 1024:
                raise AnalyticsError("The Python input is too large.")
            def write():
                try:
                    stream = self._process.stdin
                    view = memoryview(encoded)
                    while view and not self._closed.is_set():
                        count = stream.write(view)
                        if not count:
                            raise OSError()
                        view = view[count:]
                    stream.flush()
                except (OSError, ValueError):
                    self.close()
            threading.Thread(target=write, daemon=True).start()
            result = self._receive(timeout, check_current)
            if result.get("id") != ident:
                self.close()
                raise AnalyticsError("The isolated Python protocol lost its request binding. The session was stopped.")
            return result

    def _require_live(self):
        if self._closed.is_set() or time.monotonic() - self.started >= MAX_LIFETIME:
            self.close()
            raise AnalyticsError("This Python session has ended. Start a new session to continue.")

    def status(self):
        return {"session_id": self.id, "chat_id": self.chat_id, "active": not self._closed.is_set(),
                "datasets": self.datasets, "versions": getattr(self, "versions", {}), "cells": len(self.cells),
                "remaining_seconds": max(0, int(MAX_LIFETIME - (time.monotonic() - self.started))),
                "max_cells": MAX_CELLS, "artifacts": [{"artifact_id": key, **value} for key, value in self.artifacts.items()],
                "last_receipt": self.cells[-1] if self.cells else None}

    def run(self, code, check_current=None):
        with self._cell_lock:
            return self._run(code, check_current)

    def _run(self, code, check_current=None):
        code = validate_code(code)
        self._require_live()
        if len(self.cells) >= MAX_CELLS:
            raise AnalyticsError("This Python session reached its 24-cell limit. Export its outputs and start a new session.")
        started = time.monotonic()
        value = self._rpc({"kind": "run", "code": code}, check_current=check_current)
        try:
            if (set(value) != {"id", "kind", "status", "stdout", "stderr", "stdout_truncated", "stderr_truncated", "error", "artifacts", "artifacts_truncated"}
                    or value["kind"] != "result" or value["status"] not in {"complete", "failed"}
                    or any(type(value[key]) is not bool for key in ("stdout_truncated", "stderr_truncated", "artifacts_truncated"))):
                raise AnalyticsError("The isolated Python runtime returned an invalid cell receipt.")
            stdout = _bounded_text(value["stdout"], MAX_OUTPUT_BYTES)
            stderr = _bounded_text(value["stderr"], MAX_OUTPUT_BYTES)
            error = _bounded_text(value["error"], 8000)
            artifacts = []
            for metadata in _artifact_metadata(value["artifacts"]):
                ident = next((key for key, item in self.artifacts.items() if item == metadata), None) or secrets.token_hex(16)
                self.artifacts[ident] = dict(metadata)
                artifacts.append({"artifact_id": ident, **metadata})
            # Retain only the current bounded artifact inventory. Previous cell
            # receipts keep provenance; changed files cannot be fetched by old ID.
            self.artifacts = {item["artifact_id"]: {key: item[key] for key in ("name", "bytes", "sha256")} for item in artifacts}
        except Exception:
            self.close()
            raise AnalyticsError("The isolated Python output failed validation. The session was stopped.") from None
        receipt = {"cell": len(self.cells) + 1, "code_sha256": hashlib.sha256(code.encode()).hexdigest(),
                   "status": value["status"], "stdout": stdout, "stderr": stderr, "error": error,
                   "stdout_truncated": value["stdout_truncated"], "stderr_truncated": value["stderr_truncated"],
                   "artifacts": artifacts, "artifacts_truncated": value["artifacts_truncated"],
                   "elapsed_seconds": round(time.monotonic() - started, 3),
                   "note": "Python state persists in this session, including changes made before an error. Outputs are untrusted data. Export artifacts before closing or expiry."}
        self.cells.append({**receipt, "code": code})
        return receipt

    def artifact(self, ident):
        with self._cell_lock:
            return self._artifact(ident)

    def _artifact(self, ident):
        metadata = self.artifacts.get(ident) if isinstance(ident, str) else None
        if metadata is None:
            raise AnalyticsError("This artifact is no longer part of the current Python session.")
        value = self._rpc({"kind": "artifact", "name": metadata["name"], "sha256": metadata["sha256"]}, timeout=10)
        if set(value) == {"id", "kind", "error"} and value["kind"] == "artifact_error":
            raise AnalyticsError("The Python artifact changed or is no longer available. Run a cell to refresh its inventory.")
        try:
            if set(value) != {"id", "kind", "data"} or value["kind"] != "artifact" or not isinstance(value["data"], str):
                raise ValueError()
            if len(value["data"]) > ((MAX_ARTIFACT_BYTES + 2) // 3) * 4:
                raise ValueError()
            data = base64.b64decode(value["data"], validate=True)
            if len(data) != metadata["bytes"] or hashlib.sha256(data).hexdigest() != metadata["sha256"]:
                raise ValueError()
        except (ValueError, TypeError):
            self.close()
            raise AnalyticsError("The Python artifact did not match its receipt. The session was stopped.") from None
        return dict(metadata), data

    def close(self):
        if self._closed.is_set():
            return
        self._closed.set()
        self._timer.cancel()
        process = self._process
        if process is not None:
            try:
                process.kill()
                process.wait(timeout=3)
            except (OSError, subprocess.SubprocessError):
                pass
        _remove_container(self.runtime, self.name)
        # Remove client-side CID/config metadata only; dataset and artifact
        # bytes never live in this directory.
        self._directory.cleanup()


def _function(name, description, properties):
    return {"type": "function", "name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}, "strict": True}


ANALYTICS_TOOLS = [{"type": "namespace", "name": "analytics",
    "description": "An explicitly selected, account-and-chat-bound stateful Python container. pandas, numpy, matplotlib and scipy are preloaded. Every code cell requires the owner's separate native review. No network, package installation, host paths or credentials. Only the imported snapshots are available; their local originals are unchanged. Output and runtime limits apply.",
    "tools": [_function("status", "List the imported dataset IDs/columns, Python versions and current artifact IDs. datasets[id] holds a pandas DataFrame; df is a copy of the first dataset. Values initially remain strings: convert types explicitly. Use OUTPUT_DIR for exportable files. This reads no additional files.", {}),
              _function("run", "Propose one Python cell for exact native owner review, then execute it once if approved. State persists. print() produces bounded text; matplotlib figures are automatically saved as PNG. Save CSV/JSON/text/PDF/XLSX or rasters under OUTPUT_DIR. No secrets, network, filesystem mounts or automatic retries. Returned artifact IDs can be exported by the owner in Python analysis; never invent download links or claim a save.", {"code": {"type": "string"}})]}]


def _setup():
    """Invoked by the explicit setup command or the reviewed build button."""
    global _support_cache
    runtime = _engine()
    with tempfile.TemporaryDirectory(prefix="april-analytics-build-") as directory:
        root = Path(directory)
        shutil.copy2(Path(__file__).resolve().parent / "Dockerfile.analytics", root / "Dockerfile")
        shutil.copy2(ASSETS / "analytics_container_entry.py", root / "analytics_container_entry.py")
        config = root / "docker-empty-config"; config.mkdir(mode=0o700)
        command = [runtime["docker"], "--config", str(config), "--host", runtime["endpoint"], "build", "--pull", "--tag", IMAGE_TAG,
                   "--build-arg", "APRIL_ASSETS_SHA256=" + _assets_hash(), str(root)]
        environment = _docker_env(); environment["DOCKER_BUILDKIT"] = "0"
        if subprocess.run(command, stdin=subprocess.DEVNULL, env=environment, check=False, timeout=1200).returncode:
            raise AnalyticsError("The explicit local Python image build did not finish.")
    runtime["image_id"] = _inspect_image(runtime)
    with tempfile.TemporaryDirectory(prefix="april-analytics-probe-") as directory:
        (Path(directory) / "docker-empty-config").mkdir(mode=0o700)
        name = "april-analytics-" + uuid.uuid4().hex
        try:
            value = _run_json(_docker_args(runtime, name, directory, probe=True), timeout=30)
        finally:
            _remove_container(runtime, name)
    if value != POLICY:
        raise AnalyticsError("The installed local Python image did not pass its isolation probe.")
    with _support_lock:
        _support_cache=(0,None)
    if sys.stdout is not None:
        print("APRIL's local Python runtime is ready. Each session and code cell still requires native review.")


if __name__ == "__main__":
    if sys.argv[1:] != ["--setup"]:
        raise SystemExit("Use scripts/setup_analytics.sh explicitly; APRIL never builds this image automatically.")
    try:
        _setup()
    except (AnalyticsError, PreviewError) as exc:
        raise SystemExit(str(exc)) from None
