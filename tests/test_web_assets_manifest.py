from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

from apps.desktop.web_assets import _CSS, _JS


class _AssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "link" and attributes.get("rel") == "stylesheet":
            href = attributes.get("href")
            if href is not None:
                self.stylesheets.append(href)
        if tag == "script":
            src = attributes.get("src")
            if src is not None:
                self.scripts.append(src)


def test_desktop_html_assets_match_the_approved_manifest_in_order() -> None:
    repo = Path(__file__).resolve().parents[1]
    parser = _AssetParser()
    parser.feed((repo / "apps/desktop/web/index.html").read_text(encoding="utf-8"))

    assert tuple(parser.stylesheets) == _CSS
    assert tuple(parser.scripts) == _JS
