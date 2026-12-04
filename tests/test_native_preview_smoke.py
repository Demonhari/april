"""Credential-free native preview and packaged probe checks on real macOS CI."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from interactive_preview import NETWORK_PROFILE, SANDBOX, configure_context, preview_document, sandbox_launcher


class NativePreviewSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sys.platform != "darwin":
            if os.environ.get("APRIL_REQUIRE_NATIVE_PREVIEW") == "1":
                raise RuntimeError("Native preview verification requires macOS.")
            raise unittest.SkipTest("Native preview runtime needs a real Mac")

    def test_real_sandboxed_browser_runs_inline_script_and_blocks_external_access(self):
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory(prefix="april-preview-test-") as directory, sync_playwright() as driver:
            launcher = sandbox_launcher(driver.chromium.executable_path, directory)
            browser = driver.chromium.launch(executable_path=launcher, headless=True, chromium_sandbox=True, timeout=20000)
            context = configure_context(browser)
            try:
                page = context.new_page()
                page.set_content(preview_document('''<button id="counter" onclick="this.textContent='Clicked'">Start</button>
                <script>
                  try { parent.document.body.dataset.escaped = 'yes'; } catch (_) { window.parentBlocked = true; }
                  try { localStorage.setItem('secret', 'value'); } catch (_) { window.storageBlocked = true; }
                  fetch('https://example.com/april-preview-test').then(() => window.networkBlocked = false).catch(() => window.networkBlocked = true);
                </script>'''), wait_until="domcontentloaded")
                frame = page.frames[1]
                frame.locator("#counter").click()
                self.assertEqual(frame.locator("#counter").inner_text(), "Clicked")
                frame.wait_for_function("window.networkBlocked === true")
                self.assertTrue(frame.evaluate("window.parentBlocked && window.storageBlocked"))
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
        result = subprocess.run([SANDBOX, "-p", NETWORK_PROFILE, str(binary), "--april-preview-network-probe"],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=25, check=False)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace")[-3000:])
