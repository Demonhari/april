# APRIL 2.4 capability comparison

This file closes the implementation checklist from the December 2026 comparison
without treating source code, setup, live acceptance and model quality as the
same evidence. APRIL is the owner's personal desktop-only macOS assistant.

## Comparison items addressed

| Comparison area | 2.4 implementation / retained foundation | Remaining boundary |
| --- | --- | --- |
| Response intelligence and naturalness | Adaptive response policy; latest-request language precedence; editable detail, language and tone; evidence/completeness instructions; real response checks and human review. | A client cannot replace a model's underlying intelligence. Answer quality needs actual matched prompts/models/settings and human assessment. |
| Rich interactive output | Existing calculators, comparison cards, sortable tables, quizzes, forms, drafts, artifact cards and sandboxed previews remain. New claim-level citations, source/evidence/timeline cards, chart controls/CSV and mindmap/quadrant diagrams. | No universal ChatGPT component/marketplace API or built-in live maps, shopping, weather or image-search feed. Extensions and independent provider services can supply additional data. |
| Memory and long context | Existing explicit memory, conflicts, suggestions, prior-message/project retrieval and extractive continuity; new scoped/expiring/pinned memories, relevance, reviewed deduplication, provenance, selection preview and budget diagnostics. | No import of ChatGPT's private memory/history. Local token estimates are conservative, not provider measurements. Unsupported semantic languages use visible keyword fallback. |
| Multi-step autonomy | Existing dependency graph, checkpoints, follow-ups, bounded parallel reads and continuation; new durable unresolved-action priority and explicit evidence-based acceptance. | User control, time/tool budgets and write review remain. No unlimited unattended write agent or automatic replay after interruption. |
| Voice and multimodal | Existing on-device recognition, native speech, interruption/echo controls, audio-file transcription, images and screen captures; new automatic installed-voice language matching with visible fallback, cleaner spoken prose and reviewed timestamped video-frame attachments. | Native speech is not a cloud speech-to-speech model. No continuous camera/live video or model-native real-time emotional/prosodic audio service. On-device language support depends on installed Apple resources. |
| Files and artifacts | Existing persistent drafts, selected revisions, editable DOCX/PPTX/XLSX/PDF exports, original document readers, exact-byte/page review and design feedback; richer source/chart output and complete local data queries in 2.4. | Format limits and original-byte/range bounds remain. Complex Office fidelity needs inspection in the target application. Large arbitrary Python analysis requires the supported optional local runtime. |
| Coding | Existing local Codex editing/build/test, live localhost preview, source diffs/checkpoints, commit-pinned checkout setup, binary publication, saved goals and dated exact-commit CI; new source-bound acceptance definitions and publication gates. | No managed hosted coding VM. Runtime/dependency installation and network-denied sandbox requirements remain explicit. Publication within APRIL still uses reviewed branches. |
| Research | Existing domain-guided web research and bounded independent delegation; new per-claim sources, disagreements/unresolved evidence presentation and source-aware timelines. | Citation placement does not verify the page or the model's interpretation. Research completeness and freshness require a real source review. |
| Connected apps and MCP | Existing read/write-reviewed GitHub, Render, Google, Microsoft, Slack, Notion and Dropbox integrations, original file readers, connection probes and HTTP MCP with multimodal output. | Real provider registrations, scopes and credentials are necessary. No turnkey managed marketplace, arbitrary stdio process execution, dynamic MCP client registration or server-initiated sampling. |
| Desktop usability | Existing search, projects, independent tasks, file library and setup screens; new command palette/recent-chat search, keyboard navigation, optional global quick chat, dataset and video review workflows. | macOS permissions and device behavior need owner-machine acceptance. The global shortcut is a session opt-in and may conflict with another app. |
| Quality evaluation | Live, explicitly authorized signed-in text-case capture, import/export, model/input/configuration fingerprints, cancellation, source-bound coding checks, human notes, baseline and CLI regression gates. | Tool/file/visual cases require manual captures. Neither test count nor mechanical text matching is a numerical ChatGPT parity score. |
| Cloud, sharing and delivery | Existing read-only separately hosted worker, authenticated jobs/schedules, deduplicated result import, encrypted project/profile transfer and opt-in folder sync. | Hosting/provisioning, server credentials and signing identity cannot be granted by this commit. No public share service, synchronized hosted account backend, live co-editing or mobile clients are introduced. |

## What a repository update can establish

Source changes and tests establish that implemented workflows have exercised
contracts and observable behavior within their tested environment. CI can build
the Intel/Apple Silicon application and run browser/native smoke checks. It
does not establish that an owner's provider grants, microphone, global shortcut,
image entitlement, remote worker or live model are configured and working.

The release's build number is 20400 (version 2.4.0). Local builds remain ad-hoc
signed unless the owner supplies Developer ID credentials for the existing
signing/notarization process. Text inference continues through the documented
ChatGPT sign-in/plan path; image generation remains a separately configured API.
No existing authorization boundary is widened merely to resemble another
product's workflow.

Run [verify.sh](verify.sh), inspect the exact commit's CI, then record the
relevant [on-Mac acceptance results](ON_MAC_ACCEPTANCE.md). Use
[Response checks](evals/README.md) to assess answer quality against real captured
responses with matched configurations.
