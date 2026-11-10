# APRIL v3 architecture

APRIL keeps conversation state, permissions and durable records in Core. External
providers perform all model inference; the owner selects the Brain roles and
approves consequential actions. Workflows are owner-editable free-form graphs;
Core validates each graph when it is saved and again before every run.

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
| B2 | Workflows canvas and Test (dry-run) tab. |
| B3 | Usage tab. |
| B4 | Fix-code workflow execution. |
| Later | Wake-phrase polish, camera presence using Apple Vision, and Touch ID approvals. |

## Workflow graphs (B2)

Each workflow has one trigger and typed nodes connected through named ports.
The offline canvas is intentionally free-form; safety comes from validation,
not from restricting what can be drawn. Node configuration is strict and
bounded, and templates accept only `{{input}}` and `{{prev}}`.

| Palette | Node types |
| --- | --- |
| Triggers | `trigger.voice_turn`, `trigger.text_turn`, `trigger.phrase`, `trigger.shortcut`, `trigger.manual` |
| AI roles | `ai.ask_role` for Everyday, Deep thinker, Coder, or Reviewer |
| Logic | `logic.if`, `logic.loop` (the only cycle), `logic.merge` |
| Output | `out.show`, `out.speak`, `out.notify` |
| Development | `dev.worktree_create`, `dev.run_tests`, `dev.show_diff`, locked `dev.approval`, `dev.commit_branch` |
| Memory | Read-only `mem.recall` |

The save-time and run-time validator checks one trigger, node/edge/port schemas,
cycles and loop limits, worktree-before-write and approval-before-commit paths,
voice-safe provider and fallback resolution, voice speech output, paid consent
and spend caps, the 40-node limit, and that approval nodes cannot be disabled.
Invalid graphs never execute. Role edits automatically disable workflows that
become invalid and show their validation status. Dry-run uses the same router
and validator but never calls a provider.
