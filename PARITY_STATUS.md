# APRIL 2.8 capability comparison

## December 14 update

The [desktop setup guide](docs/UNIFIED_DESKTOP.md) covers automatic model switching, provider rate windows, Gmail arrival checks, scheduled Space drafts and longer dictation. You can also [continue coding from a phone and publish a reviewed branch on the Mac](docs/PRIVATE_PROJECT_SESSIONS.md#continue-coding-from-the-phone).

Use [Guided Auto](docs/SMART_WORK.md) for reviewed multi-app requests and adaptive thinking. [Expanded recall](docs/CONTEXT_UPGRADE.md) adds current project recaps and lets you prioritize sources. [Conversation controls](PRIVATE_CHATS.md#move-one-conversation) cover edited versions, saving temporary chats and moving eligible saved chats into or out of the encrypted vault.

| Workflow | Where to start |
| --- | --- |
| Review a project from a phone and inspect its test output | [Private project sessions](docs/PRIVATE_PROJECT_SESSIONS.md) |
| Pause a monitor, prepare work or analyze a change, and share a schedule | [Follow-up rules and schedule templates](docs/RESPONSIBILITY_RULES.md) |
| Fill supported fields and switch tabs on an existing site | [Chrome and Edge controls](docs/BROWSER_UPGRADE.md) |
| Design forms, edit text copies and exchange assistant templates | [Interactive panels and assistant marketplace](docs/PLUGIN_PACKAGES.md#open-a-side-panel) |
| Merge spreadsheet and slide edits, and review suggestions from comments | [Live Space collaboration](docs/SITE_AND_SPACE_UPGRADE.md#work-together-in-the-space-editor) |

Rebuild the Mac app with `./install.sh`. Update any worker, extension, marketplace and sharing host you use to the same revision. These services remain optional and require separate setup. The usage dashboard reports observed request outcomes, including retry guidance when provided. The remaining ChatGPT plan percentage still requires manual entry.

The [Guided Auto and connected workflows guide](docs/SMART_WORK.md) covers usage tracking, context previews, browser and Office tools, Git handoffs, linked conversations and optional setup on a private Linux host such as Project Infinity.

The [review and continuity guide](docs/REVIEW_AND_CONTINUITY.md) covers batch worktree transfers, signed PR reviews, preview diagnostics, hosted browser sign-in, adaptive follow-ups, project recall, worker provisioning, device handoff, Excel, site publishing and plugin integrations. These are owner-controlled desktop and self-hosted workflows. Hosted features need independent setup. The guide updates the earlier capability notes below.

The [connected workspace guide](docs/CONNECTED_WORKSPACE.md) covers visual preview edits, SQLite, private links, parallel worktrees, Python dependencies, recurring briefings, encrypted worker sync, collaboration, Office, hosted browsing, signed catalogs and mailbox setup.

The [workspace delivery guide](docs/WORKSPACE_DELIVERY.md) covers direct GitHub commits, responsive previews with saved API data, GitLab reviews, remote setups, email replies, Mac demonstrations, recording analysis in chat, account sync, team sources and live site publication. Use it for the current controls and setup requirements.

The [GitHub studio and continuity guide](docs/STUDIO_AND_CONTINUITY.md) covers the latest repository preview, pull request reviews, resumable project jobs, work history, paired Mac sessions, team documents, meeting capture, SSH development folders and optional application hosting. It gives setup steps and limits for each workflow.

The [desktop guide](docs/DECEMBER_14_DESKTOP.md) covers the original scheduled build, meeting, analysis and collaboration controls.

The [hosted workflow guide](docs/HOSTED_WORKFLOWS.md) covers GitHub change
proposals from an independent worker, recurring checks with stop conditions,
simultaneous editing of shared text and a moderated workflow marketplace.
These services require separate setup. No service starts when APRIL opens.

The [13 December desktop guide](docs/DESKTOP_DELIVERY.md) covers staged Git
publication and verification, parallel chats, adjustable research, bounded
watches, voice corrections, local media clips, Chrome and Edge side chat,
workbook analysis and optional sharing. Follow its setup and scope notes
for the current checkout.

The [desktop review and recovery update](docs/DESKTOP_REVIEW_AND_RECOVERY.md)
adds topic-ranked handoff, local file windows, independent answer reviews,
Git staging, linked GPT-Live tasks, Office editing, feedback exchange and
paged background collection. Its usage and scope supersede the older
workflow descriptions below.

This records the December 2026 implementation. Source behavior, offline tests,
configured services and observed model quality are separate evidence. APRIL
remains a personal desktop-only macOS assistant for Intel and Apple Silicon.
The displayed release is version **2.8.0**, build **20800**. The latest source
includes the integrated 2.9 workflows described in
[the integration guide](docs/DESKTOP_CAPABILITY_INTEGRATION.md) and the latest
[December desktop integration](docs/DECEMBER_DESKTOP_COMPLETION.md).
The newest changes and the disposition of the remaining comparison items are
recorded in [the integrated workflow update](docs/DECEMBER_10_PARITY_IMPLEMENTATION.md), building on [10 December implementation](docs/DECEMBER_10_IMPLEMENTATION.md).

The [follow-through update](docs/DECEMBER_10_FOLLOW_THROUGH.md) further extends connected project reads, reviewed work-context memory, local follow-up preparation and unsent email drafts. Its acceptance and remaining limitations are recorded separately.

The [December 11 desktop depth update](docs/DECEMBER_11_DESKTOP_DEPTH.md) fixes the two missing native bridge entries and adds paged discussions, scoped task filtering, source hints, memory provenance, follow-up blocker visibility, draft attachment coverage and bounded rank/percentile formula previews.

The [12 December workflow update](docs/DECEMBER_12_IMPLEMENTATION.md) adds native
recording analysis through a separate API connection, approved source-linked
context profiles, Linear/ClickUp reviewed writes, durable plugin drafts,
reviewed desktop mail delivery, responsibility monitor controls, and deployed
page observations. These are implemented workflows; live API/device acceptance
and infrastructure provisioning remain separate from offline verification.

The [desktop workflow guide](docs/DESKTOP_WORKFLOW_REVIEW.md) updates the
following rows with optional web activation, project continuity, independent
Live audio, animated GIFs, recording coverage, pinned dependency setup,
bounded repair turns, control checks, Word/Excel/PowerPoint edits, local
discussion threads, signed provider events and matched assessment summaries.
Separate provider credentials and live verification still apply.

## Implemented capabilities and remaining boundaries

| Area | Current implementation | Remaining boundary |
| --- | --- | --- |
| Response intelligence and composer | Auto workflow selection with an Activity receipt, unchanged tool grants and stable continuation mode; exact-quote request/workflow previews, bounded recovery from repeated failed reads, longer goal/constraint retention, inspectable source fragments and optional local inline completions; native intent matching and catalog-bounded effort selection. | The selected model supplies underlying intelligence. Local completion/routing is heuristic and native embeddings vary. Matched captures and human review are needed to assess quality. |
| Task coordination | Revision-checked dependency plans, acceptance criteria, actual same-run evidence IDs, invalidation after goal/prerequisite changes, Activity outcome review with failed attempts and uncertain actions, checkpoints, bounded delegation and continuation. | A plan does not prove work was done. The model can request review, not certify owner acceptance. Time/tool limits, account scopes and uncertain-action barriers remain. |
| Memory and context | Project-specific goal, deadline and technology suggestions, explicit format and example language preferences, native opt-in for automatic saving of recognized standalone preferences, source-wide memory opt-out, conflict-safe review; approved scoped/expiring/pinned memories, hybrid retrieval, latest-request query facets, related-statement review, revision-bound reconciliation, exact-source consolidation/correction with native review and stale-source rejection, source-linked revision timeline/restoration, opt-in persistent distributed-passage indexing with exact offsets/hashes, and current-chat goal/constraint continuity. | No private ChatGPT memory/history import. Migrated histories are labeled first observed. Candidates do not establish truth. Only recognized, conflict-free whole-message preferences can activate automatically after opt-in; other changes require review. Token estimates are local bounds. Passage sampling is not exhaustive; native embedding spaces are language/model-specific. |
| Voice | On-device voice/tool conversations with fast/adaptive/manual endings, bounded manual transcript hold and content-free session timings; optional API audio with balanced/semantic/manual turn controls, real manual buffer submission, playback guards and first-audio observations, reviewed context, app reads (per-call by default or a separately reviewed twelve-read session grant) and captions, plus reviewed handoff or concurrent selected-tool tasks and delivery back into the same audio session. | End-and-handoff remains available; concurrent task review can keep the same audio session open. Both preserve selected turn grants. Actual device/recognition quality needs live acceptance. Session timings do not isolate model latency. API audio has separate setup/billing; no continuous camera, background wake service or hosted voice entitlement. |
| Visual inputs and recordings | On-device microphone and system audio meeting notes, time-limited main screen or camera sampling in linked real-time voice, confirmed paste and drop image imports, explicit image/screen submission and reviewed timestamped frames for ordinary chat/voice; separate reviewed recording analysis with direct audio input and bounded client-side video frame/soundtrack reads, source hashes, inspected-interval receipts and local saved results. | Recording analysis needs its own OpenAI API key/model access and FFmpeg/FFprobe. ChatGPT sign-in does not grant audio/video input. Live inputs require macOS 15 or later. Visual input is sampled and native device and live API acceptance remain separate. |
| Rich output | Charts with proportional numeric/date line coordinates, comparisons, quizzes, sources, timelines, live-information cards, composed components, offline coordinate/3-D views, provider-calculated route diagrams with local zoom/pan, scenario parameter sweeps, and conservative automatic data chart/table composition with complete-table switching. | Data-only validation and bounded arithmetic. Calculated routes need a separate provider key and exact native review; no live map tiles, traffic or navigation service. Scenarios are calculations, not verified forecasts; no generated scripts run in the WebView. |
| Files and artifact design | Original document readers, editable drafts/Office/PDF exports, immutable dataset joins and quality checks, deterministic layout repair proposals, exact-export inspection, reviewed copies, bulk rectangular worksheet drafts, custom-slide alignment/layering and bounded dependency-aware formula calculation including conditional expressions, exact XLOOKUP/XMATCH, text/type functions and numeric date functions; relative-reference copy/fill with atomic validation. | Bounded formats, formula subset and supported layout repairs. Unsupported formulas remain explicit; this is not a complete Excel engine. Heuristic diagnostics do not prove visual fidelity; target-app/page inspection remains necessary. Some renderers require separately installed software. |
| Python analytics | Local column summaries, paired-column plots and regression work without Docker. A reviewed build button prepares the optional Python image. Optional stateful local container with pandas/NumPy/matplotlib/SciPy, immutable selected-table import, exact cell review, bounded text/artifacts and native export; selected session tools in the normal conversation. | Explicit Docker/image setup and supported isolation controls are required. No network or host mounts; 45-second cells, 24 cells, 15-minute sessions, 1 GiB memory. A timeout ends the session; export before expiry. |
| Browser and desktop | Optional Chrome and Edge side panel for selected text, reviewed window image and accessibility capture, isolated browser, reviewed interactions, visible pending website dialogs with one-use native decisions, native handoff/resumption, bounded current-control search, accessible labels and ambiguity/disabled-state reporting; selected native-app controls; fresh read-only recovery, bounded page/frame text observation and uncertain outcomes for interrupted actions. | Sensitive, expired and unreviewed-frame dialogs need owner handoff. Origin/network restrictions continue during handoff. Fresh search never replays an action. No inferred login success or bundled hosting; unsupported auth flows need separate setup. |
| Research and live information | Domain-guided research, selected-source delegation, saved-receipt full-text search and hash-bound passage pagination, exact-passage claim audits, repeated-URL/reported-date observations, counterevidence and coverage; explicit weather/reference rates/licensed image discovery and optional stock/sports/place/product adapters, with local product filters and selected-item comparisons. | Provider credentials, quotas and bounded coverage remain. Exact passage occurrence is not entailment or source independence; reported dates are unverified metadata. Search results do not prove inventory; reference rates are not executable quotes. |
| Connected apps and extensions | Revision-bound automatic skill matching, extension suggestions, selected-app discovery, scoped reads/reviewed writes, MCP allowlists/OAuth, and versioned JSON instruction packages with reviewed install/restore, managed-skill protection, searchable bundled workflow templates, reviewed catalog imports and an optional moderated marketplace for instruction packages. | Provider credentials/registrations remain separate. Package readiness is local configuration, not live access. The owner supplies hosting. Publisher identity remains unverified and packages cannot execute code. |
| Coding and websites | Local or hosted scheduled checks in disposable copies, optional restricted static site bundles, hosted proposals from selected GitHub paths at a pinned commit, staged-only or full workspace review, local review commits, commit-specific CI monitoring and source-hashed repository retrieval, failure-receipt analysis and repair, standalone pinned worktree setup, restricted local execution, checkpoint review, source-bound acceptance, reviewed publication/deployment, and up to three separately granted repository runtimes with a six-task dependency graph, immediate scheduling when prerequisites finish and observed command verification summaries. | No managed coding VM or new unrestricted shell grant. Runtime/dependencies/hosting need setup. Worker proposals need Mac review. Mac publication supports review branches and separately approved direct workspace commits; deploy receipts alone do not establish the live site. |
| Responsibilities and Space | Durable objectives, linked work/schedule evidence, meaningful before/after evidence differences, due review and idempotent queued next actions, and explicitly scheduled read-only checks with refreshed scope-bound evidence; local versioned page/grid/slide editors, response import, source checks/refresh, literal-value pivot summaries, range formatting, exact page selection replacement and native exports. | Starting the next prepared action requires a separate one-use grant. The optional host supports live editing, revision comments and revocable role links. Space exchanges individual reviewed revisions. Account-only copies require per-person invitations and a configured team key. Ordinary bearer links remain transferable. |
| Hosted work and recovery | Independently hosted read-only jobs, schedules, finite evidence checks with optional previous-result context, durable bounded read receipts, explicit recovery with unchanged grants, one-use continuation records, opt-in 1–12 segments and 1–120 minutes, deduplicated completed-result imports, configured credential-expiry health, verified SES/SNS inbound email jobs with fixed scopes and durable delivery receipts. | Hosting, persistent storage, server credentials and token rotation are separate. Interrupted work never silently restarts; recurring work pauses on unfinished outcomes. No distributed scheduler or hosted OAuth/token-refresh service is introduced. |
| Custom assistants and learning | Revisioned local instructions/knowledge/templates/tool recommendations, an explicit account default pinned to a saved revision with one-turn overrides, Study mode, reviewed flashcards, explicit recall grading and due progress. | Instructions grant no tools. Profile changes clear the default; schedules do not inherit it. Sharing an assistant requires a reviewed export and a separately hosted, moderated directory. Credentials stay local. Mastery has no independent assessment. Records stay account scoped and local. |
| Daily briefings | Account-scoped focus/timezone/category preferences, prioritized bounded metadata previews, evidence-bound composer drafts and explicitly reviewed IANA wall-clock read-only schedules with fresh selected local categories and app/web choices. | Local scheduler needs an awake, connected, signed-in Mac. Profile or scope changes stop execution. New wall-clock schedules preserve local delivery time across DST; legacy elapsed schedules are not silently migrated. No incoming email address or cloud service is provisioned. |
| Private conversations | Separate authenticated encrypted chat/attachment/document/receipt storage, native passphrase authentication, account/idle/session revocation and UI clearing. Private content stays outside shared memory, search, sync and automation. | Eligible existing chats can move into and out of the vault after review. Earlier plaintext copies can remain. There is no passphrase recovery. Explicit copies/exports leave vault protection. Model submissions still reach the selected provider; native Mac acceptance is required. |
| Desktop usability | Pinned conversations, history sorting, projects, file library, command palette, optional quick chat, completion inbox, opt-in generic notifications and bounded caching of unchanged completed response rendering, and actual content-free per-segment response/tool measurements. | Native alerts/shortcuts depend on macOS settings. Temporary chats produce no durable notifications. No measured responsiveness improvement is claimed without device benchmarks. |
| Quality evaluation | 100 authored matched cases with exact prompts, manual setup/evidence requirements, actual capture support, response/configuration fingerprints, human scoring, missing-evidence/stale-review tracking, matched captured latency pairs and regression reports. | Case count, offline tests and mechanical matches do not measure ChatGPT parity. No live model/device/tool observations are fabricated by supplying an evaluation catalog. |
| Sharing and delivery | Encrypted selective transfers, opt-in folder sync, optional phone access to worker jobs and an optional host for live text edits with revocable viewer, commenter and editor links, Intel/Apple Silicon packaging and optional signing/notarization workflow. | The owner must configure hosting for plaintext copies. Concurrent text edits and supported workbook and slide fields use shared copies. Native publishing requires approval. Identity services, native multiplayer Office editing and mobile clients are outside this build. Developer ID credentials are not supplied. Some local record types intentionally remain outside selective transfer formats. |

## What is established by the repository

Run [verify.sh](verify.sh) and inspect the exact commit's CI for exercised code,
composed browser UI and packaging results. CI can build Intel/Apple Silicon and
run native/isolated-preview smoke checks; it cannot establish the owner's live
microphone, provider grants, account allowance, hosted worker or response quality.
A skipped check remains unverified. Run the relevant
[on-Mac acceptance checks](ON_MAC_ACCEPTANCE.md) after updating.

Text inference uses documented ChatGPT sign-in and plan allowance. Images and
real-time audio use separately configured API connections. No other application's
credentials are reused and no optional API is a fallback for normal text.
New database tables/columns are additive; default account and tool boundaries
are preserved. Local builds remain ad-hoc signed unless real Developer ID
credentials are supplied through the existing release workflow.

See [RELEASE_2_8.md](RELEASE_2_8.md) for workflow details,
[UPGRADE_NOTES.md](UPGRADE_NOTES.md) for migration/setup, and
[Response checks](evals/README.md) for genuine matched-output evaluation.
