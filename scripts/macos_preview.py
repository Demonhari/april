"""Build a personal-Mac APRIL DMG, optionally installing into ~/Applications.

The app contains application code and dependencies, but not models, credentials,
databases, recordings, or cloud state. Its venv uses the builder Mac's Python;
this is a same-Mac preview, not a notarized/distributable application.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import plistlib
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from apps.macos_preview.locking import owner_application_lock

ROOT = Path(__file__).resolve().parents[1]
IDENTIFIER = "local.april.assistant.personal-preview"
ALLOWED_ROOTS = frozenset(
    {"agents", "apps", "april_common", "configs", "services", "skills", "scripts"}
)
REQUIRED = frozenset({"pyproject.toml", "constraints-dev.txt", "uv.lock", "README.md"})
EXCLUDED_PARTS = frozenset(
    {
        ".git",
        ".venv",
        "__pycache__",
        "data",
        "logs",
        "models",
        "dist",
        "cloud_web",
        "cloud",
        "android",
        "remote_worker",
        "node_modules",
        "credentials",
        "keystores",
        ".pytest_cache",
    }
)
EXCLUDED_SUFFIXES = frozenset(
    {
        ".pyc",
        ".db",
        ".sqlite",
        ".sqlite3",
        ".pem",
        ".key",
        ".p12",
        ".jks",
        ".gguf",
        ".onnx",
        ".safetensors",
        ".wav",
        ".mp3",
    }
)


class PreviewError(RuntimeError):
    """Safe-to-display packaging failure."""


def command(args: list[str], cwd: Path = ROOT, timeout: int = 1200) -> str:
    result = subprocess.run(
        args, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False
    )
    if result.returncode:
        # Do not print pip/git output because it can contain credential-bearing URLs.
        raise PreviewError(f"{Path(args[0]).name} failed with exit {result.returncode}.")
    return result.stdout


@contextmanager
def committed_source(staging: Path, *, repo: Path = ROOT) -> Iterator[tuple[Path, str]]:
    """Use only committed HEAD, leaving local edits and the current branch untouched.

    A disposable detached Git worktree is independent of the owner's index,
    stash and uncommitted files. The source copied into APRIL.app therefore
    always matches the displayed build commit, even if the working tree is dirty.
    """
    commit = command(["/usr/bin/git", "rev-parse", "--verify", "HEAD"], cwd=repo).strip()
    if len(commit) not in (40, 64) or any(char not in "0123456789abcdef" for char in commit):
        raise PreviewError("Git HEAD is not a valid commit hash.")
    checkout = staging / "checkout"
    command(
        ["/usr/bin/git", "-c", "core.fsmonitor=false",
         "worktree", "add", "--detach", str(checkout), commit],
        cwd=repo, timeout=240,
    )
    try:
        yield checkout, commit
    finally:
        command(
            ["/usr/bin/git", "worktree", "remove", "--force", str(checkout)],
            cwd=repo, timeout=180,
        )


def eligible_file(repo: Path, value: str) -> Path | None:
    path = Path(value)
    if not value or path.is_absolute() or ".." in path.parts:
        return None
    if path.parts[0] not in ALLOWED_ROOTS and value not in REQUIRED:
        return None
    if set(path.parts) & EXCLUDED_PARTS or path.suffix.lower() in EXCLUDED_SUFFIXES:
        return None
    if any(part.startswith(".env") for part in path.parts):
        return None
    full = repo / path
    if (
        not full.is_file()
        or full.is_symlink()
        or full.resolve() != repo.resolve() / path
        or not stat.S_ISREG(full.stat().st_mode)
        or full.stat().st_nlink != 1
    ):
        raise PreviewError(f"Unsafe source path: {value}")
    if full.stat().st_size > 8 * 1024 * 1024:
        raise PreviewError(f"Source file exceeds package size policy: {value}")
    return path


def source_files(repo: Path) -> list[Path]:
    listed = command(["/usr/bin/git", "-c", "core.fsmonitor=false", "ls-files", "-z"], repo).split(
        "\0"
    )
    files = sorted(
        {selected for name in listed if (selected := eligible_file(repo, name)) is not None}
    )
    if not REQUIRED.issubset({str(path) for path in files}):
        raise PreviewError("Required application source files are missing.")
    return files


def verify_owned_app(path: Path) -> None:
    if path.is_symlink():
        raise PreviewError("Application path is a symlink.")
    if not path.exists():
        return
    manifest = path / "Contents" / "Info.plist"
    if not manifest.is_file() or manifest.is_symlink():
        raise PreviewError("Refusing to replace an unrecognised app.")
    with manifest.open("rb") as stream:
        info = plistlib.load(stream)
    if info.get("CFBundleIdentifier") != IDENTIFIER:
        raise PreviewError("Another application already occupies APRIL.app.")


def make_python_interpreter_signable(runtime: Path) -> None:
    """Replace venv interpreter symlinks with copies before app code signing."""
    linked = runtime / "bin" / "python3.11"
    try:
        source = linked.resolve(strict=True)
    except OSError as exc:
        raise PreviewError("Bundled Python interpreter is missing.") from exc
    if not source.is_file() or not os.access(source, os.X_OK):
        raise PreviewError("Bundled Python interpreter is unavailable.")
    mode = stat.S_IMODE(source.stat().st_mode) | 0o111
    staged = runtime / "bin" / ".python-signable"
    shutil.copyfile(source, staged)
    staged.chmod(mode)
    try:
        for name in ("python", "python3", "python3.11"):
            destination = runtime / "bin" / name
            if destination.is_symlink() or destination.exists():
                destination.unlink()
            shutil.copyfile(staged, destination)
            destination.chmod(mode)
    finally:
        staged.unlink(missing_ok=True)


def build_app(repo: Path, app: Path, commit: str) -> None:
    contents = app / "Contents"
    resources = contents / "Resources"
    source = resources / "source"
    source.mkdir(parents=True)
    for relative in source_files(repo):
        destination = source / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(repo / relative, destination)
        destination.chmod(0o755 if (repo / relative).stat().st_mode & 0o111 else 0o644)
    binary = contents / "MacOS" / "APRIL"
    binary.parent.mkdir()
    binary.write_text(
        "#!/bin/bash\nset -euo pipefail\numask 077\n"
        'CONTENTS="$(cd "$(dirname "$0")/.." && pwd -P)"\n'
        'SOURCE="$CONTENTS/Resources/source"\n'
        'PYTHON="$CONTENTS/Resources/runtime/bin/python"\n'
        'if [[ ! -x "$PYTHON" ]]; then\n'
        "  /usr/bin/osascript -e 'display alert \"APRIL runtime is missing\"'\n"
        "  exit 1\nfi\n"
        'export PYTHONPATH="$SOURCE"\n'
        # A running app must not mutate its sealed resources with bytecode.
        # This keeps the Launch Services identity and privacy attribution
        # stable for subsequent Speech and microphone access.
        'export PYTHONDONTWRITEBYTECODE=1\n'
        'cd "$SOURCE"\n'
        'exec "$PYTHON" -m apps.macos_preview.launch "$@"\n',
        encoding="utf-8",
    )
    binary.chmod(0o755)
    with (contents / "Info.plist").open("wb") as stream:
        plistlib.dump(
            {
                "CFBundleName": "APRIL",
                "CFBundleDisplayName": "APRIL Preview",
                "CFBundleExecutable": "APRIL",
                "CFBundleIdentifier": IDENTIFIER,
                "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": "0.1.0",
                "CFBundleVersion": "1",
                "LSMinimumSystemVersion": "13.0",
                "NSHighResolutionCapable": True,
                "NSMicrophoneUsageDescription": (
                    "APRIL uses the mic for enabled wake phrases and consented on-device dictation."
                ),
                "NSSpeechRecognitionUsageDescription": (
                    "Use on-device Apple Speech for optional wake phrases and consented dictation."
                ),
                "NSAppleEventsUsageDescription": (
                    "Open a local Terminal window showing April's live diagnostics."
                ),
            },
            stream,
        )
    helper_app = contents / "Helpers" / "APRILWakeHelper.app"
    helper_contents = helper_app / "Contents"
    helper_binary = helper_contents / "MacOS" / "APRILWakeHelper"
    helper_binary.parent.mkdir(parents=True)
    with (helper_contents / "Info.plist").open("wb") as stream:
        plistlib.dump(
            {
                "CFBundleName": "APRIL",
                "CFBundleDisplayName": "APRIL",
                "CFBundleExecutable": "APRILWakeHelper",
                "CFBundleIdentifier": IDENTIFIER,
                "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": "0.1.0",
                "CFBundleVersion": "1",
                "LSMinimumSystemVersion": "13.0",
                "NSMicrophoneUsageDescription": (
                    "APRIL uses the mic for enabled wake phrases and consented on-device dictation."
                ),
                "NSSpeechRecognitionUsageDescription": (
                    "APRIL uses on-device Apple Speech for enabled wake phrases and consented dictation."
                ),
            },
            stream,
        )
    helper_source = source / "apps" / "desktop" / "APRILWakeHelper.swift"
    module_cache = Path(tempfile.mkdtemp(prefix="april-swift-cache-", dir=app.parent))
    try:
        compiled = subprocess.run(
            [
                "xcrun", "swiftc", "-module-cache-path", str(module_cache),
                "-O", "-target", f"{platform.machine()}-apple-macosx13.0",
                "-framework", "AVFoundation", "-framework", "Speech",
                str(helper_source), "-o", str(helper_binary),
            ],
            capture_output=True, text=True, timeout=300, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise PreviewError("APRIL native wake helper could not be compiled.") from None
    finally:
        shutil.rmtree(module_cache, ignore_errors=True)
    if compiled.returncode:
        # Compiler diagnostics reference only APRIL source lines; show them
        # so a helper build failure is actionable instead of opaque.
        print((compiled.stderr or compiled.stdout)[-4000:], file=sys.stderr)
        raise PreviewError("APRIL native wake helper could not be compiled.")
    helper_binary.chmod(0o755)
    helper_sign = subprocess.run(
        ["/usr/bin/codesign", "--force", "--sign", "-", "--identifier", IDENTIFIER, str(helper_app)],
        capture_output=True, text=True, check=False,
    )
    if helper_sign.returncode:
        raise PreviewError("APRIL native wake helper could not be signed.")
    (resources / "build.txt").write_text(
        f"source_commit={commit}\nmode=personal-mac-preview\nnotarized=false\n"
    )
    runtime = resources / "runtime"
    command([sys.executable, "-m", "venv", str(runtime)], timeout=180)
    python = runtime / "bin" / "python"
    print("Installing locked APRIL dependencies into the app...")
    command(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-input",
            "-c",
            str(source / "constraints-dev.txt"),
            str(source) + "[desktop]",
        ],
        cwd=source,
    )
    make_python_interpreter_signable(runtime)
    env = dict(os.environ, PYTHONPATH=str(source))
    # Use the *bundled* runtime to prove all mandatory startup components.
    # Optional quiet-wake PyObjC imports must never block an otherwise
    # functional AirPods/desktop installation. The staged smoke check reports
    # only fixed labels, without printing raw exceptions or private paths.
    check = subprocess.run(
        [str(python), "-m", "scripts.check_mac_bundle"],
        env=env,
        cwd=source,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if check.returncode:
        markers = [
            line.strip()
            for line in check.stdout.splitlines()
            if line.startswith("APRIL_BUNDLE_CHECK_FAILED ")
        ]
        detail = markers[-1] if markers else "APRIL_BUNDLE_CHECK_FAILED stage=unknown"
        raise PreviewError(
            f"{detail}; previous app preserved, no DMG published."
        )
    for line in check.stdout.splitlines():
        if line.startswith((
            "APRIL_BUNDLE_CHECK_OK ", "APRIL_QUIET_WAKE_BINDINGS ",
            "APRIL_QUIET_WAKE_HELPER ",
        )):
            print(line)
    if "APRIL_QUIET_WAKE_HELPER available" not in check.stdout:
        raise PreviewError(
            "APRIL native wake helper failed validation; previous APRIL.app preserved."
        )
    signed = subprocess.run(
        ["/usr/bin/codesign", "--force", "--deep", "--sign", "-", "--identifier", IDENTIFIER, str(app)],
        capture_output=True, text=True, check=False,
    )
    verified = subprocess.run(
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)],
        capture_output=True, text=True, check=False,
    ) if signed.returncode == 0 else signed
    if signed.returncode or verified.returncode:
        raise PreviewError("APRIL app code signature validation failed.")


def install_app(app: Path, destination: Path, backup_dir: Path) -> Path | None:
    verify_owned_app(destination)
    if destination.parent.is_symlink() or backup_dir.is_symlink():
        raise PreviewError("Refusing to install through a symlinked directory.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    staged = destination.parent / (".APRIL-" + secrets.token_hex(8) + ".app")
    backup: Path | None = None
    try:
        shutil.copytree(app, staged, symlinks=True)
        verify_owned_app(staged)
        if destination.exists():
            backup = backup_dir / ("APRIL-" + secrets.token_hex(10) + ".app")
            os.replace(destination, backup)
        try:
            os.replace(staged, destination)
        except OSError:
            if backup is not None:
                os.replace(backup, destination)
            raise
        return backup
    finally:
        if staged.exists():
            shutil.rmtree(staged)


def doctor() -> None:
    if platform.system() != "Darwin":
        raise PreviewError("A genuine macOS DMG must be built on a Mac.")
    if os.geteuid() == 0:
        raise PreviewError("Run as your ordinary user, without sudo.")
    if not (3, 11) <= sys.version_info[:2] < (3, 14):
        raise PreviewError("Activate Python 3.11, 3.12, or 3.13.")
    if not Path("/usr/bin/hdiutil").is_file():
        raise PreviewError("macOS hdiutil is missing.")


def _latest_app_event(name: str) -> dict[str, object] | None:
    """Read one bounded, privacy-safe event from the installed app's log."""
    path = Path.home() / "Library" / "Logs" / "APRIL" / "live.log"
    try:
        if path.is_symlink() or not path.is_file():
            return None
        metadata = path.stat()
        if (
            metadata.st_uid != os.getuid()
            or not stat.S_ISREG(metadata.st_mode)
            or metadata.st_size > 2 * 1024 * 1024
        ):
            return None
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            raw = os.read(fd, 2 * 1024 * 1024)
        finally:
            os.close(fd)
        for line in reversed(raw.splitlines()):
            try:
                record = json.loads(line)
            except (UnicodeDecodeError, ValueError):
                continue
            if isinstance(record, dict) and record.get("event") == name:
                return record
    except (OSError, ValueError):
        return None
    return None


def preflight() -> None:
    """Verify the actual desktop dependencies, never the caller's base environment.

    Stage a private temporary APRIL.app from committed HEAD and run its built-in
    import, asset and route checks. Neither local edits nor the installed app,
    owner settings, model files, Keychain or personal databases are touched.
    """
    doctor()
    with tempfile.TemporaryDirectory(prefix="april-preflight-") as temporary:
        stage = Path(temporary)
        with committed_source(stage) as (checkout, commit):
            build_app(checkout, stage / "APRIL.app", commit)
    print("APRIL Mac bundled preflight passed; live account/audio tests still required.")


def voice_doctor() -> dict[str, str]:
    """Inspect the *installed* app's Apple-framework bindings, without a microphone.

    Probes run in independent child processes using the installed APRIL Python.
    Native imports can abort, so never load them into the operator's shell.
    Only fixed diagnostic categories are printed; no paths, keys, or stderr.
    """
    doctor()
    runtime = (
        Path.home() / "Applications" / "APRIL.app"
        / "Contents" / "Resources" / "runtime" / "bin" / "python"
    )
    # venv/bin/python is normally a symlink to the builder's Python. Validate
    # the target exists and is executable instead of rejecting that layout.
    try:
        resolved_runtime = runtime.resolve(strict=True)
    except OSError:
        resolved_runtime = Path()
    if (
        not runtime.is_file()
        or not os.access(resolved_runtime, os.X_OK)
    ):
        raise PreviewError("Installed APRIL Python is unavailable; build APRIL first.")
    app_bundle = runtime.parents[4]
    info_path = app_bundle / "Contents" / "Info.plist"
    if info_path.is_file():
        with info_path.open("rb") as stream:
            info = plistlib.load(stream)
        app_identifier = info.get("CFBundleIdentifier", "unknown")
        signature = subprocess.run(
            ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app_bundle)],
            capture_output=True, text=True, timeout=30, check=False,
        )
        print(
            "APRIL_APP_SIGNATURE "
            f"bundle_id={app_identifier} valid={str(signature.returncode == 0).lower()}"
        )
        identity_probe = subprocess.run(
            [
                str(runtime), "-I", "-c",
                "from Foundation import NSBundle; print(NSBundle.mainBundle().bundleIdentifier() or 'none')",
            ],
            env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
            capture_output=True, text=True, timeout=20, check=False,
        )
        if identity_probe.returncode == 0:
            print(f"APRIL_PYTHON_PROCESS_ID {identity_probe.stdout.strip()}")
    probe_source = (
        "import importlib, sys\n"
        "try:\n"
        "    importlib.import_module(sys.argv[1])\n"
        "except Exception as exc:\n"
        "    import re\n"
        "    text=str(exc)\n"
        "    missing=re.search(r'Library not loaded: ([^\\n]+)', text)\n"
        "    category='missing_swift_runtime' if missing and 'swift' in missing.group(1).casefold() else ('missing_native_library' if missing else type(exc).__name__)\n"
        "    print(category)\n"
        "    raise SystemExit(1)\n"
    )
    allowed = {
        "ModuleNotFoundError", "ImportError", "OSError", "RuntimeError",
        "missing_swift_runtime", "missing_native_library",
    }
    result: dict[str, str] = {}
    for module in ("Foundation", "AppKit", "Speech", "AVFoundation"):
        try:
            check = subprocess.run(
                [str(runtime), "-I", "-c", probe_source, module],
                env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
                capture_output=True, text=True, timeout=20, check=False,
            )
        except subprocess.TimeoutExpired:
            state = "import_timeout"
        except OSError:
            state = "probe_failed"
        else:
            if check.returncode == 0:
                state = "available"
            elif check.returncode < 0:
                state = "native_import_crashed"
            else:
                category = check.stdout.strip()
                state = category if category in allowed else "import_failed"
        result[module] = state
        print(f"APRIL_VOICE_BINDING {module}={state}")
    versions_source = (
        "import importlib.metadata as m, json, sys\n"
        "names=('pyobjc-core','pyobjc-framework-Cocoa','pyobjc-framework-Speech','pyobjc-framework-AVFoundation')\n"
        "def version(n):\n"
        " try: return m.version(n)\n"
        " except m.PackageNotFoundError: return 'missing'\n"
        "print(json.dumps({'python':'.'.join(map(str,sys.version_info[:3])),'packages':{n:version(n) for n in names}}))\n"
    )
    try:
        versions = subprocess.run(
            [str(runtime), "-I", "-c", versions_source],
            env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
            capture_output=True, text=True, timeout=20, check=False,
        )
        if versions.returncode == 0:
            details = json.loads(versions.stdout)
            print(f"APRIL_VOICE_PYTHON version={details['python']}")
            for package, version in details["packages"].items():
                print(f"APRIL_VOICE_PACKAGE {package}={version}")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        pass
    helper = (
        runtime.parents[3] / "Helpers" / "APRILWakeHelper.app" / "Contents"
        / "MacOS" / "APRILWakeHelper"
    )
    helper_available = False
    helper_result = None
    try:
        if not helper.is_file() or not os.access(helper, os.X_OK):
            raise OSError
        helper_result = subprocess.run(
            [str(helper), "--status"], capture_output=True, text=True,
            timeout=20, check=False,
        )
        helper_available = (
            helper_result.returncode == 0
            and helper_result.stdout.startswith("STATUS ")
            and "bundle=local.april.assistant.personal-preview " in helper_result.stdout
        )
    except (OSError, subprocess.SubprocessError):
        pass
    print("APRIL_QUIET_WAKE_HELPER " + ("available" if helper_available else "unavailable"))
    print("APRIL_QUIET_WAKE_BINDINGS " + ("available" if helper_available else "unavailable"))
    if helper_available and helper_result is not None:
        status = helper_result.stdout.strip().removeprefix("STATUS ")
        fields = dict(part.split("=", 1) for part in status.split() if "=" in part)
        if {"speech", "microphone", "on_device"}.issubset(fields):
            print(
                "APRIL_VOICE_AUTH_PROBE context=standalone_helper_process "
                f"speech={fields['speech']} microphone={fields['microphone']} "
                f"on_device={fields['on_device']}"
            )
    app_route = _latest_app_event("wake.route")
    if app_route is not None:
        valid_routes = {"built_in", "bluetooth", "other", "missing"}
        state = app_route.get("state")
        input_route = app_route.get("input_route")
        output_route = app_route.get("output_route")
        count = app_route.get("count")
        alive_unknown = app_route.get("alive_unknown_count")
        route_values = {
            "state": (
                state if isinstance(state, str)
                and state in {"selected", "unselected"} else "unknown"
            ),
            "input": (
                input_route if isinstance(input_route, str)
                and input_route in valid_routes else "unknown"
            ),
            "output": (
                output_route if isinstance(output_route, str)
                and output_route in valid_routes else "unknown"
            ),
            "input_supported": app_route.get("input_supported") is True,
            "output_supported": app_route.get("output_supported") is True,
            "devices": count if type(count) is int and 0 <= count <= 100_000 else 0,
            "alive_unknown": (
                alive_unknown
                if type(alive_unknown) is int and 0 <= alive_unknown <= 100_000
                else 0
            ),
        }
        print(
            "APRIL_APP_AUDIO_ROUTE source=installed_app_log "
            + " ".join(f"{key}={value}" for key, value in route_values.items())
        )
    app_wake = _latest_app_event("wake.listener")
    if app_wake is not None:
        state = app_wake.get("state")
        if (
            not isinstance(state, str)
            or state not in {"started", "listening", "stopped", "failed"}
        ):
            state = "unknown"
        print(
            "APRIL_APP_WAKE_STATE source=installed_app_log "
            f"state={state}"
        )
    if not helper_available and result["Speech"] == "available":
        report_source = (
            "import json\n"
            "import Speech\n"
            "from apps.desktop.airpods_auto_voice import CoreAudioReader\n"
            "speech=int(Speech.SFSpeechRecognizer.authorizationStatus())\n"
            "try:\n"
            " import AVFoundation\n"
            " mic=str(int(AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(AVFoundation.AVMediaTypeAudio)))\n"
            "except Exception:\n"
            " mic='unavailable'\n"
            "try:\n"
            " s=CoreAudioReader().snapshot()\n"
            " devices={d.uid:d for d in s.devices}\n"
            " def kind(uid):\n"
            "  d=devices.get(uid or '')\n"
            "  return 'missing' if d is None else ('bluetooth' if d.bluetooth else ('built_in' if d.transport=='bltn' else 'other'))\n"
            " routes={'input':kind(s.input_uid),'output':kind(s.output_uid)}\n"
            "except Exception:\n"
            " routes={'input':'unavailable','output':'unavailable'}\n"
            "on_device=False\n"
            "for lang in ('en_GB','en_US','en_IE'):\n"
            " try:\n"
            "  r=Speech.SFSpeechRecognizer.alloc().initWithLocale_(__import__('Foundation').NSLocale.localeWithLocaleIdentifier_(lang))\n"
            "  if r and r.isAvailable() and r.supportsOnDeviceRecognition(): on_device=True; break\n"
            " except Exception: pass\n"
            "print(json.dumps({'speech_authorization':speech,'microphone_authorization':mic,'on_device_recognizer':on_device,'routes':routes},sort_keys=True))\n"
        )
        try:
            report = subprocess.run(
                [str(runtime), "-c", report_source],
                env={
                    "PATH": "/usr/bin:/bin",
                    "HOME": str(Path.home()),
                    "PYTHONPATH": str(runtime.parents[2] / "source"),
                },
                capture_output=True, text=True, timeout=30, check=False,
            )
            if report.returncode == 0:
                state = json.loads(report.stdout)
                print(
                    "APRIL_VOICE_AUTH "
                    f"speech={state['speech_authorization']} "
                    f"microphone={state['microphone_authorization']} "
                    f"on_device={str(state['on_device_recognizer']).lower()}"
                )
                print(
                    "APRIL_AUDIO_ROUTE "
                    f"input={state['routes']['input']} output={state['routes']['output']}"
                )
            else:
                print("APRIL_VOICE_AUTH unavailable")
        except (OSError, subprocess.SubprocessError, ValueError, KeyError):
            print("APRIL_VOICE_AUTH unavailable")
    print("APRIL_VOICE_NOTE standalone_permission_probe_may_not_match_installed_app_context")
    return result


def build(install: bool = False) -> Path:
    doctor()
    if command(["/usr/bin/git", "status", "--porcelain", "--untracked-files=no"]).strip():
        print("Building committed Git HEAD only; your local changes remain untouched.")
    commit = command(["/usr/bin/git", "rev-parse", "--verify", "HEAD"]).strip()
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    dmg = dist / (
        "APRIL-" + commit[:12] + "-" + platform.machine() + "-" + secrets.token_hex(4) + ".dmg"
    )
    if dmg.exists():
        raise PreviewError(f"DMG already exists: {dmg}. Preserve or rename it.")
    with tempfile.TemporaryDirectory(prefix=".april-", dir=dist) as temporary:
        stage = Path(temporary)
        app = stage / "APRIL.app"
        with committed_source(stage) as (checkout, snapshot_commit):
            if snapshot_commit != commit:
                raise PreviewError("Git HEAD changed while creating the Mac package.")
            build_app(checkout, app, snapshot_commit)
        image = stage / "dmg"
        image.mkdir()
        shutil.copytree(app, image / app.name, symlinks=True)
        (image / "Applications").symlink_to(Path.home() / "Applications", target_is_directory=True)
        (image / "README.txt").write_text(
            "APRIL Personal Preview: unsigned and not notarized.\n"
            "Drag APRIL.app into Applications on the same Mac that built this DMG.\n"
            "App data, model weights and credentials are not included in this image.\n"
            "For updates, quit APRIL and run ./update.sh from your Git checkout.\n"
        )
        command(
            [
                "/usr/bin/hdiutil",
                "create",
                "-volname",
                "APRIL Personal Preview",
                "-srcfolder",
                str(image),
                "-format",
                "UDZO",
                str(dmg),
            ],
            timeout=360,
        )
        command(["/usr/bin/hdiutil", "verify", str(dmg)], timeout=240)
        checksum = hashlib.sha256(dmg.read_bytes()).hexdigest()
        dmg.with_suffix(".dmg.sha256").write_text(f"{checksum}  {dmg.name}\n")
        if install:
            target = Path.home() / "Applications" / "APRIL.app"
            with owner_application_lock(
                Path.home() / "Library" / "Application Support" / "APRIL" / "personal-preview"
            ):
                backup = install_app(
                    app,
                    target,
                    Path.home() / "Library" / "Application Support" / "APRIL" / "backups",
                )
            print(f"Installed: {target}")
            if backup is not None:
                print(f"Previous app retained at: {backup}")
    print(f"Verified DMG: {dmg}")
    print("Only the application is packaged; user data is preserved separately.")
    return dmg


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the APRIL Personal Mac Preview DMG.")
    parser.add_argument("--doctor", action="store_true")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--voice-doctor", action="store_true")
    parser.add_argument("--install", action="store_true")
    args = parser.parse_args()
    try:
        doctor()
        if args.preflight:
            if args.install or args.doctor or args.voice_doctor:
                raise PreviewError("Use --preflight separately from other options.")
            preflight()
        elif args.voice_doctor:
            if args.install or args.doctor:
                raise PreviewError("Use --voice-doctor separately from other options.")
            voice_doctor()
        elif args.doctor:
            print("macOS preview build prerequisites are present.")
        else:
            build(install=args.install)
    except (PreviewError, OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
        print(f"APRIL preview build failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
