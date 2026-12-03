"""Offline checks for Python selection without changing the user's environment."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

HELPER = Path(__file__).resolve().parents[1] / "python.sh"

class LauncherTests(unittest.TestCase):
    def test_explicit_python_and_rejected_override(self):
        import sys
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, APRIL_PYTHON=sys.executable)
            result = subprocess.run(
                ["bash", "-c", 'source "$1"; april_select_python && printf "%s" "$PYTHON"', "_", str(HELPER)],
                cwd=folder, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, sys.executable)
            env["APRIL_PYTHON"] = str(Path(folder) / "missing")
            result = subprocess.run(
                ["bash", "-c", 'source "$1"; april_select_python', "_", str(HELPER)],
                cwd=folder, env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not a working Python", result.stderr)

    def test_incompatible_default_uses_compatible_candidate(self):
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ)
            env.pop("APRIL_PYTHON", None)
            # Override the version probe so the test is deterministic even on
            # hosts with Homebrew interpreters or different PATH order.
            result = subprocess.run(
                ["bash", "-c", 'source "$1"; april_supported_python() { [ "$1" = python3.12 ]; }; python3.12() { :; }; april_select_python && printf "%s" "$PYTHON"', "_", str(HELPER)],
                cwd=folder, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "python3.12")
