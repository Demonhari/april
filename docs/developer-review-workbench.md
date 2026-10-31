# APRIL Developer: proposal review workbench

The Developer page now opens a **read-only review workbench** for existing
completed \`review\` tasks. It uses their already-saved plan, source snapshots,
agent summaries, timeline, and generated proposal files. **No new Claude/Codex
calls are made when opening or switching review tabs.**

## Review workflow

- **Changed files** is the default tab. Select a frontend or backend file
  to inspect a server-computed unified diff, proposed source or original
  snapshot. Added and removed lines are colour-coded, with line numbers.
- **Overview** displays separate Codex backend and Claude frontend summaries,
  Claude's integration review, and recorded task events.
- **Architecture** displays the original proposed design and role assignments.
- **API contract** displays the planned interface, clearly marked as untested.
- **Verification** displays manual test instructions, exact no-execution/
  no-deployment status, and the private local artifact path.

The header displays *actual recorded values*, including proposed file count,
line additions/deletions, model calls and an explicit **Tests: Not run**.
An unreadable artifact is shown as unavailable; it is never marked verified.

The localhost Core API provides a bearer-authenticated,
development-only, loopback-only read-only endpoint:

\`GET /developer/tasks/{task_id}/review\`

To inspect one proposed file (the path must already appear in the saved task):

\`GET /developer/tasks/{task_id}/review?file=frontend%2Findex.html\`

For safety, the endpoint reads only task-owned bounded text files from the
owner-controlled private review preview directory. It rejects traversal,
symlinks, malformed IDs, unknown file names and unexpected file types. It
never accepts a requested absolute filesystem path. The UI inserts all
untrusted model outputs with \`textContent\`, not parsed HTML.

**This is not a code approval/merge tool.** APRIL does not execute generated
files, run generated tests, apply the patch, commit, push or deploy. A future
integration may add explicit reviewed actions through APRIL's authoritative
permission engine. The existing one-time source-snapshot approval prior to
agent calls remains unchanged.

The workbench supports previously completed proposals; no rerun is necessary.


## Human review notes

The **Verification** tab now has a reviewer-notes editor with explicit
**Mark as inspected**, **Needs changes**, and **Reject proposal** actions.
These save a bounded annotation into APRIL's local SQLite database via
\`POST /developer/tasks/{task_id}/review-feedback\`. They do not change task
execution state and are **not tool-execution approvals**. No AI rerun, Git
operation or deployment occurs when saving a review decision.

Recorded notes can be revised later by the local authenticated owner;
original proposal files, test evidence and source snapshots remain unchanged.
