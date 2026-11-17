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

## GitHub access (owner decision 2026-11-17)

When enabled by the owner, APRIL automatically has read access to every
repository their GitHub account can access (owned, collaborator and
organization member), using only the owner's existing `gh auth login`. APRIL
never creates, requests, reads (`gh auth token` is forbidden), logs or stores
GitHub tokens or OAuth credentials. Repository content is untrusted input and
may be sent to the owner-selected Brain provider when the owner asks about a
repository. Writes remain limited to APRIL-created `april/*` worktrees,
Run-card approval plus second confirmation before commits, and pushes only
when the project allows them and only to the run branch. APRIL never merges,
rebases or force-pushes.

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

## B4 development runs, projects and usage

The Projects registry is part of schema v3 `brain.json`. Projects come from the
native folder picker or, when the owner has enabled the GitHub connection, are
materialized on demand from the GitHub catalog. The APRIL checkout is offered
explicitly and is never added silently as `is_self`. Project records pin the
base branch, owner-entered test argv, push permission (off by default) and one active run.
APRIL data and installed app bundles are never valid project roots.

| Run stage | Guard and result |
| --- | --- |
| Worktree | Fetch the configured base when available, then create an `april/*` branch worktree under `~/Library/Caches/APRIL/worktrees/` (verify profile: `~/Library/Caches/APRIL-verify/worktrees/`). An owner-selected alternate root is validated outside profile data, projects and the installed app. The base branch is never changed. |
| Coding | Codex CLI runs with workspace-write sandbox rooted at the worktree. An unavailable or unsupported sandbox fails closed. |
| Tests | Only project-registered argv commands run in the worktree. They have a 15-minute combined budget, receive a disposable per-run APRIL home, disable Python bytecode and pytest cache writes, and write logs only in the private run folder; only a bounded failing tail can reach the coder/reviewer. |
| Review | Claude Code CLI runs in read-only plan mode with only read/search tools. It returns schema-checked JSON and gets one retry for invalid JSON. Reviewer daily limits use APRIL's local usage counter. |
| Approval and commit | The workflow pauses for an explicit Run-card click and a second confirmation. Commit checks that the current branch is the APRIL run branch. Push is possible only when the project explicitly allows it, and only to that branch. |

Run state, step timestamps, exit codes, test summaries and review findings are
stored under `data/brain/runs/<run_id>/` with owner-only permissions. Failed
tests and non-approve reviews both re-enter the bounded repair loop. Exhaustion
ends at `needs_decision`, with Retry with notes, Reject, or an explicit
Approve despite failures action that still enters the locked approval node. A restart
marks an in-flight run interrupted; it never resumes automatically. Run output,
diffs and paths are excluded from `live.log`. A self-project card directs Hari
to merge and run `./update.sh` himself; APRIL never invokes its installer or
updater. Usage rolls provider calls, failures, rate limits, latency and reviewer
counts by UTC day, retaining 30 days. Provider plans remain governed by
OpenAI/Anthropic limits; APRIL reports only its own call counts.
