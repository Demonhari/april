# APRIL 2.5 capability comparison

This tracks the implementation work requested in December 2026. Source code,
passing tests, configured services and observed model quality are separate
evidence. APRIL remains the owner's personal desktop-only macOS assistant.

## Comparison items addressed

| Comparison area | 2.5 implementation / retained foundation | Remaining boundary |
| --- | --- | --- |
| Response intelligence and naturalness | Adaptive task guidance, actual registered tool inventory, explicit local composer suggestions, response/language preferences, scoped continuation and captured-response review. | A client does not replace the selected model's underlying intelligence. Quality needs matched prompts/models/settings and human review; no numerical ChatGPT parity claim. |
| Custom assistants | Versioned account-scoped instructions, knowledge notes, templates and recommended tools; exact revision selection per turn and on resume. | Instructions do not grant tools. No hosted public assistant store, shared credentials or transfer of private ChatGPT GPT configurations. |
| Learning | Per-turn Study guidance, reviewed saved flashcards, answer reveal, explicit recall grading, due dates and persisted progress. | Local practice and self-reported recall. No independently measured mastery or cloud learning account. |
| Rich interactive output | New validated places/directions links, product comparisons, image-reference results, weather, market and sports cards; retained charts, tables, quizzes, forms, diagrams and previews. | Cards require sourced data. There is no universal shopping, financial, sports, image-search or live-map service. Remote thumbnails/maps do not load automatically. |
| Live weather | Explicit place-name lookup and bounded Open-Meteo forecasts with requested coordinates, verified units, source URL, UTC dates, timestamps and exact rendered receipts. | Requires Web for the turn and provider availability. Current conditions are model estimates; old snapshots remain historical. No implicit device location or alert service. |
| Memory and long context | Scoped/expiring/pinned approved memories, hybrid lexical/optional native semantic recall with coverage diagnostics, reviewed paraphrase/correction reconciliation and revision-bound relationships; prior-message/project retrieval and extractive continuity. | No import of ChatGPT private memory/history. Native embedding availability varies by language/device; fallback is visible. Reconciliation requires owner judgment. Local token estimates are not provider measurements. |
| Multi-step autonomy | Existing dependency graph, checkpoints, follow-ups, bounded parallel reads and continuation; new durable unresolved-action priority and explicit evidence-based acceptance. | User control, time/tool budgets and write review remain. No unlimited unattended write agent or automatic replay after interruption. |
| Voice and multimodal | Existing on-device recognition, native speech, interruption/echo controls, audio-file transcription, images and screen captures; new automatic installed-voice language matching with visible fallback, cleaner spoken prose and reviewed timestamped video-frame attachments. | Native speech is not a cloud speech-to-speech model. No continuous camera/live video or model-native real-time emotional/prosodic audio service. On-device language support depends on installed Apple resources. |
| Files and artifacts | File filters/sorting/local excerpt previews, persistent draft revisions, original document readers, complete bounded data queries, editable Office/PDF exports, five design presets, dashboard slides and export quality checks. | Bounded formats/ranges remain. Design checks do not establish visual or Office fidelity; inspect exports. Large arbitrary Python analysis needs the separately enabled restricted runtime. |
| Coding | Existing local Codex editing/build/test, live localhost preview, source diffs/checkpoints, commit-pinned checkout setup, binary publication, saved goals and dated exact-commit CI; new source-bound acceptance definitions and publication gates. | No managed hosted coding VM. Runtime/dependency installation and network-denied sandbox requirements remain explicit. Publication within APRIL still uses reviewed branches. |
| Research | Domain-guided web research and bounded delegation; claim citations, coverage/counterevidence/source stances, filterable status timelines and sourced information cards. | Rendering a citation does not verify the page or its interpretation. Completeness and freshness require reviewing actual evidence. |
| Connected apps and MCP | Scoped GitHub/Render/Google/Microsoft/Slack/Notion/Dropbox integrations, separate reviewed writes and HTTP MCP; searchable capability directory with stored checks and setup navigation. | Real registrations/credentials/scopes remain necessary. Local readiness is not live provider health. No turnkey hosted marketplace, arbitrary stdio execution or server-initiated sampling. |
| Desktop usability | Command palette, optional global quick chat, projects, file library, assistant/study controls, and a persistent account-scoped completion Inbox with opt-in generic native alerts. | Native alerts depend on macOS settings. Temporary chats produce no durable notifications. Inbox is capped at 300 receipts, with up to 100 displayed at once. |
| Quality evaluation | Explicit live text-case capture, manual tool/artifact evidence imports, response/configuration fingerprints, per-dimension human scoring bound to response digests, coverage reports and regression checks. | Offline unit counts and text matches do not measure model parity. Tool/file/visual tasks need genuine manual evidence; rubric scores are human judgments. |
| Cloud, sharing and delivery | Separately hosted read-only worker, authenticated jobs/schedules, deduplicated imports, encrypted selective transfers, opt-in folder sync and Intel/Apple Silicon packaging. | Hosting, server credentials and Developer ID signing require real setup. No hosted account backend, public sharing, realtime co-editing or mobile client is introduced. New assistants/study records and memory reconciliation audits remain local rather than silently expanding selective exports. |

## What a repository update can establish

Source changes and tests establish that implemented workflows have exercised
contracts and observable behavior within their tested environment. CI can build
the Intel/Apple Silicon application and run browser/native smoke checks. It
does not establish that an owner's provider grants, microphone, global shortcut,
image entitlement, remote worker or live model are configured and working.

The release's build number is 20500 (version 2.5.0). Local builds remain ad-hoc
signed unless the owner supplies Developer ID credentials for the existing
signing/notarization process. Text inference continues through the documented
ChatGPT sign-in/plan path; image generation remains a separately configured API.
No existing authorization boundary is widened merely to resemble another
product's workflow.

Run [verify.sh](verify.sh), inspect the exact commit's CI, then record the
relevant [on-Mac acceptance results](ON_MAC_ACCEPTANCE.md). Use
[Response checks](evals/README.md) to assess answer quality against real captured
responses with matched configurations.
