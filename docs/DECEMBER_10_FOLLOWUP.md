# Desktop follow-up: reliability and selected-source routing

This pass fixes the five concrete defects identified after 5e296391 and improves
local source routing without altering account, execution or write permissions.

- A long current request retains both its opening and final wording in the
  bounded retrieval query, with room for selected verbatim middle constraints.
  The actual model message is unchanged. This does not make recall exhaustive.
- Saving an identical normalized assistant profile is a no-op; stale revisions
  still fail and substantive edits still invalidate the reviewed default.
- Completed and paused schedule summaries do not describe a future run.
- Research audit history can page through older saved receipts without loading
  an unbounded history. Cursor pages remain account/chat scoped. Malformed
  records are skipped without concealing the next page; original receipt hashes
  are still checked.
- Newly reviewed daily briefings preserve the equivalent wall-clock time in the
  saved IANA timezone. The first run picker remains Mac-local; review shows
  the corresponding recurrence in the briefing timezone. Spring-forward gaps
  shift by the gap, fall-back times run once, and missed dates are skipped.
  Existing elapsed-interval briefings are not silently migrated. Pause/remove
  and review a replacement to adopt the wall-clock rule.
- Named-source hints rank already registered routes first and recommend
  relevant connected apps. They do not auto-connect or expand a tool grant.
- Linked real-time audio supports separately reviewed, simultaneous tasks in
  independent saved conversations. Select the separate conversation option;
  it copies no source conversation history or project. The existing four-task
  and exclusive-resource limits apply. A task picker preserves exact worker
  status, results and separate reviewed transfers to the originating audio chat.
  Captions remain ephemeral until explicitly saved. Recent finished task views
  expire after fifteen minutes; their ordinary saved chats remain.

## Scope and acceptance

The larger comparison includes independent hosted browser/coding sessions,
email ingress, shared-account collaboration, hosted storage, live maps,
provider registrations, autonomous voice-driven tool invocation, expanded file limits,
locked conversations, and full Office editing. Those are not implemented by
this reliability batch. The local desktop security boundaries remain intact.
Real response quality requires matched captures and live Mac/provider checks.

Run ./verify.sh and inspect exact-commit CI. New tests cover the above behavior
with offline fixtures; live service and device performance are not inferred.
