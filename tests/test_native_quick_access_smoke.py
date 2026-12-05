"""Exercise the real system hotkey registration ABI without sending key events."""
import sys
import unittest

from quick_access import CarbonShortcut


@unittest.skipUnless(sys.platform == "darwin", "Native shortcut registration requires macOS")
class NativeQuickAccessSmokeTests(unittest.TestCase):
    def test_fixed_shortcut_registers_and_unregisters_without_keyboard_monitor(self):
        from AppKit import NSApplication
        NSApplication.sharedApplication()
        shortcut = CarbonShortcut(lambda: None)
        try:
            self.assertTrue(shortcut.enable())
            self.assertTrue(shortcut.enabled)
        finally:
            shortcut.disable()
        self.assertFalse(shortcut.enabled)


if __name__ == "__main__": unittest.main()
