# ruff: noqa: PT009, PT027
"""Regression tests for host-independent cloud test fixtures, not runtime policy."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from cloud_tests.support import isolated_april_environment


class CloudEnvironmentIsolationTests(unittest.TestCase):
    def test_local_overrides_are_excluded_and_environment_restored(self) -> None:
        host = {
            "APRIL_HOME": "/existing/local-april",
            "APRIL_RUNTIME_BACKEND": "llama_cpp",
            "APRIL_ENVIRONMENT": "development",
            "APRIL_CREDENTIAL_STORE": "keychain",
            "APRIL_TOOL_WORKER_ENABLED": "true",
            "APRIL_API_TOKEN": "test-host-token-not-a-real-secret",
            "UNRELATED_TEST_SETTING": "keep-me",
        }
        desired = {"APRIL_HOME": "/temporary/cloud-home", "APRIL_ENV": "production"}
        with patch.dict(os.environ, host):
            before = dict(os.environ)
            with isolated_april_environment(desired):
                actual = {
                    key: value for key, value in os.environ.items() if key.startswith("APRIL_")
                }
                self.assertEqual(actual, desired)
                self.assertEqual(os.environ["UNRELATED_TEST_SETTING"], "keep-me")
            self.assertEqual(dict(os.environ), before)

    def test_environment_is_restored_even_when_test_raises(self) -> None:
        with patch.dict(os.environ, {"APRIL_RUNTIME_BACKEND": "llama_cpp"}):
            before = dict(os.environ)
            with (
                self.assertRaisesRegex(RuntimeError, "fixture failure"),
                isolated_april_environment({"APRIL_ENV": "production"}),
            ):
                os.environ["APRIL_TEMPORARY"] = "test-only"
                raise RuntimeError("fixture failure")
            self.assertEqual(dict(os.environ), before)

    def test_unrelated_overrides_are_rejected_without_mutation(self) -> None:
        before = dict(os.environ)
        with self.assertRaises(ValueError), isolated_april_environment({"PATH": "/unexpected"}):
            self.fail("An unrelated environment override must not be accepted.")
        self.assertEqual(dict(os.environ), before)


if __name__ == "__main__":
    unittest.main()
