# APRIL 2.7 capability comparison

This records the December 2026 implementation. Source behavior, offline tests,
configured services and observed model quality are separate evidence. APRIL
remains a personal desktop-only macOS assistant for Intel and Apple Silicon.
The release is version **2.7.0**, build **20700**.

## Implemented capabilities and remaining boundaries

| Area | Current implementation | Remaining boundary |
| --- | --- | --- |
| Response intelligence | Compound task guidance, broader follow-up goal retention, optional native semantic intent matching, local previews and catalog-bounded automatic effort. Manual effort and current user corrections take precedence. | The selected model supplies underlying intelligence. Local routing is heuristic and native embedding availability varies. Matched captures and human review are needed to assess quality. |
| Task coordination | Revision-checked dependency plans, acceptance criteria, actual same-run evidence IDs, invalidation after goal/prerequisite changes, Activity display, checkpoints, bounded delegation and continuation. | A plan does not prove work was done. The model can request review, not certify owner acceptance. Time/tool limits, account scopes and uncertain-action barriers remain. |
| Memory and context | Approved scoped/expiring/pinned memories, hybrid retrieval, related-statement review across different keys, optional native semantic candidates, revision-bound reconciliation, provenance and longer relevant follow-up continuity. | No private ChatGPT memory/history import. Candidates do not establish truth or contradiction; memory changes require review. Token estimates are local bounds, not provider measurements. |
| Voice | On-device voice/tool conversations plus optional API speech-to-speech with echo cancellation/interruption. Linked sessions explicitly select current-chat context, approved memory, read-only apps and optional captions. Captions can be reviewed and saved once. | Dedicated audio/transcription API setup and separate billing; actual device, latency and language quality need live acceptance. No continuous camera/video, background wake service or hosted ChatGPT voice entitlement. |
| Visual inputs | Explicit image/screen submission and reviewed timestamped video frames can be used in ordinary chat and linked real-time sessions. | Bounded still-image evidence. No claims about omitted frames, continuous motion or unprovided video audio. Capture and submission remain deliberate. |
| Rich output | Existing charts, comparisons, quizzes, sources, timelines and live-information cards; new composition of supported components and local parameterized scenario calculators. | Data-only validation and arithmetic allowlists. Scenarios are assumptions/calculations, not verified forecasts. No arbitrary generated scripts in the WebView. |
| Files and artifact design | Original document readers, editable drafts/Office/PDF exports, immutable dataset joins and quality checks, deterministic layout repair proposals, exact-export inspection and reviewed copies. | Bounded formats and supported layout repairs. Heuristic diagnostics do not prove visual fidelity; target-app/page inspection remains necessary. Some renderers require separately installed software. |
| Browser and desktop | Isolated visible browser, reviewed interactions, explicit handoff and native resumption, fresh controls after manual steps, retained selected native-app controls. | Origin/network restrictions continue during handoff. No page inspection while handed off and no inferred login success. Unsupported authentication flows can still require separate setup. |
| Research and live information | Domain-guided research, selected-source delegation, source/claim receipts, counterevidence and coverage; explicit weather/reference rates/licensed image discovery and optional stock/sports/place/product adapters. | Provider credentials, quotas and bounded coverage remain. A citation renderer does not verify a page. Search results do not prove inventory; reference rates are not executable quotes. |
| Connected apps and extensions | Selected-app unified discovery, original read-next IDs and per-source errors, scoped read connectors, exact reviewed writes, HTTP MCP and readiness/setup directory. | Real registrations, grants and provider configuration remain necessary. No universal hosted marketplace, implicit account-wide search or arbitrary stdio execution. |
| Coding and websites | Restricted local editing/build/test, checkpoint/diff review, source-bound acceptance, reviewed branch publication, website release manifests and reviewed exact-source deployment to an existing matching Render service. | No managed hosted coding VM. Runtime/dependency/hosting accounts and credentials need setup. In-app GitHub publication still uses review branches; a deploy receipt alone does not establish the live site. |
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

See [RELEASE_2_7.md](RELEASE_2_7.md) for workflow details,
[UPGRADE_NOTES.md](UPGRADE_NOTES.md) for migration/setup, and
[Response checks](evals/README.md) for genuine matched-output evaluation.
