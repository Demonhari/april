"""GitHub verify reports consume only fixed events emitted by the app."""

from __future__ import annotations

from typing import Any

import pytest


def test_github_event_lines_use_only_fixed_app_events(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import verify_live

    events: list[dict[str, Any]] = [
        {"event": "verify.github", "step": "status", "state": "pass"},
        {"event": "verify.github", "step": "sync", "state": "pass", "count": 40},
        {"event": "verify.github", "step": "preview", "state": "pass"},
        {"event": "verify.github", "step": "auto_resolve", "state": "pass"},
    ]

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("verify-live must not invoke GitHub or subprocesses")

    monkeypatch.setattr(verify_live.subprocess, "run", forbidden)
    lines, code = verify_live._github_report_lines(events)
    assert code == 0
    assert [line.split(":")[0] for line in lines] == [
        "- GitHub status",
        "- GitHub sync",
        "- GitHub APRIL README preview",
        "- GitHub auto resolution dry-run",
    ]
    assert "40 repositories" in lines[1]


def test_github_event_lines_mark_missing_steps_as_fixed_failure() -> None:
    from scripts import verify_live

    lines, code = verify_live._github_report_lines([])
    assert code == 1
    assert all("event_missing" in line for line in lines)


def test_verify_flag_survives_profile_environment_selection(tmp_path) -> None:
    from apps.macos_preview.launch import native_desktop_environment

    verify = native_desktop_environment(
        tmp_path / "verify",
        {
            "APRIL_VERIFY_GITHUB": "1",
            "APRIL_VERIFY_REPO_ROOT": str(tmp_path.resolve()),
            "GH_TOKEN": "never-copy",
        },
        verify_profile=True,
    )
    owner = native_desktop_environment(
        tmp_path / "owner",
        {
            "APRIL_VERIFY_GITHUB": "1",
            "APRIL_VERIFY_REPO_ROOT": str(tmp_path.resolve()),
            "GH_TOKEN": "never-copy",
        },
        verify_profile=False,
    )
    assert verify.get("APRIL_VERIFY_GITHUB") == "1"
    assert verify.get("APRIL_VERIFY_REPO_ROOT") == str(tmp_path.resolve())
    assert "APRIL_VERIFY_GITHUB" not in owner
    assert "APRIL_VERIFY_REPO_ROOT" not in owner
