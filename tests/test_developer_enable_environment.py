"""APRIL local coding opt-in must reach only the loopback Core API process."""
from __future__ import annotations

from april_common.process_environment import (
    ProcessCategory,
    build_process_environment,
    without_raw_credentials,
)


def test_developer_opt_in_forwarded_only_to_core_api() -> None:
    parent = {
        "HOME": "/Users/test",
        "PATH": "/usr/bin:/bin",
        "APRIL_DEVELOPER_ENABLED": "1",
        "APRIL_API_TOKEN": "never-forward-raw-token",
        "APRIL_RUNTIME_TOKEN": "never-forward-raw-runtime-token",
    }
    clean = without_raw_credentials(parent)
    core = build_process_environment(
        ProcessCategory.CORE_API, source=clean
    )
    assert core.get("APRIL_DEVELOPER_ENABLED") == "1"
    assert "APRIL_API_TOKEN" not in core
    assert "APRIL_RUNTIME_TOKEN" not in core
    for category in ProcessCategory:
        if category is ProcessCategory.CORE_API:
            continue
        child = build_process_environment(category, source=clean)
        assert "APRIL_DEVELOPER_ENABLED" not in child, category


def test_missing_opt_in_is_not_invented() -> None:
    result = build_process_environment(
        ProcessCategory.CORE_API,
        source={"HOME": "/Users/test", "PATH": "/usr/bin"},
    )
    assert "APRIL_DEVELOPER_ENABLED" not in result


def test_disabled_flag_remains_disabled() -> None:
    result = build_process_environment(
        ProcessCategory.CORE_API,
        source={"APRIL_DEVELOPER_ENABLED": "0"},
    )
    assert result["APRIL_DEVELOPER_ENABLED"] == "0"
