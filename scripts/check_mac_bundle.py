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
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path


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


def native_speech_subprocess_probe() -> bool:
    """Isolate optional native imports, including potential framework aborts."""
    return native_speech_subprocess_status() == "available"


def native_speech_subprocess_status() -> str:
    """Return a fixed failure category without exposing loader paths or text."""
    if sys.platform != "darwin":
        return "unsupported_platform"
    try:
        check = subprocess.run(
            [
                sys.executable, "-c",
                "import importlib, re\n"
                "try:\n"
                " importlib.import_module('Speech'); importlib.import_module('AVFoundation')\n"
                "except Exception as exc:\n"
                " text=str(exc)\n"
                " missing=re.search(r'Library not loaded: ([^\\n]+)',text)\n"
                " swift=bool(missing and 'swift' in missing.group(1).casefold())\n"
                " category=('missing_swift_runtime' if swift else "
                "'missing_native_library' if missing else type(exc).__name__)\n"
                " print(category)\n"
                " raise SystemExit(1)\n"
                "print('available')",
            ],
            capture_output=True, text=True, timeout=20, check=False,
        )
        if check.returncode == 0:
            return "available"
        if check.returncode < 0:
            return "native_import_crashed"
        category = check.stdout.strip()
        allowed = {
            "missing_swift_runtime", "missing_native_library",
            "ModuleNotFoundError", "ImportError", "OSError", "RuntimeError",
        }
        return category if category in allowed else "import_failed"
    except (OSError, subprocess.TimeoutExpired):
        return "probe_failed"


def native_wake_helper_probe() -> bool:
    """Verify the bundled Apple Speech/AVAudioEngine helper without a mic."""
    if sys.platform != "darwin":
        return False
    source = Path(__file__).resolve().parents[1]
    helper = (
        source.parents[1] / "Helpers" / "APRILWakeHelper.app" / "Contents"
        / "MacOS" / "APRILWakeHelper"
    )
    helper_app = helper.parents[2]
    try:
        signature = subprocess.run(
            ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(helper_app)],
            capture_output=True, text=True, timeout=20, check=False,
        )
        identity = subprocess.run(
            ["/usr/bin/codesign", "-dv", "--verbose=2", str(helper_app)],
            capture_output=True, text=True, timeout=20, check=False,
        )
        if signature.returncode or identity.returncode:
            return False
        if "Identifier=local.april.assistant.personal-preview" not in identity.stderr:
            return False
        result = subprocess.run(
            [str(helper), "--status"], capture_output=True, text=True,
            timeout=20, check=False,
        )
        # The installed binary must pass its own wake-matcher and
        # recognition-lifecycle policy checks (no microphone is opened).
        self_tests = [
            subprocess.run(
                [str(helper), option], capture_output=True, text=True,
                timeout=20, check=False,
            )
            for option in ("--self-test-matcher", "--self-test-policy")
        ]
    except (OSError, subprocess.SubprocessError):
        return False
    return (
        result.returncode == 0
        and result.stdout.startswith("STATUS ")
        and "bundle=local.april.assistant.personal-preview " in result.stdout
        and [test.returncode for test in self_tests] == [0, 0]
        and self_tests[0].stdout.strip() == "MATCHER_TESTS_OK"
        and self_tests[1].stdout.strip() == "POLICY_TESTS_OK"
    )


def run_smoke(
    *, output: Callable[[str], None] = print,
    native_probe: Callable[[], bool] = native_wake_helper_probe,
    import_module: Callable[[str], object] = importlib.import_module,
) -> int:
    """Print only fixed stage codes; return 1 on a mandatory failure."""
    try:
        jwt = import_module("jwt")
        if not callable(getattr(jwt, "PyJWKClient", None)):
            raise ImportError("required JWT client is unavailable")
        import_module("cryptography.hazmat.primitives.asymmetric.rsa")
    except Exception:
        output("APRIL_BUNDLE_MISSING chatgpt_signin")
        return 1

    current = "desktop_imports"
    try:
        # Deferred imports allow errors to report this known stage reliably.
        import apps.desktop.airpods_auto_voice
        import apps.desktop.native_app
        import apps.desktop.reply_logging
        import apps.desktop.silent_wake
        import apps.desktop.voice_style
        import apps.desktop.voice_wake
        import apps.macos_preview.launch
        import apps.runner.main  # noqa: F401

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

    output("APRIL_BUNDLE_CHECK_OK mandatory=5")
    helper_available = native_probe()
    output("APRIL_QUIET_WAKE_HELPER " + ("available" if helper_available else "unavailable"))
    # PyObjC's CoreMedia-linked AVFoundation module is bypassed by this helper.
    binding_status = "available" if helper_available else native_speech_subprocess_status()
    output(
        "APRIL_QUIET_WAKE_BINDINGS "
        + ("available" if binding_status == "available" else f"unavailable reason={binding_status}")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(run_smoke())
