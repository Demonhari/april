# APRIL 2.8 capability comparison

This records the December 2026 implementation. Source behavior, offline tests,
configured services and observed model quality are separate evidence. APRIL
remains a personal desktop-only macOS assistant for Intel and Apple Silicon.
The displayed release is version **2.8.0**, build **20800**. The latest source
includes the integrated 2.9 workflows described in
[the integration guide](docs/DESKTOP_CAPABILITY_INTEGRATION.md).

## Implemented capabilities and remaining boundaries

| Area | Current implementation | Remaining boundary |
| --- | --- | --- |
| Response intelligence and composer | Exact-quote request checklists, longer goal/constraint retention, inspectable source fragments and optional local inline completions; native intent matching and catalog-bounded effort selection. | The selected model supplies underlying intelligence. Local completion/routing is heuristic and native embeddings vary. Matched captures and human review are needed to assess quality. |
| Task coordination | Revision-checked dependency plans, acceptance criteria, actual same-run evidence IDs, invalidation after goal/prerequisite changes, Activity display, checkpoints, bounded delegation and continuation. | A plan does not prove work was done. The model can request review, not certify owner acceptance. Time/tool limits, account scopes and uncertain-action barriers remain. |
| Memory and context | Approved scoped/expiring/pinned memories, hybrid retrieval, related-statement review, revision-bound reconciliation, source-linked revision timeline/restoration, opt-in persistent distributed-passage indexing with exact offsets/hashes, and current-chat goal/constraint continuity. | No private ChatGPT memory/history import. Migrated histories are labeled first observed. Candidates do not establish truth; changes require review. Token estimates are local bounds. Passage sampling is not exhaustive; native embedding spaces are language/model-specific. |
| Voice | On-device voice/tool conversations with fast/adaptive/manual endings, bounded manual transcript hold and content-free session timings; optional API audio with reviewed context, app reads and captions, plus reviewed handoff into an ordinary selected-tool task with pinned progress/results. | Voice/task handoff ends the audio session and preserves selected turn grants. Actual device/recognition quality needs live acceptance. Session timings do not establish model latency. API audio has separate setup/billing; no continuous camera, background wake service or hosted voice entitlement. |
| Visual inputs | Explicit image/screen submission and reviewed timestamped video frames can be used in ordinary chat and linked real-time sessions. | Bounded still-image evidence. No claims about omitted frames, continuous motion or unprovided video audio. Capture and submission remain deliberate. |
| Rich output | Charts, comparisons, quizzes, sources, timelines, live-information cards, composed components, offline coordinate/3-D views and scenario parameter sweeps. | Data-only validation and bounded arithmetic. Coordinate views have no maps/route/geocoding service. Scenarios are calculations, not verified forecasts; no generated scripts run in the WebView. |
| Files and artifact design | Original document readers, editable drafts/Office/PDF exports, immutable dataset joins and quality checks, deterministic layout repair proposals, exact-export inspection, reviewed copies, and bounded dependency-aware forward/cross-sheet formula calculation with cycle rejection. | Bounded formats and supported layout repairs. Heuristic diagnostics do not prove visual fidelity; target-app/page inspection remains necessary. Some renderers require separately installed software. |
| Python analytics | Optional stateful local container with pandas/NumPy/matplotlib/SciPy, immutable selected-table import, exact cell review, bounded text/artifacts and native export; selected session tools in the normal conversation. | Explicit Docker/image setup and supported isolation controls are required. No network or host mounts; 45-second cells, 24 cells, 15-minute sessions, 1 GiB memory. A timeout ends the session; export before expiry. |
| Browser and desktop | Isolated browser, reviewed interactions, native handoff/resumption, bounded current-control search, accessible labels and ambiguity/disabled-state reporting; selected native-app controls; fresh read-only recovery and explicit uncertain outcomes for interrupted actions. | Origin/network restrictions continue during handoff. Fresh search never replays an action. No inferred login success or hosted browser service; unsupported auth flows need separate setup. |
| Research and live information | Domain-guided research, selected-source delegation, source/claim receipts, counterevidence and coverage; explicit weather/reference rates/licensed image discovery and optional stock/sports/place/product adapters. | Provider credentials, quotas and bounded coverage remain. A citation renderer does not verify a page. Search results do not prove inventory; reference rates are not executable quotes. |
| Connected apps and extensions | Selected-app discovery, scoped reads/reviewed writes, MCP allowlists/OAuth, and versioned JSON instruction packages with reviewed install/restore, managed-skill protection and setup guidance. | Provider credentials/registrations remain separate. Package readiness is local configuration, not live access. No implicit account-wide search, executable plugin loader or public marketplace. |
| Coding and websites | Source-hashed repository retrieval, failure-receipt analysis and repair, standalone pinned worktree setup, restricted local execution, checkpoint review, source-bound acceptance, reviewed publication/deployment, and up to three separately granted repository runtimes with a six-task dependency graph. | No managed coding VM or new unrestricted shell grant. Runtime/dependencies/hosting need setup. In-app GitHub publication uses review branches; deploy receipts alone do not establish the live site. |
| Responsibilities and Space | Durable objectives, linked work/schedule evidence, due review and idempotent queued next actions, and explicitly scheduled read-only checks with refreshed scope-bound evidence; local versioned page/grid/slide editors, response import, source checks/refresh and native exports. | Existing work grants apply. Source refresh checks local evidence and never silently reads a provider. No public links, hosted account backend or concurrent multi-user editing. |
| Hosted work and recovery | Independently hosted read-only jobs/schedules, durable bounded read receipts, explicit recovery with unchanged grants, one-use continuation records, opt-in 1–12 segments and 1–120 minutes, deduplicated completed-result imports. | Hosting, persistent storage, server credentials and token rotation are separate. Interrupted work never silently restarts; recurring work pauses on unfinished outcomes. No distributed scheduler or hosted OAuth/token-refresh service is introduced. |
| Custom assistants and learning | Revisioned local instructions/knowledge/templates/tool recommendations, Study mode, reviewed flashcards, explicit recall grading and due progress. | Instructions grant no tools. No public assistant marketplace, shared credentials or independently measured mastery. Records stay account scoped and local. |
| Desktop usability | Projects, file library, command palette, optional quick chat, completion inbox, opt-in generic notifications and bounded caching of unchanged completed response rendering. | Native alerts/shortcuts depend on macOS settings. Temporary chats produce no durable notifications. No measured responsiveness improvement is claimed without device benchmarks. |
| Quality evaluation | 100 authored matched cases with exact prompts, manual setup/evidence requirements, actual capture support, response/configuration fingerprints, human scoring and regression reports. | Case count, offline tests and mechanical matches do not measure ChatGPT parity. No live model/device/tool observations are fabricated by supplying an evaluation catalog. |
| Sharing and delivery | Existing encrypted selective transfers, opt-in folder sync, Intel/Apple Silicon packaging and optional signing/notarization workflow. | No hosted account backend, public sharing, realtime co-editing or mobile client. Developer ID credentials are not supplied. Some local record types intentionally remain outside selective transfer formats. |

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
