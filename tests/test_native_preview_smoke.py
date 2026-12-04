"""Credential-free native preview and packaged probe checks on real macOS CI."""
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import tempfile
import unittest

from interactive_preview import configure_context, load_preview_page, sandbox_launcher


class NativePreviewSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sys.platform != "darwin":
            if os.environ.get("APRIL_REQUIRE_NATIVE_PREVIEW") == "1":
                raise RuntimeError("Native preview verification requires macOS.")
            raise unittest.SkipTest("Native preview runtime needs a real Mac")

    def test_real_sandboxed_browser_runs_inline_script_and_blocks_external_access(self):
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory(prefix="april-preview-test-") as directory, sync_playwright() as driver,\
                sandbox_launcher(driver.chromium.executable_path, directory) as launcher:
            browser = driver.chromium.launch(executable_path=launcher, headless=True, chromium_sandbox=True, timeout=20000)
            context = configure_context(browser)
            try:
                page = context.new_page()
                load_preview_page(page,'''<button id="counter" onclick="this.textContent='Clicked'">Start</button>
                <script>
                  try { parent.document.body.dataset.escaped = 'yes'; } catch (_) { window.parentBlocked = true; }
                  try { localStorage.setItem('secret', 'value'); } catch (_) { window.storageBlocked = true; }
                  fetch('https://example.com/april-preview-test').then(() => window.networkBlocked = false).catch(() => window.networkBlocked = true);
                </script>''')
                frame = page.frames[1]
                frame.locator("#counter").click()
                self.assertEqual(frame.locator("#counter").inner_text(), "Clicked")
                frame.wait_for_function("window.networkBlocked === true")
                self.assertTrue(frame.evaluate("window.parentBlocked && window.storageBlocked"))
                self.assertEqual(frame.evaluate("self.origin"),"null")
                self.assertIsNone(page.locator("body").get_attribute("data-escaped"))
                self.assertEqual(len(context.pages), 1)
            finally:
                context.close(); browser.close()

    def test_packaged_private_probe_exits_without_initializing_a_user_profile(self):
        binary = Path(__file__).resolve().parents[1] / ".april-build/dist/APRIL.app/Contents/MacOS/APRIL"
        if not binary.is_file():
            if os.environ.get("APRIL_REQUIRE_NATIVE_PREVIEW") == "1":
                self.fail("Build APRIL before mandatory packaged preview verification.")
            self.skipTest("No packaged application exists in this checkout")
        with tempfile.TemporaryDirectory(prefix="april-preview-probe-") as directory,\
                sandbox_launcher(str(binary), directory) as launcher:
            result = subprocess.run([launcher, "--april-preview-network-probe"],
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=25, check=False)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace")[-3000:])

    def test_private_ipc_cannot_connect_to_a_sibling_socket_or_symlink_escape(self):
        # Keep the unsandboxed test listener's path below macOS sockaddr_un's
        # limit; it is outside the launcher's separately created IPC directory.
        with tempfile.TemporaryDirectory(prefix="ap-ipc-") as directory, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            outside = Path(directory).resolve() / "outside"
            listener.bind(str(outside)); listener.listen(1)
            with sandbox_launcher(sys.executable, directory) as launcher:
                args = shlex.split(Path(launcher).read_text().split("\nexec ", 1)[1])
                ipc = Path(args[2].removeprefix("PREVIEW_IPC="))
                self.assertEqual(ipc.parent, Path("/private/tmp"))
                self.assertEqual(ipc.stat().st_mode & 0o777, 0o700)
                alias = ipc / "escape"
                alias.symlink_to(outside)
                code = '''import errno, socket, sys
for path in sys.argv[1:]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(1)
        result = connection.connect_ex(path)
        if result not in (errno.EPERM, errno.EACCES):
            raise SystemExit(1)
'''
                result = subprocess.run([launcher, "-c", code, str(outside), str(alias)],
                                        stdin=subprocess.DEVNULL, capture_output=True, timeout=15, check=False)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace")[-3000:])
            self.assertFalse(ipc.exists())
