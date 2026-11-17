"""Offline release checks for the personal Mac preview (no real DMG on Linux)."""

from __future__ import annotations

import os
import plistlib
import stat
import subprocess
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from conftest import INSTALLER_OWNER_WRITE_ALLOWLIST, _is_installer_owned_bundle

from apps.macos_preview.launch import bootstrap, main, native_desktop_environment
from apps.macos_preview.locking import owner_application_lock
from scripts import verify_live
from scripts.macos_preview import (
    IDENTIFIER,
    PreviewError,
    _latest_app_event,
    committed_source,
    doctor,
    eligible_file,
    install_app,
    make_python_interpreter_signable,
    preflight,
    source_files,
    verify_owned_app,
    voice_doctor,
)

ROOT = Path(__file__).resolve().parents[1]


def test_verify_cleanup_stops_only_verify_home_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = (
        "123 python -m services.jobs.worker --april-home "
        "/Users/test/Library/Application Support/APRIL-verify\n"
        "124 python -m services.jobs.worker --april-home "
        "/Users/test/Library/Application Support/APRIL/personal-preview\n"
    )
    monkeypatch.setattr(
        verify_live,
        "VERIFY_HOME",
        Path("/Users/test/Library/Application Support/APRIL-verify"),
    )
    monkeypatch.setattr(
        verify_live.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout=rows),
    )
    sent: list[int] = []
    monkeypatch.setattr(verify_live.os, "kill", lambda pid, signal: sent.append(pid))
    verify_live._stop_verify_children()
    assert sent == [123]


def test_verify_app_stop_escalates_only_after_sigterm_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    signals: list[tuple[int, int]] = []
    tick = 0.0

    def monotonic() -> float:
        nonlocal tick
        tick += 1.0
        return tick

    monkeypatch.setattr(verify_live.time, "monotonic", monotonic)
    monkeypatch.setattr(verify_live.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(
        verify_live.os,
        "kill",
        lambda pid, sig: signals.append((pid, sig)),
    )
    monkeypatch.setattr(
        verify_live.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout=""),
    )
    verify_live._stop(42)
    assert signals[0] == (42, verify_live.signal.SIGTERM)
    assert signals[-1] == (42, verify_live.signal.SIGKILL)


def test_verify_owner_write_allowlist_is_limited_to_installer_artifacts() -> None:
    support = Path("/Users/test/Library/Application Support/APRIL")
    assert verify_live.INSTALLER_OWNER_WRITE_ALLOWLIST == (
        "Application Support/APRIL/backups/APRIL-<20 lowercase hex>.app/**",
        "Application Support/APRIL/personal-preview/application.lock",
    )
    assert verify_live._installer_owned_path(
        support / "backups" / ("APRIL-" + "a" * 20 + ".app"), (support, Path("/logs"))
    )
    assert not verify_live._installer_owned_path(
        support / "backups" / "user-file.json", (support, Path("/logs"))
    )
    assert not verify_live._installer_owned_path(
        support / "personal-preview" / "data" / "brain.json", (support, Path("/logs"))
    )
    assert verify_live._installer_owned_file(
        support / "personal-preview" / "application.lock", support
    )
    assert not verify_live._installer_owned_file(
        support / "personal-preview" / "data" / "brain.json", support
    )
    assert verify_live.INSTALLER_OWNER_WRITE_ALLOWLIST[:1] == INSTALLER_OWNER_WRITE_ALLOWLIST
    assert _is_installer_owned_bundle(
        support / "backups" / ("APRIL-" + "f" * 20 + ".app"), support
    )
    assert not _is_installer_owned_bundle(
        support / "backups" / "APRIL-user.app", support
    )


def test_verify_live_stops_before_install_when_owner_profile_worker_is_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        verify_live.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=(
                "42 APRIL /Applications/APRIL.app/Contents/MacOS/APRIL --profile owner\n"
                "43 python services.tool_worker.server --april-home "
                "/Users/test/Library/Application Support/APRIL-verify\n"
            ),
        ),
    )
    assert verify_live._owner_instance_state() == "owner_april_running"


def test_verify_live_ignores_verify_profile_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        verify_live.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=(
                "43 python services.tool_worker.server --april-home "
                "/Users/test/Library/Application Support/APRIL-verify\n"
            ),
        ),
    )
    assert verify_live._owner_instance_state() is None


def fake_app(path: Path, identifier: str = IDENTIFIER, marker: str = "version") -> Path:
    (path / "Contents").mkdir(parents=True)
    with (path / "Contents/Info.plist").open("wb") as output:
        plistlib.dump({"CFBundleIdentifier": identifier}, output)
    (path / "Contents" / "marker").write_text(marker)
    return path


def test_update_uses_safe_git_pull_without_stashing_or_resetting() -> None:
    script = (ROOT / "update.sh").read_text(encoding="utf-8")
    assert "git pull --ff-only" in script
    assert 'git status --porcelain' in script
    assert "git stash" not in script
    assert "git reset --hard" not in script
    assert "Commit or stash existing changes first" not in script


def test_shell_entry_points_are_executable_and_parse() -> None:
    for name in ("install.sh", "update.sh"):
        file = ROOT / name
        assert file.is_file()
        assert os.access(file, os.X_OK)
        subprocess.run(["bash", "-n", str(file)], check=True)


def test_real_disk_image_requires_macos() -> None:
    with (
        patch("scripts.macos_preview.platform.system", return_value="Linux"),
        pytest.raises(PreviewError, match="Mac"),
    ):
        doctor()


def test_preflight_uses_temporary_bundled_python_not_base_environment(
    tmp_path: Path,
) -> None:
    checkout = tmp_path / "committed-source"
    commit = "a" * 40
    with (
        patch("scripts.macos_preview.doctor"),
        patch(
            "scripts.macos_preview.committed_source",
            return_value=nullcontext((checkout, commit)),
        ),
        patch("scripts.macos_preview.build_app") as bundle,
        patch("builtins.print") as output,
    ):
        preflight()
    assert bundle.call_count == 1
    source, destination, identity = bundle.call_args.args
    assert source == checkout
    assert destination.name == "APRIL.app"
    assert identity == commit
    assert not destination.parent.exists()  # Disposable runtime cleaned up.
    assert any("preflight passed" in str(call) for call in output.call_args_list)


def test_preflight_fails_safely_if_bundled_import_check_fails(tmp_path: Path) -> None:
    with (
        patch("scripts.macos_preview.doctor"),
        patch(
            "scripts.macos_preview.committed_source",
            return_value=nullcontext((tmp_path / "checkout", "a" * 40)),
        ),
        patch(
            "scripts.macos_preview.build_app",
            side_effect=PreviewError(
                "APRIL_BUNDLE_CHECK_FAILED stage=desktop_imports type=ModuleNotFoundError;"
                " previous app preserved."
            ),
        ),
        pytest.raises(PreviewError, match="stage=desktop_imports") as exc,
    ):
        preflight()
    assert "API_TOKEN" not in str(exc.value)


def test_committed_source_preserves_dirty_checkout_and_packages_head(
    tmp_path: Path,
) -> None:
    root = tmp_path / "local-april"
    root.mkdir()
    file = root / "voice.py"
    file.write_text("committed = True\n", encoding="utf-8")
    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/usr/bin/git", "-C", str(root), *args],
            check=True, capture_output=True, text=True,
        )
    git("init", "-q")
    git("add", "voice.py")
    git("-c", "user.name=April Test",
        "-c", "user.email=april@example.invalid", "commit", "-qm", "base")
    file.write_text("uncommitted = True\n", encoding="utf-8")
    status_before = git("status", "--porcelain").stdout
    staging = tmp_path / "temporary"
    staging.mkdir()
    with committed_source(staging, repo=root) as (snapshot, commit):
        assert (snapshot / "voice.py").read_text(encoding="utf-8") == (
            "committed = True\n"
        )
        assert commit == git("rev-parse", "HEAD").stdout.strip()
        assert file.read_text(encoding="utf-8") == "uncommitted = True\n"
    assert not (staging / "checkout").exists()
    assert git("status", "--porcelain").stdout == status_before
    assert file.read_text(encoding="utf-8") == "uncommitted = True\n"


def test_voice_doctor_probes_installed_runtime_without_microphone(
    tmp_path: Path,
) -> None:
    runtime = (
        tmp_path / "Applications" / "APRIL.app"
        / "Contents" / "Resources" / "runtime" / "bin" / "python"
    )
    runtime.parent.mkdir(parents=True)
    runtime.write_text("private fake python executable", encoding="utf-8")
    runtime.chmod(0o755)
    answers = [
        SimpleNamespace(returncode=0, stdout="", stderr=""),
        SimpleNamespace(returncode=0, stdout="", stderr=""),
        SimpleNamespace(returncode=1, stdout="ModuleNotFoundError\n", stderr="private data"),
        SimpleNamespace(returncode=-11, stdout="", stderr="private data"),
        SimpleNamespace(returncode=0, stdout='{}\n', stderr=""),
    ]
    with (
        patch("scripts.macos_preview.doctor"),
        patch("scripts.macos_preview.Path.home", return_value=tmp_path),
        patch("scripts.macos_preview.subprocess.run", side_effect=answers) as run,
        patch("builtins.print") as output,
    ):
        result = voice_doctor()
    assert result["Foundation"] == "available"
    assert result["Speech"] == "ModuleNotFoundError"
    assert result["AVFoundation"] == "native_import_crashed"
    assert run.call_count == 5
    assert all(call.args[0][1] == "-I" for call in run.call_args_list)
    assert all("private data" not in str(call) for call in output.call_args_list)
    assert any("APRIL_QUIET_WAKE_BINDINGS unavailable" in str(call)
               for call in output.call_args_list)


def test_live_route_diagnostics_read_only_safe_installed_app_fields(
    tmp_path: Path,
) -> None:
    path = tmp_path / "Library" / "Logs" / "APRIL" / "live.log"
    path.parent.mkdir(parents=True, mode=0o700)
    path.write_text(
        '{"event":"wake.route","state":"selected",'
        '"input_route":"built_in","output_route":"built_in"}\n',
        encoding="utf-8",
    )
    path.chmod(0o600)
    with patch("scripts.macos_preview.Path.home", return_value=tmp_path):
        assert _latest_app_event("wake.route") == {
            "event": "wake.route", "state": "selected",
            "input_route": "built_in", "output_route": "built_in",
        }
        assert _latest_app_event("wake.detected") is None


def test_voice_doctor_does_not_touch_missing_installed_app(tmp_path: Path) -> None:
    with (
        patch("scripts.macos_preview.doctor"),
        patch("scripts.macos_preview.Path.home", return_value=tmp_path),
        pytest.raises(PreviewError, match="Installed APRIL Python"),
    ):
        voice_doctor()


def test_source_filter_excludes_generated_data_and_credentials(tmp_path: Path) -> None:
    for value in ("apps/helper.py", "README.md", "configs/april.yaml"):
        target = tmp_path / value
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("safe", encoding="utf-8")
        assert eligible_file(tmp_path, value) == Path(value)
    for value in (
        ".env",
        "apps/.env.local",
        "apps/cloud_web/app.js",
        "services/cloud/server.py",
        "models/secret.gguf",
        "data/april.db",
        ".git/config",
        "../outside",
        "dist/APRIL.app",
    ):
        assert eligible_file(tmp_path, value) is None


def test_source_filter_rejects_links(tmp_path: Path) -> None:
    original = tmp_path / "apps" / "real.py"
    original.parent.mkdir()
    original.write_text("safe")
    (original.parent / "linked.py").symlink_to(original)
    with pytest.raises(PreviewError):
        eligible_file(tmp_path, "apps/linked.py")
    hardlink = original.parent / "hard.py"
    os.link(original, hardlink)
    with pytest.raises(PreviewError):
        eligible_file(tmp_path, "apps/hard.py")


def test_python_venv_interpreters_become_regular_files_for_app_signature(
    tmp_path: Path,
) -> None:
    runtime = tmp_path / "runtime"
    source = tmp_path / "python3.11"
    (runtime / "bin").mkdir(parents=True)
    source.write_text("python executable fixture", encoding="utf-8")
    source.chmod(0o755)
    for name in ("python", "python3", "python3.11"):
        (runtime / "bin" / name).symlink_to(source)
    make_python_interpreter_signable(runtime)
    for name in ("python", "python3", "python3.11"):
        path = runtime / "bin" / name
        assert not path.is_symlink()
        assert path.read_text(encoding="utf-8") == "python executable fixture"
        assert os.access(path, os.X_OK)


def test_git_selection_includes_only_tracked_source(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name in ("pyproject.toml", "constraints-dev.txt", "uv.lock", "README.md", "apps/demo.py"):
        target = tmp_path / name
        target.parent.mkdir(exist_ok=True)
        target.write_text("test")
    (tmp_path / ".env").write_text("SECRET=not-for-bundling")
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "add",
            "pyproject.toml",
            "constraints-dev.txt",
            "uv.lock",
            "README.md",
            "apps/demo.py",
        ],
        check=True,
    )
    result = {str(path) for path in source_files(tmp_path)}
    assert "apps/demo.py" in result
    assert ".env" not in result
    assert len(result) == 5


def test_app_install_refuses_unrecognised_destination(tmp_path: Path) -> None:
    source = fake_app(tmp_path / "source")
    other = fake_app(tmp_path / "Applications" / "APRIL.app", "other.vendor.app")
    with pytest.raises(PreviewError, match="Another application"):
        install_app(source, other, tmp_path / "backups")
    assert (other / "Contents/marker").read_text() == "version"


def test_app_install_uses_backup_without_touching_user_data(tmp_path: Path) -> None:
    source = fake_app(tmp_path / "new", marker="new")
    target = fake_app(tmp_path / "Applications" / "APRIL.app", marker="old")
    user_data = tmp_path / "Application Support" / "APRIL" / "memory.sqlite3"
    user_data.parent.mkdir(parents=True)
    user_data.write_text("kept")
    backup = install_app(source, target, tmp_path / "backups")
    assert backup is not None
    assert (target / "Contents/marker").read_text() == "new"
    assert (backup / "Contents/marker").read_text() == "old"
    assert user_data.read_text() == "kept"


def test_app_install_refuses_symlink_destination(tmp_path: Path) -> None:
    source = fake_app(tmp_path / "source")
    target = tmp_path / "Applications" / "APRIL.app"
    target.parent.mkdir()
    target.symlink_to(source, target_is_directory=True)
    with pytest.raises(PreviewError, match="symlink"):
        install_app(source, target, tmp_path / "backups")


def test_first_run_generates_tokens_without_overwriting_settings(tmp_path: Path) -> None:
    source = tmp_path / "source"
    for name in ("configs", "agents"):
        path = source / name
        path.mkdir(parents=True)
        (path / "sample.txt").write_text("stock")
    state = tmp_path / "Library" / "APRIL"
    assert bootstrap(source, state) == state
    env = state / ".env"
    initial = env.read_text()
    assert "APRIL_API_TOKEN=" in initial
    assert "APRIL_RUNTIME_TOKEN=" in initial
    assert "APRIL_RUNTIME_BACKEND=hosted" in initial
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    (state / "configs/sample.txt").write_text("custom")
    bootstrap(source, state)
    assert (state / "configs/sample.txt").read_text() == "custom"
    assert env.read_text() == initial



def test_native_app_overrides_legacy_backend_without_touching_user_profile(
    tmp_path: Path,
) -> None:
    from april_common.settings import load_settings

    # An existing installation can still contain the pre-migration llama.cpp
    # config and .env. The native app must never edit those owner-controlled
    # files, nor use the old local-model backend.
    source = Path(__file__).resolve().parents[1]
    state = bootstrap(source, tmp_path / "existing-april-profile")
    env_file = state / ".env"
    previous_env = env_file.read_text(encoding="utf-8").replace(
        "APRIL_RUNTIME_BACKEND=hosted",
        "APRIL_RUNTIME_BACKEND=llama_cpp",
    )
    env_file.write_text(previous_env, encoding="utf-8")
    yaml_path = state / "configs" / "april.yaml"
    previous_yaml = yaml_path.read_text(encoding="utf-8").replace(
        "backend: hosted",
        "backend: llama_cpp",
    )
    yaml_path.write_text(previous_yaml, encoding="utf-8")

    inherited = {
        "HOME": str(tmp_path),
        "APRIL_RUNTIME_BACKEND": "fake",
        "APRIL_HOME": "/unrelated-april-checkout",
        "APRIL_ENV": "production",
    }
    env = native_desktop_environment(state, inherited)
    assert env["APRIL_HOME"] == str(state)
    assert env["APRIL_ENV"] == "development"
    assert env["APRIL_RUNTIME_BACKEND"] == "hosted"
    assert env["APRIL_RUNTIME_PREFIX_PREWARM"] == "false"
    assert env["APRIL_WAKE_HELPER"].endswith(
        "/dist/Helpers/APRILWakeHelper.app/Contents/MacOS/APRILWakeHelper"
    )
    assert "APRIL_API_TOKEN" not in env
    with patch.dict(os.environ, env, clear=True):
        effective = load_settings(root=state)
    assert effective.runtime.backend == "hosted"
    assert env_file.read_text(encoding="utf-8") == previous_env
    assert yaml_path.read_text(encoding="utf-8") == previous_yaml


@pytest.mark.parametrize("screen", ["brain.setup", "brain.run-needs-decision"])
def test_verify_profile_uses_separate_home_log_and_fixed_screen(
    tmp_path: Path, screen: str
) -> None:
    state = tmp_path / "APRIL-verify"
    bootstrap(Path(__file__).resolve().parents[1], state)
    captured: dict[str, str | None] = {}

    def capture_native_start() -> None:
        captured["home"] = os.environ.get("APRIL_HOME")
        captured["env"] = os.environ.get("APRIL_ENV")
        captured["profile"] = os.environ.get("APRIL_PROFILE")
        captured["log"] = os.environ.get("APRIL_LOG_PATH")
        captured["screen"] = os.environ.get("APRIL_VERIFY_OPEN_SCREEN")

    with (
        patch.dict(
            os.environ,
            {"APRIL_HOME": str(state), "HOME": os.environ["HOME"]},
            clear=True,
        ),
        patch("apps.macos_preview.launch.bootstrap", return_value=state),
        patch("apps.macos_preview.launch.owner_application_lock", return_value=nullcontext()),
        patch("apps.desktop.native_app.launch_native", side_effect=capture_native_start),
        patch("apps.macos_preview.launch.start_terminal_log_window") as logs,
        patch("apps.desktop.diagnostics.event"),
        patch("sys.argv", ["APRIL", "--profile", "verify", "--open", screen]),
    ):
        main()

    assert captured == {
        "home": str(state),
        "env": "development",
        "profile": "verify",
        "log": str(Path.home() / "Library" / "Logs" / "APRIL-verify" / "live.log"),
        "screen": screen,
    }
    logs.assert_not_called()



def test_installed_launcher_uses_native_hosted_profile(tmp_path: Path) -> None:
    state = tmp_path / "existing-april-profile"
    seen: dict[str, str | None] = {}

    def capture_native_start() -> None:
        seen["backend"] = os.environ.get("APRIL_RUNTIME_BACKEND")
        seen["home"] = os.environ.get("APRIL_HOME")
        seen["developer"] = os.environ.get("APRIL_DEVELOPER_ENABLED")

    with (
        patch("apps.macos_preview.launch.bootstrap", return_value=state),
        patch("apps.macos_preview.launch.owner_application_lock", return_value=nullcontext()),
        patch("apps.desktop.native_app.launch_native", side_effect=capture_native_start),
        patch("apps.macos_preview.launch.start_terminal_log_window") as logs,
        patch("sys.argv", ["APRIL"]),
        patch.dict(
            os.environ,
            {"APRIL_RUNTIME_BACKEND": "llama_cpp", "APRIL_HOME": "/other-profile"},
        ),
    ):
        main()

    assert seen == {
        "backend": "hosted",
        "home": str(state),
        "developer": "1",
    }
    logs.assert_called_once_with()



def test_voice_wake_login_launch_starts_hidden(tmp_path: Path) -> None:
    state = tmp_path / "april-profile"
    with (
        patch("apps.macos_preview.launch.bootstrap", return_value=state),
        patch("apps.macos_preview.launch.owner_application_lock", return_value=nullcontext()),
        patch("apps.desktop.native_app.launch_native") as native,
        patch("apps.macos_preview.launch.start_terminal_log_window") as logs,
        patch("sys.argv", ["APRIL", "--background"]),
    ):
        main()
    native.assert_called_once_with(start_hidden=True)
    logs.assert_not_called()


def test_native_launcher_tolerates_macos_process_serial_number(tmp_path: Path) -> None:
    state = tmp_path / "april-profile"
    with (
        patch("apps.macos_preview.launch.bootstrap", return_value=state),
        patch("apps.macos_preview.launch.owner_application_lock", return_value=nullcontext()),
        patch("apps.desktop.native_app.launch_native") as native,
        patch("apps.macos_preview.launch.start_terminal_log_window") as logs,
        patch("sys.argv", ["APRIL", "-psn_0_1234567"]),
    ):
        main()
    native.assert_called_once_with()
    logs.assert_called_once_with()


def test_native_launcher_rejects_unknown_arguments(tmp_path: Path) -> None:
    with (
        patch("sys.argv", ["APRIL", "--bad-option"]),
        pytest.raises(SystemExit, match="Unknown APRIL launch option"),
    ):
        main()


def test_first_run_refuses_symlinked_home(tmp_path: Path) -> None:
    source = tmp_path / "source"
    target = tmp_path / "real"
    target.mkdir()
    (tmp_path / "home").symlink_to(target, target_is_directory=True)
    with pytest.raises(RuntimeError, match="symlink"):
        bootstrap(source, tmp_path / "home")


def test_owned_application_validation(tmp_path: Path) -> None:
    path = fake_app(tmp_path / "APRIL.app")
    verify_owned_app(path)
    assert (
        plistlib.load((path / "Contents/Info.plist").open("rb"))["CFBundleIdentifier"] == IDENTIFIER
    )
    with (
        patch("scripts.macos_preview.platform.system", return_value="Darwin"),
        patch("scripts.macos_preview.sys.version_info", (3, 9)),
        pytest.raises(PreviewError),
    ):
        doctor()


def test_app_lock_blocks_parallel_updates(tmp_path: Path) -> None:
    home = tmp_path / "state"
    with (
        owner_application_lock(home),
        pytest.raises(RuntimeError, match="already running"),
        owner_application_lock(home),
    ):
        pass
    with owner_application_lock(home):
        assert stat.S_IMODE((home / "application.lock").stat().st_mode) == 0o600
