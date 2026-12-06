# APRIL 2.8: responsibilities and coding continuity

## Persistent responsibilities

**Responsibilities** adds ongoing objectives to the workspace navigation. Each
record has a review interval and explicit links to up to ten existing work items
and ten existing schedules. The sidebar reports due reviews. Opening the panel
reads local saved state; it does not start a model request, read connected apps,
or enable background work.

The panel derives suggestions from due reviews, changed linked evidence, blocked
or failed work, saved review/approval states, ready prerequisites and schedule
monitor results. Its activity view joins linked work steps, monitor events,
owner review notes and next-action receipts. Existing schedules keep their
separately approved model, read scopes and background-agent settings.

The complete next-action workflow is:

1. Save an objective, choose linked evidence and a review interval.
2. Select **Prepare next action** to inspect the exact objective and bounded
   historical checkpoint that will become a work item.
3. Select **Queue this next action**. One SQLite transaction saves the standard
   queued work item and its responsibility checkpoint. Repeated submissions of
   the same revision/evidence return the existing item instead of creating or
   rerunning it.
4. Open **Work items** and run the task with the current model and selected
   permissions. Existing native approval, evidence ledger, work plans,
   checkpoints and continuation controls handle execution.
5. Review the result and record a responsibility review. This advances the
   review date; it does not mark linked tasks complete or certify their claims.

Review, edit and queue operations reject stale revisions or changed source
evidence. A paused responsibility makes no next-action suggestions. Removing a
responsibility preserves linked work, schedules and chats. Records and all
queries are account scoped. Up to 50 responsibilities are supported, with the
latest 100 reviews and 100 action checkpoints retained per responsibility.

These are local proactive suggestions and checkpointed work coordination.
Responsibilities do not add an autonomous background agent, new connector
grants, automatic external writes or remote execution.

## Repository retrieval

**Coding workspace → Find relevant source** searches the explicitly selected
folder. Matches include their path, line excerpt and exact SHA-256 file hash.
The read is limited to 600 eligible text files, an 8 MB search corpus, 160 ranked
passages and 20 displayed matches. The existing workspace path policy excludes
credential paths, symlinks, dependency directories, binary files and files above
the editor limit. Changed matched files cause the lookup to fail for refresh.

Exact symbol, path and keyword matches work locally. The optional sentence
similarity checkbox uses the existing installed macOS embedding adapter; it
downloads no model and makes no inference request. The UI reports actual keyword
fallback when a usable local embedding is unavailable. Similarity is retrieval
relevance, not confidence in an answer or complete repository coverage.

## Failure investigation and repair

**Read current failure evidence** consults existing command receipts whose
before, after and final source digests match the current eligible source. Only
the latest receipt for each command and working directory is considered. A later
successful receipt supersedes the earlier failure for that same command on that
same source; changed source does not inherit a previous pass or failure.

The panel displays actual error excerpts and a suggested investigation category
such as missing dependencies, assertion failures, syntax/type errors, permission
denials or timeouts. These deterministic hints do not establish root cause.

**Prepare repair task** shows the source-bound task before execution. **Review
and run repair** requires the separately enabled restricted runtime for the
same folder, an available selected model, and native confirmation. The account,
workspace identity, runtime grant, current source and selected failure receipt
are rechecked after approval. Main-composer files and folder snapshots are left
pending and are not included in this separately reviewed repair. The task uses
the existing execution path and its
text checkpoint/receipt lifecycle. It preserves the network/escalation policy
and stops at a local reviewable result; it does not publish or merge changes.

## Isolated Git worktree setup

**Choose destination and export setup** selects a destination parent with the
native folder picker, reviews the source commit and file count, then saves a
standalone Python program with the native save dialog. Exporting does not create
or run a worktree.

The owner runs the program with Python 3.11+ in Terminal and explicitly confirms
`CREATE WORKTREE`. The program:

- Pins the original checkout, Git directory, worktree metadata parent and
  destination parent identities; rejects common-directory indirection and
  symlinked metadata before mutations; checks the reviewed HEAD before and
  during setup; expires after 24 hours.
- Creates a fresh detached Git worktree at the reviewed commit. Uncommitted
  edits remain in the original folder.
- Registers with `--no-checkout`, initializes its index with `read-tree`, then
  writes raw committed blobs with exclusive descriptor-scoped writes and hash/
  size verification. Hooks and checkout filters never run.
- Disables Git network protocols, credential helpers, submodule recursion and
  hooks. No project command, dependency installation or test is run.
- Refuses an existing destination, stale HEAD, replaced folder, unsupported
  tracked symlink/submodule/private paths, more than 1,500 files, files over
  8 MiB, or more than 64 MB of committed source.
- Reports a possible partial folder/registration on failure. It never retries,
  removes a worktree automatically or overwrites an existing folder.

After successful setup, choose the new folder in Coding workspace and separately
enable Local work for it. APRIL retains **one active local coding task**. The
worktree provides isolated working files; it does not introduce parallel coding
runtimes or a cloud execution service. Git metadata is shared with the original
repository, as with ordinary Git worktrees.

## Validation

Offline tests cover responsibility ownership, stale evidence/revisions,
transaction rollback, queue idempotency, restart persistence, source retrieval,
real source-bound failure receipts, native review cancellation and changed
account/runtime/workspace grants. Exported worktree tests use actual local Git
repositories, hostile smudge/process filters and a post-checkout hook, exact
binary bytes and executable modes, stale HEAD, replaced parents, cancellation
and existing destinations.

Composed browser tests cover prepare/queue/run separation, inert source text,
exact digest arguments and late responses after account/workspace changes.
These tests require the project's pinned Playwright browser environment. No live
macOS picker, sandbox, provider or plan-allowance validation is implied by these
offline checks.
