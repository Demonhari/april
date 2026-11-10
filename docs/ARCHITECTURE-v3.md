# APRIL v3 architecture

APRIL keeps conversation state, permissions and durable records in Core. External
providers perform all model inference; the owner selects the Brain roles and
approves consequential actions.

## Layers

| Layer | Responsibilities |
| --- | --- |
| Mac app shell | Wake phrases, Apple on-device dictation, macOS `say`, orb with hidden chat, and the APRIL Brain screen. |
| APRIL Core (no AI inside) | Rules-first router, owner-private `brain.json`, locked rules, memory, tasks, tools, and the L0–L5 permission engine. |
| AI roles on subscriptions | Everyday brain: ChatGPT plan and fast model for every voice/text turn. Deep thinker: ChatGPT plan and a larger model. Coding worker: Codex CLI in a git worktree. Reviewer: Claude Code CLI, read-only and limited to a few calls per day. |
| Owner | Approves consequential actions and all commits. |

## Default workflows (B2–B4)

| Workflow | Planned behavior |
| --- | --- |
| Voice chat | Everyday brain answers; the shell uses on-device dictation and macOS speech. |
| Text chat | Everyday brain answers through the same APRIL Core conversation. |
| Deep think | The owner explicitly asks the Deep thinker for a larger reasoning pass. |
| Fix code | Codex works in a branch worktree → tests run → Claude reviews → at most two fix rounds → owner approves the locked result → commit to the branch. |
| Second opinion | The owner explicitly requests an independent review from another selected provider. |

## Locked rules

- No paid API request without explicit consent and configured spend caps.
- Voice never uses CLI lanes.
- Code changes run only in a worktree on a branch.
- The owner approves before any commit.
- APRIL never reinstalls itself.
- The permission engine overrides every workflow.
- APRIL never silently switches to a provider the owner did not choose.

## Build order

| Phase | Scope |
| --- | --- |
| B1 | Brain roles configuration and the Roles tab. |
| B2 | Workflows tab. |
| B3 | Test (dry-run) and Usage tabs. |
| B4 | Fix-code workflow execution. |
| Later | Wake-phrase polish, camera presence using Apple Vision, and Touch ID approvals. |
