"""Owner-private GitHub catalog and local checkout lookup."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from april_common.diagnostics import event
from services.brain.github_cli import GhClient, GhError

DEFAULT_SETTINGS: dict[str, object] = {
    "enabled": False,
    "include_forks": True,
    "include_archived": True,
    "excluded": [],
    "repo_folders": ["~/Documents/my_git"],
}
_SKIP_DIRS = frozenset({"node_modules", ".venv", "dist", "build"})
_FULL_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


class GitHubCatalogError(RuntimeError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class GitHubCatalog:
    def __init__(
        self,
        home: Path,
        *,
        client: GhClient | None = None,
        project_rows: Callable[[], list[Mapping[str, Any]]] | None = None,
        process_runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        user_home: Path | None = None,
    ) -> None:
        self.home = home
        self.user_home = user_home or _profile_user_home(home)
        self.root = home / "data" / "brain" / "github"
        self.settings_path = self.root / "settings.json"
        self.cache_path = self.root / "catalog.json"
        self.client = client or GhClient()
        self._project_rows = project_rows or (lambda: [])
        self._runner = process_runner
        self._lock = threading.Lock()
        self._settings_lock = threading.RLock()
        self._status_lock = threading.Lock()
        self._status_cache: dict[str, object] | None = None
        self._status_cached_at = 0.0
        self._timer: threading.Timer | None = None
        self._closed = False
        self.sync_state = "idle"
        self._mkdir()
        if not self.settings_path.exists():
            self._atomic(self.settings_path, DEFAULT_SETTINGS)

    def _mkdir(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)

    @staticmethod
    def _atomic(path: Path, value: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path.parent, 0o700)
        temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with os.fdopen(
                os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb"
            ) as stream:
                stream.write(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
            os.chmod(path, 0o600)
        finally:
            temp.unlink(missing_ok=True)

    def settings(self) -> dict[str, object]:
        with self._settings_lock:
            try:
                info = self.settings_path.stat(follow_symlinks=False)
                if (
                    self.settings_path.is_symlink()
                    or not self.settings_path.is_file()
                    or info.st_mode & 0o077
                ):
                    return validate_settings(None)
                raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeError, GitHubCatalogError):
                raw = None
            try:
                return validate_settings(raw)
            except GitHubCatalogError:
                return validate_settings(None)

    def configure(self, **changes: object) -> dict[str, object]:
        current = self.settings()
        was_enabled = current["enabled"] is True
        current.update(changes)
        valid = validate_settings(current)
        if valid["enabled"] is not True:
            valid["enabled"] = False
        self._atomic(self.settings_path, valid)
        if valid["enabled"] is True and not was_enabled:
            self.start_sync_loop()
        elif valid["enabled"] is not True:
            self.stop_sync_loop()
        return valid

    def cached(self) -> dict[str, object]:
        try:
            info = self.cache_path.stat(follow_symlinks=False)
            if (
                self.cache_path.is_symlink()
                or not self.cache_path.is_file()
                or info.st_mode & 0o077
            ):
                return {"repos": [], "synced_at": None}
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return {"repos": [], "synced_at": None}
        if not isinstance(raw, dict) or not isinstance(raw.get("repos"), list):
            return {"repos": [], "synced_at": None}
        return raw

    def status(self, *, refresh: bool = False) -> dict[str, object]:
        """Return a thread-safe, one-minute cache of the bounded gh identity check."""
        with self._status_lock:
            now = time.monotonic()
            if not refresh and self._status_cache is not None and now - self._status_cached_at < 60:
                return dict(self._status_cache)
            try:
                status = self.client.status()
            except GhError as exc:
                if exc.code in {"gh_timeout", "gh_unreachable"}:
                    status = {
                        "logged_in": False,
                        "login": None,
                        "host": "github.com",
                        "error": "gh_unreachable",
                    }
                else:
                    status = {
                        "logged_in": False,
                        "login": None,
                        "host": "github.com",
                        "error": exc.code,
                    }
            self._status_cache = dict(status)
            self._status_cached_at = now
            return dict(status)

    def rows(self, *, include_hidden: bool = False) -> list[dict[str, Any]]:
        settings = self.settings()
        cached_rows = self.cached().get("repos", [])
        if not isinstance(cached_rows, list):
            return []
        repos = [row for row in cached_rows if isinstance(row, dict)]
        excluded = settings.get("excluded")
        excluded_names = excluded if isinstance(excluded, list) else []
        include_forks = settings.get("include_forks") is True
        include_archived = settings.get("include_archived") is True
        return [
            row
            for row in repos
            if (include_hidden or row.get("full_name") not in excluded_names)
            and (include_forks or row.get("fork") is not True)
            and (include_archived or row.get("archived") is not True)
        ]

    def sync(self) -> dict[str, object]:
        started = time.monotonic()
        if not self.settings()["enabled"]:
            raise GitHubCatalogError("github_disabled")
        if not self._lock.acquire(blocking=False):
            cached_rows = self.cached().get("repos", [])
            count = len(cached_rows) if isinstance(cached_rows, list) else 0
            return {"state": "running", "count": count}
        self.sync_state = "running"
        try:
            if self.status().get("logged_in") is not True:
                status = self.status()
                raise GhError(str(status.get("error") or "gh_not_logged_in"))
            repos = self.client.list_repos()
            if len(repos) > 2000:
                raise GhError("gh_output_too_large")
            stamp = datetime.now(UTC).isoformat(timespec="seconds")
            self._atomic(self.cache_path, {"repos": repos, "synced_at": stamp})
            self.sync_state = "success"
            event(
                "github.sync",
                state="success",
                count=len(repos),
                ms=max(0, min(600_000, int((time.monotonic() - started) * 1000))),
            )
            return {"state": "success", "count": len(repos), "synced_at": stamp}
        except GhError as exc:
            self.sync_state = "failed"
            event(
                "github.sync",
                state="failed",
                reason=exc.code,
                count=0,
                ms=max(0, min(600_000, int((time.monotonic() - started) * 1000))),
            )
            raise GitHubCatalogError(exc.code) from None
        except Exception:
            self.sync_state = "failed"
            event(
                "github.sync",
                state="failed",
                reason="github_check_failed",
                count=0,
                ms=max(0, min(600_000, int((time.monotonic() - started) * 1000))),
            )
            raise GitHubCatalogError("github_failed") from None
        finally:
            self._lock.release()
            if self.settings()["enabled"] and not self._closed:
                self._schedule()

    def start_sync_loop(self) -> None:
        self._closed = False
        if self.settings()["enabled"]:
            # Start immediately on a worker; app startup never waits for gh.
            threading.Thread(target=self._background_sync, daemon=True).start()

    def _background_sync(self) -> None:
        try:
            self.sync()
        except GitHubCatalogError:
            self._schedule()

    def _schedule(self) -> None:
        with self._settings_lock:
            if self._closed or not self.settings()["enabled"]:
                return
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(6 * 60 * 60, self._background_sync)
            self._timer.daemon = True
            self._timer.start()

    def stop_sync_loop(self) -> None:
        self._closed = True
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def resolve_repos(self, text: str) -> list[dict[str, Any]]:
        if not isinstance(text, str):
            return []
        folded = text.casefold()
        rows = self.rows()
        projects = list(self._project_rows())
        exact_full_names = [
            row for row in rows if _whole_word(folded, str(row.get("full_name", "")).casefold())
        ]
        if exact_full_names:
            return exact_full_names
        matched: list[dict[str, Any]] = []
        for row in rows:
            full = str(row.get("full_name", ""))
            name = str(row.get("name") or full.split("/", 1)[-1])
            variants = {
                full.casefold(),
                name.casefold(),
                name.replace("-", " ").replace("_", " ").casefold(),
            }
            if any(_whole_word(folded, variant) for variant in variants if variant):
                matched.append(row)
                continue
            for project in projects:
                source = project.get("source")
                source_name = source.get("full_name") if isinstance(source, Mapping) else None
                if (
                    isinstance(source, Mapping)
                    and isinstance(source_name, str)
                    and source_name.casefold() == full.casefold()
                    and any(
                        _whole_word(folded, str(value).casefold())
                        for value in (project.get("name"), project.get("id"))
                        if isinstance(value, str)
                    )
                ):
                    matched.append(row)
                    break
        return matched

    def local_checkout(self, full_name: str) -> Path | None:
        return self.local_checkouts({full_name}).get(full_name.casefold())

    def local_checkouts(self, full_names: set[str]) -> dict[str, Path]:
        targets = {name.casefold() for name in full_names if _FULL_NAME.fullmatch(name)}
        found: dict[str, Path] = {}
        if not targets:
            return found
        settings = self.settings()
        deadline = time.monotonic() + 5
        visited = 0
        roots = settings.get("repo_folders")
        for raw_root in roots if isinstance(roots, list) else []:
            root = Path(str(raw_root)).expanduser()
            if root.is_symlink() or not root.is_dir():
                continue
            stack = [(root, 0)]
            while stack and visited < 500 and time.monotonic() < deadline:
                current, depth = stack.pop()
                visited += 1
                if current.name.startswith(".") and current != root:
                    continue
                if (current / ".git").exists():
                    origin = self._origin_full_name(current)
                    if origin in targets and origin not in found:
                        found[origin] = current.resolve(strict=True)
                    if targets <= set(found):
                        return found
                if depth >= 2:
                    continue
                try:
                    children = sorted(current.iterdir(), key=lambda item: item.name.casefold())
                except OSError:
                    continue
                stack.extend(
                    (child, depth + 1)
                    for child in reversed(children)
                    if child.is_dir()
                    and not child.is_symlink()
                    and not child.name.startswith(".")
                    and child.name not in _SKIP_DIRS
                )
        return found

    def _origin_matches(self, path: Path, full_name: str) -> bool:
        return self._origin_full_name(path) == full_name.casefold()

    def _origin_full_name(self, path: Path) -> str | None:
        try:
            result = self._runner(
                ["/usr/bin/git", "-C", str(path), "remote", "get-url", "origin"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                shell=False,
                timeout=2,
                check=False,
                text=True,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode:
            return None
        return _github_full_name(result.stdout.strip())

    def managed_checkout_dir(self, owner: str, repo: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", owner) or not re.fullmatch(
            r"[A-Za-z0-9_.-]{1,100}", repo
        ):
            raise GitHubCatalogError("path_denied")
        verify = os.environ.get("APRIL_PROFILE") == "verify"
        suffix = "APRIL-verify" if verify else "APRIL"
        root = self.user_home / "Library" / "Caches" / suffix / "repos"
        dest = root / owner / repo
        try:
            dest.resolve(strict=False).relative_to(root.resolve(strict=False))
        except ValueError:
            raise GitHubCatalogError("path_denied") from None
        return dest

    def materialize_checkout(self, row: Mapping[str, Any]) -> tuple[Path, str]:
        full_name = row.get("full_name")
        owner, sep, repo = full_name.partition("/") if isinstance(full_name, str) else ("", "", "")
        if not sep or not _FULL_NAME.fullmatch(str(full_name)):
            event("github.materialize", state="failed", reason="repo_not_found")
            raise GitHubCatalogError("repo_not_found")
        if row.get("archived") is True:
            event("github.materialize", state="failed", reason="repo_archived")
            raise GitHubCatalogError("repo_archived")
        local = self.local_checkout(str(full_name))
        if local:
            event("github.materialize", state="success", kind="local")
            return local, "local"
        destination = self.managed_checkout_dir(owner, repo)
        root = destination.parent.parent
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(root, 0o700)
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(destination.parent, 0o700)
        try:
            self.client.clone(str(full_name), destination)
        except GhError as exc:
            event(
                "github.materialize",
                state="failed",
                kind="managed",
                reason=exc.code,
            )
            raise GitHubCatalogError(exc.code) from None
        event("github.materialize", state="success", kind="managed")
        return destination.resolve(strict=True), "managed"


def validate_settings(raw: object) -> dict[str, object]:
    value = dict(DEFAULT_SETTINGS)
    if isinstance(raw, dict):
        value.update({key: raw[key] for key in value if key in raw})
    if (
        type(value["enabled"]) is not bool
        or type(value["include_forks"]) is not bool
        or type(value["include_archived"]) is not bool
    ):
        raise GitHubCatalogError("settings_invalid")
    excluded = value["excluded"]
    folders = value["repo_folders"]
    if (
        not isinstance(excluded, list)
        or len(excluded) > 2000
        or not all(isinstance(item, str) and _FULL_NAME.fullmatch(item) for item in excluded)
    ):
        raise GitHubCatalogError("settings_invalid")
    if (
        not isinstance(folders, list)
        or len(folders) > 20
        or not all(isinstance(item, str) and len(item) <= 4096 for item in folders)
    ):
        raise GitHubCatalogError("settings_invalid")
    value["excluded"] = sorted(set(excluded), key=str.casefold)
    value["repo_folders"] = list(folders)
    return value


def _whole_word(text: str, phrase: str) -> bool:
    import re

    return (
        re.search(r"(?<![\w])" + re.escape(phrase) + r"(?![\w])", text, flags=re.IGNORECASE)
        is not None
    )


def _github_full_name(url: str) -> str | None:
    value = url.removeprefix("git@").removeprefix("ssh://")
    if value.startswith("github.com:"):
        path = value.split(":", 1)[1]
    else:
        parsed = urlparse(url)
        if parsed.hostname not in {"github.com", "www.github.com"}:
            return None
        path = parsed.path.lstrip("/")
    if path.casefold().endswith(".git"):
        path = path[:-4]
    path = path.strip("/")
    return path.casefold() if _FULL_NAME.fullmatch(path) else None


def _profile_user_home(profile_home: Path) -> Path:
    """Keep synthetic test profiles' managed clones inside their temporary home."""
    resolved = profile_home.expanduser().resolve(strict=False)
    real_support = Path.home() / "Library" / "Application Support"
    if resolved.is_relative_to(real_support):
        return Path.home()
    return resolved
