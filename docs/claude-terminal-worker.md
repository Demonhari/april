# APRIL Claude Terminal worker (macOS personal preview)

Claude Code can show `Not logged in` when APRIL's Core API is started from
a GUI app even though an identical restricted CLI call succeeds from Terminal.
APRIL does not export OAuth tokens or alter Keychain access controls.

In Terminal, with the reviewed APRIL source checkout:

```sh
conda activate april-dev-312
cd /Users/hari/Documents/my_git/april-developer-check
./start-claude-bridge.sh
```

Keep Terminal running. Open APRIL.app normally and use
**Developer → Check provider sign-in**. Once the official CLI reports a
subscription login inside the Terminal worker, APRIL reports
`execution_context: terminal_worker` and `subscription_authenticated: true`.
Claude planning/frontend/review requests are then delegated to the worker,
rather than attempted in APRIL's GUI-launched process.

The bridge uses an owner-only Unix-domain socket (no TCP network endpoint).
The only supported operations are `status`, bounded and tool-free
`generate`, and `cancel`. Original APRIL exact-snapshot approval,
no model-initiated approvals, and proposal-only restrictions remain.
No files from the original Git project are written, tested, committed,
pushed, or deployed in this preview.

Press Ctrl+C to stop the worker. Do not close that Terminal before tasks
finish. No paid API-key fallback is enabled. The CI test uses fake agents;
**live Claude Code authentication and actual generation must be checked
on the owner's Mac**.

An alternative for a one-off diagnosis is launching the installed
`~/Applications/APRIL.app/Contents/MacOS/APRIL` executable directly from
Terminal after quitting APRIL and stopping its private services.
