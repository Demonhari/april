# Mac test recovery: worker startup and cloud fixture isolation

The Python 3.12 installation succeeded in the reported run. Its three failures
were two Tool Worker startup timeouts and one cloud-profile backend mismatch.
This change addresses those paths; it does not complete Developer Mode or packaging.

## Worker startup

The original manager polled 50 times at 20 ms, leaving about one second for a
cold Python process to import dependencies and publish its socket. The manager
now uses a monotonic deadline with a 10-second default. A constructor override
must be finite and in (0, 60] seconds. The readiness handshake remains
capability-authenticated and is bounded by the remaining startup budget.

An early child exit, rejected health response, unsafe endpoint, or expired
startup deadline still fails closed. Cancellation and validation failures now
also stop/reap an owned child. Existing external-worker and inode-validated
socket cleanup policies are unchanged. No sandbox or permission gate is disabled.

The regression worker is a deterministic subprocess that implements only the
health protocol. Those tests exercise actual process and Unix-socket lifecycles,
not the production executor's macOS sandbox or real model/provider readiness.

## Cloud test isolation

`tests/conftest.py` does not provide its environment fixture to the sibling
`cloud_tests/` directory, and unittest does not execute pytest fixtures. The
cloud integration test previously preserved host APRIL variables when setting
its cloud config. `APRIL_HOME`, `APRIL_RUNTIME_BACKEND`, or other local overrides
could therefore replace the intended temporary cloud profile.

A test-only context now removes inherited APRIL variables, sets the temporary
home and cloud config explicitly, and restores the original process environment
on both normal exit and exceptions. Unrelated environment variables remain.
The regression also exercises the complete integration test with deliberately
conflicting local settings. Application environment-over-YAML precedence and
the user's .env files, shell profiles, credentials, and local models are unchanged.

## Verification on the target Mac

Use the existing `april-dev-312` environment and an updated preview checkout:

```sh
conda activate april-dev-312
python -m pytest -q -o addopts='' tests/test_tool_worker_startup.py \
  tests/test_phase4a_jobs_workers.py cloud_tests/test_environment_isolation.py \
  cloud_tests/test_core_integration.py
python -m pytest -q -o addopts='' tests cloud_tests
```

The new startup tests can also run independently of the main pytest fixtures:

```sh
python -m unittest discover -s tests -p test_tool_worker_startup.py -v
python -m unittest discover -s cloud_tests -p test_environment_isolation.py -v
```

Thirteen focused tests passed on Linux/Python 3.13.5 in a partial source checkout:
ten subprocess/health-protocol tests and three environment-isolation tests.
The full Core integration regression and complete original suite were not run
there. Target-Mac acceptance, full-suite verification, Ruff and mypy remain
separate checks; no production or installer readiness is implied.

The attachment's Conda update notice and Starlette/httpx deprecation warning
were not the three reported failures. Do not upgrade the base Conda environment,
replace the locked dependency graph, or disable safety checks to hide them.

The DMG installer, updater, live coding-agent integration, and ChatGPT voice
bridge remain unfinished; a passing test suite is not an installable release.
