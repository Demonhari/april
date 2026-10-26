# ruff: noqa: PT027
# Standalone unittest suite deliberately does not depend on pytest.
"""Console credential regression checks; no real host credential or secret is used."""

from __future__ import annotations

import subprocess
import unittest
from unittest.mock import patch

from services.cloud import admin


class AdminCredentialTests(unittest.TestCase):
    def test_decryption_uses_embedded_credential_name(self) -> None:
        key = b"x" * 32
        result = subprocess.CompletedProcess([], 0, stdout=key)
        with patch.object(admin.subprocess, "run", return_value=result) as run:
            assert admin.master_key() == key
        run.assert_called_once_with(
            [
                "systemd-creds",
                "decrypt",
                "--name=april-master",
                "/etc/april-cloud/master.cred",
                "-",
            ],
            check=True,
            capture_output=True,
        )

    def test_wrong_key_length_is_rejected(self) -> None:
        result = subprocess.CompletedProcess([], 0, stdout=b"invalid")
        with (
            patch.object(admin.subprocess, "run", return_value=result),
            self.assertRaises(ValueError),
        ):
            admin.master_key()

    def test_decryption_failure_has_no_plaintext_fallback(self) -> None:
        failure = subprocess.CalledProcessError(1, ["systemd-creds", "decrypt"])
        with (
            patch.object(admin.subprocess, "run", side_effect=failure),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            admin.master_key()
