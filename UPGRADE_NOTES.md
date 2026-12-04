# APRIL 2.1 workflow upgrade

This release connects the capabilities added in APRIL 2.0 into longer, reviewable
workflows. The application remains a personal macOS client using official ChatGPT
sign-in, account-scoped local history and explicitly enabled capabilities.

## Implemented changes

| Area | What now works | Setup or practical limit |
| --- | --- | --- |
| Tested source → publication | Capture actual eligible disk changes, show the exact diff, associate command receipts with the same before/after source digest, revalidate after native approval and publish a fresh review branch. Follow up with PR and CI evidence for the published commit. | Select the same coding/execution folder and connect GitHub. Local HEAD must match the remote base. Up to 100 text files / 4 MB; safe project dotfiles and executable modes are supported. Exclusions and missing test evidence stay visible. |
| Runtime readiness | Detect compatible Codex protocol and local project manifests/dependencies; show concrete setup commands. | The official runtime must enforce restricted reads, disabled network and no escalation. Dependencies are installed separately by the owner; readiness does not bypass the sandbox. |
| Long work continuation | Tool limits produce a durable paused checkpoint instead of losing the run. Continue the same task/chat after validating original scopes and restoring available selected materials. | Limits still apply to each segment. Pending raw calls are not replayed. Previous stateful request fingerprints prevent accidental repeat execution. Lost in-memory grants must be selected again. |
| Knowledge retrieval | Persistent source-hashed passage index; up to three passages per file and eight total; lexical retrieval and optional native semantic reranking, offsets/location and extraction-coverage metadata. | This is retrieval over bounded local extracts, not unlimited document ingestion. OCR remains explicitly selected and must be checked. |
| Task memory | Extractive digests preserve user requirements, decisions, corrections and outstanding work, alongside provenance. | Prior assistant statements remain separately labelled unverified. Memory suggestions still need review. |
| Image iteration | List, inspect and reuse saved image IDs from the current account/chat; attach an image to the next message without sending; approve size/quality/background and reference choices. | Requires a separate Images API credential and billing approval. Bounded JPEG feedback lets the model inspect generated output. Images do not become a text API fallback. |
| Export quality loop | Render actual PDF/DOCX/XLSX/PPTX bytes; display chosen pages and attach them for review. The model can request up to three rendered pages with file hash and coverage metadata. | Office layout rendering requires installed LibreOffice. PDF needs an installed local rasterizer. An unavailable renderer reports that limitation. No visual claim is made for pages not rendered. |
| Structural Office edits | DOCX paragraph/block insertion and styles; XLSX sheet creation, row appends and formatting; PPTX slide order, notes, addition and guarded deletion. | Native-selected input, exact reviewed operations, current-file checks and a separate output copy. Complex Office features may not round-trip perfectly. |
| Streaming speech | Speak complete prose sentences while the text response is arriving; skip fenced code and clear queued/native playback on Stop or Interrupt. | On-device recognition and system voices remain. The mic is paused during replies; spoken barge-in, echo cancellation, wake words and full-duplex cloud audio are not implemented. |
| Browser workflows | Selected embedded frames, rich text editors, control-local keys, drag actions and batches of up to ten exact ordinary field changes. | Native action review, origin checks, sensitive-field exclusions and post-approval revalidation remain. Batches do not click Submit; websites may autosave, and partial outcomes are explicit. |
| Native app workflows | Grant one to four running apps and switch between them with review. Switching invalidates old snapshots. | Accessibility and screenshot permissions are still needed. No arbitrary global mouse/keyboard input or access to unselected apps. |
| Provider OAuth and actions | Registered-provider Slack/Notion/Dropbox/Microsoft sign-in, PKCE for public clients, supported token refresh and content-free connection status. Richer fixed reviewed actions and their read prerequisites. | Requires real provider app registration/consent. Manual tokens remain read-only. See [PROVIDER_SETUP.md](PROVIDER_SETUP.md). |
| Interactive generated HTML | Explicitly open a stored, completed HTML block in an isolated local container with an opaque iframe, restrictive CSP and Chromium's sandbox. APRIL displays rendered pixels and forwards bounded preview controls. | Requires a local Docker engine and an explicitly built preview image (`./scripts/setup_preview.sh`). No host mounts, ports, credentials, IP networking, account bridge, saved site storage, uploads or downloads. Fails closed if isolation is unavailable; 15-minute lifetime. |
| Remote read-only work | Executable HTTPS worker/client integration, SQLite queue, durable receipts, schedules, authenticated fixed event triggers, cancellation and explicit result import. | Independently provision hosting, credentials and persistent storage. No deployment is performed by installing APRIL. Manually provisioned tokens need rotation; see [REMOTE_WORKER.md](REMOTE_WORKER.md). |
| Encrypted transfer | Project bundles include generated images. Separate profile export/import includes approved memories, instructions, appearance and reusable skills, with native review and conflict preservation. | Transfers no tokens or permission grants. Folder sync still uses a service/folder the owner configured. No live coediting, public-share hosting or automatic cross-device account service. |

## Coding: evidence stays attached to source

Open **Coding workspace**, choose a local project, and use **Readiness** to see
which runtime and dependency prerequisites are available. Run builds/tests with
the separately enabled restricted execution runtime for that folder. APRIL
records actual command exit codes and output and captures the eligible source
digest before and after the command.

Use **Review local changes for GitHub** to choose the repository, base and commit
message. The review shows disk-derived contents, exclusions and matching command
receipts. After native approval, source and remote base are checked again before
branch publication. The resulting commit/tree is recorded for PR/CI follow-up.
A successful command does not establish that it was the right test or that it
covered every file. Missing or mismatched verification is stated explicitly.
Merging and deployment remain independently reviewed operations.

Relevant modules: `coding_workflow.py`, `git_workspace.py`, `git_changes.py`,
`coding_paths.py`, `production_capabilities.py` and `coding_workflow_ui.js`.

## Continue work without replaying uncertain actions

The work ledger stores a checkpoint at a tool budget boundary. **Context →
Continue saved work** and the work item's Run button resume the original chat and
task. APRIL verifies account, project, provider-connection identity and selected
execution/browser/desktop/extension grants. Reconnecting a different external
account or revoking/regranting a runtime invalidates the old scope.

The continuation includes evidence summaries, outstanding tool names and
fingerprints of stateful requests already attempted. Raw pending requests are
not executed on resume. Incomplete assistant prose remains incomplete history;
it is not converted into verified evidence. File bytes and folder snapshots that
were intentionally kept only in memory cannot be reconstructed after restart.

Relevant modules: `work_continuation.py`, `work_engine.py`, `chat.py`,
`memory_work_capabilities.py` and `memory_work_ui.js`.

## Fixed reviewed provider actions

The model can propose these actions as validated data. It cannot invoke their
mutation endpoints as function tools. A fresh, account-bound review and native
confirmation is required for each operation.

| Provider | Added operations | Change check |
| --- | --- | --- |
| Gmail | Create draft; add/remove labels | Exact message and label IDs; draft creation does not send mail |
| Google Docs | Replace document-wide exact text | Current revision, occurrence count, required revision at write and provider-confirmed changed count |
| Google Sheets | Update a selected range with literal values | SHA-256 of full raw current values before write; receipt states that the API has no atomic revision condition |
| Google Calendar | Update or delete selected event | Current etag and conditional `If-Match`; no invitation notifications added by these operations |
| Slack | Post exact message or thread reply | Exact channel ID/text/thread timestamp; no automatic unfurling |
| Notion | Append paragraphs to selected page | Preflight edit-time comparison; receipt states the lack of an atomic revision condition |
| Dropbox | Create or revise a text file | Conflict-safe add or provider-enforced expected revision |
| Microsoft 365 | Send mail; create calendar event | Exact recipients/content/time; send acceptance is explicitly distinguished from delivery |

Reads now expose the information needed to prepare these proposals: Gmail labels,
Docs revisions and text across tabs, complete-value hashes for Sheets, event
etags and bounded revision-checked OneDrive content. Download URLs remain native,
and the Graph bearer is never sent to the file-storage endpoint. Existing GitHub,
Render, Google send/reply/create and selected-calendar invitation flows remain.

## Updating and validation

Pull main and run `./run.sh`, or rebuild with `./install.sh`. Database additions
are additive. Existing account history, image records and local projects remain.
Old Google connections must reconnect for the expanded compose/modify/Docs/Sheets
write scopes. Other optional capabilities activate only when explicitly configured.

Packaging now repairs dynamically linked source builds of cryptography by
rebuilding the exact installed version with static OpenSSL. Dependency ranges
and supported Python versions are unchanged. Source rebuilding requires the Xcode
command-line tools, Rust and OpenSSL headers/static libraries; install
`openssl@3 rust` with Homebrew, or set `OPENSSL_DIR` to the matching OpenSSL prefix.
The builder otherwise discovers it with `brew --prefix openssl@3`. Statically
linked wheels are retained. The finished app must pass its normal imports and
TLS trust, AES-GCM, Scrypt and JWT smoke checks before a build is accepted.

Interactive previews use an optional local container because real Intel and
Apple Silicon CI showed that Chromium cannot initialize its own sandbox inside
the former macOS Seatbelt wrapper. The direct launcher is disabled. The replacement
keeps Chromium's sandbox, denies IP sockets, disables container networking and
exposes only rendered images and bounded user controls to APRIL. Image setup is
explicit; opening a preview does not pull images or start a remote service.

Run `./verify.sh` for the offline suite. CI additionally requires a runnable
Chromium browser, exercises the real isolated preview container, compiles Python,
checks shell scripts and builds both Apple Silicon and Intel applications with
packaged crypto and code-signature checks. Tests cover stale
source, changed approvals, credential isolation/refresh races, continuation,
image/profile transfer, real reviewed payloads, remote lifecycle and UI behavior.

Real provider authorization, plan-supported inference, Mac Keychain prompts,
Accessibility, microphone/audio routing and OS sandbox enforcement still need a
live check on the owner's Mac. Native Apple signing/notarization requires real
Developer ID credentials. Source tests and ad-hoc build signatures do not replace
that distribution step.

## Remaining boundaries

The release adds the local workflows and optional service implementation above.
It does not supply OpenAI's hosted ChatGPT-only entitlements, an Apple identity,
provider app registrations, configured cloud infrastructure, mobile clients,
public project URLs or live collaborative editing. It retains bounded retrieval,
tool execution and Office formats, and it does not claim unrestricted human-level
computer control or reliable full-duplex voice. These limits are shown where they
affect an action instead of being represented as completed capabilities.
