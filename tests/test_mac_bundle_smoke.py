"""Offline bundle smoke diagnostic regression tests.

The same script is invoked inside the DMG's isolated virtual environment.
Optional Apple Speech framework errors must never prevent the desktop from
installing; mandatory errors identify a fixed safe stage without path/token
leakage.
"""

from __future__ import annotations

from unittest.mock import patch

from scripts.check_mac_bundle import (
    native_speech_available,
    native_speech_subprocess_probe,
    run_smoke,
)


def test_optional_framework_import_unavailable_is_not_a_bundle_failure() -> None:
    messages: list[str] = []
    assert run_smoke(output=messages.append, native_probe=lambda: False) == 0
    assert messages == [
        "APRIL_BUNDLE_CHECK_OK mandatory=4",
        "APRIL_QUIET_WAKE_HELPER unavailable",
        "APRIL_QUIET_WAKE_BINDINGS unavailable reason=ModuleNotFoundError",
    ]


def test_optional_framework_probe_runs_in_isolated_process() -> None:
    with (
        patch("scripts.check_mac_bundle.sys.platform", "darwin"),
        patch("scripts.check_mac_bundle.subprocess.run") as run,
    ):
        run.return_value.returncode = -11  # A native framework may crash.
        assert not native_speech_subprocess_probe()
        assert run.call_args.args[0][1] == "-c"
        assert run.call_args.kwargs["timeout"] == 20
        assert "import_module('Speech')" in run.call_args.args[0][2]
        run.return_value.returncode = 0
        assert native_speech_subprocess_probe()


def test_optional_framework_import_available_is_reported() -> None:
    names: list[str] = []

    def fake_module(name: str) -> object:
        names.append(name)
        return object()

    with patch("scripts.check_mac_bundle.sys.platform", "darwin"):
        assert native_speech_available(fake_module)
    assert names == ["Speech", "AVFoundation"]


def test_broken_optional_native_bindings_fail_closed_without_crashing_app() -> None:
    def fail(_name: str) -> object:
        raise RuntimeError("private System Settings path: /Users/example/secret")

    with patch("scripts.check_mac_bundle.sys.platform", "darwin"):
        assert not native_speech_available(fail)


def test_mandatory_asset_error_reports_fixed_stage_not_private_error(
) -> None:
    seen: list[str] = []

    def fail_assets(_source: object) -> str:
        raise RuntimeError("API_TOKEN=secret local /Users/account/.env")

    with patch(
        "apps.desktop.web_assets.bundled_desktop_html",
        side_effect=fail_assets,
    ):
        assert run_smoke(output=seen.append, native_probe=lambda: True) == 1
    assert seen == [
        "APRIL_BUNDLE_CHECK_FAILED stage=webview_assets type=RuntimeError"
    ]
    assert "API_TOKEN" not in seen[0]
    assert "/Users/" not in seen[0]


def test_mandatory_route_error_is_not_silently_ignored() -> None:
    seen: list[str] = []
    with patch(
        "scripts.check_native_desktop_routes.check_routes",
        side_effect=ValueError("not a permitted route"),
    ):
        assert run_smoke(output=seen.append, native_probe=lambda: False) == 1
    assert seen == [
        "APRIL_BUNDLE_CHECK_FAILED stage=core_routes type=ValueError"
    ]
