"""Test-only environment isolation shared by pytest and unittest cloud runs."""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from unittest.mock import patch


@contextmanager
def isolated_april_environment(overrides: Mapping[str, str]) -> Iterator[None]:
    """Replace host APRIL settings temporarily; preserve unrelated environment.

    The sibling tests/conftest.py fixtures do not apply to cloud_tests, and
    unittest does not load pytest fixtures. Keep isolation explicit here instead
    of changing the application's intentional environment-over-YAML precedence.
    No .env file, shell profile, or parent-shell environment is modified.
    """
    if any(not key.startswith("APRIL_") for key in overrides):
        raise ValueError("Cloud fixture overrides must use the APRIL_ prefix.")
    environment = {key: value for key, value in os.environ.items() if not key.startswith("APRIL_")}
    environment.update(overrides)
    with patch.dict(os.environ, environment, clear=True):
        yield
