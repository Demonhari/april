# APRIL 2.8: continuous context, responsibilities and a local workspace

Version **2.8.0**, build **20800**, extends the personal macOS app across the
eleven areas in the capability comparison. The changes are additive to APRIL
2.7. They use the existing ChatGPT sign-in, account-scoped SQLite store, native
review controls and explicit per-turn tool selection.

## What changed

| Track | Implemented behavior | Where to use it |
| --- | --- | --- |
| CP1: request intelligence | Bounded literal request checklists for compound tasks; earlier goals and accepted constraints feed follow-up retrieval, task guidance and effort selection. The original submitted message is unchanged. | Ordinary conversations; request/context preview under Tools. |
| CP2: composer | Opt-in local draft completions, with delayed computation, Tab/click acceptance and Escape dismissal. No extra model call is made. | Tools → Composer and context; then type in the composer. |
| CP3: memory/context | A source-linked memory revision timeline, exact revision restoration and clear coverage for relevant current-chat context. | Memory → Timeline; Tools → Inspect request context. |
| CP4: ongoing responsibility | Durable objectives linked to existing work and schedules; due reviews, blocked/changed evidence, a linked activity trail, and an evidence-bound next action queued once as ordinary saved work. | Responsibilities. |
| CP5: browser recovery | Fresh control search by label/name/role, accessible labels, disabled/read-only state and ambiguous-match warnings. A changed page never reuses old action IDs. | Enabled Browser, through `find_controls`. |
| CP6: interactive output | Offline geographic coordinate views, rotatable 3-D point/wireframe views and local parameter sweeps for scenario calculations. | `april-map`, `april-plot3d` and existing `april-scenario` response blocks. |
| CP7: voice | Saved, fast, adaptive and manual turn endings; bounded manual transcript hold; actual local timing summaries for completed turns. | Voice → Voice turn endings and Check voice audio. |
| CP8: Space | Versioned local Markdown pages, editable workbook grids and slide decks, response artifact import, source links/checks, explicit source refresh and native exports. | Space. |
| CP9: plugin packages | Reviewed JSON import, versioned instruction skills, connection setup guidance, local readiness, history/restore, export and removal. | Capabilities → Plugin packages. |
| CP10: coding | Bounded repository retrieval with exact source hashes, failure-receipt analysis, a source-bound repair workflow and a reviewed standalone worktree setup program. | Coding workspace → investigation and worktree controls. |
| CP11: verification | Regression coverage for the new stores, stale evidence/reviews, input bounds, cross-account isolation, exported Git worktree behavior, composed UI and native packaging. | `verify.sh` and the exact commit's required CI jobs. |

## Context and composer behavior

Short references such as “do that” and longer explicit continuations can retain
the current conversation's goal and up to six relevant earlier constraints,
along with the recent tail. Retrieval examines at most eighty bounded completed
user messages from the current chat. Explicit topic resets delimit the history.
The context preview identifies the exact source fragments and its coverage.
Retrieval does not turn on memory, project knowledge or another provider.

Task guidance now includes bounded exact-quote request requirements where useful.
This makes multi-part instructions visible to the selected model; it is not a
verification that the model obeyed them. Catalog-supported effort selection and
manual effort preferences still apply. Standalone requests retain their full
guidance text instead of being shortened to the retrieval query budget.

Composer completion is off initially and saved per account. It runs locally after
a 240 ms typing pause. Suggestions are bound to the account, chat, exact draft
and caret state. Changed drafts, account/chat switches, input-method composition
and dismissal invalidate stale suggestions. Accepting a completion edits the
composer; it does not send a request or select tools.

Memory history retains up to forty revision snapshots per memory record. Records
that predate the feature are marked as first observed rather than given invented
historical revisions. Restoring a previous approved wording uses a new current
revision and checks both the selected snapshot and the current memory revision.
Existing project scope, expiry, conflict and approval rules still apply. Deleting
a memory also deletes its associated timeline.

## Responsibilities and next actions

A responsibility stores an objective, a review interval and explicitly selected
work/schedule links. It survives restarts. Due status and changed evidence are
derived from those actual local records, not inferred from an assumed outcome.
The existing scheduler remains responsible for scheduled reads and the existing
work engine remains responsible for execution.

Preparing a next action captures the exact objective and current linked evidence.
Queuing it creates a regular saved work item and a durable responsibility receipt
in one database transaction. Reusing the same evidence-bound review returns the
existing queued action rather than duplicating work. Source or responsibility
changes invalidate a pending review. The new item runs through the existing tool
selection, budgets and reviewed-action controls.

This is a persistent personal work organizer. It does not create a new unattended
write authority, an always-on cloud agent or an extra hosted scheduler.

## Browser recovery

`find_controls` searches a bounded range of current interactive controls by
ordinary label, name, tag or role words. Start with offset zero and follow
`coverage.next_offset` when supplied. A zero-match range does not prove the full
page has no matching control. Search returns fresh control IDs and invalidates
the previous set; it does not activate a match.

Labels now include associated HTML labels and `aria-labelledby` text. Inherited
fieldset disablement, explicit disabled/read-only state and duplicate labels
are exposed. Every subsequent action still rechecks the selected page/frame and
the exact control metadata before and after native approval. Existing credential
exclusions, origin restrictions, handoff behavior and uncertain-action barriers
remain in force. There is no automatic replay after a page rerenders.

## Interactive outputs and Space

Geographic views accept up to two hundred supplied latitude/longitude points,
with groups, descriptions and optional source links. Filtering and fit-to-points
work offline. They are coordinate visualizations, without map tiles, geocoding,
route planning or live location.

The 3-D component accepts up to three hundred finite points and six hundred
validated edges. The local view supports rotation and point inspection with an
equal scale across all three axes. Data coordinates, labels, units and assumptions
remain visible; a supplied sketch is not presented as a measured scientific model.
Scenario sweeps sample one declared bounded input while the other inputs stay
fixed. The existing arithmetic allowlist remains the evaluator.

Space provides structured editors for pages, workbook cells and slide content.
Items belong to the account and their saved project, with a Personal Space for
ungrouped conversations. Deleting or moving the originating chat preserves the
item, history and saved source snapshots; unavailable sources are labeled.
Updates use an explicitly open saved conversation in the item's project, with
immutable version history and revision checks. Response artifacts can be imported
or explicitly applied to a selected item. A revision request prepares a composer
draft; the user sends it and chooses tools normally.

Source links retain local revision/hash evidence. Check sources reports changed
or unavailable local sources; refresh updates only the selected source snapshots.
Neither action silently fetches an external service. To refresh remote evidence,
first run the explicitly authorized source read in chat, then link the resulting
local evidence. Native-selected exports reuse the existing document, workbook
and presentation exporters.

Space has bounded per-item, history and total-storage limits. It supports text and
data; transient response attachment indices are not persisted as though they were
durable image assets. It does not provision public links, a collaboration server
or multi-user editing. Existing selective transfers retain their documented
formats; these new records are not automatically added to a transfer.

## Voice controls and measurements

The default uses the existing saved pause setting. **Fast** uses a pause of at
most 0.8 seconds and a shorter bounded finalization wait; it may end a slower
phrase early. **Adaptive** can extend the saved pause up to four seconds using
recent local transcript-update cadence. That is a heuristic, not audio-based
speech detection or a claim of semantic understanding.

**Manual** waits for Send speech. If the recognizer produces a final result or
the fifty-second utterance limit is reached, recognition stops and the transcript
is held. In turn-based mode the recognizer's microphone stops; in spoken-interruption
mode its shared audio engine keeps the microphone active until End voice.
The held text is submitted only by Send speech;
End/cancellation discards it. Late callbacks cannot replace or submit held text.
This setting is selected for the session, separately from conversation style,
spoken interruption and optional session-scoped wake listening.

Check voice audio now summarizes up to sixty completed turns in the current
session: first transcript, finalization and turn duration, with sample counts,
median and p95. Samples contain no transcript or microphone audio and are not
persisted. The last session's summary remains available in memory for the same
account until another session or account reset. Partial-transcript fallback is
identified when the recognizer's finalization wait expires.

First-transcript time includes time spent speaking; finalization time starts
after endpoint detection. Manual review wait is reported separately and excluded
from recognition duration/finalization; an unobserved endpoint has no timing sample.
These are not model response latency, hardware benchmarks or measurements of
ChatGPT voice. Device routing, actual recognition quality and timing must be
checked on the owner's Mac. The existing optional real-time audio service still
requires its own API setup and billing; ordinary text remains on ChatGPT sign-in.

## Data-only plugin packages

An imported package is a UTF-8 JSON file up to 128 KB. It declares a package ID,
version, title, description, instructions and optional connection/provider hints.
The preview displays the exact instructions, version changes and SHA-256 digest.
Installation requires a one-use native review bound to the account and current
package revision. No import fetches a URL, installs code, connects a service,
enables a tool or changes the active turn's selections.

The package owns an ordinary instruction skill, which must be selected for each
turn. An update cannot overwrite a skill the owner edited or removed separately.
Removal keeps locally edited skills and independently connected services. A
changed manifest requires a different version; up to twenty package revisions
support reviewed restoration. The package limit is fifty per account.

Readiness compares local connection definitions and tool allowlists. It does not
claim credentials or remote access were verified. Set up each recommended service
through the existing native credential/OAuth flow and inspect its allowed tools.
Provider checks remain an explicit action in Setup. There is no public marketplace
or arbitrary executable plugin loader.

See [the package format](docs/PLUGIN_PACKAGES.md) and
[the example package](examples/research.april-plugin.json).

## Coding investigation and worktrees

Repository retrieval reads only the selected workspace, reports bounded coverage
and returns exact file hashes with excerpts. Optional native semantic matching
has an explicit fallback. Failure analysis consumes actual command receipts;
it distinguishes a failed command from an independently established failing test.
Preparing a repair binds the prompt to the current source and failed receipt.
Running it rechecks the account, selected workspace, runtime grant and evidence
after native confirmation.

The worktree workflow exports an inspectable standalone Terminal program after
the owner selects a new destination. APRIL does not execute an unrestricted shell
inside its process. The program checks its pinned source/HEAD and destination,
creates an isolated detached worktree and materializes ordinary committed files
without repository hooks or checkout filters. It rejects protected paths,
symlinks/submodules and replaced destinations/metadata. Existing source edits
are left in the original checkout. A new worktree must be selected and enabled
as its own coding workspace before APRIL uses it.

This supplies practical local isolation. It does not create a hosted coding VM
or multiple independent unrestricted execution agents. Existing reviewed branch
publication, exact-source CI checks and deployment rules remain unchanged.

## Validation and boundaries

Run `verify.sh` and inspect the exact commit's CI. The offline suite exercises
data validation, revision/owner isolation, stale source changes, privacy bounds,
manual voice state transitions, actual local Git operations and UI contracts.
CI additionally requires real Chromium UI tests, both macOS package builds and
the existing isolated-preview/native smoke checks.

No authored test case or synthetic adapter result is a live model/device score.
Use [ON_MAC_ACCEPTANCE.md](ON_MAC_ACCEPTANCE.md) and the existing response
evaluation workflow for matched real captures. This release does not supply
provider entitlements, signing/notarization credentials, hosted browser/coding
machines, public sharing, multi-user coediting, continuous camera capture or a
mobile app. Those require separate platform work or service configuration; they
cannot be completed or truthfully verified by this desktop source change alone.
