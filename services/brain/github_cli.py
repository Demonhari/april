"""Bounded, token-free GitHub CLI access through the owner's gh login."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

from services.brain.github_safety import _BLOCKED_COMMIT_PARTS

_REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_SAFE_EXECUTABLE = re.compile(r"^[A-Za-z0-9_./+-]+$")
_SAFE_REF = re.compile(r"^[A-Za-z0-9_./-]{1,200}$")
_SAFE_PATH = re.compile(r"^[A-Za-z0-9_./@+-]{1,500}$")
MAX_OUTPUT = 2_000_000


class GhError(RuntimeError):
    """Fixed-code GitHub CLI error."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class GhClient:
    def __init__(
        self,
        executable: Path | None = None,
        process_runner: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
        *,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._base_env = dict(os.environ if environ is None else environ)
        candidate = executable or self.discover(self._base_env)
        if candidate is None:
            self.executable = None
        else:
            value = str(candidate)
            if not candidate.is_absolute() or not _SAFE_EXECUTABLE.fullmatch(value):
                raise GhError("path_denied")
            self.executable = candidate
        self._runner = process_runner

    @staticmethod
    def discover(environ: Mapping[str, str] | None = None) -> Path | None:
        for raw in ("/opt/homebrew/bin/gh", "/usr/local/bin/gh"):
            path = Path(raw)
            if path.is_file() and os.access(path, os.X_OK):
                return path
        found = shutil.which("gh", path=(environ or os.environ).get("PATH", ""))
        return Path(found) if found else None

    @property
    def available(self) -> bool:
        return self.executable is not None

    def _env(self) -> dict[str, str]:
        gh = self.executable
        path_dirs = [str(gh.parent)] if gh else []
        path_dirs.extend(["/usr/bin", self._base_env.get("PATH", "")])
        result = {
            "HOME": self._base_env.get("HOME", str(Path.home())),
            "PATH": os.pathsep.join(item for item in path_dirs if item),
            "LANG": self._base_env.get("LANG", "en_US.UTF-8"),
            "GH_PROMPT_DISABLED": "1",
            "GH_NO_UPDATE_NOTIFIER": "1",
            "NO_COLOR": "1",
            "GH_PAGER": "",
            "GIT_TERMINAL_PROMPT": "0",
        }
        for key in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"):
            result.pop(key, None)
        return result

    def _call(self, args: Sequence[str], *, timeout: float = 20) -> bytes:
        if self.executable is None:
            raise GhError("gh_missing")
        argv = [str(self.executable), *args]
        try:
            result = self._runner(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                timeout=timeout,
                check=False,
                env=self._env(),
            )
        except subprocess.TimeoutExpired as exc:
            raise GhError("gh_timeout") from exc
        except OSError as exc:
            raise GhError("gh_missing") from exc
        output = result.stdout or b""
        if isinstance(output, str):
            output = output.encode("utf-8", "replace")
        if len(output) > MAX_OUTPUT:
            raise GhError("gh_output_too_large")
        if result.returncode:
            stderr = result.stderr or b""
            if isinstance(stderr, bytes):
                diagnostic = stderr[:8192].decode("utf-8", "replace").casefold()
            else:
                diagnostic = str(stderr)[:8192].casefold()
            if any(
                phrase in diagnostic
                for phrase in (
                    "not logged in",
                    "please run gh auth login",
                    "authentication required",
                    "http 401",
                )
            ):
                raise GhError("gh_not_logged_in")
            if any(
                phrase in diagnostic
                for phrase in (
                    "could not resolve host",
                    "connection refused",
                    "connection reset",
                    "failed to connect",
                    "network is unreachable",
                    "tls handshake timeout",
                    "no route to host",
                )
            ):
                raise GhError("gh_unreachable")
            raise GhError("gh_failed")
        return output

    def _json(self, args: Sequence[str], *, timeout: float = 20) -> Any:
        try:
            return json.loads(self._call(args, timeout=timeout).decode("utf-8"))
        except (ValueError, UnicodeError) as exc:
            raise GhError("gh_failed") from exc

    def _json_pages(self, args: Sequence[str], *, timeout: float = 60) -> list[Any]:
        payload = self._call(args, timeout=timeout).decode("utf-8")
        decoder = json.JSONDecoder()
        values: list[Any] = []
        offset = 0
        try:
            while offset < len(payload):
                while offset < len(payload) and payload[offset].isspace():
                    offset += 1
                if offset == len(payload):
                    break
                value, offset = decoder.raw_decode(payload, offset)
                values.append(value)
        except (ValueError, UnicodeError) as exc:
            raise GhError("gh_failed") from exc
        return values

    @staticmethod
    def _repo(repo: str) -> str:
        if not isinstance(repo, str) or not _REPO.fullmatch(repo):
            raise GhError("repo_not_found")
        return repo

    def status(self) -> dict[str, object]:
        try:
            login = self._call(["api", "user", "--jq", ".login"]).decode().strip()
        except GhError as exc:
            if exc.code == "gh_not_logged_in":
                return {
                    "logged_in": False,
                    "login": None,
                    "host": "github.com",
                    "error": "gh_not_logged_in",
                }
            raise
        if not re.fullmatch(r"[A-Za-z0-9-]{1,39}", login):
            raise GhError("gh_failed")
        return {"logged_in": True, "login": login, "host": "github.com"}

    def list_repos(self) -> list[dict[str, Any]]:
        projection = (
            "map({full_name, owner: .owner.login, name, private, fork, archived, "
            'default_branch, pushed_at, html_url, description: (.description // "" | .[:300]), '
            "language})"
        )
        pages = self._json_pages(
            [
                "api",
                "--paginate",
                "user/repos?per_page=100&affiliation=owner,collaborator,organization_member&sort=pushed",
                "--jq",
                projection,
            ],
            timeout=60,
        )
        rows: list[Any] = []
        for page in pages:
            if not isinstance(page, list):
                raise GhError("gh_failed")
            rows.extend(page[: max(0, 2000 - len(rows))])
            if len(rows) >= 2000:
                break
        clean = [
            row for row in rows if isinstance(row, dict) and isinstance(row.get("full_name"), str)
        ]
        return clean[:2000]

    def readme(self, repo: str) -> str:
        repo = self._repo(repo)
        value = self._call(
            ["api", "-H", "Accept: application/vnd.github.raw", f"repos/{repo}/readme"], timeout=60
        )
        return value[:64_000].decode("utf-8", "replace")

    def tree(self, repo: str, ref: str) -> list[str]:
        repo = self._repo(repo)
        if (
            not isinstance(ref, str)
            or not _SAFE_REF.fullmatch(ref)
            or ref.startswith("-")
            or ".." in ref.split("/")
        ):
            raise GhError("path_denied")
        rows = self._json(
            [
                "api",
                f"repos/{repo}/git/trees/{quote(ref, safe='')}?recursive=1",
                "--jq",
                '.tree | map(select(.type == "blob") | .path) | .[:2001]',
            ],
            timeout=60,
        )
        if not isinstance(rows, list) or len(rows) > 2000:
            raise GhError("gh_output_too_large")
        return [path for path in rows if isinstance(path, str)][:2000]

    def file(self, repo: str, path: str, ref: str) -> str:
        repo = self._repo(repo)
        if (
            not self._valid_file_path(path)
            or not isinstance(ref, str)
            or not _SAFE_REF.fullmatch(ref)
        ):
            raise GhError("path_denied")
        value = self._call(
            [
                "api",
                "-H",
                "Accept: application/vnd.github.raw",
                f"repos/{repo}/contents/{quote(path, safe='/')}?ref={quote(ref, safe='')}",
            ],
            timeout=60,
        )
        if len(value) > 64_000:
            raise GhError("gh_output_too_large")
        return value.decode("utf-8", "replace")

    @staticmethod
    def _valid_file_path(path: str) -> bool:
        if (
            not isinstance(path, str)
            or not path
            or len(path) > 500
            or path.startswith("/")
            or "\\" in path
            or not _SAFE_PATH.fullmatch(path)
        ):
            return False
        parts = path.split("/")
        if any(
            part in {"", ".", ".."}
            or part.casefold() in _BLOCKED_COMMIT_PARTS
            or part.casefold().startswith(".env")
            or part.casefold().startswith("id_rsa")
            for part in parts
        ):
            return False
        name = parts[-1].casefold()
        return Path(name).suffix not in {
            ".pem",
            ".key",
            ".p12",
            ".pfx",
            ".jks",
            ".keystore",
        }

    def commits(self, repo: str, n: int = 10) -> list[dict[str, Any]]:
        repo = self._repo(repo)
        n = _bounded_count(n)
        return self._json(
            [
                "api",
                f"repos/{repo}/commits?per_page={n}",
                "--jq",
                f"map({{sha: .sha[:8], message: .commit.message[:300], "
                f"date: .commit.author.date}}) | .[:{n}]",
            ],
            timeout=60,
        )

    def prs(self, repo: str, n: int = 10) -> list[dict[str, Any]]:
        repo = self._repo(repo)
        n = _bounded_count(n)
        return self._json(
            [
                "pr",
                "list",
                "-R",
                repo,
                "--limit",
                str(n),
                "--json",
                "number,title,state,updatedAt,url",
            ],
            timeout=60,
        )

    def issues(self, repo: str, n: int = 10) -> list[dict[str, Any]]:
        repo = self._repo(repo)
        n = _bounded_count(n)
        return self._json(
            [
                "issue",
                "list",
                "-R",
                repo,
                "--limit",
                str(n),
                "--json",
                "number,title,state,updatedAt,url",
            ],
            timeout=60,
        )

    def search_code(self, query: str, owner: str) -> list[dict[str, Any]]:
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            raise GhError("path_denied")
        if not isinstance(owner, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", owner):
            raise GhError("path_denied")
        return self._json(
            [
                "search",
                "code",
                "--owner",
                owner,
                "--limit",
                "20",
                "--json",
                "repository,path,textMatches",
                "--",
                query,
            ],
            timeout=60,
        )

    def clone(self, repo: str, dest: Path) -> Path:
        repo = self._repo(repo)
        if not dest.is_absolute() or dest.exists() or not _SAFE_EXECUTABLE.fullmatch(str(dest)):
            raise GhError("path_denied")
        try:
            self._call(["repo", "clone", repo, str(dest), "--", "--filter=blob:none"], timeout=600)
        except GhError:
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            raise
        return dest


def _bounded_count(value: int) -> int:
    if type(value) is not int or not 1 <= value <= 20:
        raise GhError("path_denied")
    return value
