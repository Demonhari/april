"""Deterministic, privacy-safe smoke test of the *bundled* April desktop.

Called by the DMG builder using the new bundle's Python interpreter.
Each mandatory check reports a fixed stage name and exception class so the
installer never hides which subsystem failed. Optional Apple Speech framework
bindings must not make the entire Mac app impossible to install: quiet wake
stays unavailable until both native modules can import successfully.
Never inspect user configuration, credentials, audio, or the network.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Callable

# Fixed stage identifiers; never print exception contents or user paths.
STAGES = (
    "desktop_imports",
    "webview_assets",
    "core_routes",
    "owner_private_diagnostics",
)


def native_speech_available(
    import_module: Callable[[str], object] = importlib.import_module,
) -> bool:
    """Optional frameworks: fail closed for quiet wake, not the whole app."""
    if sys.platform != "darwin":
        return False
    try:
        import_module("Speech")
        import_module("AVFoundation")
        return True
    except Exception:
        # Apple Objective-C bridges can raise errors other than ImportError
        # when the framework binary is incompatible with the host macOS.
        return False


def run_smoke(
    *, output: Callable[[str], None] = print,
    native_probe: Callable[[], bool] = native_speech_available,
) -> int:
    """Print only fixed stage codes; return 1 on a mandatory failure."""
    current = "desktop_imports"
    try:
        # Deferred imports allow errors to report this known stage reliably.
        import apps.macos_preview.launch  # noqa: F401
        import apps.runner.main  # noqa: F401
        import apps.desktop.native_app  # noqa: F401
        import apps.desktop.airpods_auto_voice  # noqa: F401
        import apps.desktop.voice_wake  # noqa: F401
        import apps.desktop.voice_style  # noqa: F401
        import apps.desktop.silent_wake  # noqa: F401

        current = "webview_assets"
        from apps.desktop.web_assets import bundled_desktop_html

        bundled_desktop_html(Path("apps/desktop/web"))

        current = "core_routes"
        from scripts.check_native_desktop_routes import check_routes

        check_routes()

        current = "owner_private_diagnostics"
        from scripts.check_native_desktop_routes import check_live_diagnostics

        check_live_diagnostics()
    except Exception as exc:
        # Full tracebacks might contain local secrets/owner paths. Emit only
        # the fixed stage and Python exception's class name.
        output(f"APRIL_BUNDLE_CHECK_FAILED stage={current} type={type(exc).__name__}")
        return 1

    output("APRIL_BUNDLE_CHECK_OK mandatory=4")
    # An unavailable optional native speech bridge must not invalidate a
    # previously working AirPods/desktop install.
    output(
        "APRIL_QUIET_WAKE_BINDINGS "
        + ("available" if native_probe() else "unavailable")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(run_smoke())
