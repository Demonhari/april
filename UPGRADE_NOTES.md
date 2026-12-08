# APRIL upgrade notes

The latest integrated source update adds optional isolated Python, coordinated
repository tasks, passage memory, voice-task handoff, responsibility checks,
browser recovery and workbook dependencies. Read
[the integration guide](docs/DESKTOP_CAPABILITY_INTEGRATION.md) before enabling
new runtimes. Ordinary chat does not require Docker or another service.

## Version 2.8

The current version is **2.8.0** (build **20800**). See
[RELEASE_2_8.md](RELEASE_2_8.md) for workflows, bounds and validation.

| Area | Added behavior | Setup or practical boundary |
| --- | --- | --- |
| Requests and composer | Exact-quote request checklists, longer relevant follow-up continuity, local context preview and opt-in debounced inline completion. | No extra model calls or tool grants; model quality still needs matched real captures. |
| Memory | Bounded revision timeline, source availability and reviewed restoration of earlier approved wording/policy. | Existing records start as first observed. Deleting a memory cascades its history. |
| Responsibilities | Persistent objectives, linked evidence, due review and an idempotent next-action queue into ordinary work. | Existing work/schedule permissions remain; this does not create a cloud agent or unattended write grant. |
| Browser and voice | Fresh control search with accessible labels/ambiguity; fast/adaptive/manual voice endings and local timing summaries. | Browser actions still review current controls. Actual microphone/device latency remains an on-Mac check. |
| Outputs and Space | Offline coordinate/3-D components, scenario sweeps, versioned local pages/workbooks/decks and explicit source refresh. | No map service, public sharing or collaboration backend; refresh compares local evidence. |
| Packages | Reviewed JSON instruction packages with version history, restoration, managed-skill protection and connection guidance. | No executable plugins or automatic service connections. Credentials use existing native secure setup. |
| Coding | Source-hashed retrieval, failure-receipt investigation, source-bound repair and reviewed standalone worktree setup. | Worktree program is run separately in Terminal and the new workspace needs its own grant. |

The new SQLite tables are additive and account scoped. Existing settings retain
their defaults; composer prediction is off until enabled and voice still uses
the saved pause unless a different session mode is selected. The normal database
and optional vault remain the source of truth. Existing selective transfer/sync
formats are not expanded to imply that every new local record is synchronized.
No new Python dependency or mandatory external service is introduced.

## Previous version 2.7

Version **2.7.0** used build **20700**. See
[RELEASE_2_7.md](RELEASE_2_7.md) for exact workflows and limitations.

| Area | Added behavior | Setup or practical boundary |
| --- | --- | --- |
| Task coordination | Revision-checked dependency plans, acceptance criteria and actual evidence IDs; Activity plan display; broader follow-up goal retention. | Existing explicit tool selection and reviewed writes remain. Plans describe intended work; evidence and owner acceptance establish outcomes. |
| Task matching and thinking | Optional native semantic matching with multilingual fallback; local explanations and catalog-bounded effort selection. | Installed language-model availability varies. Auto selects at most high; manual effort wins. No hosted router or extra model calls. |
| Memory review | Bounded related-statement candidates across memory keys, optional native semantic matching, visible method/coverage. | Candidates do not establish a contradiction and never rewrite approved facts automatically. |
| Voice | Opt-in saved-chat/memory snapshots, selected read-only app tools, reviewed captions, explicit image/frame questions. | Separately billed audio/transcription API; live device/provider acceptance is still needed. No continuous video or hidden microphone capture. |
| Outputs | Composed data components, safe parameterized scenario calculations, proposed artifact layout repairs with exact-export review. | Bounded supported formulas and layouts. Heuristic layout checks are not visual proof; inspect exported pages. |
| Browser | Owner handoff pauses every browser read/action and the current task. Resumption reviews the current origin and invalidates old controls. | Existing network restrictions apply during handoff. A login needing unsupported navigation can still require separate setup. |
| Remote work | Durable read checkpoints, reviewed continuation receipts, opt-in time/segment limits, repeated-evidence stop. | Upgrade/restart the independently provisioned worker and reconnect to expose these features. No token-refresh service or hosted account is created. |
| Rendering | Account-scoped bounded cache of completed response HTML. | Streaming updates remain uncached; account changes clear the cache. No performance or latency benchmark is claimed. |

Database changes are additive. Existing history, account scopes and optional
vault support remain. Remote job recovery is an explicit new read-only run;
old incomplete answers retain their status and pending calls are not replayed.
The expanded response case set supplies prompts and assessment criteria, not
invented captures or a measured ChatGPT-equivalence score.

## Previous version 2.6

Version **2.6.0** used build **20600**. See [RELEASE_2_6.md](RELEASE_2_6.md)
for selected-app search, compound request guidance, follow-up retrieval, broader
live information, data joins, exported-file diagnostics, reviewed website
delivery and optional real-time audio. Existing local records and tool grants
are preserved; optional audio/data-provider connections require explicit setup.

The notes below retain the 2.5 implementation history.

# APRIL 2.5 — assistants, learning, sourced information and delivery

APRIL 2.5 addresses the concrete desktop-code gaps from the comparison and
corrects the distinction between missing, already implemented, setup-dependent
and unmeasured capabilities. It adds real workflows and regression checks;
it does not assert identical model behavior or inherit hosted ChatGPT services.

## New in 2.5

| Area | Implemented workflow | Setup and evidence boundaries |
| --- | --- | --- |
| Custom assistants and guidance | Account-scoped versioned profiles with instructions, knowledge notes, templates and tool recommendations. Explicit composer suggestions use local rules; submitted requests include the actual tool inventory. Profiles are checked before a turn starts and included in continuation scope. | Profile recommendations never enable a tool. Editing/deleting a selected profile invalidates its old revision. The selected model still determines the response's reasoning quality. |
| Learning | Per-turn Study guidance and persistent, manually reviewed flashcard decks. Reveal answers, record recall grades and revisit due cards. Reordering unchanged cards preserves progress; changed content resets that card. | Self-report is not a mastery measurement. Imported JSON is reviewed by the owner before saving. Profiles and decks are local records, not a hosted assistant or learning service. |
| Memory quality | Hybrid lexical/optional on-device semantic ranking, coverage/fallback diagnostics, reviewed paraphrase/correction consolidation, explicit memory relationships and revision-bound history. | All active memory remains approved, scoped and unexpired. Changed relationships do not silently target a new revision. Native embeddings depend on language availability. Selective profile exports retain their existing scope and do not include new relationship audits. |
| Live and rich information | Source/timestamp-bearing places, products, image references, market/sports snapshots; explicit Open-Meteo location search and weather tools. Exact successful weather receipts render even after an unfinished model code fence, with a visible display cap. | Web must be selected. Weather supplies model estimates and 1–7 UTC forecast days, not sensor observations or alerts. Other card types present supplied evidence, not newly provisioned feeds. Remote media/maps open only on clicks. |
| Research and artifacts | Evidence coverage, counterevidence and source stances; persistent timeline/status filters. Five design presets, editable dashboard slides, executive/decision templates and contrast/density/missing-content checks. | Coverage descriptions are model/source assertions to verify. Design checks are heuristics; actual exported-file/page review and target Office inspection remain necessary. |
| Discovery, files and delivery | Searchable capability directory, stored connection-check status, setup navigation, file filtering/sorting/local excerpt previews and a durable completion inbox. Imported remote results and local schedules share the inbox. | Directory readiness does not perform live probes. Temporary chats never create durable alerts. Desktop notifications are opt-in, generic, and depend on macOS settings; ordinary successful chat receipts are also opt-in. |
| Response evaluation | Expanded cases, explicit imported tool/artifact evidence, response-digest-bound human rubric scores and evidence coverage reporting. | Real manual captures are necessary for tool/file/visual cases. Text matches, test counts and subjective scores do not establish a universal ChatGPT parity percentage. |

New local tables are additive and included in the existing SQLite vault. Assistant
profiles, study progress and reconciliation audits are not silently added to
selective project/profile transfer formats. The Inbox retains at most 300
receipts per account and shows at most 100. Notifications cannot retry work,
change permissions or turn a partial result into a completed conversation.

## Retained 2.4 experience improvements

| Area | Implemented behavior | Coverage and limits |
| --- | --- | --- |
| Response guidance | Latest-request language/format precedence, persistent owner detail/language/tone defaults, task continuity, evidence-based completion and substantive internal answer review. | Model behavior remains probabilistic. Guidance does not grant tools or prove factual correctness. |
| Claim-level citations | Actual Responses URL annotations are mapped to clickable inline source numbers; the native streaming body is replaced only when its exact emitted suffix matches. Source cards retain supported response passages. | Ambiguous offsets, unknown locations and callers without replacement support retain source cards without attaching sources to guessed claims. No page is fabricated or independently verified by the renderer. |
| Research presentation | Validated source, conflicting-evidence and timeline components; chart series controls and formula-safe CSV copying; bounded static mindmap and quadrant diagrams. | Data-only components, fixed SVG and deliberate HTTPS link opening. Model-authored assessments remain labeled assessments. |
| Memory and context | Query relevance, project scopes, expiration, pinning, exact duplicate consolidation with revision checks, retained provenance, local selection preview and context budget diagnostics. Profile schema 2 preserves scope during encrypted transfer and reads older backups. | Permanent inferred facts still require review. Conservative client estimates are not provider token counts. Existing Preferences saves preserve the newer response settings. |
| Work recovery | Unresolved action receipts are counted across the entire chat, prioritize recovery context and stop automatic continuation even after many newer successful actions. Dataset continuation is tied to exact in-session snapshots. | No uncertain-write replay, silent restart or widening of tool grants. |
| Coding acceptance | Exact command/cwd receipts and explicit owner observations are matched to source and check-definition digests. Defined checks gate publication and are rechecked after review. | Only captured source and listed requirements are covered. Manual observations are distinct from machine execution. Source changes invalidate earlier observations. |
| Response evaluation | Explicit signed-in text-case runs, actual prompt/guidance hashes, selected model/effort, timing, incomplete-state retention, cancellation, saved reports, imported captures, human review and baseline regressions. CLI supports Markdown and failing regression/completeness gates. | Plan usage requires an actual run. Tool, file and artifact cases need matching manual captures. Mechanical checks are not an overall quality score. |
| Larger data analysis | Immutable native-selected CSV/TSV/XLSX snapshots, complete filtered statistics, grouped summaries, histograms, pairwise correlations and bounded paginated rows. Per-turn tools query only selected snapshot IDs. Reports include hashes and coverage. | 32 MiB/file; three snapshots/64 MiB total; 100,000 rows, 100 columns and one million cells each. One selected worksheet; cached formula values only. No SQL, arbitrary code or path-based access. |
| Desktop access | Command palette, recent-chat search, keyboard navigation and optional session-only Option-Space quick chat. Quick chat sends only its own text and preserves files/folder snapshots queued in the main composer. | Global shortcut registration can conflict with another app; Command-K remains available. No keyboard monitoring or clipboard reading. |
| Video context | Native local decoding, review of 1–4 frames, actual timestamps, source hash and an explicit coverage manifest before attachment. | Requires macOS 13+. MP4/MOV/M4V up to 256 MiB/ten minutes. Sampled still frames only; not continuous video, motion/audio understanding or camera streaming. |
| Native speech quality | Automatic installed-voice selection follows the reply's detected language and remains stable during that reply. Explicit voice selection wins. Both native playback paths report fallback, and spoken prose excludes code, URLs and citation metadata. | Local language detection can be uncertain; script fallbacks are labeled. Missing installed voices use the visible macOS-default fallback. No voice download or cloud speech service is started. |

### Validation and migration

All changes use the existing account-scoped stores and permission boundaries.
New memory, diagnostics, evaluation and acceptance tables/columns are additive.
Existing chat history and the legacy profile/branch are preserved. Dataset
snapshots, video reviews and the optional global shortcut are session state and
clear on sign-out/quit. Dataset results and explicitly sent video frames follow
the normal saved-versus-temporary chat rules.

Offline tests cover numerical results/coverage, account isolation, stale
memory/acceptance revisions, source annotations, uncertain-action recovery,
evaluation cancellation and the actual composed UI. CI requires a browser,
tests the isolated preview image, and builds on Intel and Apple Silicon. A new
macOS smoke check decodes a committed synthetic video through AVFoundation.
Live account/model quality, microphone routes, global shortcuts and optional
provider grants remain covered by [ON_MAC_ACCEPTANCE.md](ON_MAC_ACCEPTANCE.md).

See [PARITY_STATUS.md](PARITY_STATUS.md) for all comparison items and the honest
remaining service/product boundaries.

## Retained 2.3 foundation

APRIL 2.3 introduced task follow-ups, deeper source reads and coding lifecycle
improvements. It builds on 2.2's independent tasks, continuation, reviewed setup,
voice/image interaction and remote-result delivery. Official ChatGPT sign-in,
account-scoped history, native review and per-turn tool grants remain the
foundation. A code update does not establish identical ChatGPT answer quality or
grant hosted-product entitlements.

## New in 2.3

| Area | Implemented behavior | Practical boundary |
| --- | --- | --- |
| Running-task input | The composer accepts durable text follow-ups, preserves the previous partial assistant message, replans before unstarted tools, and provides a model-free progress check. Coding directions are pinned to the exact active runtime turn and uncertain delivery is retained. | Inputs do not add tools or attachments to the active grant. Pending inputs after interruption require explicit reuse. No automatic replay or restart. |
| Tool concurrency | Up to four independent reads run together with cancellation joined before cleanup. Immutable cached reads are not re-fetched merely to fill a batch. | Stateful tools and native approvals retain ordered boundaries; exclusive resources are still exclusive. |
| Model controls/context | Available reasoning efforts follow catalog metadata or narrow documented model defaults. Larger models receive larger coherent transcript budgets, with Unicode-safe estimates and attributed earlier constraints. | Unknown models use Auto; Ultra is not an API value. Local estimates do not guarantee the provider's tokenizer or plan entitlement. |
| Memory | Reviewed Malayalam/Manglish and Hindi preferences join English and Tamil/Tanglish. Language aliases share conflict resolution and approved language preferences remain prominent. | Suggestions stay inactive until reviewed. Unsupported semantic embeddings report keyword fallback. |
| Diagrams/charts | Expanded bounded static flow, sequence, class, ER, state, timeline, Gantt, pie and XY rendering; multi-series grouped/stacked bar, line, pie and scatter charts with legends/data tables. | Supports a safe grammar subset, not every Mermaid directive/plugin. No generated HTML/JS is executed by these components. |
| Connected documents | Gmail and Microsoft mail PDF/Office/image attachments; Drive, Dropbox and OneDrive content/range readers; native Google document exports; hash/revision/checksum checks. | Original bytes stay capped at 8 MiB. Available scopes, parser coverage and provider revisions determine what can be read. |
| MCP multimodal | Validated embedded text/documents, HTTPS resource links and decoded/re-encoded raster vision inputs. Selected remote document readers preserve vision separately from bounded text receipts. | Approvals and per-tool allowlists remain. Raw reserved fields, unsafe links and unsupported content do not become model inputs. Images never enter durable tool receipts. |
| Coding lifecycle | A commit-pinned checkout export, persistent goal/verification, environment setup links, source-bound command evidence and publication/dated-CI status in one workspace. | Checkout and dependency setup execute only after their reviewed Terminal step. The local agent remains offline and restricted. Goal state is evidence-derived and does not resume by itself. |
| Native binary publication | Actual selected-workspace files can include bounded binary and larger content. Reviews show real text diffs or explicit old/new byte, SHA and mode summaries, then recheck local and remote source. | Model-authored proposals stay text-only. Publication creates a new review branch; merge/deployment remain separately reviewed operations. |
| Workbooks and page feedback | Larger streaming structured XLSX exports; native CSV-to-XLSX conversion; region comments bound to exact cached export pages and prepared for the next explicit send. | CSV supports 32 MiB, 100,000 rows/100 columns/1,000,000 cells. Structured workbooks are bounded to 20,000 rows per sheet and 500,000 total cells. Office fidelity still requires target-app inspection. |
| Quality evaluation | Ten fixed comparison cases and a credential-free offline CLI for explicitly captured APRIL/ChatGPT responses, configuration differences and human review. | No paid model calls or invented parity score. Real matching captures and assessment remain necessary. |

### Using the new workflow

While APRIL is working, type a correction into the normal composer. **Check
progress** shows current recorded activity without interrupting inference. If
the task stops before input is consumed, review the saved input and copy it to
the composer when ready. Removing queued text cannot undo any direction already
sent to the coding runtime.

In **Coding workspace**, export an exact repository checkout if needed, then
select its folder. Save the **Project goal** and **Required verification**,
prepare the environment and choose **Run saved goal and verification**. Reopen
**Load goal and current evidence** to inspect the actual source digest, command
receipts, matching publication target and last CI check. After publication,
refresh CI for the exact commit before proceeding with PR or deployment work.

For a file revision, open **Review full file**, select a rendered page/region,
add comments under **Request a targeted revision**, then choose **Use feedback in
next message**. The original review hash and page assets are retained; nothing
is sent until you submit. **Capabilities → Large CSV workbooks → Choose CSV or
TSV** works from a native-selected data file and saves locally without a model
reconstructing rows.

See [evals/README.md](evals/README.md) for repeatable comparison captures and
human review. Formatting tests alone cannot establish reasoning quality.

## Existing capability foundation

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
The app version is **2.5.0** (build **20500**). Schema additions are additive; this release does not
delete existing chats, images, projects, credentials or the legacy branch.

Run `./verify.sh` for the offline suite. CI additionally requires runnable
Chromium for the composed UI, exercises the actual isolated preview container,
and builds Intel and Apple Silicon applications with packaged cryptography,
native framework imports and code-signature checks. Targeted new tests cover
real concurrent threads, deadline cancellation, scoped automatic continuation,
stale browser reviews, image mask bytes, native audio callback contracts,
progressive source reads, quote-grounded memories, immutable export coverage,
provider probes and remote-import races. The 2.3 regressions additionally cover
queued-input transaction failure, late steering acknowledgements, duplicate-read
caching, model-aware context, multilingual preferences, document hashes,
multimodal normalization, workbook limits, page feedback and source-bound coding
lifecycle/publication.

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
