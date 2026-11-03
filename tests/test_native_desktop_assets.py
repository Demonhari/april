"""Offline native WebView assets and launch tests.

The Mac UI is rendered from one trusted HTML string, not a file:// URL, static
HTTP server, or externally fetched scripts. No actual GUI or network is needed.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.desktop.native_app import NativeBridge, launch_native
from apps.desktop.web_assets import _CSS, _JS, bundled_desktop_html

ROOT = Path(__file__).resolve().parents[1] / "apps" / "desktop" / "web"


def test_bundled_native_html_has_all_scripts_and_styles_without_file_requests() -> None:
    html = bundled_desktop_html(ROOT)
    assert '<script src="' not in html
    assert '<link rel="stylesheet"' not in html
    assert html.count("<script>") == len(_JS)
    assert html.count("<style>") == len(_CSS)
    assert html.count("</script>") == len(_JS)
    assert html.count("</style>") == len(_CSS)
    # Resource loading is determined by markup, not harmless URL text in
    # bundled, trusted JS comments or strings.
    assert '<script src="http' not in html
    assert '<link href="http' not in html
    assert "Content-Security-Policy" in html
    assert "connect-src 'none'" in html
    assert html.index("root.AprilDesktopAuth =") < html.index("root.AprilCore =")
    assert html.index("root.AprilCore =") < html.index("(async function boot()")
    assert 'id="greeting"' in html


def _copy_assets(tmp_path: Path) -> Path:
    for name in ("index.html", *_CSS, *_JS):
        shutil.copyfile(ROOT / name, tmp_path / name)
    return tmp_path


def test_native_assets_fail_closed_on_missing_or_unapproved_scripts(tmp_path: Path) -> None:
    root = _copy_assets(tmp_path)
    (root / "voice.js").unlink()
    with pytest.raises(RuntimeError, match="voice.js"):
        bundled_desktop_html(root)
    _copy_assets(tmp_path)
    original = (root / "index.html").read_text(encoding="utf-8")
    (root / "index.html").write_text(
        original.replace('src="assistant.js"', 'src="https://invalid.example/script.js"'),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="manifest"):
        bundled_desktop_html(root)


def test_native_assets_reject_symlinked_script(tmp_path: Path) -> None:
    root = _copy_assets(tmp_path)
    (root / "ui.js").unlink()
    (root / "ui.js").symlink_to(ROOT / "ui.js")
    with pytest.raises(RuntimeError, match="ui.js"):
        bundled_desktop_html(root)


def test_inline_script_close_tag_cannot_escape_its_container(tmp_path: Path) -> None:
    root = _copy_assets(tmp_path)
    file = root / "assistant.js"
    file.write_text('const test = "</script>";', encoding="utf-8")
    html = bundled_desktop_html(root)
    assert '<script>\nconst test = "<\\/script>";\n</script>' in html
    assert html.count("</script>") == len(_JS)


def test_mac_launcher_uses_inline_html_not_file_url() -> None:
    fake_window = SimpleNamespace()
    fake_host = MagicMock()
    fake_webview = SimpleNamespace(
        create_window=MagicMock(return_value=fake_window),
        start=MagicMock(),
    )
    with (
        patch("apps.desktop.native_app.DesktopHost", return_value=fake_host),
        patch("apps.desktop.native_app.bundled_desktop_html", return_value="<html>April</html>"),
        patch.dict(sys.modules, {"webview": fake_webview}),
    ):
        launch_native()
    options = fake_webview.create_window.call_args
    assert options.args == ("APRIL",)
    assert options.kwargs["html"] == "<html>April</html>"
    assert "url" not in options.kwargs
    assert options.kwargs["hidden"] is False
    fake_webview.start.assert_called_once()
    fake_host.stop.assert_called_once()


def test_native_ui_status_logs_only_allowlisted_boot_stages(capsys: pytest.CaptureFixture[str]) -> None:
    bridge = NativeBridge(MagicMock())
    assert bridge.ui_status("ui_ready")
    assert not bridge.ui_status("token=SECRET")
    assert not bridge.ui_status("/Users/owner/private.txt")
    output = capsys.readouterr().out
    assert "APRIL desktop UI: ui_ready" in output
    assert "SECRET" not in output
    assert "/Users" not in output
