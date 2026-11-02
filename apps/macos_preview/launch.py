"""Launch the existing APRIL Desktop from an owner-installed personal Mac bundle."""

from __future__ import annotations

import os
import secrets
import shutil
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


def main() -> None:
    home = bootstrap()
    # Host APRIL_* overrides belong to other checkouts or cloud profiles, not this app.
    env = {name: value for name, value in os.environ.items() if not name.startswith("APRIL_")}
    env["APRIL_HOME"] = str(home)
    env["APRIL_ENV"] = "development"
    env["APRIL_DEVELOPER_ENABLED"] = "1"
    # Local modules use the app-owned APRIL_HOME and the installed runtime.
    # There is no Uvicorn listener, desktop URL or separate model server.
    os.environ.clear()
    os.environ.update(env)
    from apps.desktop.native_app import launch_native

    with owner_application_lock(home):
        launch_native()


if __name__ == "__main__":
    main()
