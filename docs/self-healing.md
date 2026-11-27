# Fix code self-healing

Status: implemented (owner decision 2026-11-27, recorded in `AGENTS.md`).

When a Fix code run fails, APRIL keeps working on it within a budget you set,
instead of stopping at the first failure. Every attempt is visible on the Run
card, and the locked owner approval still decides every commit.

## How a failure is handled

Each attempt ends in a recorded state with a fixed reason code. APRIL never
reads provider output to decide what to do.

| Failure | Examples | What APRIL does |
| --- | --- | --- |
| Transient | `cli_timeout`, `cli_failed`, `cli_output_invalid`, `rate_limited`, `timeout`, `worktree_create_failed`, `branch_exists` | Waits (20 s × attempt; 5 min × attempt for rate limits), then resumes from the step that failed, in the same worktree and branch. |
| Checks | `checks_not_approved` (tests or review still failing after the workflow's repair rounds) | Asks the coder lane for a read-only diagnosis, then gives the coder fresh repair rounds with that plan. If the next attempt fails the same way (same failing tail and findings), healing stops with `no_progress`. |
| Owner | `cli_not_signed_in`, `cli_not_found`, `cli_cannot_sandbox`, `project_run_active`, `validation_failed`, cancel, reject | Never retried. The Run card explains the reason and offers the fix (for example **Reject blocking run**). |

Healing stops when the attempt count or the time budget runs out
(`healing_budget_exhausted`). The run then stays in `needs_decision` (checks)
or `failed` (transient), with **Retry from last completed step** available.

## Settings

APRIL Brain → Workflows → **Self-healing for Fix code**, stored owner-private
in `data/brain/healing.json` (0600):

| Setting | Default | Range |
| --- | --- | --- |
| Heal failed runs automatically | on | on/off |
| Maximum attempts | 3 | 0–6 |
| Time budget | 90 minutes | 10–480 |
| Diagnose test or review failures before retrying | on | on/off |

API: `GET /brain/healing`, `PUT /brain/healing` (422 with
`healing_attempts_invalid`, `healing_minutes_invalid` or
`healing_settings_invalid`).

## Guarantees

- Healing never passes the locked approval node, never commits, pushes,
  merges or reinstalls APRIL.
- Cancel works at any time, including while APRIL is waiting to retry.
- After each attempt, APRIL signals the attempt's cancellation event, so a
  Codex or Claude Code process left over from a timed-out step is stopped.
- Diagnosis text is untrusted model output. It is shown on the Run card and
  passed to the coder as advisory context only.
- `live.log` records only fixed codes: `workflow.heal` with
  `healing | retry | stopped`, the reason code and the attempt number.
- Verify scratch projects (`is_scratch`) never heal, so `make verify-live`
  stays deterministic.

## Related fixes that shipped with healing

- The workflow engine no longer cuts coding off after 120 s. Coder and
  reviewer steps get `2 × 900 + 60` seconds, above the CLI's own limit.
- Runner and CLI failures keep their fixed reason codes in `live.log` and on
  the run, instead of all being reported as `provider_unavailable`. The failing
  node type is logged too.
- A run blocked by another open run records `blocking_run_id`.
- An unexpected exception marks the run `failed / internal_error` instead of
  leaving it stuck in a working state that blocks the project.

## Self-project auto-land

Owner decision 2026-11-27. When **Land APRIL's own fixes on main
automatically** is on for the APRIL self project (APRIL Brain → Projects →
Edit APRIL), a run that passes the owner's tests and gets an explicit
`approve` from the reviewer does not wait for your tap:

1. The approval node passes automatically (`auto_approved: true` on the run).
2. APRIL commits on the run's `april/*` branch.
3. It fetches `origin/main`, checks the run branch already contains it, and
   runs `git push origin HEAD:refs/heads/main`: a fast-forward with no force,
   no merge commit and no rebase.
4. The Run card shows **Landed on main · <sha>**. Install it with `./update.sh`.

If `main` moved during the run (`main_moved`) or the push fails, the commit
stays on its branch and the card says why. Failing tests, a review that is not
an explicit `approve`, a skipped review or "approve despite failures" always
fall back to the normal Run-card approval. Other projects can never auto-land.
Combined with self-healing, a self-fix keeps going until it lands or the
healing budget runs out.

## Asking in plain language

Fix code no longer needs messages to start with `fix:`. A text message such as
"there's an issue when starting a new chat, let's use april to fix april" is
recognised by fixed rules in `services/brain/fix_intent.py` (no model call)
and starts a Fix code run on the APRIL project:

- References to APRIL's code ("april git repo", "april's code", "your code",
  "fix yourself", "let april fix …") plus a problem word ("issue", "bug",
  "broken", "error", "fix", …) select the APRIL self project for that run.
- A registered project named together with an action ("fix", "look into",
  "debug") and a code noun ("repo", "code", "app") selects that project.
- "in April" and other uses of the month or the name never count.

If the APRIL project is not registered yet, the request itself registers it,
using `~/Documents/my_git/april`, default tests (`make desktop-js` plus the
Brain pytest suites when `.venv` exists), and a note in the reply. If that
checkout does not exist, APRIL says so and opens APRIL Brain settings. Voice
turns never start Fix code.

Auto-land also requires at least one test command that ran and passed.
