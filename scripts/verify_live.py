"""Run APRIL's isolated installed-app verification profile on macOS."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
APP = Path.home() / "Applications" / "APRIL.app"
VERIFY_HOME = Path.home() / "Library" / "Application Support" / "APRIL-verify"
VERIFY_LOG = Path.home() / "Library" / "Logs" / "APRIL-verify" / "live.log"
SCREENS = (
    "brain.roles",
    "brain.workflows",
    "brain.editor:fix-code",
    "brain.test",
    "brain.projects",
    "brain.projects-edit",
    "brain.setup",
    "brain.run-needs-decision",
    "brain.usage",
    "connections",
    "voice",
    "chat",
)
INSTALLER_OWNER_WRITE_ALLOWLIST = (
    "Application Support/APRIL/backups/APRIL-<20 lowercase hex>.app/**",
    "Application Support/APRIL/personal-preview/application.lock",
)
SENTINELS = (
    "Reply with exactly: APRIL_OK",
    "APRIL_OK",
    "fix: make add() return a+b",
    "return a+b",
    str(ROOT),
    str(VERIFY_HOME),
)


class _StopVerification(Exception):
    """Stop after a recorded failed preflight step."""


def run(command: list[str], *, timeout: int = 1800) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env=os.environ.copy(),
    )


def _write_report(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text("# APRIL verify-live\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o600)


def _owner_inventory() -> dict[str, tuple[int, int, int, int]]:
    roots = (
        Path.home() / "Library" / "Application Support" / "APRIL",
        Path.home() / "Library" / "Logs" / "APRIL",
    )
    inventory: dict[str, tuple[int, int, int, int]] = {}
    for root in roots:
        if not root.exists():
            continue
        pending = [str(root)]
        while pending:
            directory = pending.pop()
            try:
                entries = os.scandir(directory)
            except OSError:
                continue
            with entries:
                for entry in entries:
                    try:
                        stat_result = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if _installer_owned_path(Path(entry.path), roots):
                            # update.sh intentionally retains old application bundles here;
                            # they are install artifacts, not the owner's APRIL profile.
                            continue
                        pending.append(entry.path)
                    else:
                        inventory[entry.path] = (
                            stat_result.st_mtime_ns,
                            stat_result.st_ctime_ns,
                            stat_result.st_size,
                            stat_result.st_ino,
                        )
    return inventory


def _installer_owned_path(path: Path, roots: tuple[Path, ...]) -> bool:
    """Match updater-owned backups and the single-owner lock file."""
    if len(roots) < 1:
        return False
    support_root = roots[0]
    try:
        relative = path.relative_to(support_root).as_posix()
    except ValueError:
        return False
    return (
        re.fullmatch(r"backups/APRIL-[0-9a-f]{20}\.app(?:/.*)?", relative)
        is not None
        or relative == "personal-preview/application.lock"
    )


def _installer_owned_file(path: Path, support_root: Path) -> bool:
    """Allow only the metadata change made by update.sh's flock guard."""
    return path == support_root / "personal-preview" / "application.lock"


def _owner_instance_state() -> str | None:
    """Fail closed if an owner-profile APRIL app or worker is still running."""
    try:
        result = subprocess.run(
            ["/bin/ps", "-axo", "pid=,command="],
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return "owner_process_scan_failed"
    if result.returncode:
        return "owner_process_scan_failed"
    support = str(Path.home() / "Library" / "Application Support" / "APRIL") + "/"
    app_path = str(Path.home() / "Applications" / "APRIL.app")
    for line in result.stdout.splitlines():
        command = line.strip().split(maxsplit=1)
        if len(command) != 2:
            continue
        argv = command[1]
        if "APRIL-verify" in argv or "--profile verify" in argv:
            continue
        if app_path in argv or "/Applications/APRIL.app/" in argv:
            return "owner_april_running"
        if support in argv and (
            "services.tool_worker.server" in argv
            or "services.jobs.worker" in argv
            or "services.api" in argv
            or "services.tri_triag" in argv
        ):
            return "owner_april_running"
    return None


def _pid_for_verify_profile() -> int | None:
    lock_path = VERIFY_HOME / "application.lock"
    if lock_path.exists():
        lock_owner = subprocess.run(
            ["/usr/sbin/lsof", "-t", str(lock_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        for value in lock_owner.stdout.splitlines():
            try:
                return int(value.strip())
            except ValueError:
                continue
    listing = subprocess.run(
        ["/bin/ps", "-axo", "pid=,comm="], capture_output=True, text=True, check=False
    )
    for line in listing.stdout.splitlines():
        fields = line.strip().split(maxsplit=1)
        if len(fields) != 2 or fields[1].rsplit("/", 1)[-1] != "APRIL":
            continue
        try:
            pid = int(fields[0])
        except ValueError:
            continue
        envline = subprocess.run(
            ["/bin/ps", "eww", "-p", str(pid)], capture_output=True, text=True, check=False
        ).stdout
        if "APRIL_PROFILE=verify" in envline:
            return pid
    return None


def _window_ids(pid: int, helper: Path) -> list[str]:
    result = subprocess.run(
        [str(helper), str(pid)], capture_output=True, text=True, check=False, timeout=20
    )
    return [value for value in result.stdout.splitlines() if value.isdigit()]


def _window_id(pid: int, helper: Path) -> str | None:
    values = _window_ids(pid, helper)
    return values[0] if values else None


def _screen_report_path(screen: str) -> Path:
    safe = screen.replace(":", "-").replace(".", "-")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", safe):
        raise ValueError("invalid_verify_screen")
    return VERIFY_HOME / "data" / "verify-live" / "screens" / f"{safe}.json"


def _verification_js_errors(offset: int) -> list[dict[str, Any]]:
    try:
        with VERIFY_LOG.open("rb") as log_file:
            log_file.seek(offset)
            rows = log_file.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    errors: list[dict[str, Any]] = []
    for row in rows:
        try:
            item = json.loads(row)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("event") == "verify.javascript":
            errors.append(item)
    return errors


def _launch(screen: str | None = None) -> tuple[int | None, str, list[dict[str, Any]]]:
    log_offset = VERIFY_LOG.stat().st_size if VERIFY_LOG.exists() else 0
    screen_report = _screen_report_path(screen) if screen is not None else None
    if screen_report is not None:
        screen_report.unlink(missing_ok=True)
    command = ["/usr/bin/open", "-n", str(APP), "--args", "--profile", "verify"]
    if screen is not None:
        command.extend(["--open", screen])
    launched = subprocess.run(command, capture_output=True, text=True, check=False)
    if launched.returncode:
        return None, "open_failed", []
    deadline = time.monotonic() + 120
    pid = None
    while time.monotonic() < deadline:
        pid = _pid_for_verify_profile()
        if pid is not None and VERIFY_LOG.exists():
            try:
                with VERIFY_LOG.open("rb") as log_file:
                    log_file.seek(log_offset)
                    appended = log_file.read().decode("utf-8", errors="replace")
                records = [json.loads(row) for row in appended.splitlines()]
            except (OSError, ValueError):
                records = []
            if any(
                isinstance(item, dict) and item.get("event") == "webview.ui_ready"
                for item in records
            ):
                if screen_report is None:
                    return pid, "ready", _verification_js_errors(log_offset)
                deadline_ready = time.monotonic() + 30
                while time.monotonic() < deadline_ready:
                    js_errors = _verification_js_errors(log_offset)
                    if js_errors:
                        return pid, "js_error", js_errors
                    try:
                        report = json.loads(screen_report.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        report = None
                    if isinstance(report, dict):
                        if report.get("ready") is True:
                            return pid, "ready", []
                        if report.get("ready") is False:
                            return pid, "selector_missing", []
                    time.sleep(0.25)
                return pid, "selector_timeout", _verification_js_errors(log_offset)
        time.sleep(1)
    return pid, "startup_timeout", _verification_js_errors(log_offset)


def _stop(pid: int | None) -> None:
    if pid is None:
        _stop_verify_children()
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    else:
        deadline = time.monotonic() + 15
        alive = True
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                alive = False
                break
            time.sleep(0.25)
        if alive:
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
    _stop_verify_children()


def _stop_verify_children() -> None:
    """Stop only APRIL workers whose argv names the verify home."""
    listing = subprocess.run(
        ["/bin/ps", "-axo", "pid=,command="],
        capture_output=True,
        text=True,
        check=False,
    )
    verify_home = str(VERIFY_HOME)
    pids: list[int] = []
    for line in listing.stdout.splitlines():
        fields = line.strip().split(maxsplit=1)
        if len(fields) != 2 or verify_home not in fields[1] or "services." not in fields[1]:
            continue
        try:
            pids.append(int(fields[0]))
        except ValueError:
            continue
    for worker_pid in pids:
        try:
            os.kill(worker_pid, signal.SIGTERM)
        except ProcessLookupError:
            continue


def _snapshot_helper(directory: Path) -> Path:
    source = directory / "window_id.swift"
    binary = directory / "window_id"
    source.write_text(
        """import CoreGraphics
import Foundation
guard CommandLine.arguments.count == 2,
      let pid = Int32(CommandLine.arguments[1]) else { exit(2) }
let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
let rows = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] ?? []
for row in rows {
    let owner = row[kCGWindowOwnerPID as String] as? Int
    let layer = row[kCGWindowLayer as String] as? Int
    if owner == Int(pid) && layer == 0,
       let window = row[kCGWindowNumber as String] {
        print(window)
    }
}
if rows.isEmpty { exit(1) }
""",
        encoding="utf-8",
    )
    compiled = subprocess.run(
        ["/usr/bin/swiftc", str(source), "-o", str(binary)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if compiled.returncode:
        raise RuntimeError("window_id_helper_failed")
    return binary


def _isolated_core_result() -> dict[str, Any] | None:
    result = VERIFY_HOME / "data" / "verify-live" / "core.json"
    try:
        raw = json.loads(result.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def main() -> int:
    if sys.platform != "darwin":
        print("verify-live is a macOS-only check; no-op on this host.")
        return 0

    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    report_path = ROOT / "dist" / "verify-live" / stamp / "report.md"
    lines = [
        f"- Host: macOS {platform.mac_ver()[0]}, {platform.machine()}",
        f"- Installed app: `{APP}`",
    ]
    owner_state = _owner_instance_state()
    if owner_state is not None:
        lines.append(f"- Owner-instance preflight: **FAIL** (`{owner_state}`).")
        lines.append(
            "- Verification stopped before tests, install, or app launch. Quit owner APRIL "
            "and its Core workers, then rerun `make verify-live`."
        )
        _write_report(report_path, lines)
        print("Owner APRIL is running; quit it before verify-live. Report:")
        print(report_path)
        return 1
    owner_before = _owner_inventory()
    status = 0
    try:
        (VERIFY_HOME / "data" / "verify-live" / "core.json").unlink(missing_ok=True)
        porcelain = run(["/usr/bin/git", "status", "--porcelain"], timeout=30)
        if porcelain.returncode or porcelain.stdout.strip():
            lines.append("- Preflight git status: **FAIL** (working tree must be clean).")
            status = 1
            raise _StopVerification
        branch = run(["/usr/bin/git", "branch", "--show-current"], timeout=30)
        if branch.returncode or branch.stdout.strip() != "feat/fix-code-hardening":
            lines.append("- Branch check: **FAIL** (expected feat/fix-code-hardening).")
            status = 1
            raise _StopVerification
        for label, command in (
            ("make typecheck", ["make", "typecheck"]),
            ("make desktop-js", ["make", "desktop-js"]),
            ("make swift-check", ["make", "swift-check"]),
            ("isolated pytest", [".venv/bin/python", "-m", "pytest", "-rA"]),
        ):
            started = time.monotonic()
            completed = run(command, timeout=3600 if label == "isolated pytest" else 1800)
            elapsed = time.monotonic() - started
            check_state = "PASS" if completed.returncode == 0 else "FAIL"
            lines.append(f"- Preflight {label}: **{check_state}** ({elapsed:.1f}s).")
            if completed.returncode:
                lines.append(f"  - Exit code: `{completed.returncode}`.")
                status = 1
                if label == "isolated pytest":
                    summary = next(
                        (
                            row
                            for row in reversed(completed.stdout.splitlines())
                            if re.search(r"\b\d+ failed\b", row)
                            and re.search(r"\b\d+ passed\b", row)
                        ),
                        None,
                    )
                    if summary is not None:
                        counts = {
                            label: int(match.group(1))
                            if (match := re.search(rf"\b(\d+) {label}\b", summary))
                            else 0
                            for label in ("passed", "failed", "skipped")
                        }
                        lines.append(
                            "  - Pytest summary: "
                            f"{counts['passed']} passed, {counts['failed']} failed, "
                            f"{counts['skipped']} skipped."
                        )
                    raise _StopVerification
                else:
                    raise _StopVerification

        owner_state = _owner_instance_state()
        if owner_state is not None:
            lines.append(
                f"- Owner-instance pre-install check: **FAIL** (`{owner_state}`); "
                "quit owner APRIL before installation."
            )
            status = 1
            raise _StopVerification

        update_started = time.monotonic()
        update = run(["./update.sh"], timeout=2400)
        update_state = "PASS" if update.returncode == 0 else "FAIL"
        lines.append(
            f"- Build/install `./update.sh`: **{update_state}** "
            f"({time.monotonic() - update_started:.1f}s)."
        )
        lines.append("- Installer output (last 40 lines):")
        lines.extend(
            "  - " + row[:300] for row in (update.stdout + update.stderr).splitlines()[-40:]
        )
        if update.returncode:
            status = 1
            raise _StopVerification
        if not APP.exists():
            lines.append("- Installed app launch: **FAIL** (APRIL.app is missing).")
            status = 1
            raise _StopVerification

        launch_started = time.monotonic()
        first_pid, ready, startup_js_errors = _launch()
        launch_elapsed = time.monotonic() - launch_started
        launch_state = "PASS" if ready == "ready" and not startup_js_errors else "FAIL"
        lines.append(
            f"- Verify-profile app launch and WebView: **{launch_state}** "
            f"(`{ready}`, {launch_elapsed:.1f}s)."
        )
        for error in startup_js_errors:
            lines.append(
                "  - Verify JavaScript error: "
                f"`{error.get('source', 'unknown')!s}:{error.get('line', 0)}:"
                f"{error.get('col', 0)}` {str(error.get('message', ''))[:500]}"
            )
        if ready != "ready" or startup_js_errors:
            status = 1
        if ready == "ready":
            deadline = time.monotonic() + 900
            core = _isolated_core_result()
            while core is None and time.monotonic() < deadline:
                time.sleep(1)
                core = _isolated_core_result()
            if core is None:
                lines.append(
                    "- Core verification through the native bridge: **FAIL** (no result file)."
                )
                status = 1
            else:
                for key in (
                    "brain",
                    "workflow_validity",
                    "dryrun",
                    "invalid_graph",
                    "text_turn",
                    "fix_code_off_message",
                    "fix_code",
                ):
                    value = core.get(key, "failed")
                    label = (
                        "SKIPPED" if value == "skipped"
                        else "PASS"
                        if value == "passed" or (key == "fix_code" and value == "needs_decision")
                        else "FAIL"
                    )
                    reason = core.get(key + "_reason")
                    suffix = f" — `{reason}`" if isinstance(reason, str) else ""
                    lines.append(f"- Core {key}: **{label}**{suffix}.")
                    if key == "fix_code" and value == "needs_decision":
                        lines.append(
                            "  - Failing checks looped and stopped at the owner decision card."
                        )
                        lines.append(
                            f"  - Verify Run ID: `{core.get('fix_code_run_id', 'unknown')}`."
                        )
                        lines.append(
                            f"  - Worktree: `{core.get('fix_code_worktree_path', 'unknown')}`."
                        )
                        cache_state = (
                            "PASS" if core.get("fix_code_worktree_under_cache") else "FAIL"
                        )
                        lines.append(f"  - Cache root check: **{cache_state}**.")
                        if core.get("fix_code_worktree_under_cache") is not True:
                            status = 1
                    if label == "FAIL":
                        status = 1
                if isinstance(core.get("latency_ms"), int):
                    lines.append(f"- Real text-turn latency: `{core['latency_ms']} ms`.")
                usage_state = "PASS" if core.get("usage_observed") else "SKIPPED"
                lines.append(f"- Usage counters observed: **{usage_state}**.")

        visual_findings: list[str] = []
        screenshot_paths: list[str] = []
        all_screens_captured = True
        with tempfile.TemporaryDirectory(prefix="april-verify-helper-") as temporary:
            helper = _snapshot_helper(Path(temporary))
            for screen in SCREENS:
                screen_started = time.monotonic()
                _stop(first_pid)
                pid, screen_ready, screen_js_errors = _launch(screen)
                if screen_ready != "ready" or pid is None:
                    all_screens_captured = False
                    lines.append(
                        f"- Screenshot `{screen}`: **SKIPPED** "
                        f"(`{screen_ready}`, {time.monotonic() - screen_started:.1f}s)."
                    )
                    for error in screen_js_errors:
                        lines.append(
                            "  - Verify JavaScript error: "
                            f"`{error.get('source', 'unknown')!s}:{error.get('line', 0)}:"
                            f"{error.get('col', 0)}` {str(error.get('message', ''))[:500]}"
                        )
                    first_pid = pid
                    continue
                windows = _window_ids(pid, helper)
                target = report_path.parent / (screen.replace(":", "-") + ".png")
                if not windows:
                    all_screens_captured = False
                    lines.append(
                        f"- Screenshot `{screen}`: **SKIPPED** "
                        f"(window unavailable, {time.monotonic() - screen_started:.1f}s)."
                    )
                else:
                    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    # DOM readiness can precede the first WindowServer/WebView
                    # composite, especially on a cold verify-profile launch.
                    time.sleep(1.5)
                    candidates: list[tuple[int, Path]] = []
                    for index, window in enumerate(windows):
                        candidate = Path(temporary) / f"window-{index}.png"
                        capture = subprocess.run(
                            ["/usr/sbin/screencapture", "-l", window, str(candidate)],
                            capture_output=True,
                            text=True,
                            check=False,
                            timeout=30,
                        )
                        if capture.returncode == 0 and candidate.is_file():
                            candidates.append((candidate.stat().st_size, candidate))
                    best = max(candidates, default=(0, Path("")), key=lambda item: item[0])
                    # Static but valid settings screens can compress below
                    # 120 KB. DOM readiness is checked before capture and the
                    # screenshots are reviewed visually, so use a lower
                    # floor to reject empty WindowServer placeholders without
                    # rejecting ordinary low-motion UI.
                    if best[0] >= 75_000:
                        shutil.copyfile(best[1], target)
                        target.chmod(0o600)
                        screenshot_paths.append(str(target.relative_to(ROOT)))
                        lines.append(
                            f"- Screenshot `{screen}`: **PASS** "
                            f"(`{target.relative_to(ROOT)}`, "
                            f"window candidates: {len(windows)}, "
                            f"{time.monotonic() - screen_started:.1f}s)."
                        )
                    else:
                        all_screens_captured = False
                        lines.append(
                            f"- Screenshot `{screen}`: **FAIL** "
                            f"(no rendered window candidate, {time.monotonic() - screen_started:.1f}s)."
                        )
                first_pid = pid
            _stop(first_pid)

        lines.append("- Screenshot visual review: **PENDING**; review all captured files.")
        lines.extend(f"  - `{path}`" for path in screenshot_paths)
        if not screenshot_paths:
            visual_findings.append(
                "No window screenshots captured; screen capture or window discovery blocked."
            )
            status = 1
        if not all_screens_captured:
            status = 1
        lines.extend(f"- Visual finding: {finding}" for finding in visual_findings)

        try:
            log_text = VERIFY_LOG.read_text(encoding="utf-8")
        except OSError:
            log_text = ""
        leaked = any(sentinel in log_text for sentinel in SENTINELS)
        log_state = "FAIL" if leaked else "PASS"
        lines.append(
            f"- Verify-profile log audit: **{log_state}** (sentinel text absent: {not leaked})."
        )
        if leaked:
            status = 1
        lines.append(f"- Verification home: `{VERIFY_HOME}`; owner profile was not selected.")
    except _StopVerification:
        pass
    except Exception as exc:
        # Report only a fixed exception class token, never exception text.
        error_type = type(exc).__name__
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,40}", error_type):
            error_type = "Exception"
        lines.append(f"- Verification runner: **FAIL** (`{error_type}`).")
        status = 1
    finally:
        owner_after = _owner_inventory()
        if owner_after != owner_before:
            old, new = set(owner_before), set(owner_after)
            added = new - old
            removed = old - new
            modified = {path for path in old & new if owner_before[path] != owner_after[path]}
            changed_paths = added | removed | modified
            roots = (
                (
                    "APRIL support",
                    Path.home() / "Library" / "Application Support" / "APRIL",
                ),
                ("APRIL logs", Path.home() / "Library" / "Logs" / "APRIL"),
            )
            for label, root in roots:
                count = sum(Path(path).is_relative_to(root) for path in changed_paths)
                if count:
                    lines.append(f"- Owner isolation delta: `{label}` ({count} file changes).")
            support_root = Path.home() / "Library" / "Application Support" / "APRIL"
            allowed_changes = {
                path
                for path in changed_paths
                if _installer_owned_file(Path(path), support_root)
            }
            unexpected_changes = changed_paths - allowed_changes
            isolation_state = "FAIL" if unexpected_changes else "PASS"
            lines.append(
                f"- Owner-profile isolation: **{isolation_state}** "
                f"({len(unexpected_changes)} unexpected; "
                f"{len(allowed_changes)} installer-owned change)."
            )
            for path in sorted(allowed_changes):
                lines.append(
                    "  - Installer-owned relative path: `APRIL/"
                    f"{Path(path).relative_to(support_root).as_posix()}`."
                )
            for path in sorted(changed_paths):
                owner_root = next(
                    (
                        root
                        for root in (
                            Path.home() / "Library" / "Application Support" / "APRIL",
                            Path.home() / "Library" / "Logs" / "APRIL",
                        )
                        if Path(path).is_relative_to(root)
                    ),
                    None,
                )
                if owner_root is not None:
                    lines.append(
                        f"  - `{owner_root.name}/{Path(path).relative_to(owner_root).as_posix()}`"
                    )
            if unexpected_changes:
                status = 1
        else:
            lines.append(
                "- Owner-profile isolation: **PASS** (owner data and logs unchanged; "
                "retained application bundles under Application Support/APRIL/backups are "
                "excluded as installer artifacts)."
            )
        _write_report(report_path, lines)
        print(report_path)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
