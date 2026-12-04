# APRIL 2.2 — continuous work and richer interaction

APRIL 2.2 closes the local workflow gaps identified in the December comparison:
independent tasks, automatic continuation, reviewed setup, spoken interruption,
visual image editing, progressive document retrieval, richer editable files,
browser workflows, live connection checks and automatic remote-result import.
It keeps official ChatGPT sign-in, account-scoped history, native review and
explicit per-task tool grants.

## Changes in this release

| Area | Implemented behavior | Practical boundary |
| --- | --- | --- |
| Independent work | Up to four chats or scheduled reads run concurrently. Running tasks shows each task and stops only the selected chat. | A browser, coding workspace, native-app session, extension connection or speech output cannot be shared by conflicting tasks. |
| Automatic continuation | Work, Code and Research can continue from durable checkpoints with the same reviewed scopes. Choose segment and elapsed-time limits; defaults are four segments and twenty minutes. | Individual segments retain the existing tool budgets. The maximum is twelve segments / two hours. Uncertain actions, changed grants, repeated evidence and review/input requirements pause the task. No automatic restart after closing APRIL. |
| Runtime and dependencies | Setup exports a fixed, reviewable standalone Python program for the official Codex CLI or source-pinned npm/Python dependency preparation. It explains prerequisites and supports enabling execution for the selected coding folder. | Export does not install anything. Run the reviewed program separately in Terminal. Its network/package-script permissions never become runtime permissions. Custom package managers still need their own setup. |
| Publication follow-up | Persisted publications can be reopened and checked against their exact commit, with status/check/workflow evidence and PR links. | Missing API permissions or incomplete checks remain visibly incomplete. Publication, PR creation, merge and deployment keep their native review boundaries. |
| Voice | Optional spoken interruption uses one native voice-processing audio graph for microphone input and synthesized PCM output. It keeps interruption words, rejects detected playback echoes and supports session-only “Hey April” gating. Audio health reports the active route, input level and timing. | Requires supported Apple Speech and native voice processing. Unavailable processing fails closed; choose turn-based mode explicitly. No always-on wake service, uploaded microphone stream or cloud-audio fallback. Live audio quality requires a Mac test. |
| Image editing | Paint an edit region, sketch over a selected image, or start a blank sketch. Prepared edits are bound to the account/chat and become explicit next-turn attachments. Masked requests send actual source PNG and mask bytes. | Drawing does not submit a request. Generation/editing still needs a separate Images connection and exact native billing approval; model behavior may vary. |
| Memory | Unicode-aware matching, Tamil/Tanglish patterns and optional model categorization grounded in exact completed user-message quotes. Digests retain more distinct task constraints and state omitted coverage. | Suggestions remain pending until approved. This is bounded contextual recall, not permanent recall of every prior message or unreviewed personal inference. |
| Project knowledge | Search additional distinct passages with source-bound cursors. Read original PDF pages, DOCX paragraphs, XLSX rows, PPTX slides and text lines beyond the initial excerpt. Evidence UI exposes hashes and ranges. | Original document bytes remain limited to 8 MiB. Each read is bounded; OCR and extraction limits remain explicit. A completed range read is not a claim that the whole document was read. |
| Editable files | Reusable font/palette/page settings, document headers/footers, numbered lists, quotations, page breaks, worksheet layout and positioned editable slide text/shapes/images. | Data schemas remain validated. Formula and library-format limitations remain; custom scripts/macros are not executed. |
| Exact-file review | Export once, render successive page batches and save the same cached bytes. First/last and demanding layouts receive priority. Coverage reports actual rendered and remaining pages. | Rendering alone is not visual quality verification. Model image-budget omissions are separately reported. PDF needs a rasterizer; Office rendering also needs LibreOffice. Reviews expire after fifteen minutes. |
| Browser | Paginate controls beyond the first snapshot and page through longer text. Review exact field values plus one final button together. Use an unchanged screenshot for a reviewed canvas-only click. | New origins, sensitive-field exclusions and revalidation remain. Canvas clicks are limited to the approved main page, outside forms, within a ninety-second screenshot lifetime. Partial outcomes are never replayed automatically. |
| Provider setup | Guided setup and explicit live read probes for GitHub, Render, Gmail, Drive, Calendar, Slack, Notion, Dropbox and Microsoft. Results are content-free and bound to the current connection identity. | A successful probe establishes that one read succeeded, not that every scope, resource or write will work. Provider registration/consent is external. |
| Hosted results | Opt into bounded polling and idempotent import of completed jobs from your independently connected worker while APRIL is open. Sign-out, reconnection and changed settings invalidate in-flight imports. | No hosting, credentials or paid service is provisioned. The remote worker remains authenticated, account-namespaced and read-only. |

## Work controls

Open **Tools & options** in Work, Code or Research and choose **Keep working**.
Automatic continuation starts another segment only after saving the current
checkpoint and revalidating account, project, provider identities, runtime grants
and selected attachments. The selected deadline covers in-flight work as well as
the gap between segments. A deadline preserves partial output as incomplete
history. A manual Continue action remains available for a saved checkpoint.

The Running tasks panel provides chat-scoped cancellation. Ordinary text chats
and scheduled reads may proceed independently; conflicting use of the same
native resource is rejected with a clear wait/disable message. Native
confirmation dialogs are serialized so separate tasks cannot present competing
reviews at once. Account and connection changes still wait for active work.

## Setup and publication

**Setup** distinguishes stored configuration, runtime readiness and actual
provider checks. It makes no network probe merely by opening the panel. Select
the connected apps to check, then request a fresh read.

Dependency setup captures the current manifest hashes and selected-folder
identity. The exported program checks them again, sanitizes inherited environment
variables and shows the exact installation commands before asking the operator
to proceed. npm lifecycle scripts and Python source builds are disabled unless
explicitly selected. Setup is a standalone operation with ordinary user
permissions, separate from APRIL's restricted coding runtime.

The coding runtime still requires its supported readable-root sandbox, disabled
network and no escalation. It cannot silently use the setup program to expand
its access. Publication captures exact eligible local changes and matching
command evidence, rechecks them after native approval and creates a fresh
`april/review-*` branch. History and live CI checks now survive reopening the
publication panel. Creating a PR, merging and deploying remain distinct reviewed
operations.

## Voice and image sessions

Turn-based voice remains the default. Select **Spoken interruption** before
starting voice to use the shared native audio engine. This mode requires the
device's voice-processing path; changing audio devices ends the session instead
of continuing with unverified audio routing. The microphone remains local.
Echo suppression is conservative and can miss quiet speech; the explicit
Interrupt control remains available. **Wait for “Hey April”** applies only to the
started session and stops when that session ends.

Image marks stay local until you prepare them and submit the next turn. The
prepared edit has an opaque owner/chat-bound identifier, source hashes and real
mask/sketch assets. The Images request displays prompt, model, references and
settings for native approval. Generated images remain available for reuse,
inspection and native export. ChatGPT text sign-in does not supply API image
billing.

## Evidence and file review

The **Evidence** panel supplements the initial project excerpt with explicit
source selection, more passages and original ranges. Cursors invalidate when
their account/project/query or indexed source changes. The source is checked
again after parsing; a range cannot leak from a removed project link or switched
account. Reordered PowerPoint slides are read in presentation order.

**Review full file** caches one export and rasterizes bounded batches. **Next
pages** continues the same file, and **Save this exact file** writes those cached
bytes through a native destination picker. Export hashes and actual page
coverage remain visible. The model must also honor any image-input omissions
reported by the chat transport. All rendered pages and all visually inspected
pages are different claims.

## Remote-result delivery

The remote worker still runs only after independent provisioning described in
[REMOTE_WORKER.md](REMOTE_WORKER.md). Automatic import is a separate opt-in bound
to the specific saved worker connection. Polling reads at most the latest one
hundred job records and imports at most five completed results per pass, with a
forty-five-second request budget. It cannot submit work, retry a job, cancel
remote work, refresh server credentials or deploy infrastructure.

Imported results are deduplicated by account, endpoint and job ID. Incomplete
results imported manually remain incomplete history. Local polling resumes only
while APRIL is running and the matching connection/preference is still valid.

## Updating and validation

Quit APRIL, update the checkout and run `./run.sh`, or use `./update.sh` to rebuild.
The app version is **2.2.0**. Schema additions are additive; this release does not
delete existing chats, images, projects, credentials or the legacy branch.

Run `./verify.sh` for the offline suite. CI additionally requires runnable
Chromium for the composed UI, exercises the actual isolated preview container,
and builds Intel and Apple Silicon applications with packaged cryptography,
native framework imports and code-signature checks. Targeted new tests cover
real concurrent threads, deadline cancellation, scoped automatic continuation,
stale browser reviews, image mask bytes, native audio callback contracts,
progressive source reads, quote-grounded memories, immutable export coverage,
provider probes and remote-import races.

[ON_MAC_ACCEPTANCE.md](ON_MAC_ACCEPTANCE.md) gives the remaining live acceptance
steps. Offline tests do not certify real provider grants, paid image entitlement,
audio-device behavior or model quality. The existing cryptography build repair,
restricted container preview and independent signing/notarization workflow are
retained.

## External and product boundaries

A code update cannot grant hosted ChatGPT-only entitlements, provider application
registrations, cloud credentials, microphone/Accessibility permissions, Apple
Developer ID or hosting subscriptions. These require the owner's real accounts
and environment. APRIL remains a personal macOS application with optional
read-only remote work and encrypted folder/project transfer. This release does
not create mobile clients, a public sharing service, a synchronized hosted
account system or a live collaborative editor.
