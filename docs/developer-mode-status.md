# APRIL Developer Mode — partial foundation, not an installable release

This branch does **not** deliver the requested Mac installer or a working
Claude/Codex development app. `main` and the existing Cloud Edition remain unchanged.
Do not describe this change as a completed Developer Mode, DMG, or production release.

## Included in this change

- Standalone task records with exact-payload digest checks, expiring single-use
  approvals, one-running-task enforcement, cancellation, events and explicit
  interruption recovery. An unapproved task cannot transition to a completed result.
- Small filesystem primitives that reject traversal, linked inputs, special files,
  binary/oversized text and selected sensitive-file categories; new-file writes
  never overwrite existing files.
- A bounded trusted-process helper with argv-only execution, output and time limits,
  cancellation and process-group cleanup.
- 46 offline standard-library regression tests. No API keys, subscriptions,
  microphones, models, cloud resources or live provider calls are needed.

These modules are intentionally **unregistered**. They do not change APRIL's existing
configuration, API routes, permissions, cloud worker capabilities, or application
startup. No Claude/Codex adapter or orchestration workflow is activated or shipped
in this subset.

## Run only the foundation tests

From this branch's repository root, using Python 3.11–3.13 on macOS or Linux:

```sh
python3 -m unittest discover -s tests/developer -p 'test_*.py' -v
```

The tests create disposable temporary directories and run harmless Python fixture
processes. They do not call Claude or Codex or change your existing repositories.
Tests are under `tests/` so the normal pytest suite also discovers them.

Local verification during authoring: **46 passed on Linux / Python 3.13.5**.
This is isolated evidence for these new primitives, not a run of APRIL's original
full regression suite. Ruff, mypy, the native Mac build, real CLI authentication,
live inference, audio and UI acceptance have **not** been verified for this change.

## Not implemented or delivered

- Root `./install.sh`, a genuine runtime-complete `.dmg`, and root `./update.sh`.
- A native Developer Mode window or integration into the existing desktop interface.
- Claude architecture/frontend and Codex backend delegation, workspaces, integration,
  test execution, bounded repair rounds and final evidence reporting.
- The authenticated ChatGPT bridge, voice invocation and remote development dispatch.

A repository write for the installer/UI bundle was blocked by the connected tool's
safety checks during authoring. Those files were not published. The existing
`apps/runner/release_tools.py` application builder creates a launcher that expects
an installed `run` command or importable Python modules; enclosing that launcher
alone in a DMG would not be a self-contained installation.

## Required integration and release gates

Use APRIL Core's existing `ToolExecutionContext`, deterministic permission engine,
audit recording and exact-action owner approval. The prototype Store does not
identify or authenticate its caller; a payload hash is not an authorization token.
Recovery must only run after exclusive worker ownership is established. SQLite
records and filesystem permissions do not protect against a hostile process with
the same user's privileges. Secret detection is best-effort, not a guarantee.

`run_process` is a trusted internal primitive, not an arbitrary-shell tool or an
untrusted-code sandbox. Process-group termination cannot contain a process that
creates a new session. Do not execute generated code, expose this helper over the
network, or grant agents access until APRIL's isolation and permissions are integrated
and tested. File roots must come from trusted project grants, never model text.

The eventual installer must build a genuine macOS image with its required runtime,
resources and architecture verified on the target Mac. Keep credentials, memory,
models, logs and generated artifacts outside the application bundle and Git.
The updater must preserve data, refuse unsafe branch/working-tree changes, stage
and validate before replacing the app, support rollback, and never disable macOS
security checks. Test install, launch, restart, update failure, rollback, and paths
containing spaces on a real Intel Mac before calling the requested workflow ready.
