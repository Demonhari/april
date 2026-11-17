"""Assemble the trusted April desktop into one WebView HTML document.

macOS WKWebView may render file:// documents without loading neighbouring JS/CSS.
The installed app never needs a static HTTP server: embed only the fixed, bundled
UI manifest into the HTML string passed directly to pywebview.
"""

from __future__ import annotations

import re
from pathlib import Path

# Explicit allowlist: no plugins, user paths, remote assets, or arbitrary globs.
_CSS = ("assistant.css", "review.css")
_JS = (
    "token_bridge.js",
    "dashboard_helpers.js",
    "developer_review.js",
    "store.js",
    "events.js",
    "ui.js",
    "core_client.js",
    "voice.js",
    "voice_commands.js",
    "speech_stream.js",
    "conversation_controller.js",
    "cards.js",
    "workflow_ui.js",
    "panels.js",
    "assistant.js",
)
_CSS_LINK = re.compile(r'<link rel="stylesheet" href="([^"]+)"\s*/?>')
_SCRIPT_SRC = re.compile(r'<script src="([^"]+)"></script>')
_BYTES_LIMIT = 1_048_576


def _embedded_code(source: Path, name: str, *, tag: str) -> str:
    """Load only declared files located immediately inside the app UI folder."""
    if name not in (*_CSS, *_JS):
        raise ValueError("Unapproved desktop asset")
    file = source / name
    if file.is_symlink() or not file.is_file() or file.resolve().parent != source.resolve():
        raise RuntimeError(f"APRIL desktop resource is unavailable: {name}")
    if file.stat().st_size > 256_000:
        raise RuntimeError(f"APRIL desktop resource is too large: {name}")
    data = file.read_text(encoding="utf-8")
    # Escaping the literal closing HTML tag prevents an inline JavaScript or
    # stylesheet string from accidentally closing its enclosing element.
    closing = re.compile(rf"</{tag}(?=[\s>/])", flags=re.IGNORECASE)
    return closing.sub(lambda _match: f"<\\/{tag}", data)


def bundled_desktop_html(source: Path) -> str:
    """Build the exact audited shell with no file:// or localhost asset loads."""
    source = source.resolve(strict=True)
    entry = source / "index.html"
    if entry.is_symlink() or not entry.is_file() or entry.resolve().parent != source:
        raise RuntimeError("APRIL desktop HTML entrypoint is missing.")
    html = entry.read_text(encoding="utf-8")
    css = _CSS_LINK.findall(html)
    scripts = _SCRIPT_SRC.findall(html)
    if tuple(css) != _CSS or tuple(scripts) != _JS:
        raise RuntimeError("APRIL desktop asset manifest changed unexpectedly.")
    if "<script " in html.replace("<script src=", "<script-src=") or "<iframe" in html:
        raise RuntimeError("APRIL desktop contains an unapproved embedded resource.")

    def stylesheet(match: re.Match[str]) -> str:
        return "<style>\n" + _embedded_code(source, match.group(1), tag="style") + "\n</style>"

    def script(match: re.Match[str]) -> str:
        return "<script>\n" + _embedded_code(source, match.group(1), tag="script") + "\n</script>"

    html = _CSS_LINK.sub(stylesheet, html)
    html = _SCRIPT_SRC.sub(script, html)
    if _CSS_LINK.search(html) or _SCRIPT_SRC.search(html):
        raise RuntimeError("APRIL desktop contains unresolved external assets.")
    if len(html.encode("utf-8")) > _BYTES_LIMIT:
        raise RuntimeError("APRIL bundled desktop exceeded its size limit.")

    # Inline code is intentionally allowed; all network loads and frames are
    # disabled. No user-generated HTML or data is placed into this document.
    policy = (
        "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; "
        "style-src 'unsafe-inline'; img-src data: blob:; media-src blob: data:; "
        "connect-src 'none'; object-src 'none'; frame-src 'none'; "
        "base-uri 'none'; form-action 'none'"
    )
    marker = '<meta name="referrer" content="no-referrer" />'
    if html.count(marker) != 1:
        raise RuntimeError("APRIL desktop security metadata is missing.")
    return html.replace(
        marker,
        marker
        + '\n    <meta http-equiv="Content-Security-Policy" '
        + 'content="'
        + policy
        + '" />',
    )
