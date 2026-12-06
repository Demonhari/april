# APRIL 2.6 capability comparison

This tracks the implementation work requested in December 2026. Source code,
passing tests, configured services and observed model quality are separate
evidence. APRIL remains the owner's personal desktop-only macOS assistant.

## Comparison items addressed

| Comparison area | 2.6 implementation / retained foundation | Remaining boundary |
| --- | --- | --- |
| Response intelligence and naturalness | Compound-intent task guidance grounded in registered tools, explicit composer suggestions, response/language preferences, follow-up topic resolution, scoped continuation and captured-response review. | A client does not replace the selected model's underlying intelligence. Quality needs matched prompts/models/settings and human review; no numerical ChatGPT parity claim. |
| Custom assistants | Versioned account-scoped instructions, knowledge notes, templates and recommended tools; exact revision selection per turn and on resume. | Instructions do not grant tools. No hosted public assistant store, shared credentials or transfer of private ChatGPT GPT configurations. |
| Learning | Per-turn Study guidance, reviewed saved flashcards, answer reveal, explicit recall grading, due dates and persisted progress. | Local practice and self-reported recall. No independently measured mastery or cloud learning account. |
| Rich interactive output | Sourced places/directions links, product discovery, licensed image references, hourly weather, reference rates, US stock and football cards; local pan/zoom coordinate overview; retained charts, tables, quizzes, forms, diagrams and previews. | Provider quotas/credentials and bounded market/sport coverage remain. No verified retailer inventory, street-map tile service or universal live feed. Remote thumbnails/maps do not load automatically. |
| Live information | Explicit Open-Meteo place/forecast/hourly reads, Frankfurter reference conversion, Openverse image discovery and optional Finnhub, football-data.org and Brave adapters. Exact rendered receipts retain times, sources and coverage. | Requires Web for the turn; keyed lookups additionally require native review. Rates are dated reference rates; search results and weather model estimates retain their stated limitations. No implicit device location or alert service. |
| Memory and long context | Scoped/expiring/pinned approved memories, hybrid lexical/optional native semantic recall with coverage diagnostics, reviewed paraphrase/correction reconciliation and revision-bound relationships; prior-message/project retrieval and extractive continuity. | No import of ChatGPT private memory/history. Native embedding availability varies by language/device; fallback is visible. Reconciliation requires owner judgment. Local token estimates are not provider measurements. |
| Multi-step autonomy | Existing dependency graph, checkpoints, follow-ups, bounded parallel reads and continuation; new durable unresolved-action priority and explicit evidence-based acceptance. | User control, time/tool budgets and write review remain. No unlimited unattended write agent or automatic replay after interruption. |
| Voice and multimodal | On-device voice/tool conversations plus optional separately billed speech-to-speech Realtime API sessions with native echo cancellation, interruption, mute/end and time limits; audio-file transcription, images/screens and reviewed video frames remain. | Real-time audio requires a dedicated API key and supported Mac device; its separate session has no saved context/tools. No continuous camera/live video, background wake service or measured ChatGPT voice-quality equivalence. |
| Files and artifacts | Immutable dataset joins with cardinality/duplicate/coverage checks, local sorting/quality analysis, persistent drafts, original document readers, editable Office/PDF exports and inspections of actual exported structure and numeric cells. | Bounded formats/ranges remain. Structural/design checks do not establish visual or Office fidelity; inspect exported pages in the target app. Large arbitrary Python analysis needs the separately enabled restricted runtime. |
| Coding and websites | Local Codex editing/build/test, localhost preview, source diffs/checkpoints, commit-pinned checkout/publication and acceptance; hashed website release packages and reviewed exact-source deployment to an existing matching Render service. | No managed hosted coding VM. New hosting accounts/resources, dependencies and credentials need explicit setup. Publication within APRIL still uses reviewed branches; deployment receipts do not alone establish a live site. |
| Research | Domain-guided web research and bounded delegation; claim citations, coverage/counterevidence/source stances, filterable status timelines and sourced information cards. | Rendering a citation does not verify the page or its interpretation. Completeness and freshness require reviewing actual evidence. |
| Connected apps and MCP | Selected-app unified discovery over existing supported read routes, bounded parallelism, per-source coverage/errors and original read-next identifiers; scoped integrations, reviewed writes, HTTP MCP and setup directory retained. | Real registrations/credentials/scopes remain necessary. Search semantics differ by app and metadata is not full content. No account-wide search grant, turnkey hosted marketplace or arbitrary stdio execution. |
| Desktop usability | Command palette, optional global quick chat, projects, file library, assistant/study controls, and a persistent account-scoped completion Inbox with opt-in generic native alerts. | Native alerts depend on macOS settings. Temporary chats produce no durable notifications. Inbox is capped at 300 receipts, with up to 100 displayed at once. |
| Quality evaluation | Twenty-three matched cases: ten eligible text cases plus thirteen manual tool/artifact/evidence/memory/audio cases; actual captures, response/configuration fingerprints, human scoring, coverage and regression reports. | Offline unit counts and text matches do not measure model parity. Manual workflows need genuine observations; rubric scores are human judgments. |
| Cloud, sharing and delivery | Separately hosted read-only worker, authenticated jobs/schedules, deduplicated imports, encrypted selective transfers, opt-in folder sync and Intel/Apple Silicon packaging. | Hosting, server credentials and Developer ID signing require real setup. No hosted account backend, public sharing, realtime co-editing or mobile client is introduced. New assistants/study records and memory reconciliation audits remain local rather than silently expanding selective exports. |

## What a repository update can establish

Source changes and tests establish that implemented workflows have exercised
contracts and observable behavior within their tested environment. CI can build
the Intel/Apple Silicon application and run browser/native smoke checks. It
does not establish that an owner's provider grants, microphone, global shortcut,
image entitlement, remote worker or live model are configured and working.

The release's build number is 20600 (version 2.6.0). Local builds remain ad-hoc
signed unless the owner supplies Developer ID credentials for the existing
signing/notarization process. Text inference continues through the documented
ChatGPT sign-in/plan path; image generation and real-time audio use separately
configured API connections. Real-time audio is never a fallback for local voice
or normal text inference.
No existing authorization boundary is widened merely to resemble another
product's workflow.

Run [verify.sh](verify.sh), inspect the exact commit's CI, then record the
relevant [on-Mac acceptance results](ON_MAC_ACCEPTANCE.md). Use
[Response checks](evals/README.md) to assess answer quality against real captured
responses with matched configurations.
