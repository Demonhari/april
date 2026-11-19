from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from services.brain.dev_runner import DevRunner
from services.brain.github_catalog import GitHubCatalog, GitHubCatalogError, _github_full_name
from services.brain.github_cli import GhClient, GhError
from services.brain.github_context import DISABLED_NOTICE, GitHubContext
from services.brain.graph import default_workflows, github_workflows, validate_workflow
from services.brain.router import route_turn


def test_gh_missing_and_fixed_error_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(GhClient, "discover", staticmethod(lambda _env=None: None))
    client = GhClient(environ={"HOME": "/tmp", "GH_TOKEN": "secret"})
    assert not client.available
    with pytest.raises(GhError, match="gh_missing"):
        client.status()


def test_gh_stub_status_strips_tokens_and_never_requests_auth_token(tmp_path: Path) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def runner(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, b"hari\n")

    client = GhClient(
        tmp_path / "gh",
        runner,
        environ={
            "HOME": "/tmp/isolate",
            "PATH": "/bin",
            "GH_TOKEN": "secret",
            "GITHUB_TOKEN": "secret",
            "GH_ENTERPRISE_TOKEN": "secret",
        },
    )
    assert client.status()["logged_in"] is True
    argv, kwargs = calls[0]
    assert argv[1:] == ["api", "user", "--jq", ".login"]
    assert kwargs["shell"] is False
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert not {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"} & set(kwargs["env"])
    assert all("auth" not in value for value in argv)


def test_gh_executable_stub_records_safe_argv(tmp_path: Path) -> None:
    executable = tmp_path / "gh-stub"
    captured = tmp_path / "argv.json"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import json,sys\n"
        f"open({str(captured)!r}, 'w', encoding='utf-8').write(json.dumps(sys.argv[1:]))\n"
        "print('hari')\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    client = GhClient(executable, environ={"HOME": str(tmp_path), "PATH": "/usr/bin"})
    assert client.status()["logged_in"] is True
    assert json.loads(captured.read_text(encoding="utf-8")) == ["api", "user", "--jq", ".login"]


def test_gh_logout_pagination_and_repository_cap(tmp_path: Path) -> None:
    def logged_out(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(argv, 1, b"", b"please run gh auth login")

    client = GhClient(tmp_path / "gh", logged_out, environ={"HOME": str(tmp_path)})
    assert client.status()["logged_in"] is False

    observed: list[tuple[list[str], dict[str, Any]]] = []

    def paged(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        observed.append((argv, kwargs))
        page_one = [_row(f"owner/repo-{index}") for index in range(100)]
        page_two = [_row(f"owner/repo-{index}") for index in range(100, 2100)]
        return subprocess.CompletedProcess(
            argv, 0, (json.dumps(page_one) + "\n" + json.dumps(page_two)).encode(), b""
        )

    client = GhClient(tmp_path / "gh", paged, environ={"HOME": str(tmp_path)})
    rows = client.list_repos()
    assert len(rows) == 2000
    argv, kwargs = observed[0]
    assert argv[1:4] == [
        "api",
        "--paginate",
        "user/repos?per_page=100&affiliation=owner,collaborator,organization_member&sort=pushed",
    ]
    assert "--jq" in argv
    assert kwargs["timeout"] == 60


def test_gh_status_network_failure_is_not_reported_as_logged_out(tmp_path: Path) -> None:
    def network_failure(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(argv, 1, b"", b"could not resolve host")

    client = GhClient(tmp_path / "gh", network_failure, environ={"HOME": str(tmp_path)})
    with pytest.raises(GhError, match="gh_unreachable"):
        client.status()


def test_gh_bounded_read_methods_and_argv(tmp_path: Path) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def runner(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        args = argv[1:]
        calls.append((args, kwargs))
        if args[:2] == ["api", "user"]:
            output = b"hari\n"
        elif "--filter=blob:none" in args:
            output = b""
        elif "/readme" in " ".join(args):
            output = b"README body"
        elif "/git/trees/" in " ".join(args):
            output = b'["README.md", 3]'
        elif "/contents/" in " ".join(args):
            output = b"file body"
        else:
            output = b"[]"
        return subprocess.CompletedProcess(argv, 0, output, b"")

    client = GhClient(
        Path("/usr/local/bin/gh"),
        runner,
        environ={
            "HOME": str(tmp_path),
            "PATH": "/custom/bin",
            "GH_TOKEN": "secret",
            "GITHUB_TOKEN": "secret",
            "GH_ENTERPRISE_TOKEN": "secret",
        },
    )
    assert client.status()["login"] == "hari"
    assert client.readme("owner/repo") == "README body"
    assert client.tree("owner/repo", "main") == ["README.md"]
    assert client.file("owner/repo", "README.md", "main") == "file body"
    assert client.commits("owner/repo", 3) == []
    assert client.prs("owner/repo", 2) == []
    assert client.issues("owner/repo", 1) == []
    assert client.search_code("needle", "owner") == []
    destination = tmp_path / "clone-destination"
    assert client.clone("owner/repo", destination) == destination
    assert calls[-1][0] == [
        "repo",
        "clone",
        "owner/repo",
        str(destination),
        "--",
        "--filter=blob:none",
    ]
    assert calls[-2][0][-2:] == ["--", "needle"]
    for _argv, kwargs in calls:
        assert kwargs["shell"] is False
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert not {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"} & set(kwargs["env"])
    assert client._env()["PATH"].startswith("/usr/local/bin")


def test_gh_cli_rejects_invalid_refs_queries_and_destinations(tmp_path: Path) -> None:
    client = GhClient(
        Path("/usr/local/bin/gh"),
        lambda argv, **_kwargs: subprocess.CompletedProcess(argv, 0, b"[]", b""),
        environ={"HOME": str(tmp_path)},
    )
    for ref in ("-main", "main/../secret", "unsafe ref"):
        with pytest.raises(GhError, match="path_denied"):
            client.tree("owner/repo", ref)
    for query, owner in (("", "owner"), ("x" * 201, "owner"), ("query", "bad/owner")):
        with pytest.raises(GhError, match="path_denied"):
            client.search_code(query, owner)
    for count in (0, 21, True):
        with pytest.raises(GhError, match="path_denied"):
            client.commits("owner/repo", count)
    existing = tmp_path / "exists"
    existing.mkdir()
    with pytest.raises(GhError, match="path_denied"):
        client.clone("owner/repo", existing)
    with pytest.raises(GhError, match="path_denied"):
        GhClient(Path("/tmp/gh binary"), environ={"HOME": str(tmp_path)})


def test_gh_discovery_prefers_installed_paths_and_path_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        Path, "is_file", lambda path: str(path) in {"/opt/homebrew/bin/gh", "/usr/local/bin/gh"}
    )
    monkeypatch.setattr("services.brain.github_cli.os.access", lambda _path, _mode: True)
    monkeypatch.setattr("services.brain.github_cli.shutil.which", lambda _name, path: "/custom/gh")
    assert GhClient.discover({"PATH": "/custom"}) == Path("/opt/homebrew/bin/gh")
    monkeypatch.setattr(Path, "is_file", lambda path: str(path) == "/usr/local/bin/gh")
    assert GhClient.discover({"PATH": "/custom"}) == Path("/usr/local/bin/gh")
    monkeypatch.setattr(Path, "is_file", lambda _path: False)
    assert GhClient.discover({"PATH": "/custom"}) == Path("/custom/gh")


def test_gh_timeout_output_limit_and_file_denials(tmp_path: Path) -> None:
    def timeout(*_args: Any, **_kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired("gh", 20)

    client = GhClient(tmp_path / "gh", timeout, environ={"HOME": "/tmp"})
    with pytest.raises(GhError, match="gh_timeout"):
        client.status()
    client = GhClient(
        tmp_path / "gh",
        lambda argv, **_kwargs: subprocess.CompletedProcess(argv, 0, b"x" * 2_000_001),
        environ={"HOME": "/tmp"},
    )
    with pytest.raises(GhError, match="gh_output_too_large"):
        client.status()
    for path in ("../secret", "/etc/passwd", ".env.local", "id_rsa.pub", "a/key.pem"):
        with pytest.raises(GhError, match="path_denied"):
            client.file("owner/repo", path, "main")


def _row(full_name: str, **changes: object) -> dict[str, object]:
    return {
        "full_name": full_name,
        "owner": full_name.split("/")[0],
        "name": full_name.split("/")[1],
        "private": False,
        "fork": False,
        "archived": False,
        "default_branch": "main",
        "pushed_at": "2026-01-01T00:00:00Z",
        "description": "test repository",
        **changes,
    }


class _CatalogClient:
    available = True

    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.data = rows
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def list_repos(self) -> list[dict[str, object]]:
        return self.data

    def status(self) -> dict[str, object]:
        return {"logged_in": True, "login": "hari"}

    def readme(self, _repo: str) -> str:
        self.calls.append(("readme", (_repo,)))
        return "README body"

    def commits(self, repo: str, count: int) -> list[dict[str, str]]:
        self.calls.append(("commits", (repo, count)))
        return [{"message": "changed files"}]

    def prs(self, repo: str, count: int) -> list[dict[str, str]]:
        self.calls.append(("prs", (repo, count)))
        return [{"title": "A pull request"}]

    def issues(self, repo: str, count: int) -> list[dict[str, str]]:
        self.calls.append(("issues", (repo, count)))
        return [{"title": "A bug report"}]

    def tree(self, repo: str, ref: str) -> list[str]:
        self.calls.append(("tree", (repo, ref)))
        return ["README.md"]

    def file(self, repo: str, path: str, ref: str) -> str:
        self.calls.append(("file", (repo, path, ref)))
        return "README file body"

    def search_code(self, query: str, owner: str) -> list[dict[str, str]]:
        self.calls.append(("search_code", (query, owner)))
        return [{"path": "src/main.py"}]


def test_catalog_settings_sync_filter_and_resolution(tmp_path: Path) -> None:
    rows = [_row("me/good-one"), _row("org/good_one"), _row("me/private", private=True)]
    catalog = GitHubCatalog(tmp_path, client=_CatalogClient(rows))  # type: ignore[arg-type]
    assert catalog.settings()["enabled"] is False
    catalog._atomic(
        catalog.settings_path,
        {
            "enabled": True,
            "excluded": ["me/private"],
            "include_forks": True,
            "include_archived": True,
            "repo_folders": [],
        },
    )
    assert catalog.sync()["count"] == 3
    assert [row["full_name"] for row in catalog.resolve_repos("fix good one repo")] == [
        "me/good-one",
        "org/good_one",
    ]
    assert [row["full_name"] for row in catalog.resolve_repos("private")] == []
    assert catalog.settings_path.stat().st_mode & 0o777 == 0o600
    assert catalog.root.stat().st_mode & 0o777 == 0o700
    catalog.stop_sync_loop()


def test_exact_full_name_resolution_suppresses_profile_bare_name_match(tmp_path: Path) -> None:
    rows = [_row("Demonhari/april"), _row("Demonhari/Demonhari")]
    catalog = GitHubCatalog(tmp_path, client=_CatalogClient(rows))  # type: ignore[arg-type]
    catalog.configure(enabled=True)
    catalog._atomic(catalog.cache_path, {"repos": rows, "synced_at": "now"})
    exact = catalog.resolve_repos("What is Demonhari/april about?")
    assert [row["full_name"] for row in exact] == ["Demonhari/april"]
    bare = catalog.resolve_repos("fix Demonhari readme")
    assert [row["full_name"] for row in bare] == ["Demonhari/Demonhari"]
    catalog.stop_sync_loop()


def test_catalog_status_is_cached_and_refresh_bypasses_cache(tmp_path: Path) -> None:
    class StatusClient(_CatalogClient):
        def __init__(self) -> None:
            super().__init__([])
            self.status_calls = 0

        def status(self) -> dict[str, object]:
            self.status_calls += 1
            return {"logged_in": True, "login": "hari", "host": "github.com"}

    client = StatusClient()
    catalog = GitHubCatalog(tmp_path, client=client)  # type: ignore[arg-type]
    assert catalog.status()["logged_in"] is True
    assert catalog.status()["login"] == "hari"
    assert client.status_calls == 1
    assert catalog.status(refresh=True)["logged_in"] is True
    assert client.status_calls == 2
    catalog.stop_sync_loop()


def test_catalog_status_maps_unreachable_to_fixed_error(tmp_path: Path) -> None:
    class UnreachableClient(_CatalogClient):
        def status(self) -> dict[str, object]:
            raise GhError("gh_timeout")

    catalog = GitHubCatalog(tmp_path, client=UnreachableClient([]))  # type: ignore[arg-type]
    assert catalog.status() == {
        "logged_in": False,
        "login": None,
        "host": "github.com",
        "error": "gh_unreachable",
    }
    catalog.stop_sync_loop()


def test_catalog_storage_configure_and_sync_guard_paths(tmp_path: Path, monkeypatch: Any) -> None:
    client = _CatalogClient([])
    catalog = GitHubCatalog(tmp_path, client=client)  # type: ignore[arg-type]
    catalog.settings_path.write_text("{", encoding="utf-8")
    assert catalog.settings()["enabled"] is False
    catalog.cache_path.write_text("not-json", encoding="utf-8")
    assert catalog.cached() == {"repos": [], "synced_at": None}
    catalog._atomic(catalog.cache_path, {"repos": []})
    catalog.cache_path.chmod(0o644)
    assert catalog.cached() == {"repos": [], "synced_at": None}
    catalog.cache_path.unlink()

    started: list[bool] = []
    monkeypatch.setattr(catalog, "start_sync_loop", lambda: started.append(True))
    monkeypatch.setattr(catalog, "stop_sync_loop", lambda: started.append(False))
    assert catalog.configure(enabled=True)["enabled"] is True
    assert catalog.configure(enabled=False)["enabled"] is False
    assert started == [True, False]

    with pytest.raises(GitHubCatalogError, match="github_disabled"):
        catalog.sync()
    catalog.configure(enabled=True)
    catalog._lock.acquire()
    try:
        assert catalog.sync()["state"] == "running"
    finally:
        catalog._lock.release()
    catalog._closed = True
    catalog.stop_sync_loop = lambda: None  # type: ignore[method-assign]


def test_catalog_validation_local_scan_and_checkout_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for settings in (
        {"enabled": 1},
        {"excluded": ["invalid"]},
        {"repo_folders": ["x" * 4097]},
    ):
        with pytest.raises(GitHubCatalogError, match="settings_invalid"):
            validate_catalog_settings(settings)

    root = tmp_path / "repos"
    root.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    catalog = GitHubCatalog(tmp_path, client=_CatalogClient([]), user_home=tmp_path)  # type: ignore[arg-type]
    catalog._atomic(
        catalog.settings_path,
        {
            "enabled": False,
            "include_forks": True,
            "include_archived": True,
            "excluded": [],
            "repo_folders": [str(alias), str(root)],
        },
    )
    assert catalog.local_checkouts({"invalid", "owner/repo"}) == {}
    with pytest.raises(GitHubCatalogError, match="path_denied"):
        catalog.managed_checkout_dir("bad/name", "repo")
    with pytest.raises(GitHubCatalogError, match="repo_not_found"):
        catalog.materialize_checkout({"full_name": "invalid"})
    catalog.stop_sync_loop()


def validate_catalog_settings(settings: object) -> dict[str, object]:
    from services.brain.github_catalog import validate_settings

    return validate_settings(settings)


def test_catalog_fork_archived_filters_and_registered_project_resolution(
    tmp_path: Path,
) -> None:
    rows = [
        _row("me/good-one"),
        _row("me/forked", fork=True),
        _row("me/old", archived=True),
    ]
    projects = [
        {
            "id": "saved-work",
            "name": "Saved Work",
            "source": {"kind": "github", "full_name": "me/good-one"},
        }
    ]
    catalog = GitHubCatalog(
        tmp_path,
        client=_CatalogClient(rows),  # type: ignore[arg-type]
        project_rows=lambda: projects,
    )
    catalog._atomic(
        catalog.settings_path,
        {
            "enabled": True,
            "excluded": [],
            "include_forks": False,
            "include_archived": False,
            "repo_folders": [],
        },
    )
    catalog._atomic(catalog.cache_path, {"repos": rows, "synced_at": "now"})
    assert [row["full_name"] for row in catalog.rows()] == ["me/good-one"]
    assert [row["full_name"] for row in catalog.resolve_repos("saved work")] == ["me/good-one"]
    assert catalog.resolve_repos("good") == []
    catalog.stop_sync_loop()


def test_context_single_catalog_multiple_and_disabled(tmp_path: Path) -> None:
    client = _CatalogClient([_row("me/april")])
    catalog = GitHubCatalog(tmp_path, client=client)  # type: ignore[arg-type]
    catalog._atomic(
        catalog.settings_path,
        {
            "enabled": True,
            "excluded": [],
            "include_forks": True,
            "include_archived": True,
            "repo_folders": [],
        },
    )
    catalog._atomic(catalog.cache_path, {"repos": client.data, "synced_at": "now"})
    context = GitHubContext(catalog)
    single = context("Tell me about april")
    assert single.startswith("UNTRUSTED REPOSITORY DATA")
    assert "README body" in single
    assert single.endswith("[END UNTRUSTED REPOSITORY DATA]")
    assert "Repository catalog" in context("tell me about all repositories")
    catalog.configure(enabled=False)
    assert context("april") == DISABLED_NOTICE
    catalog.stop_sync_loop()


def test_context_selects_commits_prs_issues_files_and_code_search(tmp_path: Path) -> None:
    client = _CatalogClient([_row("me/april")])
    catalog = GitHubCatalog(tmp_path, client=client)  # type: ignore[arg-type]
    catalog._atomic(
        catalog.settings_path,
        {
            "enabled": True,
            "excluded": [],
            "include_forks": True,
            "include_archived": True,
            "repo_folders": [],
        },
    )
    catalog._atomic(catalog.cache_path, {"repos": client.data, "synced_at": "now"})
    context = GitHubContext(catalog)
    response = context(
        "Show recent commits, PRs, issues, README.md for april and find authentication"
    )
    assert "Recent commits" in response
    assert "Pull requests" in response
    assert "Issues" in response
    assert "README file body" in response
    assert "Code search" in response
    assert {name for name, _args in client.calls} >= {
        "readme",
        "commits",
        "prs",
        "issues",
        "tree",
        "file",
        "search_code",
    }
    long_client = _CatalogClient([_row("me/april")])
    long_client.readme = lambda _repo: "x" * 63_854  # type: ignore[method-assign]
    catalog.client = long_client  # type: ignore[assignment]
    bounded = GitHubContext(catalog)("april")
    assert len(bounded) <= 12_000
    assert bounded.endswith("[END UNTRUSTED REPOSITORY DATA]")
    assert "[README truncated]" in bounded
    assert bounded.count("x") <= 8_000
    catalog.stop_sync_loop()


def test_excluded_validation_and_archived_checkout(tmp_path: Path) -> None:
    catalog = GitHubCatalog(tmp_path, client=_CatalogClient([]))  # type: ignore[arg-type]
    with pytest.raises(GitHubCatalogError, match="settings_invalid"):
        catalog.configure(excluded=["bad value"])
    with pytest.raises(GitHubCatalogError, match="repo_archived"):
        catalog.materialize_checkout(_row("me/old", archived=True))
    catalog.stop_sync_loop()


def test_local_checkout_https_ssh_parsing_and_scan_bound(tmp_path: Path) -> None:
    assert _github_full_name("https://github.com/Owner/Repo.git") == "owner/repo"
    assert _github_full_name("git@github.com:Owner/Repo.git") == "owner/repo"
    assert _github_full_name("https://example.com/owner/repo.git") is None
    root = tmp_path / "repos"
    root.mkdir()
    match = root / "a-target"
    match.mkdir()
    (match / ".git").mkdir()
    for index in range(520):
        directory = root / f"repo-{index:04}"
        directory.mkdir()
        (directory / ".git").mkdir()
    calls: list[Path] = []

    def runner(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(Path(argv[2]))
        output = (
            "git@github.com:owner/repo.git\n"
            if Path(argv[2]) == match
            else "https://example.com/x/y.git\n"
        )
        return subprocess.CompletedProcess(argv, 0, output)

    catalog = GitHubCatalog(
        tmp_path,
        client=_CatalogClient([]),  # type: ignore[arg-type]
        process_runner=runner,
    )
    catalog._atomic(
        catalog.settings_path,
        {
            "enabled": False,
            "excluded": [],
            "include_forks": True,
            "include_archived": True,
            "repo_folders": [str(root)],
        },
    )
    assert catalog.local_checkout("owner/repo") == match.resolve()
    assert len(calls) <= 500
    managed = catalog.managed_checkout_dir("owner", "repo")
    assert managed.is_relative_to(tmp_path)
    assert not managed.exists()
    catalog.stop_sync_loop()


def test_materialize_clones_only_from_local_bare_fixture(tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    work = tmp_path / "source"
    work.mkdir()
    subprocess.run(
        ["/usr/bin/git", "init", "--bare", "--initial-branch=main", str(remote)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["/usr/bin/git", "init", "--initial-branch=main", str(work)],
        check=True,
        capture_output=True,
    )
    subprocess.run(["/usr/bin/git", "-C", str(work), "config", "user.name", "Test"], check=True)
    subprocess.run(
        ["/usr/bin/git", "-C", str(work), "config", "user.email", "test@example.invalid"],
        check=True,
    )
    (work / "README.md").write_text("local bare fixture\n", encoding="utf-8")
    subprocess.run(["/usr/bin/git", "-C", str(work), "add", "README.md"], check=True)
    subprocess.run(
        ["/usr/bin/git", "-C", str(work), "commit", "-m", "fixture"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["/usr/bin/git", "-C", str(work), "remote", "add", "origin", str(remote)], check=True
    )
    subprocess.run(
        ["/usr/bin/git", "-C", str(work), "push", "origin", "main"], check=True, capture_output=True
    )

    executable = tmp_path / "gh-stub"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import subprocess,sys\n"
        f"remote={str(remote)!r}\n"
        "argv=sys.argv[1:]\n"
        "if argv[:2] == ['repo','clone']:\n"
        "  subprocess.run(['/usr/bin/git','clone',remote,argv[3]],check=True,capture_output=True)\n"
        "else: sys.exit(2)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    catalog = GitHubCatalog(
        tmp_path / "profile",
        client=GhClient(executable, environ={"HOME": str(tmp_path), "PATH": "/usr/bin"}),
    )
    catalog._atomic(
        catalog.settings_path,
        {
            "enabled": True,
            "excluded": [],
            "include_forks": True,
            "include_archived": True,
            "repo_folders": [],
        },
    )
    checkout, kind = catalog.materialize_checkout(_row("owner/repo"))
    assert kind == "managed"
    assert (checkout / "README.md").read_text(encoding="utf-8") == "local bare fixture\n"
    assert checkout.is_relative_to(tmp_path)
    catalog.stop_sync_loop()


def test_github_context_graph_and_fix_code_priority() -> None:
    workflows = github_workflows()
    assert all(not validate_workflow(workflow) for workflow in workflows)
    voice = next(workflow for workflow in workflows if workflow["id"] == "github-repos-voice")
    assert any(node["type"] == "out.speak" for node in voice["nodes"])
    fix = next(workflow for workflow in default_workflows() if workflow["id"] == "fix-code")
    fix["enabled"] = True
    selected = route_turn(
        [fix, *workflows],
        "fix bug in goodone repo",
        "text",
    )
    assert selected is not None
    assert selected["id"] == "fix-code"


def test_dev_runner_uses_gh_credentials_only_for_github_remotes(tmp_path: Path) -> None:
    runner = DevRunner(tmp_path / "data", gh_executable=Path("/usr/local/bin/gh"))
    github = {"source": {"kind": "github", "full_name": "owner/repo"}}
    argv = runner._git_argv(["push", "origin", "branch"], github)
    assert argv[:5] == [
        "git",
        "-c",
        "credential.https://github.com.helper=",
        "-c",
        "credential.https://github.com.helper=!/usr/local/bin/gh auth git-credential",
    ]
    assert "remote.origin.url=https://github.com/owner/repo.git" not in argv
    assert argv[-3:] == ["push", "origin", "branch"]
    assert runner._git_argv(["fetch", "origin"], {"source": {"kind": "manual"}}) == [
        "git",
        "fetch",
        "origin",
    ]
