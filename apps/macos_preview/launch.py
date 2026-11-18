"""Launch the existing APRIL Desktop from an owner-installed personal Mac bundle."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path

from apps.macos_preview.locking import owner_application_lock

USER_HOME = Path.home() / "Library" / "Application Support" / "APRIL" / "personal-preview"
APP_SOURCE = Path(__file__).resolve().parents[2]


def bootstrap(source: Path = APP_SOURCE, home: Path = USER_HOME) -> Path:
    """Create a private first-run profile; never overwrite existing user state."""
    if home.is_symlink():
        raise RuntimeError("APRIL user home must not be a symlink.")
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    if home.stat().st_uid != os.getuid():
        raise RuntimeError("APRIL user home must belong to the owner.")
    home.chmod(0o700)
    for name in ("configs", "agents"):
        dest = home / name
        if dest.is_symlink():
            raise RuntimeError("APRIL configuration directory must not be a symlink.")
        if not dest.exists():
            shutil.copytree(source / name, dest)
    env = home / ".env"
    if env.is_symlink():
        raise RuntimeError("APRIL environment must not be a symlink.")
    if not env.exists():
        fd = os.open(env, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("APRIL_API_TOKEN=" + secrets.token_urlsafe(42) + "\n")
            handle.write("APRIL_RUNTIME_TOKEN=" + secrets.token_urlsafe(42) + "\n")
            handle.write("APRIL_API_PORT=18765\n")
            handle.write("APRIL_RUNTIME_PORT=18766\n")
            handle.write("APRIL_RUNTIME_URL=http://127.0.0.1:18766\n")
            handle.write("APRIL_RUNTIME_BACKEND=hosted\n")
            handle.write("APRIL_RUNTIME_PREFIX_PREWARM=false\n")
            handle.flush()
            os.fsync(handle.fileno())
    return home


def native_desktop_environment(
    home: Path,
    inherited: Mapping[str, str] | None = None,
    *,
    verify_profile: bool = False,
    open_screen: str | None = None,
) -> dict[str, str]:
    """Choose the installed app profile without rewriting owner configuration.

    Old installed APRIL homes may have a local-model backend in .env or YAML.
    The desktop's process environment takes precedence over both, so the
    bundled native host always selects hosted inference. Other checkout
    APRIL_* variables are deliberately ignored.
    """
    source = os.environ if inherited is None else inherited
    env = {key: value for key, value in source.items() if not key.startswith("APRIL_")}
    helper_bundle = (
        APP_SOURCE.parents[1]
        if APP_SOURCE.name == "source" and APP_SOURCE.parent.name == "Resources"
        else APP_SOURCE / "dist"
    )
    env.update(
        {
            "APRIL_HOME": str(home),
            "APRIL_ENV": "development",
            "APRIL_DEVELOPER_ENABLED": "1",
            "APRIL_PERSONAL_MAC_DESKTOP": "1",
            "APRIL_WAKE_HELPER": str(
                helper_bundle
                / "Helpers"
                / "APRILWakeHelper.app"
                / "Contents"
                / "MacOS"
                / "APRILWakeHelper"
            ),
            "APRIL_RUNTIME_BACKEND": "hosted",
            "APRIL_RUNTIME_PREFIX_PREWARM": "false",
        }
    )
    if verify_profile:
        env["APRIL_PROFILE"] = "verify"
        env["APRIL_LOG_PATH"] = str(Path.home() / "Library" / "Logs" / "APRIL-verify" / "live.log")
        if source.get("APRIL_VERIFY_GITHUB") == "1":
            env["APRIL_VERIFY_GITHUB"] = "1"
            repo_root = source.get("APRIL_VERIFY_REPO_ROOT")
            if isinstance(repo_root, str) and Path(repo_root).is_absolute():
                env["APRIL_VERIFY_REPO_ROOT"] = repo_root
        if open_screen is not None:
            env["APRIL_VERIFY_OPEN_SCREEN"] = open_screen
    return env


_VERIFY_SCREENS = frozenset(
    {
        "brain.roles",
        "brain.workflows",
        "brain.test",
        "brain.projects",
        "brain.projects-edit",
        "brain.setup",
        "brain.run-needs-decision",
        "brain.usage",
        "connections",
        "voice",
        "chat",
    }
)


def start_terminal_log_window() -> None:
    """Import diagnostics only after selecting the correct profile paths."""
    from apps.desktop.live_log_terminal import start_terminal_log_window as start

    start()


def main() -> None:
    args = [arg for arg in sys.argv[1:] if not arg.startswith("-psn_")]
    profile_index = args.index("--profile") if "--profile" in args else -1
    verify_profile = profile_index >= 0 and args[profile_index + 1 : profile_index + 2] == [
        "verify"
    ]
    open_screen: str | None = None
    if verify_profile:
        remaining = list(args)
        remaining.remove("--profile")
        remaining.remove("verify")
        if "--open" in remaining:
            index = remaining.index("--open")
            if index + 1 >= len(remaining):
                raise SystemExit("--open requires an allowed screen.")
            open_screen = remaining[index + 1]
            del remaining[index : index + 2]
        editor_screen = bool(
            open_screen and re.fullmatch(r"brain\.editor:[A-Za-z0-9_-]{1,64}", open_screen)
        )
        screen_invalid = (
            open_screen is not None and open_screen not in _VERIFY_SCREENS and not editor_screen
        )
        if remaining or screen_invalid:
            raise SystemExit("Unknown APRIL verification option.")
    elif args not in ([], ["--background"]):
        # Verification navigation and profile flags are ignored unless the
        # explicit profile selector was supplied; ordinary unknown flags fail.
        raise SystemExit("Unknown APRIL launch option.")
    start_hidden = not verify_profile and args == ["--background"]
    home = (
        Path.home() / "Library" / "Application Support" / "APRIL-verify"
        if verify_profile
        else USER_HOME
    )
    home = bootstrap(home=home)
    env = native_desktop_environment(home, verify_profile=verify_profile, open_screen=open_screen)
    # Local modules use the app-owned APRIL_HOME and the installed runtime.
    # There is no Uvicorn listener, desktop URL or separate model server.
    os.environ.clear()
    os.environ.update(env)
    from apps.desktop.diagnostics import event

    event("app.launch", state="started")
    from apps.desktop.native_app import launch_native

    try:
        with owner_application_lock(home):
            event("app.start", state="started")
            if start_hidden:
                # A wake-at-login background launch must remain unobtrusive.
                launch_native(start_hidden=True)
            elif not verify_profile:
                # Open one dedicated live diagnostics window. The AppleScript
                # call runs off-thread and never holds up April's own WebView.
                start_terminal_log_window()
                launch_native()
            else:
                launch_native()
    except BaseException:
        event("app.failed", state="failed", reason="app_exception")
        raise
    else:
        event("app.stop", state="stopped")


if __name__ == "__main__":
    main()
