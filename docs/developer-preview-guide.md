# APRIL Developer Mode — local proposal preview

APRIL now has an **opt-in local Developer page**, not a cloud coding executor or
production-autonomous software factory. The local proposal workflow is implemented, but it is not a production
autonomous coding executor. The Mac app also provides a separately verified,
explicit opt-in Claude Code subscription lane for tool-free everyday chat.

In a local checkout, use Python 3.11–3.13 and enable the page explicitly:

\`\`\`sh
APRIL_DEVELOPER_ENABLED=1 run april --fake desktop
\`\`\`

The owner-installed personal Mac preview enables this local page automatically.
Cloud edition, remote devices and the phone clients do **not** get developer
capabilities.

1. Enter a small, disposable Git repository (120 eligible tracked files,
   180 KiB total maximum), a task, and nonoverlapping frontend/backend paths.
2. APRIL records a bounded source snapshot. No models are called before
   owner approval. Inspect its actual contents and approve the exact digest.
3. APRIL uses the locally installed Claude Code CLI with your subscription
   to plan and define the API contract; Codex CLI proposes backend text; Claude
   proposes frontend text and reviews alignment. Four calls maximum.
4. APRIL writes a **private preview** under the local APRIL home, plus an
   inspectable unified diff and an unexecuted manual test plan. The original
   repository remains unchanged. The result must **not** be reported as tested,
   pushed, deployed or complete.

Official CLI sign-in is required. Existing subscription limits apply; no
automatic API key fallback, purchases, credential export, or billing upgrade.
CLI binaries are found on known local paths. Providers run with restrictive
flags and a private working directory; this is **not a sandbox for hostile code
or a replacement for operating-system isolation**.

The Local Developer API requires the normal APRIL bearer token, loopback
client/server access, a development profile, CORS disabled, no cloud config,
and explicit opt-in. It exposes no arbitrary shell, Git mutation, or deployment.
Unknown actions and unapproved requests fail closed.

Remaining milestones before final release: real Claude and Codex subscription
acceptance on the owner's Mac, project-scale context selection, verified Git
worktree edits/integration, running generated tests inside a proven isolation
boundary, bounded repair rounds, human-approved commits/pushes, reliable Mac
release signing/notarization, ChatGPT voice plugin connection, and full cloud +
phone acceptance. Never describe a proposal as a finished website.
